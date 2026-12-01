"""Virtual ESP32 sensor-node fleet.

Every virtual node behaves exactly like the real firmware in hardware/esp32_firmware:
  * own MQTT credentials, TLS with CA verification, client id = device id
  * LWT on intellimaintain/v1/<id>/status  ({"state": "offline"}, retained)
  * HMAC-SHA256 signed telemetry with sequence numbers and NTP timestamps
  * subscribes to intellimaintain/v1/<id>/cmd  (e.g. {"cmd": "set_interval", "seconds": 5})

The physics model (ml/physics.py) runs time-accelerated (default 900x) so degradation
that takes weeks in a plant unfolds in minutes during a demo. Ground truth (hidden health,
true RUL) is published on an internal topic so the dashboard can compare model output
against reality - something impossible with real machines.

Control commands (published by the backend on intellimaintain/_internal/simulator/control):
    {"action": "inject_fault", "machine_id": "PMP-201", "fault": "bearing_wear", "minutes_to_failure": 6}
    {"action": "repair", "machine_id": "MTR-101"}
    {"action": "power_off" | "power_on", "machine_id": "CNV-501"}
    {"action": "set_load", "machine_id": "CMP-301", "load": 0.95}
    {"action": "set_time_scale", "value": 900}
    {"action": "attack", "scenario": "flood|replay|injection|tampering|spoofing|brute_force|topic_scan|malformed",
     "machine_id": "CNV-501"}

Usage:  python -m intellimaintain.simulator.device_sim [--no-random-faults]
"""
from __future__ import annotations

import argparse
import json
import logging
import random
import ssl
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np
import paho.mqtt.client as mqtt

from intellimaintain.common.config import get_settings
from intellimaintain.common.contract import (
    SIM_CONTROL_TOPIC,
    build_telemetry,
    command_topic,
    status_topic,
    telemetry_topic,
)
from intellimaintain.common.logging import setup_logging
from intellimaintain.ml.physics import FAULT_TYPES, MachinePhysics, MachineSpec, MachineState
from intellimaintain.simulator.fleet import DEMO_FLEET

log = logging.getLogger("simulator")
SIM_STATE_TOPIC = "intellimaintain/_internal/simulator/state"


def make_client(client_id: str, username: str, password: str, settings) -> mqtt.Client:
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, protocol=mqtt.MQTTv311)
    c.username_pw_set(username, password)
    port = settings.mqtt_plain_port
    if settings.mqtt_use_tls:
        c.tls_set(ca_certs=str(settings.ca_cert), tls_version=ssl.PROTOCOL_TLS_CLIENT)
        port = settings.mqtt_tls_port
    c._im_port = port  # type: ignore[attr-defined]
    return c


