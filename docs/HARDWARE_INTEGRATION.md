# Hardware Integration Guide

The software was built and validated against a virtual ESP32 fleet that uses **exactly** the device contract implemented by the firmware in `hardware/`. Connecting physical sensors therefore needs no backend or dashboard changes: you provision a node, flash it, verify its data, and bind it to a machine.

## 1. Bill of materials (per monitored machine)

| Item | Suggested part | Purpose | Approx. cost (INR) |
|---|---|---|---|
| Microcontroller | ESP32 DevKit V1 (ESP-WROOM-32) | Wi-Fi, TLS, edge feature extraction | 400 |
| Accelerometer | ADXL345 breakout (I2C, ±16 g, 3200 Hz ODR) | vibration velocity RMS, kurtosis, crest factor | 250 |
| Temperature | DS18B20 waterproof probe + 4.7 kΩ resistor | bearing-housing temperature (a second probe gives ambient) | 120 |
| Current | SCT-013-030 split-core CT (30 A → 1 V) | phase current, non-invasive | 450 |
| CT interface | 2 × 10 kΩ (bias divider), 10 µF capacitor, 3.5 mm jack | mid-rail bias for the ESP32 ADC | 40 |
| Mounting | M6 stud / epoxy mounting pad, cable glands, IP54 enclosure | rigid sensor coupling, dust protection | 300 |
| Power | 5 V 2 A DIN-rail supply | node power | 350 |

A **Raspberry Pi 4** can replace the ESP32 as a gateway (for example beside a control panel). The ADXL345 connects over I2C, the DS18B20 over 1-Wire, and the SCT-013 through an **ADS1115** ADC, because the Pi has no analog input.

## 2. Wiring (ESP32)

| Sensor pin | ESP32 pin | Notes |
|---|---|---|
| ADXL345 VCC / GND | 3V3 / GND | |
| ADXL345 SDA / SCL | GPIO21 / GPIO22 | keep I2C wires < 30 cm, twisted with GND |
| ADXL345 CS | 3V3 | selects I2C mode |
| DS18B20 data | GPIO4 | 4.7 kΩ pull-up to 3V3 |
| SCT-013 | GPIO34 (ADC1) | CT across the jack; a 10 k/10 k divider biases it to 1.65 V with a 10 µF capacitor to GND |
| Status LED | GPIO2 (onboard) | on = MQTT connected, blinking = identify command |

**Mounting:** stud-mount or epoxy the accelerometer on the drive-end bearing housing, radial direction (the firmware reads the Z axis, so mount the sensor with Z perpendicular to the shaft). Clamp the CT around **one** phase conductor only, never the whole cable. Tape the DS18B20 probe to the bearing housing with thermal paste under aluminium tape.

> ⚠️ Electrical safety: the CT is non-invasive, but opening motor terminal boxes and panels must be done by a qualified electrician under lockout/tagout (`backend/knowledge_base/06_safety_and_work_order_sop.md`).

## 3. Provision the node

1. Start the server: `python run.py start` (keep the simulator while testing, or use `--no-simulator`).
2. Make sure the TLS certificate contains the server's LAN IP. The generator adds all local IPs automatically; for another address run `python -m intellimaintain.broker.certs --san 192.168.1.50 --force` and restart.
3. Dashboard → **Devices → Register node** → device ID (e.g. `esp32-mtr101-de`), hardware type, optional machine.
4. Download the generated **`config.h`** (ESP32) or **`gateway.env` + `ca.crt`** (Raspberry Pi). The credentials are shown only once.

## 4. Flash the ESP32

**Arduino IDE:** install the *esp32 by Espressif* board package and the libraries *PubSubClient*, *OneWire* and *DallasTemperature*. Copy `config.h` into `hardware/esp32_firmware/IntelliMaintainNode/`, set `WIFI_SSID`/`WIFI_PASSWORD`, choose *ESP32 Dev Module* and upload.
**PlatformIO:** `cd hardware/esp32_firmware && pio run -t upload && pio device monitor`.

