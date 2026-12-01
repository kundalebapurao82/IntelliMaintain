# Demo Guide (10 minutes)

A walkthrough for guide reviews and the final presentation. It follows the synopsis block diagram from sensors to engineer.

## Before the demo
```bash
cd backend
python run.py reset          # fresh demo plant (optional)
python run.py start
```
Wait about 2 minutes so live data accumulates, then open http://localhost:8000 and log in as **admin**. For conversational AI answers, add an API key to `backend/.env` beforehand (see README); otherwise say that the assistant is running in offline analysis mode.

## 1. Problem → live plant overview (1 min)
- **Overview:** six machines from a textile unit (ring frame motor, humidification pump, air compressor, blow-room fan, conveyor, loom motor).
- Point at the KPIs: average health, machines at risk within 7 days, open alerts, nodes online over TLS.
- The cards are sorted worst-first. **MTR-101** shows *bearing wear* with a high failure risk, and **CMP-301** is developing *overheating*.

## 2. Sensing + edge contract (1 min)
- **Devices:** six nodes, each with its own credentials, TLS and HMAC-signed telemetry.
- Explain the virtual ESP32 fleet: it publishes exactly what `hardware/esp32_firmware` publishes, so the hardware is a drop-in replacement. Open **Register node** to show the generated `config.h` (then cancel).

## 3. ML prediction service (2 min)
- **MTR-101 machine page:** health ring, 7-day failure probability, RUL, ISO 10816 zone.
- **Diagnosis:** fault-class probabilities plus contributing factors (vibration zone C/D, kurtosis > 4.5 → impulsive bearing impacts).
- **Charts:** vibration crossing the zone limits, kurtosis spiking, health falling, RUL shrinking.
- **ML Models:** failure-risk ROC-AUC 0.94, fault accuracy 92.7 %, three RUL candidates compared (including PCA+MLP from ref [4]), deep learning vs scikit-learn. Mention the honest limitation: this is synthetic data, and retraining on real data is planned.

## 4. Proving predictions against ground truth (1 min)
- **Simulation Lab:** the true RUL/condition from the physics simulator next to the model's prediction.
- Inject **Bearing wear** into **PMP-201** with "fails in 6 min". Within 1-3 minutes its card turns warning, then critical, and alerts appear as toasts.

## 5. Alerts, notifications and AI incident analysis (1.5 min)
- **Alerts:** the new alerts escalate (warning → critical) and de-duplicate.
- Expand a critical alert to show the **AI incident analysis** (assessment, probable cause, evidence, actions, urgency).
- Acknowledge it as the engineer (role-based access).

## 6. GenAI diagnostic assistant (2 min)
Ask in **AI Assistant**:
1. *"Which machine needs attention first and why?"* - the answer uses the live fleet snapshot.
2. *"Why is MTR-101 unhealthy and what should we do?"* - shows tool calls (status, trends, knowledge search) and cites `02_bearing_failure_modes.md`.
3. *"Create a work order for MTR-101"* - the work order appears in **Maintenance** (an action tool).
4. *"Were there any security incidents today?"*

## 7. Security: attack the system live (1.5 min)
- **Simulation Lab → Cyber-attack scenarios**, target **CNV-501**:
  - **Man-in-the-middle tampering** → `invalid_signature` (critical), data dropped.
  - **Replay attack** → `replay_attack` events → the node is **automatically quarantined**.
  - **Password brute force** → broker locks the account.
- **Security & IDS:** events timeline, detections by type, quarantined node, controls checklist, ML IDS metrics.
- Unblock the node (admin) and show that telemetry resumes.

## Closing (30 s)
Summarise the four pillars: secure sensing → ML prediction → GenAI diagnostics → one dashboard. Then state the future scope: real sensor retraining, a mobile app with push alerts, on-device edge inference, and ERP/CMMS integration (the notification webhook is already in place).

## Troubleshooting during a demo
| Symptom | Fix |
|---|---|
| Cards say "No data" | the simulator is not running - check the `run.py start` console |
| All nodes offline after an attack demo | the attacked node was quarantined → **Devices → Unblock** |
| Everything healthy, nothing happening | inject a fault in Simulation Lab with "fails in 3 min" |
| Assistant says offline mode | no LLM key in `backend/.env` - offline answers still work |
