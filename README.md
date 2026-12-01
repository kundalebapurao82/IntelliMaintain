# IntelliMaintain

**Secure, AI-driven predictive maintenance and conversational diagnostics for Industrial IoT.**

IntelliMaintain continuously monitors **vibration, temperature, and current** on rotating industrial machinery. Telemetry travels over a **TLS-secured MQTT pipeline** protected by a two-layer Intrusion Detection System (IDS), feeds **machine learning / deep learning models** for failure risk, Remaining Useful Life (RUL), and fault classification, and powers a **LangGraph RAG diagnostic assistant** inside a **real-time React dashboard**.

The entire stack runs locally out of the box with a physics-based **virtual ESP32 fleet**. Real **ESP32 sensor nodes** and **Raspberry Pi edge gateways** speak the exact same signed telemetry contract, allowing physical hardware to plug in with zero backend changes.

---

## Key Features

- **Multi-Sensor Edge Monitoring:** Supports ESP32 (`ADXL345`, `DS18B20`, `SCT-013`), Raspberry Pi gateways (`mock`, `i2c`, `serial` backends), and a built-in virtual fleet simulator.
- **Zero-Trust IIoT Security & IDS:** TLS 1.2+ MQTT broker, bcrypt device authentication, per-device topic ACLs, HMAC-SHA256 signed payloads, replay/rate/injection rule engine, and ML anomaly/attack detection (`IsolationForest` + `RandomForest`) with automatic device quarantine.
- **Predictive Maintenance & RUL:** `scikit-learn` (`HistGradientBoosting`, `RandomForest`, `IsolationForest`) and optional PyTorch (`1D-CNN + GRU`) models estimating 7-day failure probability, RUL, ISO 10816 vibration zone, and fault mode with human-readable contributing factors.
- **GenAI Diagnostic Assistant:** LangGraph agent with local `Chroma` + `BAAI/bge-small-en-v1.5` RAG over maintenance SOPs, live fleet tools, automatic critical incident analysis, and an offline analysis mode when no LLM API key is configured.
- **Unified Real-Time Dashboard:** React 19 + TypeScript + Tailwind CSS + Recharts interface with live WebSocket telemetry, alert workflows, work-order tracking, security console, device provisioning, model metrics, and an interactive Simulation Lab.

---

## Architecture

```mermaid
flowchart LR
  subgraph Edge["Edge & Sensors"]
    S1["ESP32 Node<br/>ADXL345 · DS18B20 · SCT-013"]
    S2["Raspberry Pi Gateway"]
    SIM["Virtual ESP32 Fleet<br/>(Physics Simulator)"]
  end
  subgraph Sec["Secure Broker & IDS"]
    B["MQTT Broker (TLS 1.2)<br/>Auth · ACLs · Brute-force Protection"]
    IDS["IDS Layer 1: Rules<br/>HMAC · Replay · Rate · Plausibility"]
    IDS2["IDS Layer 2: ML<br/>IsolationForest + RandomForest"]
  end
  subgraph Core["FastAPI Backend"]
    P["Ingestion Pipeline"]
    ML["ML Prediction Service<br/>Risk · RUL · Fault Type · Anomaly"]
    AL["Alert Engine & Notifier"]
    DB[("SQLite / TimescaleDB")]
    AG["LangGraph + RAG Agent<br/>(Chroma Vector Store)"]
  end
  UI["React Dashboard + Chat UI"]

  S1 -- "Signed JSON / TLS MQTT" --> B
  S2 -- "Signed JSON / TLS MQTT" --> B
  SIM -- "Same Contract" --> B
  B --> IDS --> P
  IDS -.-> IDS2
  P --> DB
  P --> ML --> AL
  ML --> DB
  AL --> DB
  DB --> AG
  ML --> AG
  AG <--> UI
  AL -- "WebSocket" --> UI
  P -- "WebSocket" --> UI
```

---

## Quick Start

**Prerequisites:** Python 3.10+ and Node.js 18+ (Docker is optional).

### 1. Setup & Run

