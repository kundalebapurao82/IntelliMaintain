"""End-to-end ingestion pipeline.

    MQTT broker ──► [IDS] ──► calibration ──► DB (readings) ──► sliding window
                     │                                              │
                     └─► security events / auto-block        [ML prediction]
                                                                    │
                           WebSocket bus ◄── alerts ◄── DB (predictions)

MQTT callbacks run on the paho network thread; they only enqueue. A single worker thread
processes messages in order, so per-device replay counters and windows stay consistent.
Devices that cannot speak MQTT can POST the same payload to /api/ingest (same path).
"""
from __future__ import annotations

import json
import logging
import queue
import ssl
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone

import paho.mqtt.client as mqtt
from sqlalchemy import select

from intellimaintain.common.config import Settings
from intellimaintain.common.contract import (
    BROKER_CONTROL_TOPIC,
    BROKER_EVENTS_TOPIC,
    SIM_CONTROL_TOPIC,
    TOPIC_ROOT,
    command_topic,
    parse_topic,
)
from intellimaintain.db.database import session_scope
from intellimaintain.db.models import Device, Prediction, SecurityEvent, SensorReading, utcnow
from intellimaintain.ids.engine import IDSEngine
from intellimaintain.ml.predictor import PredictionService
from intellimaintain.services.alerts import AlertEngine
from intellimaintain.services.events import EventBus
from intellimaintain.services.notifier import Notifier
from intellimaintain.services.registry import registry

log = logging.getLogger("pipeline")
STATS_TOPIC = "intellimaintain/_internal/broker/stats"
SIM_STATE_TOPIC = "intellimaintain/_internal/simulator/state"


@dataclass
class Inbound:
    topic: str
    payload: bytes
    transport: str
    received: float
    source_ip: str | None = None