class VirtualNode:
    def __init__(self, entry: dict, creds: dict, settings, rng: np.random.Generator):
        m = entry["machine"]
        self.s = settings
        self.machine_id = m["id"]
        self.device_id = entry["device"]["id"]
        self.password = creds["password"]
        self.hmac_key = creds["hmac_key"]
        self.spec = MachineSpec(rated_current_a=m["rated_current_a"], rated_rpm=m["rated_rpm"],
                                iso_class=m["iso_class"], temp_warning_c=m["temp_warning_c"],
                                temp_critical_c=m["temp_critical_c"])
        self.state = MachineState(rng=np.random.default_rng(rng.integers(1 << 32)))
        self.state.sim_clock_h = time.localtime().tm_hour + time.localtime().tm_min / 60
        sc = entry["scenario"]
        if sc["fault"] != "normal":
            self.state.start_fault(sc["fault"], sc["life_hours"], sc["shape"], sc["health"])
        self.physics = MachinePhysics(self.spec, self.state)
        self.seq = 0
        self.interval = settings.sim_publish_interval_s
        self.powered = True
        self.connected = False
        self.failed_since: float | None = None
        self.sent: deque[bytes] = deque(maxlen=50)   # used by the replay attack demo
        self.load_override: float | None = None
        self.lock = threading.Lock()
        self.client: mqtt.Client | None = None

    # ------------------------------------------------------------------ MQTT
    def connect(self) -> None:
        c = make_client(self.device_id, self.device_id, self.password, self.s)
        c.will_set(status_topic(self.device_id), json.dumps({"state": "offline"}), qos=1, retain=True)
        c.on_connect = self._on_connect
        c.on_disconnect = self._on_disconnect
        c.on_message = self._on_message
        c.reconnect_delay_set(2, 30)
        c.connect_async(self.s.mqtt_host, c._im_port, keepalive=20)
        c.loop_start()
        self.client = c

    def disconnect(self, graceful: bool) -> None:
        if not self.client:
            return
        if graceful:
            self.client.publish(status_topic(self.device_id), json.dumps({"state": "offline"}), qos=1, retain=True)
            self.client.disconnect()
        else:  # simulate power loss: drop TCP without DISCONNECT so the broker fires the LWT
            try:
                self.client.socket().close()
            except Exception:
                pass
        self.client.loop_stop()
        self.client = None
        self.connected = False

    def _on_connect(self, client, userdata, flags, rc, properties=None):
        if rc != 0:
            log.error("%s: broker refused connection (%s)", self.device_id, rc)
            return
        self.connected = True
        client.subscribe(command_topic(self.device_id), qos=1)
        client.publish(status_topic(self.device_id), json.dumps(
            {"state": "online", "fw": "sim-1.0.0", "ip": "127.0.0.1", "rssi": random.randint(-67, -48)}),
            qos=1, retain=True)
        log.info("%s connected (machine %s)", self.device_id, self.machine_id)

    def _on_disconnect(self, client, userdata, flags, rc, properties=None):
        self.connected = False

    def _on_message(self, client, userdata, msg):
        try:
            cmd = json.loads(msg.payload)
        except json.JSONDecodeError:
            return
        if cmd.get("cmd") == "set_interval":
            self.interval = float(min(max(cmd.get("seconds", 2), 1), 60))
            log.info("%s: publish interval set to %.1f s", self.device_id, self.interval)
        elif cmd.get("cmd") == "reboot":
            self.seq = 0

    # ------------------------------------------------------------------ sensing
    def tick(self, time_scale: float) -> None:
        if not self.powered or not self.connected:
            return
        with self.lock:
            dt_h = self.interval * time_scale / 3600.0
            if self.load_override is not None:
                self.state.load = self.load_override
            readings = self.physics.step(dt_h)
            self.seq += 1
            payload = build_telemetry(self.device_id, self.seq, readings, self.hmac_key, fw="sim-1.0.0")
        self.sent.append(payload)
        self.client.publish(telemetry_topic(self.device_id), payload, qos=1)
        if self.state.failed and self.failed_since is None:
            self.failed_since = time.time()
            log.warning("%s: machine %s reached functional failure (%s)", self.device_id, self.machine_id, self.state.fault)

    def truth(self) -> dict:
        s = self.state
        return {"machine_id": self.machine_id, "device_id": self.device_id, "fault": s.fault,
                "health": round(s.health, 4), "rul_hours": round(s.rul_hours(get_settings().rul_cap_hours), 1),
                "load": round(s.load, 3), "failed": s.failed, "powered": self.powered, "connected": self.connected,
                "seq": self.seq, "interval_s": self.interval}