First bring-up tips:
- Set `USE_SIMULATED_SENSORS 1` first. This proves Wi-Fi, NTP, TLS, credentials and signing before any sensor wiring.
- Expected serial output: `[wifi] ip=...` → `[ntp] syncing ... ok` → `[mqtt] connected` → `[mqtt] seq=1 vib=0.62 mm/s ... -> ok`.
- `rc=5` (not authorised) means the device is blocked or disabled, or the account is locked after repeated wrong passwords (it unlocks after 5 minutes or when an admin unblocks it). `rc=4` means wrong credentials.
- If TLS fails, the certificate SAN does not contain the `MQTT_HOST` value, or the node clock is not yet synchronised.

## 5. Raspberry Pi gateway

```bash
cd hardware/raspberry_pi_gateway
pip install -r requirements.txt
# put gateway.env and ca.crt from the dashboard here
SENSOR_BACKEND=mock python gateway.py        # verify connectivity first
# enable I2C and 1-Wire with raspi-config, then set SENSOR_BACKEND=i2c in gateway.env
python gateway.py
sudo cp intellimaintain-gateway.service /etc/systemd/system/ && sudo systemctl enable --now intellimaintain-gateway
```
`SENSOR_BACKEND=serial` relays JSON lines such as `{"vibration_rms":1.1,"temperature":44.2,"current":8.9}` from a microcontroller without Wi-Fi on USB.

## 6. Verify, calibrate, bind

1. **Devices → Unassigned nodes streaming data** shows the live readings of the new node. No predictions are made until it is bound.
2. **Calibrate** against reference instruments with a linear correction per signal (Devices → Configure):
   ```json
   {"current": {"scale": 1.04, "offset": 0.0}, "temperature": {"scale": 1.0, "offset": -1.2}}
   ```
   - Current: compare with a clamp meter at normal load.
   - Temperature: compare with an IR thermometer or a contact probe.
   - Vibration: compare with a handheld vibration meter (mm/s RMS). ADXL345 noise limits accuracy below about 0.3 mm/s, which is still adequate for detecting zones B-D.
3. **Bind** the node to its machine. If the machine was simulated, power off its virtual node in **Simulation Lab** (or run `python run.py start --no-simulator`) so two sources do not feed the same machine.
4. Check the machine nameplate data (rated current, ISO class, temperature limits) in the database or through `PUT /api/machines/{id}`. The models normalise features with these values.
5. Predictions start after 10 readings. Watch **Security & IDS** for rejected messages; a healthy node shows 0 rejected.

## 7. Moving the models to real data

The shipped models learned from the physics simulator. Once real sensors run:

1. Let the system collect normal-operation data for at least 1-2 weeks per machine. The IsolationForest anomaly score and the rule-based condition score work from day one.
2. When a real fault is repaired, **close the work order with the confirmed root cause**. Together with the stored readings, this labels the degradation period before the failure.
3. Retrain with synthetic data plus real labelled windows. Report real-data metrics separately from synthetic metrics in the project report, and keep the physics-based data as a prior while real failures are rare.

## 8. Signal contract quick reference

| Field | Unit | Required | Range accepted by IDS |
|---|---|---|---|
| `vibration_rms` | mm/s RMS (10-1000 Hz velocity) | yes | 0-100 |
| `temperature` | °C | yes | −40-200 |
| `current` | A RMS | yes | 0-500 |
| `vibration_peak` | mm/s | no | 0-300 |
| `vibration_kurtosis` | - (3 = Gaussian) | no | 0-60 |
| `crest_factor` | - | no | 0-30 |
| `ambient_temperature` | °C | no | −40-70 |
| `voltage` / `rpm` | V / rpm | no | 0-1000 / 0-30000 |

Additional limits: a message at most every 0.33 s (3 msg/s bucket), payloads ≤ 4 KB, clock within ±300 s, and no temperature jump > 25 °C between consecutive readings.