**Windows (PowerShell):**
```powershell
.\setup.ps1
.\start.ps1
```

**Linux / macOS:**
```bash
./setup.sh
./start.sh
```

> **Tip:** Pass `-NoVenv` to `.\setup.ps1` if you prefer using an existing global Python environment, or `-DeepLearning` to also install PyTorch and train the deep learning model.

**Manual setup:**
```bash
pip install -r backend/requirements.txt
cd frontend && npm install && npm run build && cd ..
cd backend && python run.py setup && python run.py start
```

### 2. Open the Dashboard

Navigate to **http://localhost:8000** (API docs available at **http://localhost:8000/docs**).

| Username | Password | Role & Permissions |
|---|---|---|
| `admin` | `admin123` | Full access: devices, credentials, security, attack simulations, model retraining |
| `engineer` | `engineer123` | Acknowledge/resolve alerts, manage work orders, AI assistant, fault injection |
| `viewer` | `viewer123` | Read-only monitoring |

> Change these default credentials before deploying outside a local demo environment.

`python run.py start` launches three coordinated processes: the **TLS MQTT broker** (`:8883`), the **FastAPI backend & dashboard** (`:8000`), and the **virtual sensor fleet** (6 textile-plant machines, with accelerated degradation so live alerts and predictions appear within minutes).

### 3. Optional: Enable an LLM Provider

Without an API key, the AI Assistant runs in **offline analysis mode** using the same live diagnostic tools, RAG knowledge base, and deterministic templates. To enable full conversational responses, add one provider key to `backend/.env` and restart:

```ini
ANTHROPIC_API_KEY=...   # Claude (default when present)
# GROQ_API_KEY=...      # Groq (llama-3.3-70b-versatile)
# OPENAI_API_KEY=...    # OpenAI
# GOOGLE_API_KEY=...    # Google Gemini
# LLM_PROVIDER=ollama   # Local Ollama instance
```

---

## Dashboard Overview

| Page | Description |
|---|---|
| **Overview** | Fleet KPIs (average health, machines at risk within 7 days, active alerts, online nodes, security events, work orders) and live machine cards sorted worst-first |
| **Machine Detail** | Health index, 7-day failure probability, RUL, ISO 10816 zone, fault probabilities with contributing factors, and live multi-signal charts |
| **Alerts** | Deduplicated condition, prediction, security, and connectivity alerts with escalation, auto-resolve, and AI incident analysis on critical alerts |
| **AI Assistant** | Streaming diagnostic chat with visible tool execution, cited knowledge-base sources, and saved sessions |
| **Maintenance** | Work-order lifecycle management; closing work orders logs confirmed root causes for future retraining |
| **Security & IDS** | Security event timeline, attack breakdown, quarantined nodes, security controls checklist, and IDS model metrics |
| **Devices** | Provision nodes, download generated ESP32 `config.h` or Raspberry Pi `gateway.env` + `ca.crt`, bind nodes to machines, calibrate, rotate keys, or block/unblock |
| **ML Models** | Evaluation metrics, model comparisons, confusion matrices, feature importance, and one-click retraining |
| **Simulation Lab** | Compare predictions against simulator ground truth, inject faults, simulate node power-off, adjust time scale, and trigger 8 cyber-attack scenarios |

---

## Common Commands

Run from `backend/`:

```bash
python run.py start --no-simulator             # Run with real hardware nodes only
python run.py attack replay --machine PMP-201  # Trigger an IDS attack test scenario
python run.py train --dl                       # Retrain predictive + IDS models (including PyTorch)
python run.py reset                            # Wipe and re-seed the demo database
python -m pytest tests                         # Run the backend test suite
```

For frontend development with hot reload (`:5173` proxied to `:8000`):

```bash
cd frontend && npm run dev
```

---

## Model Evaluation (Held-Out Synthetic Data)

Data is split **by machine life** so test machines are unseen during training. Reproduce via `python run.py train --dl` or view live metrics on the **ML Models** page.

