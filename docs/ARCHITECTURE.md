# IntelliMaintain - Software Architecture

This document explains how each block of the proposed architecture (synopsis Figure 1) is realised in software, and the main design decisions behind it.

## 1. Runtime processes

| Process | Command | Role |
|---|---|---|
| Secure MQTT broker | `python -m intellimaintain.broker.server` | TLS listener :8883, device authentication against the database, topic ACLs, connection-level intrusion detection |
| API + pipeline | `python -m intellimaintain.api.app` | FastAPI REST/WebSocket, ingestion pipeline (IDS → DB → ML → alerts), GenAI agent, serves the built dashboard |
| Virtual sensor fleet | `python -m intellimaintain.simulator.device_sim` | one MQTT client per virtual ESP32, physics-based signals, fault injection, attack scenarios |
| *(real hardware)* | ESP32 firmware / `gateway.py` | replaces the virtual fleet; same contract |

`python run.py start` supervises all three. They share only the database and MQTT, so any of them can run on a different host.

## 2. Device ↔ cloud contract (v1)

Defined in `backend/intellimaintain/common/contract.py`, and implemented identically by the simulator, the ESP32 firmware and the Raspberry Pi gateway.

| Topic | Direction | Content |
|---|---|---|
| `intellimaintain/v1/<device_id>/telemetry` | device → cloud | signed readings, QoS 1 |
| `intellimaintain/v1/<device_id>/status` | device → cloud | `{"state":"online"...}` retained; the LWT publishes `offline` |
| `intellimaintain/v1/<device_id>/cmd` | cloud → device | `set_interval`, `reboot`, `identify` |

```json
{"device_id":"esp32-node-01","seq":1842,"ts":1758012345,"fw":"1.0.0",
 "readings":{"vibration_rms":2.31,"temperature":54.2,"current":7.8,
             "vibration_peak":6.1,"vibration_kurtosis":3.2,"crest_factor":3.1,"ambient_temperature":30.4},
 "sig":"<hmac-sha256 hex>"}
```

- **Required signals:** `vibration_rms` (mm/s velocity RMS, 10-1000 Hz, ISO 10816), `temperature` (°C), `current` (A RMS). Optional signals are imputed when absent.
- **Signature:** HMAC-SHA256 over the exact JSON bytes without `sig`, with `sig` appended as the last key. No JSON canonicalisation is needed on a microcontroller.
- **Freshness:** `seq` increases monotonically and restarts at 0 after a reboot. `ts` is NTP-synchronised UTC.
- **HTTP alternative:** `POST /api/ingest` with HTTP Basic auth (device id and password) and the same body. It goes through the same IDS.

## 3. Security layers

```
Device ──TLS 1.2──► Broker ─────────────────────────► IDS rules ──► IDS ML ──► pipeline
          │           │ bcrypt auth, blocked-device refusal    │ schema, identity, HMAC,  │ traffic features
          │           │ ACL: own topics only                   │ replay/freshness, rate,  │ IsolationForest
          │           │ brute force → account/IP lockout        │ physical plausibility,   │ RandomForest attack
          │           │ connection flood, topic scanning        │ impossible jumps         │ classifier
          │           └──► security events (internal topic) ───┴──► SecurityEvent + alerts + auto-quarantine
```

| Threat (proposal §6.3) | Control | Detection event |
|---|---|---|
| Eavesdropping | TLS 1.2+, private CA, SAN-checked server certificate | - |
| Unauthorised access | bcrypt device credentials, service accounts, disabled/blocked devices refused | `auth_failure`, `brute_force_attack`, `blocked_device_connect` |
| Topic abuse / sniffing | per-identity publish and subscribe ACLs | `acl_violation_publish`, `topic_scanning` |
| Data tampering / forgery | HMAC signature per device | `invalid_signature`, `missing_signature`, `device_spoofing` |
| Replay | sequence numbers + ±300 s timestamp window | `replay_attack`, `stale_timestamp` |
| Denial of service | token bucket (3 msg/s), connection rate limit, payload size limit | `flooding_dos`, `connection_flood`, `oversize_payload` |
| False data injection | physical sensor ranges, maximum rate of change | `data_injection`, `impossible_value_jump` |
| Low-and-slow / unknown attacks | ML over 12 traffic features in a 30 s window | `ml_flooding`, `ml_replay`, `ml_injection`, `ml_spoofing`, `ml_fuzzing` |

