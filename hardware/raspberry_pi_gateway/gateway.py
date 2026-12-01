#!/usr/bin/env python3
"""IntelliMaintain Raspberry Pi edge gateway.

Reads vibration, temperature and current sensors (or relays USB-serial sensor nodes),
extracts ISO 10816 vibration features at the edge and publishes signed telemetry over
TLS MQTT using exactly the same contract as the ESP32 firmware and the simulator.

Sensor backends (SENSOR_BACKEND in gateway.env)
    mock     synthetic values - verifies Wi-Fi/TLS/credentials without sensors
    i2c      ADXL345 (I2C, smbus2) + DS18B20 (1-Wire sysfs) + SCT-013 via ADS1115 (I2C)
    serial   JSON lines from a microcontroller on USB, e.g. {"vibration_rms":1.2,"temperature":45.1,"current":8.2}

Usage:
    pip install -r requirements.txt
    cp gateway.env.example gateway.env   # or download gateway.env from the dashboard
    python gateway.py
"""
from __future__ import annotations

import glob
import hashlib
import hmac
import json
import logging
import math
import os
import random
import signal
import ssl
import sys
import time
from collections import deque
from pathlib import Path

import paho.mqtt.client as mqtt

log = logging.getLogger("gateway")
FW_VERSION = "rpi-1.0.0"


# ============================================================================ config
def load_env(path: Path) -> dict:
    cfg = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip().strip('"')
    cfg.update({k: v for k, v in os.environ.items() if k in cfg or k.startswith(("MQTT_", "DEVICE_", "HMAC_", "SENSOR_"))})
    return cfg


# ============================================================================ signing (contract v1)
def build_payload(device_id: str, seq: int, readings: dict, key: str) -> bytes:
    body = json.dumps({"device_id": device_id, "seq": seq, "ts": int(time.time()), "fw": FW_VERSION,
                       "readings": {k: round(float(v), 4) for k, v in readings.items() if v is not None}},
                      separators=(",", ":")).encode()
    sig = hmac.new(key.encode(), body, hashlib.sha256).hexdigest()
    return body[:-1] + f',"sig":"{sig}"}}'.encode()


# ============================================================================ sensors
class MockSensors:
    def read(self) -> dict:
        v = 0.7 + random.gauss(0, 0.05)
        return {"vibration_rms": v, "vibration_peak": v * 1.45, "vibration_kurtosis": 3 + random.gauss(0, 0.2),
                "crest_factor": 3.1, "temperature": 46 + random.gauss(0, 0.4), "current": 9.4 + random.gauss(0, 0.1),
                "ambient_temperature": 30.0}


class I2CSensors:
    """ADXL345 + DS18B20 + ADS1115/SCT-013 on a Raspberry Pi."""

    ADXL = 0x53

    def __init__(self, cfg: dict):
        from smbus2 import SMBus  # noqa: WPS433 - optional dependency

        self.bus = SMBus(int(cfg.get("I2C_BUS", 1)))
        if self.bus.read_byte_data(self.ADXL, 0x00) != 0xE5:
            raise RuntimeError("ADXL345 not found at 0x53")
        self.bus.write_byte_data(self.ADXL, 0x31, 0x0B)   # full resolution +-16 g
        self.bus.write_byte_data(self.ADXL, 0x2C, 0x0D)   # 800 Hz ODR (I2C read rate limit on Linux)
        self.bus.write_byte_data(self.ADXL, 0x2D, 0x08)
        self.fs = 800
        self.amps_per_volt = float(cfg.get("CURRENT_AMPS_PER_VOLT", 30))
        self.w1 = sorted(glob.glob("/sys/bus/w1/devices/28-*/w1_slave"))
        try:
            import board, busio  # noqa: F401
            import adafruit_ads1x15.ads1115 as ADS
            from adafruit_ads1x15.analog_in import AnalogIn

            ads = ADS.ADS1115(busio.I2C(board.SCL, board.SDA), data_rate=860)
            self.current_ch = AnalogIn(ads, ADS.P0, ADS.P1)       # differential across the burden resistor
        except Exception as exc:
            log.warning("ADS1115 not available (%s) - current will not be reported", exc)
            self.current_ch = None

    def _accel(self) -> list[float]:
        samples, period = [], 1.0 / self.fs
        nxt = time.perf_counter()
        for _ in range(self.fs):
            data = self.bus.read_i2c_block_data(self.ADXL, 0x36, 2)
            raw = int.from_bytes(bytes(data), "little", signed=True)
            samples.append(raw * 0.0039 * 9.80665)
            nxt += period
            time.sleep(max(0.0, nxt - time.perf_counter()))
        return samples

    def _vibration(self) -> dict:
        import numpy as np

        a = np.array(self._accel())
        a -= a.mean()
        dt = 1.0 / self.fs
        rc = 1.0 / (2 * math.pi * 10.0)
        alpha = rc / (rc + dt)
        hp_a = np.zeros_like(a)
        for i in range(1, len(a)):
            hp_a[i] = alpha * (hp_a[i - 1] + a[i] - a[i - 1])
        vel = np.cumsum(hp_a) * dt
        hp_v = np.zeros_like(vel)
        for i in range(1, len(vel)):
            hp_v[i] = alpha * (hp_v[i - 1] + vel[i] - vel[i - 1])
        s = len(a) // 8
        v_mm = hp_v[s:] * 1000.0
        a_s = a[s:]
        m2 = float(np.mean(a_s ** 2))
        return {"vibration_rms": float(np.sqrt(np.mean(v_mm ** 2))), "vibration_peak": float(np.max(np.abs(v_mm))),
                "vibration_kurtosis": float(np.mean(a_s ** 4) / (m2 ** 2)) if m2 > 1e-12 else 3.0,
                "crest_factor": float(np.max(np.abs(a_s)) / math.sqrt(m2)) if m2 > 1e-12 else 0.0}

    def _ds18b20(self, idx: int) -> float | None:
        if idx >= len(self.w1):
            return None
        text = Path(self.w1[idx]).read_text()
        if "YES" not in text:
            return None
        return int(text.split("t=")[-1]) / 1000.0

    def _current(self) -> float | None:
        if self.current_ch is None:
            return None
        vals, end = [], time.time() + 0.2
        while time.time() < end:
            vals.append(self.current_ch.voltage)
        mean = sum(vals) / len(vals)
        return math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals)) * self.amps_per_volt

    def read(self) -> dict:
        r = self._vibration()
        temp = self._ds18b20(0)
        if temp is None:
            raise RuntimeError("DS18B20 read failed")
        r["temperature"] = temp
        amb = self._ds18b20(1)
        if amb is not None:
            r["ambient_temperature"] = amb
        cur = self._current()
        if cur is None:
            raise RuntimeError("current sensor unavailable")
        r["current"] = cur
        return r