class IngestionPipeline:
    def __init__(self, settings: Settings, bus: EventBus):
        self.s = settings
        self.bus = bus
        self.registry = registry
        self.registry.refresh()
        self.ids = IDSEngine(settings, self.registry)
        self.predictor = PredictionService(settings)
        self.notifier = Notifier(settings)
        self.alerts = AlertEngine(settings, bus, self.notifier)
        self.queue: queue.Queue[Inbound | None] = queue.Queue(maxsize=20000)
        self.windows: dict[str, deque] = defaultdict(lambda: deque(maxlen=settings.feature_window))
        self.counts: dict[str, int] = defaultdict(int)
        self.smoothed: dict[str, dict] = {}
        self.live: dict[str, dict] = {}              # machine_id -> latest reading/prediction
        self.unassigned: dict[str, dict] = {}        # device_id -> latest raw readings (not bound to machine)
        self.device_seen: dict[str, float] = {}
        self.device_online: dict[str, bool] = {}
        self.broker_stats: dict = {}
        self.sim_state: dict = {}                    # ground truth from the simulator (demo only)
        self.mqtt_connected = False
        self.stats = defaultdict(int)
        self._client: mqtt.Client | None = None
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._pending_readings: list[SensorReading] = []
        self._device_updates: dict[str, dict] = {}
        self._last_flush = time.time()

    # ================================================================== lifecycle
    def start(self) -> None:
        self._restore_live_state()
        for target, name in ((self._worker, "pipeline-worker"), (self._housekeeping, "pipeline-housekeeping")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        self._connect_mqtt()

    def stop(self) -> None:
        self._stop.set()
        self.queue.put(None)
        if self._client:
            self._client.loop_stop()
            self._client.disconnect()

    def _connect_mqtt(self) -> None:
        s = self.s
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"intellimaintain-backend-{int(time.time())}",
                             protocol=mqtt.MQTTv311)
        client.username_pw_set(s.backend_mqtt_user, s.backend_mqtt_password)
        port = s.mqtt_plain_port
        if s.mqtt_use_tls:
            client.tls_set(ca_certs=str(s.ca_cert), tls_version=ssl.PROTOCOL_TLS_CLIENT)
            port = s.mqtt_tls_port
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        client.on_message = self._on_message
        client.reconnect_delay_set(1, 15)
        self._client = client
        try:
            client.connect_async(s.mqtt_host, port, keepalive=30)
        except Exception as exc:
            log.error("MQTT connect failed: %s", exc)
        client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code == 0:
            self.mqtt_connected = True
            client.subscribe([(f"{TOPIC_ROOT}/+/telemetry", 1), (f"{TOPIC_ROOT}/+/status", 1),
                              (BROKER_EVENTS_TOPIC, 1), (STATS_TOPIC, 0), (SIM_STATE_TOPIC, 0)])
            log.info("connected to MQTT broker %s (TLS=%s)", self.s.mqtt_host, self.s.mqtt_use_tls)
            self.bus.publish("system", {"mqtt_connected": True})
        else:
            log.error("MQTT broker refused connection: %s", reason_code)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties=None):
        self.mqtt_connected = False
        log.warning("disconnected from MQTT broker (%s) - reconnecting", reason_code)
        self.bus.publish("system", {"mqtt_connected": False})

    def _on_message(self, client, userdata, msg):
        self.submit(msg.topic, msg.payload, "mqtt")

    def submit(self, topic: str, payload: bytes, transport: str, source_ip: str | None = None) -> bool:
        try:
            self.queue.put_nowait(Inbound(topic, bytes(payload), transport, time.time(), source_ip))
            return True
        except queue.Full:
            self.stats["queue_overflow"] += 1
            return False

    def publish(self, topic: str, payload: dict | str, qos: int = 1, retain: bool = False) -> bool:
        if not self._client or not self.mqtt_connected:
            return False
        data = payload if isinstance(payload, str) else json.dumps(payload)
        return self._client.publish(topic, data, qos=qos, retain=retain).rc == mqtt.MQTT_ERR_SUCCESS

    def send_device_command(self, device_id: str, command: dict) -> bool:
        return self.publish(command_topic(device_id), command)

    def simulator_control(self, command: dict) -> bool:
        return self.publish(SIM_CONTROL_TOPIC, command)

    # ================================================================== worker
    def _worker(self) -> None:
        while not self._stop.is_set():
            try:
                item = self.queue.get(timeout=0.5)
            except queue.Empty:
                self._flush()
                continue
            if item is None:
                break
            try:
                parsed = parse_topic(item.topic)
                if item.topic == "__offline__":
                    dev = self.registry.device(item.payload.decode())
                    seen = self.device_seen.get(dev.id, 0) if dev else 0
                    if dev and time.time() - seen > self.s.device_offline_after_s:
                        self._set_connection(dev.id, dev.machine_id, False)
                elif item.topic == BROKER_EVENTS_TOPIC:
                    self._handle_broker_event(item)
                elif item.topic == STATS_TOPIC:
                    self.broker_stats = json.loads(item.payload)
                elif item.topic == SIM_STATE_TOPIC:
                    self.sim_state = json.loads(item.payload)
                    self.bus.publish("simulator_state", self.sim_state)
                elif parsed and parsed[1] == "telemetry":
                    self._handle_telemetry(item)
                elif parsed and parsed[1] == "status":
                    self._handle_status(item, parsed[0])
            except Exception:
                log.exception("failed to process message on %s", item.topic)
            if time.time() - self._last_flush > 1.0 or len(self._pending_readings) > 100:
                self._flush()
        self._flush()

    # ------------------------------------------------------------------ telemetry
    def _handle_telemetry(self, item: Inbound) -> None:
        self.stats["telemetry_received"] += 1
        result = self.ids.inspect(item.topic, item.payload, now=item.received)
        device_id = result.device_id
        dev = self.registry.device(device_id) if device_id else None

        if result.findings:
            self._record_security(result.findings, device_id, dev.machine_id if dev else None, item.source_ip)
        if result.block_device and device_id:
            self.block_device(device_id, "Automatically blocked by IDS")
        if not result.accepted:
            self.stats["telemetry_rejected"] += 1
            if dev:
                upd = self._device_updates.setdefault(dev.id, {})
                upd["rejected"] = upd.get("rejected", 0) + 1
            return

        tel = result.telemetry
        self.stats["telemetry_accepted"] += 1
        readings = dict(tel.readings)
        for signal, cal in (dev.calibration or {}).items():
            if signal in readings and isinstance(cal, dict):
                readings[signal] = readings[signal] * float(cal.get("scale", 1.0)) + float(cal.get("offset", 0.0))

        ts = datetime.fromtimestamp(tel.ts, tz=timezone.utc).replace(tzinfo=None)
        upd = self._device_updates.setdefault(dev.id, {})
        upd.update(last_seen=utcnow(), last_seq=tel.seq, last_ts=tel.ts, fw=tel.fw)
        upd["accepted"] = upd.get("accepted", 0) + 1
        self._mark_online(dev.id, dev.machine_id, item.received)

        if not dev.machine_id or not self.registry.machine(dev.machine_id):
            self.unassigned[dev.id] = {"device_id": dev.id, "ts": ts, "readings": readings, "seq": tel.seq}
            self.bus.publish("unassigned_telemetry", self.unassigned[dev.id])
            return

        machine = self.registry.machine(dev.machine_id)
        self._pending_readings.append(SensorReading(ts=ts, machine_id=machine.id, device_id=dev.id, seq=tel.seq,
                                                    source=item.transport, **{k: readings.get(k) for k in (
                                                        "vibration_rms", "temperature", "current", "vibration_peak",
                                                        "vibration_kurtosis", "crest_factor", "ambient_temperature",
                                                        "voltage", "rpm")}))
        window = self.windows[machine.id]
        window.append(readings)
        self.counts[machine.id] += 1
        live = self.live.setdefault(machine.id, {})
        live.update(reading={"ts": ts, **readings}, device_id=dev.id, updated_at=time.time())
        self.bus.publish("telemetry", {"machine_id": machine.id, "device_id": dev.id, "ts": ts, "readings": readings})

        if len(window) >= 10 and self.counts[machine.id] % self.s.inference_every_n == 0:
            self._predict(machine, list(window), ts)

    def _predict(self, machine, window: list[dict], ts: datetime) -> None:
        p = self.predictor.predict(window, machine.spec)
        # exponential smoothing so dashboards and alerts do not flicker window-to-window
        prev = self.smoothed.get(machine.id)
        a = 0.35
        if prev:
            p.failure_probability = round(a * p.failure_probability + (1 - a) * prev["failure_probability"], 4)
            p.rul_hours = round(a * p.rul_hours + (1 - a) * prev["rul_hours"], 1)
            p.health_index = round(a * p.health_index + (1 - a) * prev["health_index"], 1)
            probs = {k: a * v + (1 - a) * prev["fault_probabilities"].get(k, 0) for k, v in p.fault_probabilities.items()}
            p.fault_probabilities = {k: round(v, 4) for k, v in probs.items()}
            p.fault_type = max(probs, key=probs.get)
            p.fault_confidence = round(probs[p.fault_type], 4)
        from intellimaintain.ml.predictor import risk_level

        p.risk_level = risk_level(p.failure_probability)
        status = "healthy" if p.health_index >= 75 else "warning" if p.health_index >= 50 else "critical"
        latest = window[-1]
        if p.iso_zone == "D" or latest["temperature"] > machine.temp_critical_c:
            status = "critical"
        elif status == "healthy" and (p.iso_zone == "C" or latest["temperature"] > machine.temp_warning_c):
            status = "warning"
        p.status = status
        self.smoothed[machine.id] = {"failure_probability": p.failure_probability, "rul_hours": p.rul_hours,
                                     "health_index": p.health_index, "fault_probabilities": p.fault_probabilities}
        pred_dict = {
            "ts": ts, "machine_id": machine.id, "health_index": p.health_index, "status": p.status,
            "failure_probability": p.failure_probability, "risk_level": p.risk_level, "rul_hours": p.rul_hours,
            "fault_type": p.fault_type, "fault_confidence": p.fault_confidence,
            "fault_probabilities": p.fault_probabilities, "anomaly_score": p.anomaly_score, "iso_zone": p.iso_zone,
            "model_version": p.model_version, "contributing_factors": p.contributing_factors,
        }
        self.live.setdefault(machine.id, {})["prediction"] = pred_dict
        with session_scope() as db:
            self._flush(db)
            db.add(Prediction(**pred_dict))
            self.alerts.evaluate_prediction(db, machine, p, latest)
        self.stats["predictions"] += 1
        self.bus.publish("prediction", pred_dict)

    # ------------------------------------------------------------------ status / connectivity
    def _handle_status(self, item: Inbound, device_id: str) -> None:
        dev = self.registry.device(device_id)
        if not dev:
            return
        try:
            status = json.loads(item.payload or b"{}")
        except json.JSONDecodeError:
            return
        state = status.get("state")
        upd = self._device_updates.setdefault(device_id, {})
        for key in ("ip", "rssi", "fw"):
            if key in status:
                upd[key] = status[key]
        if state == "online":
            self._mark_online(device_id, dev.machine_id, time.time())
        elif state == "offline":
            self._set_connection(device_id, dev.machine_id, False)

    def _mark_online(self, device_id: str, machine_id: str | None, when: float) -> None:
        self.device_seen[device_id] = when
        if self.device_online.get(device_id) is not True:
            self._set_connection(device_id, machine_id, True)

    def _set_connection(self, device_id: str, machine_id: str | None, online: bool) -> None:
        if self.device_online.get(device_id) == online:
            return
        self.device_online[device_id] = online
        self._device_updates.setdefault(device_id, {})["connection"] = "online" if online else "offline"
        with session_scope() as db:
            self.alerts.connectivity(db, device_id, machine_id, online)
        self.bus.publish("device_status", {"device_id": device_id, "machine_id": machine_id,
                                           "connection": "online" if online else "offline"})
        log.info("device %s is %s", device_id, "online" if online else "OFFLINE")

    def _housekeeping(self) -> None:
        while not self._stop.wait(5):
            now = time.time()
            for dev in self.registry.devices():
                seen = self.device_seen.get(dev.id)
                if seen and self.device_online.get(dev.id) and now - seen > self.s.device_offline_after_s:
                    # handled on the worker thread to keep all state mutations single-threaded
                    self.submit("__offline__", dev.id.encode(), "internal")

    # ------------------------------------------------------------------ security
    def _record_security(self, findings, device_id, machine_id, source_ip) -> None:
        with session_scope() as db:
            for f in findings:
                if f.severity == "info":
                    continue
                ev = SecurityEvent(ts=utcnow(), source=f.source, event_type=f.event_type, severity=f.severity,
                                   device_id=device_id, source_ip=source_ip, description=f.description,
                                   action_taken="message dropped" if f.drop else "flagged", details=f.details)
                db.add(ev)
                db.flush()
                event = {"id": ev.id, "ts": ev.ts, "source": ev.source, "event_type": ev.event_type,
                         "severity": ev.severity, "device_id": device_id, "machine_id": machine_id,
                         "description": ev.description, "action_taken": ev.action_taken, "details": ev.details}
                self.stats["security_events"] += 1
                self.bus.publish("security_event", event)
                self.alerts.security_alert(db, event)

    def _handle_broker_event(self, item: Inbound) -> None:
        try:
            e = json.loads(item.payload)
        except json.JSONDecodeError:
            return
        dev = self.registry.device(e.get("device_id") or "")
        with session_scope() as db:
            ev = SecurityEvent(ts=utcnow(), source="broker", event_type=e["event_type"], severity=e["severity"],
                               device_id=e.get("device_id") if dev else None, client_id=e.get("client_id"),
                               source_ip=e.get("source_ip"), description=e["description"],
                               action_taken="connection refused" if "auth" in e["event_type"] or "brute" in e["event_type"]
                               else "denied", details=e.get("details", {}))
            db.add(ev)
            db.flush()
            event = {"id": ev.id, "ts": ev.ts, "source": "broker", "event_type": ev.event_type, "severity": ev.severity,
                     "device_id": ev.device_id, "machine_id": dev.machine_id if dev else None,
                     "source_ip": ev.source_ip, "description": ev.description, "action_taken": ev.action_taken,
                     "details": ev.details}
            self.bus.publish("security_event", event)
            self.alerts.security_alert(db, event)

    def block_device(self, device_id: str, reason: str) -> None:
        with session_scope() as db:
            dev = db.get(Device, device_id)
            if dev is None:
                return
            dev.status, dev.blocked_reason = "blocked", reason
        self.registry.set_status(device_id, "blocked")
        self.publish(BROKER_CONTROL_TOPIC, {"action": "disconnect_device", "device_id": device_id})
        self.bus.publish("device_updated", {"device_id": device_id, "status": "blocked", "reason": reason})
        log.warning("device %s BLOCKED: %s", device_id, reason)

    def unblock_device(self, device_id: str) -> None:
        with session_scope() as db:
            dev = db.get(Device, device_id)
            if dev is None:
                return
            dev.status, dev.blocked_reason = "active", ""
            dev.last_seq = -1
        self.ids.reset_device(device_id)
        self.publish(BROKER_CONTROL_TOPIC, {"action": "unlock_device", "device_id": device_id})
        self.registry.refresh()
        d = self.registry.device(device_id)
        if d:
            d.last_seq = -1
        self.bus.publish("device_updated", {"device_id": device_id, "status": "active"})

    # ------------------------------------------------------------------ persistence
    def _flush(self, db=None) -> None:
        if not self._pending_readings and not self._device_updates:
            self._last_flush = time.time()
            return
        readings, self._pending_readings = self._pending_readings, []
        updates, self._device_updates = self._device_updates, {}

        def write(session):
            session.add_all(readings)
            for device_id, u in updates.items():
                dev = session.get(Device, device_id)
                if not dev:
                    continue
                if "last_seen" in u:
                    dev.last_seen = u["last_seen"]
                if "last_seq" in u:
                    dev.last_seq, dev.last_ts = u["last_seq"], u["last_ts"]
                if u.get("fw"):
                    dev.fw_version = str(u["fw"])[:32]
                if "ip" in u:
                    dev.ip_address = str(u["ip"])[:64]
                if "rssi" in u:
                    dev.rssi = int(u["rssi"])
                if "connection" in u:
                    dev.connection = u["connection"]
                dev.messages_total += u.get("accepted", 0) + u.get("rejected", 0)
                dev.messages_rejected += u.get("rejected", 0)

        try:
            if db is not None:
                write(db)
            else:
                with session_scope() as session:
                    write(session)
        except Exception:
            log.exception("database flush failed (%d readings lost)", len(readings))
        self._last_flush = time.time()

    def _restore_live_state(self) -> None:
        """Load the latest prediction per machine so dashboards are populated after a restart."""
        with session_scope() as db:
            for m in self.registry.machines():
                pred = db.scalar(select(Prediction).where(Prediction.machine_id == m.id).order_by(Prediction.ts.desc()).limit(1))
                reading = db.scalar(select(SensorReading).where(SensorReading.machine_id == m.id)
                                    .order_by(SensorReading.ts.desc()).limit(1))
                live = self.live.setdefault(m.id, {})
                if pred:
                    live["prediction"] = {c.name: getattr(pred, c.name) for c in Prediction.__table__.columns if c.name != "id"}
                    self.smoothed[m.id] = {"failure_probability": pred.failure_probability, "rul_hours": pred.rul_hours,
                                           "health_index": pred.health_index,
                                           "fault_probabilities": pred.fault_probabilities or {}}
                if reading:
                    live["reading"] = {c: getattr(reading, c) for c in (
                        "ts", "vibration_rms", "temperature", "current", "vibration_peak", "vibration_kurtosis",
                        "crest_factor", "ambient_temperature", "voltage", "rpm")}
                    live["device_id"] = reading.device_id
            now = time.time()
            for d in db.scalars(select(Device)).all():
                if d.connection == "online":
                    # assume still online; housekeeping marks it offline if nothing arrives
                    self.device_online[d.id], self.device_seen[d.id] = True, now