| Model | Metric | Result |
|---|---|---|
| Failure risk (7-day horizon, HistGradientBoosting) | ROC-AUC / F1 | **0.943** / 0.755 |
| Fault type (5 classes, HistGradientBoosting) | Accuracy / Macro-F1 | **92.7%** / 0.927 |
| RUL regressor (best of HistGB, RandomForest, PCA+MLP) | MAE / RMSE / R² | 184 h / 231 h / 0.62 |
| RUL near end-of-life (true RUL < 300 h) | MAE | 134 h |
| Anomaly detector (IsolationForest) | ROC-AUC (degraded vs healthy) | 0.884 |
| Multi-task Deep Learning (1D-CNN + GRU, PyTorch) | AUC / RUL RMSE / Fault Acc | 0.946 / 241 h / 92.0% |
| IDS attack classifier (RandomForest, 6 classes) | Accuracy / Macro-F1 | 99.8% / 0.998 |
| IDS anomaly detector (IsolationForest) | Detection / False-Positive Rate | 76.5% / 0.40% |

### Notes & Limitations

- **Synthetic Training Prior:** Predictive and IDS ML models ship pre-configured for physics-informed synthetic data. Once physical sensors are deployed, collect real machine telemetry, record confirmed root causes when closing work orders, and retrain.
- **Rule-Based IDS:** HMAC signatures, sequence-number replay checks, and token-bucket rate limits operate deterministically regardless of training data.
- **Deployment Scale:** The built-in Python MQTT broker and SQLite database target single-site setups. For larger deployments, see [deploy/docker-compose.yml](deploy/docker-compose.yml) (Eclipse Mosquitto + TimescaleDB).

---

## Repository Structure

```text
├── backend/
│   ├── run.py                  # CLI: setup | start | train | attack | reset
│   ├── requirements.txt
│   ├── intellimaintain/
│   │   ├── common/             # Config, device-to-cloud contract, security helpers
│   │   ├── broker/             # TLS MQTT 3.1.1 broker, auth, ACLs, cert generator
│   │   ├── ids/                # Rule-based + ML intrusion detection
│   │   ├── ml/                 # Physics simulator, dataset, features, sklearn & PyTorch models
│   │   ├── services/           # Ingestion pipeline, alert engine, notifier, registry
│   │   ├── agent/              # LangGraph agent, tools, Chroma RAG, offline analyst
│   │   ├── api/                # FastAPI REST & WebSocket routes
│   │   ├── simulator/          # Virtual ESP32 fleet & cyber-attack scenarios
│   │   └── db/                 # SQLAlchemy models & database seeding
│   ├── knowledge_base/         # Engineering manuals, SOPs & security playbook for RAG
│   └── tests/                  # Pytest suite
├── frontend/                   # React 19 + TypeScript + Tailwind + Recharts dashboard
├── hardware/
│   ├── esp32_firmware/         # Arduino / PlatformIO firmware for ESP32 nodes
│   └── raspberry_pi_gateway/   # Python edge gateway (mock / I2C / USB-serial)
├── deploy/                     # Dockerfile, docker-compose.yml, Mosquitto config
├── docs/                       # Detailed architecture, hardware & demo guides
├── setup.ps1 / setup.sh        # Automated setup scripts
└── start.ps1 / start.sh        # Automated startup scripts
```

---

## Documentation

- [Architecture & Design](docs/ARCHITECTURE.md) — Runtime processes, MQTT payload contract, IDS layers, ML pipeline, RAG agent, and database schema.
- [Hardware Integration Guide](docs/HARDWARE_INTEGRATION.md) — Bill of materials, ESP32/sensor wiring, provisioning, flashing, calibration, and Raspberry Pi setup.
- [Demo Guide](docs/DEMO_GUIDE.md) — 10-minute end-to-end walkthrough of monitoring, fault injection, AI diagnostics, and cyber-attack defense.

---

## Contributors

- Jatin Sanjaykumar Dayama
- Sumit Sunil Khurpade
- Janhavi Mangesh Kulkarni
- Sourabh Mangesh Kulkarni
- Bapurao Anil Kundale