**Response:** offending messages are dropped **before** they reach prediction or storage. Five high-severity detections within two minutes quarantine the device: it is blocked in the database, the broker disconnects it and refuses reconnection, and a critical alert is raised with an incident analysis. Web login is rate-limited in the same way.

## 4. ML prediction service

### Training data - why a physics model
There is no public run-to-failure dataset with *vibration RMS + temperature + current* from small Indian SMB motors. `ml/physics.py` therefore models a motor-driven machine. A hidden health state follows `h(t) = 1 − (t/T)^p`. The degradation `d = 1 − h` passes through a convex signature curve that adds fault-specific effects to baseline behaviour, which depends on load and ambient temperature: shift load cycles, a daily ambient cycle and thermal lag.

| Fault mode | Vibration | Kurtosis / crest | Temperature | Current |
|---|---|---|---|---|
| Bearing wear | ↑↑ | ↑↑ (impulsive) | ↑ late | ↑ |
| Imbalance / misalignment | ↑↑ | ↓ (sinusoidal) | ↑ | ↑ |
| Overheating / cooling failure | ↑ late | - | ↑↑ | ↑ |
| Electrical fault | ↑ (2× line) | - | ↑ | ↑↑ + unstable |

`ml/dataset.py` samples 700 machine lives × 36 windows (25,200 windows). Each window has 30 consecutive readings taken at a random point of life, with a random machine size, ISO class, time-to-failure, wear shape, load and **sampling interval (2 s to 20 min)**. This domain randomisation lets the same model serve 5 s hardware readings and the time-accelerated simulator.

### Features (`ml/features.py`, shared by training and serving)
There are 18 features. They are normalised by nameplate data (ISO class zone limits, rated current, temperature limits) so one model covers motors, pumps, fans and compressors: vibration level/maximum/variability/trend, kurtosis, crest factor, peak ratio, temperature level/rise/normalised margin/trend, current ratio/variability/trend, and load-compensated temperature rise and vibration.

### Models (`ml/train.py`, `ml/deep.py`)
| Task | Candidates | Selection |
|---|---|---|
| P(failure within 168 h) | RandomForest, HistGradientBoosting | validation ROC-AUC |
| Fault type (5 classes) | HistGradientBoosting | - |
| RUL (h, capped 1000) | HistGradientBoosting, RandomForest, PCA+MLP (Kang et al. 2021) | validation RMSE |
| Anomaly | IsolationForest on healthy windows | calibrated to p50-p99.5 |
| Multi-task deep model | Conv1d×2 → GRU → shared MLP → 3 heads (PyTorch) | optional backend `dl` / `ensemble` |

Splits are grouped by machine life, so there is no leakage between windows of the same machine.

### Serving (`ml/predictor.py`, `services/pipeline.py`)
Every 5 readings per machine, the pipeline runs these models on the latest 30-reading window and combines the outputs with an **engineering condition score** (ISO 10816 zone, temperature margin, current ratio, kurtosis):

`health index = 100 × (0.55 × (1 − P_fail) + 0.45 × condition)` → healthy ≥ 75, warning 50-75, critical < 50. Vibration zone D or a temperature above the critical limit forces *critical*.

Outputs are exponentially smoothed (α = 0.35) to avoid flicker. Each prediction also carries human-readable *contributing factors*, which the dashboard and the agent use as explanations.

