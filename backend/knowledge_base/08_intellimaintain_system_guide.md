# IntelliMaintain - How the Health Assessment Works

## Data flow
Sensor node (ESP32 / Raspberry Pi) -> TLS MQTT broker (authentication, ACL) -> IDS (rules + ML) -> database -> ML prediction service -> alerts -> dashboard and AI assistant.

## Signals
- `vibration_rms` (mm/s): overall velocity, assessed with ISO 10816 zones.
- `temperature` (°C): bearing housing or motor frame surface.
- `current` (A): RMS phase current, compared with the nameplate rated current.
- Optional: kurtosis, crest factor, peak velocity, ambient temperature, voltage, speed.

## Models
- **Failure-risk classifier:** probability that the machine reaches functional failure within the next 7 days (168 h). Risk levels: low below 25 %, medium 25-50 %, high 50-75 %, critical 75 % and above.
- **Remaining useful life (RUL) regressor:** estimated operating hours until functional failure, capped at 1000 h. RUL uncertainty is large early in degradation and narrows as the fault progresses; treat it as a planning estimate, not an exact countdown.
- **Fault-type classifier:** normal, bearing wear, imbalance/misalignment, overheating/cooling failure, electrical fault.
- **Anomaly detector:** Isolation Forest trained on healthy behaviour; flags unusual operating patterns, including fault modes the classifier has never seen.
- The models are trained on a physics-informed run-to-failure dataset and must be re-validated and retrained with real plant data (confirmed root causes from closed work orders).

## Health index (0-100)
Health index = 55 % model-based (1 - failure probability) + 45 % engineering condition score (ISO vibration zone, temperature margin to limits, current relative to rated, kurtosis).
- **Healthy:** 75 or more
- **Warning:** 50-75, or vibration zone C, or temperature above the warning limit
- **Critical:** below 50, or vibration zone D, or temperature above the critical limit

## Alerts
Alerts are raised after a condition persists for two consecutive evaluations, escalate automatically (warning to critical) and auto-resolve after the condition stays clear for several evaluations. Categories: condition (vibration, temperature, current), prediction (failure risk, fault signature), security, and connectivity (sensor node offline).