class SerialSensors:
    """Relays JSON lines from a microcontroller (Arduino/ESP32 without Wi-Fi) over USB."""

    def __init__(self, cfg: dict):
        import serial  # pyserial

        self.port = serial.Serial(cfg.get("SERIAL_PORT", "/dev/ttyUSB0"), int(cfg.get("SERIAL_BAUD", 115200)), timeout=10)

    def read(self) -> dict:
        while True:
            line = self.port.readline().decode(errors="replace").strip()
            if line.startswith("{"):
                data = json.loads(line)
                if all(k in data for k in ("vibration_rms", "temperature", "current")):
                    return data


# ============================================================================ main loop
def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_env(Path(__file__).with_name("gateway.env"))
    for key in ("MQTT_HOST", "DEVICE_ID", "MQTT_PASSWORD", "HMAC_KEY"):
        if not cfg.get(key):
            sys.exit(f"missing {key} in gateway.env")
    device_id = cfg["DEVICE_ID"]
    backend = cfg.get("SENSOR_BACKEND", "mock")
    sensors = {"mock": MockSensors, "i2c": I2CSensors, "serial": SerialSensors}[backend]
    sensors = sensors() if backend == "mock" else sensors(cfg)
    interval = float(cfg.get("PUBLISH_INTERVAL_S", 5))
    topic = f"intellimaintain/v1/{device_id}/telemetry"
    status_topic = f"intellimaintain/v1/{device_id}/status"

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=device_id, protocol=mqtt.MQTTv311)
    client.username_pw_set(device_id, cfg["MQTT_PASSWORD"])
    client.tls_set(ca_certs=cfg.get("CA_CERT", "./ca.crt"), tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.will_set(status_topic, json.dumps({"state": "offline"}), qos=1, retain=True)
    client.reconnect_delay_set(5, 60)   # slow back-off: repeated failures trigger the broker lockout

    def on_connect(c, userdata, flags, rc, props=None):
        if rc == 0:
            log.info("connected to %s", cfg["MQTT_HOST"])
            c.publish(status_topic, json.dumps({"state": "online", "fw": FW_VERSION}), qos=1, retain=True)
            c.subscribe(f"intellimaintain/v1/{device_id}/cmd", qos=1)
        else:
            log.error("broker refused connection: %s (bad credentials or device blocked)", rc)

    def on_message(c, userdata, msg):
        nonlocal interval
        try:
            cmd = json.loads(msg.payload)
        except json.JSONDecodeError:
            return
        if cmd.get("cmd") == "set_interval":
            interval = float(min(max(cmd.get("seconds", 5), 1), 60))
            log.info("publish interval -> %.0f s", interval)
        elif cmd.get("cmd") == "identify":
            log.info("IDENTIFY requested from dashboard")

    client.on_connect, client.on_message = on_connect, on_message
    client.connect_async(cfg["MQTT_HOST"], int(cfg.get("MQTT_PORT", 8883)), keepalive=30)
    client.loop_start()

    running = True
    signal.signal(signal.SIGTERM, lambda *_: globals().update(stop=True))
    seq = 0
    backlog: deque[bytes] = deque(maxlen=50)   # short outages only: the IDS rejects data older than 5 min
    try:
        while running and not globals().get("stop"):
            started = time.time()
            try:
                readings = sensors.read()
                seq += 1
                payload = build_payload(device_id, seq, readings, cfg["HMAC_KEY"])
                if client.is_connected():
                    while backlog:
                        client.publish(topic, backlog.popleft(), qos=1)
                        time.sleep(0.4)                  # stay under the broker rate limit
                    client.publish(topic, payload, qos=1)
                    log.info("seq=%d vib=%.2f mm/s T=%.1f C I=%.2f A", seq, readings["vibration_rms"],
                             readings["temperature"], readings["current"])
                else:
                    backlog.append(payload)
            except Exception as exc:
                log.warning("sensor read failed: %s", exc)
            time.sleep(max(0.0, interval - (time.time() - started)))
    except KeyboardInterrupt:
        pass
    finally:
        client.publish(status_topic, json.dumps({"state": "offline"}), qos=1, retain=True)
        client.disconnect()
        client.loop_stop()


if __name__ == "__main__":
    main()