class FleetSimulator:
    def __init__(self, random_faults: bool = True):
        self.s = get_settings()
        self.rng = np.random.default_rng()
        cred_path = self.s.data_dir / "device_credentials.json"
        if not cred_path.exists():
            raise SystemExit(f"{cred_path} not found - run `python -m intellimaintain.db.seed` first")
        creds = json.loads(cred_path.read_text())
        self.nodes = {e["machine"]["id"]: VirtualNode(e, creds[e["device"]["id"]], self.s, self.rng)
                      for e in DEMO_FLEET if e["device"]["id"] in creds}
        self.time_scale = self.s.sim_time_scale
        self.random_faults = random_faults
        self.state_path: Path = self.s.data_dir / "simulator_state.json"
        self._restore()
        self.control = make_client(f"simulator-control-{int(time.time())}", self.s.simulator_mqtt_user,
                                   self.s.simulator_mqtt_password, self.s)
        self.control.on_connect = lambda c, u, f, rc, p=None: c.subscribe(SIM_CONTROL_TOPIC, qos=1) if rc == 0 else \
            log.error("control client refused: %s", rc)
        self.control.on_message = self._on_control

    # ------------------------------------------------------------------ persistence
    def _restore(self) -> None:
        if not self.state_path.exists():
            return
        try:
            saved = json.loads(self.state_path.read_text())
        except json.JSONDecodeError:
            return
        for mid, st in saved.get("machines", {}).items():
            node = self.nodes.get(mid)
            if not node:
                continue
            node.state.fault, node.state.life_hours = st["fault"], st["life_hours"]
            node.state.age_hours, node.state.shape = st["age_hours"], st["shape"]
            # like real firmware, the message counter restarts at 0 after a restart; the IDS
            # recognises the low sequence number + newer timestamp as a device reboot
        log.info("restored simulator state from %s", self.state_path.name)

    def _save(self) -> None:
        data = {"machines": {mid: {"fault": n.state.fault, "life_hours": n.state.life_hours,
                                   "age_hours": n.state.age_hours, "shape": n.state.shape, "seq": n.seq}
                             for mid, n in self.nodes.items()}, "saved_at": time.time()}
        self.state_path.write_text(json.dumps(data, indent=2))

    # ------------------------------------------------------------------ control
    def _node(self, cmd: dict) -> VirtualNode | None:
        if cmd.get("machine_id") in self.nodes:
            return self.nodes[cmd["machine_id"]]
        for n in self.nodes.values():
            if n.device_id == cmd.get("device_id"):
                return n
        return None

    def _on_control(self, client, userdata, msg):
        try:
            cmd = json.loads(msg.payload)
        except json.JSONDecodeError:
            return
        action = cmd.get("action")
        node = self._node(cmd)
        log.info("control command: %s", cmd)
        if action == "inject_fault" and node and cmd.get("fault") in FAULT_TYPES[1:]:
            minutes = float(cmd.get("minutes_to_failure", 6))
            life_h = minutes * 60 * self.time_scale / 3600.0
            with node.lock:
                node.state.start_fault(cmd["fault"], life_hours=life_h, shape=2.0, health=float(cmd.get("health", 1.0)))
                node.failed_since = None
        elif action == "repair" and node:
            with node.lock:
                node.state.repair()
                node.state.temperature = None
                node.failed_since = None
                node.load_override = None
        elif action == "power_off" and node:
            node.powered = False
            node.disconnect(graceful=False)
        elif action == "power_on" and node:
            node.powered = True
            node.connect()
        elif action == "set_load" and node:
            node.load_override = float(cmd.get("load", 0.8)) if cmd.get("load") is not None else None
        elif action == "reload_credentials" and node:
            creds = json.loads((self.s.data_dir / "device_credentials.json").read_text()).get(node.device_id, {})
            if creds:
                node.disconnect(graceful=True)
                node.password, node.hmac_key = creds["password"], creds["hmac_key"]
                node.seq = 0
                if node.powered:
                    node.connect()
        elif action == "set_time_scale":
            self.time_scale = float(min(max(cmd.get("value", 900), 1), 20000))
        elif action == "attack":
            from intellimaintain.simulator.attacks import run_attack

            target = node or self.nodes.get("CNV-501") or next(iter(self.nodes.values()))
            threading.Thread(target=run_attack, args=(cmd.get("scenario", "flood"), target, self.s),
                             daemon=True, name="attack").start()
        self._publish_truth()

    def _publish_truth(self) -> None:
        if self.control.is_connected():
            self.control.publish(SIM_STATE_TOPIC, json.dumps({
                "time_scale": self.time_scale, "ts": time.time(),
                "machines": [n.truth() for n in self.nodes.values()]}), qos=0, retain=True)

    # ------------------------------------------------------------------ main loop
    def run(self) -> None:
        self.control.connect_async(self.s.mqtt_host, self.control._im_port, keepalive=30)
        self.control.loop_start()
        for node in self.nodes.values():
            node.connect()
        log.info("simulating %d machines, time scale %.0fx, interval %.1f s",
                 len(self.nodes), self.time_scale, self.s.sim_publish_interval_s)
        next_tick = {mid: time.time() + random.uniform(0, 1.0) for mid in self.nodes}
        last_save = last_truth = time.time()
        try:
            while True:
                now = time.time()
                for mid, node in self.nodes.items():
                    if now >= next_tick[mid]:
                        next_tick[mid] = now + node.interval
                        try:
                            node.tick(self.time_scale)
                        except Exception:
                            log.exception("tick failed for %s", mid)
                        self._lifecycle(node, now)
                if now - last_truth > 2:
                    self._publish_truth()
                    last_truth = now
                if now - last_save > 30:
                    self._save()
                    last_save = now
                time.sleep(0.05)
        except KeyboardInterrupt:
            pass
        finally:
            self._save()
            for node in self.nodes.values():
                node.disconnect(graceful=True)

    def _lifecycle(self, node: VirtualNode, now: float) -> None:
        # a failed machine is "repaired by the maintenance team" after a while
        if node.failed_since and now - node.failed_since > 150:
            log.info("%s: auto-repair after failure", node.machine_id)
            with node.lock:
                node.state.repair()
                node.state.temperature = None
                node.failed_since = None
        # occasionally a healthy machine starts degrading (keeps long demos interesting)
        if self.random_faults and node.state.fault == "normal" and random.random() < 1 / 4000:
            fault = random.choice(FAULT_TYPES[1:])
            life = float(self.rng.uniform(25, 60)) * 60 * self.time_scale / 3600
            log.info("%s: new %s process started (life %.0f h)", node.machine_id, fault, life)
            with node.lock:
                node.state.start_fault(fault, life_hours=life)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-random-faults", action="store_true")
    args = ap.parse_args()
    s = get_settings()
    setup_logging("simulator", s.log_level)
    FleetSimulator(random_faults=not args.no_random_faults).run()


if __name__ == "__main__":
    main()