## 5. Alert engine (`services/alerts.py`)
- Rules: vibration zone C/D, temperature warning/critical, current overload (>110 %/125 %), ML failure prediction (P ≥ 0.5 or RUL < 120 h), developing fault signature, security events (high and critical), sensor node offline (via LWT or 60 s silence).
- One active alert per (machine or device, rule). Alerts open after 2 consecutive evaluations, **escalate** in place, and **auto-resolve** after 6 clear evaluations.
- Channels: WebSocket to the dashboard (toasts, bell, browser notifications); optional e-mail (SMTP), Telegram and a generic webhook (for CMMS/ERP), with a minimum severity and a rate limit.
- A new critical alert triggers an **AI incident report** that is attached to the alert and indexed into the knowledge base.

## 6. GenAI diagnostic agent (`agent/`)

```mermaid
flowchart LR
  START --> retrieve["retrieve<br/>(RAG: Chroma similarity search,<br/>scoped to the machine mentioned)"]
  retrieve --> agent["agent<br/>(LLM + system prompt with live fleet snapshot<br/>+ retrieved context)"]
  agent -- tool calls --> tools["tools<br/>fleet overview · machine status · sensor trends ·<br/>alerts · security events · knowledge search ·<br/>maintenance history · create work order"]
  tools --> agent
  agent -- final answer --> END
```

- **RAG over logs and live predictions:** static knowledge (8 engineering documents: ISO 10816, bearing failure stages, motor electrical/thermal faults, imbalance/misalignment, pumps/compressors/fans, LOTO and work-order SOP, IIoT security playbook, system guide), machine profiles, maintenance history and incident reports are embedded locally with `BAAI/bge-small-en-v1.5` into Chroma. **Live predictions** change every few seconds, so they reach the model through the system-prompt snapshot and tools rather than embeddings.
- **Memory:** a LangGraph checkpointer per chat session; conversations are also stored in the database.
- **Providers:** Anthropic Claude (`claude-opus-5`, with server-side refusal fallbacks enabled), Groq, OpenAI, Gemini or Ollama, selected automatically from configured keys. With no key the **offline analyst** answers with intent detection, the same tools, RAG sources and a fault-specific action playbook, so the system stays usable in air-gapped plants.
- **Why RAG rather than fine-tuning:** plant data changes continuously, answers must cite verifiable sources, and a student team cannot maintain a fine-tuned LLM. RAG grounds a general model in plant-specific facts without retraining (Lewis et al. 2020).

## 7. Data model (`db/models.py`)

| Table | Content |
|---|---|
| `machines` | nameplate data, ISO class, temperature limits, criticality |
| `devices` | edge nodes: bcrypt password hash, HMAC key, status (active/blocked/disabled), calibration, replay counters, telemetry statistics |
| `sensor_readings` | time series (indexed by machine and time) - becomes a hypertable on TimescaleDB |
| `predictions` | health index, failure probability, RUL, fault probabilities, ISO zone, model version, contributing factors |
| `alerts` | severity, category, rule, lifecycle (open/acknowledged/resolved), AI summary, occurrences |
| `security_events` | source (broker/ids-rules/ids-ml/api), type, severity, device, IP, action taken |
| `maintenance_logs` | work orders and history, including the confirmed root cause (`fault_type`) used for retraining |
| `users`, `chat_messages` | RBAC accounts (admin/engineer/viewer) and assistant conversations |

SQLite (WAL mode) is the default; set `DATABASE_URL` for PostgreSQL or TimescaleDB. Readings and predictions older than `READING_RETENTION_DAYS` (30) are purged every hour.

## 8. Frontend (`frontend/`)
React 19 + TypeScript + Vite + Tailwind CSS v4 + Recharts. A single WebSocket per tab feeds an external store: high-frequency telemetry is appended to charts without re-rendering the app, and aggregate state is published about three times per second. Charts use one y-axis each (small multiples), limit lines for ISO zones and temperature/current limits, a fixed categorical colour per signal, and reserved status colours that always appear with an icon and a label. Light and dark themes are supported, and the layout is responsive down to phone width.
