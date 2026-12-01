"""Two-layer Intrusion Detection System for the MQTT telemetry stream.

Layer 1 - deterministic rules (per message, before any data is trusted)
    oversize payload, malformed JSON / schema violation, topic <-> payload device mismatch
    (spoofing), unknown or blocked device, missing / invalid HMAC signature (tampering),
    sequence replay, stale / future timestamp, flooding (token bucket), physically
    implausible values (injection) and impossible value jumps.

Layer 2 - machine learning (per device, over a sliding traffic window)
    IsolationForest anomaly score + RandomForest attack classifier on 12 traffic
    features (see ids/traffic.py). Catches low-and-slow patterns below the rule
    thresholds and labels the attack family.

Response
    Offending messages are dropped before they reach the ML prediction service or the
    database. Every detection becomes a SecurityEvent; repeated high-severity events
    auto-block the device (the broker then refuses its connections).

Broker-level detections (auth failures / brute force, ACL violations, connection floods)
are raised by the secure broker and forwarded to the same event pipeline.
"""
from __future__ import annotations

import logging
import math
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from pathlib import Path

import joblib
import numpy as np

from intellimaintain.common.config import Settings
from intellimaintain.common.contract import (
    REQUIRED_SIGNALS,
    ContractError,
    Telemetry,
    out_of_range,
    parse_telemetry,
    parse_topic,
    verify_signature,
)
from intellimaintain.ids.traffic import (
    ATTACK_DESCRIPTIONS,
    ATTACK_SEVERITY,
    TrafficRecord,
    traffic_features,
)
from intellimaintain.services.registry import Registry

log = logging.getLogger("ids")
SEVERITY_RANK = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}


@dataclass
class Finding:
    event_type: str
    severity: str
    description: str
    drop: bool = True
    source: str = "ids-rules"
    details: dict = field(default_factory=dict)


@dataclass
class Inspection:
    accepted: bool
    device_id: str | None
    telemetry: Telemetry | None = None
    findings: list[Finding] = field(default_factory=list)
    block_device: bool = False
    reboot_detected: bool = False


class _DeviceTraffic:
    def __init__(self) -> None:
        self.records: deque[TrafficRecord] = deque(maxlen=600)
        self.tokens: float | None = None
        self.token_ts = time.time()
        self.iat_history: deque[float] = deque(maxlen=120)
        self.last_arrival: float | None = None
        self.stats: dict[str, tuple[float, float]] = {}   # EWMA mean, var per signal
        self.last_values: dict[str, float] = {}
        self.last_value_time = 0.0
        self.last_ml_eval = 0.0
        self.flood_dropped = 0
        self.last_flood_event = 0.0
        self.severe_events: deque[float] = deque(maxlen=100)
        self.jump_streak: list[tuple[int, dict]] = []   # consecutive (seq, readings) that failed the jump check


class IDSEngine:
    ML_WINDOW_S = 30.0

    def __init__(self, settings: Settings, registry: Registry, model_path: Path | None = None):
        self.s = settings
        self.registry = registry
        self._state: dict[str, _DeviceTraffic] = defaultdict(_DeviceTraffic)
        self._lock = threading.RLock()
        self._dedupe: dict[tuple[str, str], float] = {}
        self.model = None
        self.stats = {"inspected": 0, "accepted": 0, "dropped": 0}
        path = model_path or settings.models_dir / "ids_model.joblib"
        if settings.ids_ml_enabled and path.exists():
            try:
                self.model = joblib.load(path)
                log.info("IDS ML models loaded (%s)", path.name)
            except Exception as exc:  # pragma: no cover
                log.warning("could not load IDS model: %s", exc)
        elif settings.ids_ml_enabled:
            log.warning("IDS ML model not found at %s - rules only (run training)", path)

    # ------------------------------------------------------------------ public API
    def inspect(self, topic: str, raw: bytes, now: float | None = None) -> Inspection:
        now = now or time.time()
        with self._lock:
            result = self._inspect(topic, raw, now)
            self.stats["inspected"] += 1
            self.stats["accepted" if result.accepted else "dropped"] += 1
            return result

    def reset_device(self, device_id: str) -> None:
        with self._lock:
            self._state.pop(device_id, None)

    # ------------------------------------------------------------------ internals
    def _inspect(self, topic: str, raw: bytes, now: float) -> Inspection:
        parsed_topic = parse_topic(topic)
        topic_device = parsed_topic[0] if parsed_topic else None
        st = self._state[topic_device or "_unknown"]
        rec = TrafficRecord(t=now, size=len(raw), schema_ok=True, sig_state=-1, seq_delta=1,
                            skew_s=0.0, z_max=0.0, jump_rel=0.0)
        res = Inspection(accepted=False, device_id=topic_device)

        def finish(findings_first: bool = True) -> Inspection:
            if st.last_arrival is not None:
                st.iat_history.append(now - st.last_arrival)
            st.last_arrival = now
            st.records.append(rec)
            if topic_device:
                self._ml_evaluate(topic_device, st, now, res)
                for f in res.findings:
                    if SEVERITY_RANK.get(f.severity, 0) >= 3 and f.event_type != "blocked_device_traffic":
                        st.severe_events.append(now)
                if (self.s.ids_auto_block and res.findings
                        and self._count_recent(st.severe_events, now, self.s.ids_auto_block_window_s)
                        >= self.s.ids_auto_block_threshold):
                    dev = self.registry.device(topic_device)
                    if dev and dev.status == "active":
                        res.block_device = True
                        res.findings.append(Finding(
                            "device_auto_blocked", "critical",
                            f"Device {topic_device} automatically blocked after "
                            f"{self.s.ids_auto_block_threshold}+ high-severity detections within "
                            f"{self.s.ids_auto_block_window_s} s", drop=True,
                            details={"window_s": self.s.ids_auto_block_window_s}))
                        st.severe_events.clear()
            return res

        # --- 1. size
        if len(raw) > self.s.ids_max_payload_bytes:
            rec.schema_ok = False
            res.findings.append(Finding("oversize_payload", "medium",
                                        f"Payload of {len(raw)} bytes exceeds the {self.s.ids_max_payload_bytes} byte limit",
                                        details={"size": len(raw)}))
            return finish()
        if not parsed_topic or parsed_topic[1] != "telemetry":
            res.findings.append(Finding("invalid_topic", "medium", f"Telemetry received on unexpected topic '{topic}'"))
            return finish()

        # --- 2. schema
        try:
            tel = parse_telemetry(raw)
        except ContractError as exc:
            rec.schema_ok = False
            res.findings.append(Finding("malformed_payload", "medium", f"Rejected payload: {exc}",
                                        details={"code": exc.code, "preview": raw[:120].decode(errors="replace")}))
            return finish()
        res.telemetry = tel

        # --- 3. identity
        if tel.device_id != topic_device:
            res.findings.append(Finding("device_spoofing", "high",
                                        f"Payload claims device '{tel.device_id}' but was published on the topic of "
                                        f"'{topic_device}'", details={"claimed": tel.device_id}))
            rec.sig_state = 0
            return finish()
        dev = self.registry.device(topic_device)
        if dev is None:
            res.findings.append(Finding("unknown_device", "high",
                                        f"Telemetry from unregistered device '{topic_device}'"))
            return finish()
        if dev.status == "blocked":
            res.findings.append(Finding("blocked_device_traffic", "medium",
                                        f"Traffic from blocked device '{topic_device}' discarded"))
            return finish()
        if dev.status == "disabled":
            res.findings.append(Finding("disabled_device_traffic", "low",
                                        f"Traffic from disabled device '{topic_device}' discarded"))
            return finish()

        # --- 4. integrity (HMAC)
        sig_ok = verify_signature(raw, dev.hmac_key)
        rec.sig_state = -1 if sig_ok is None else int(sig_ok)
        if sig_ok is False:
            res.findings.append(Finding("invalid_signature", "critical",
                                        "HMAC signature mismatch: message was forged or modified in transit"))
            return finish()
        if sig_ok is None and dev.require_signature:
            res.findings.append(Finding("missing_signature", "high",
                                        "Unsigned telemetry from a device that requires HMAC signatures"))
            return finish()

        # --- 5. freshness / replay
        skew = now - tel.ts
        rec.skew_s = abs(skew)
        rec.seq_delta = tel.seq - dev.last_seq if dev.last_seq >= 0 else 1
        if abs(skew) > self.s.ids_max_clock_skew_s:
            res.findings.append(Finding("stale_timestamp", "high" if skew > 0 else "medium",
                                        f"Message timestamp is {abs(skew):.0f} s in the {'past' if skew > 0 else 'future'} "
                                        f"(limit {self.s.ids_max_clock_skew_s} s) - possible replay",
                                        details={"skew_s": round(skew, 1), "seq": tel.seq}))
            return finish()
        if dev.last_seq >= 0 and tel.seq <= dev.last_seq:
            if tel.seq < 10 and tel.ts > dev.last_ts:
                res.reboot_detected = True       # counter reset after a device restart
            else:
                res.findings.append(Finding("replay_attack", "high",
                                            f"Sequence number {tel.seq} already seen (last {dev.last_seq}) - replayed message",
                                            details={"seq": tel.seq, "last_seq": dev.last_seq}))
                return finish()

        # --- 6. rate limiting (token bucket)
        rate = self.s.ids_max_msgs_per_sec
        if st.tokens is None:
            st.tokens = rate * 5
        st.tokens = min(rate * 5, st.tokens + (now - st.token_ts) * rate)
        st.token_ts = now
        if st.tokens < 1.0:
            st.flood_dropped += 1
            if now - st.last_flood_event > 10:
                res.findings.append(Finding("flooding_dos", "high",
                                            f"Message rate above {rate:g} msg/s - {st.flood_dropped} messages dropped",
                                            details={"dropped": st.flood_dropped}))
                st.last_flood_event, st.flood_dropped = now, 0
            else:
                res.findings.append(Finding("flooding_dos", "info", "rate limited", details={"suppressed": True}))
            return finish()
        st.tokens -= 1.0

        # --- 7. physical plausibility (false data injection)
        bad = out_of_range(tel.readings)
        z_max, jump = self._value_stats(st, tel.readings, now)
        rec.z_max, rec.jump_rel = z_max, jump
        if bad:
            res.findings.append(Finding("data_injection", "high",
                                        f"Physically implausible sensor values: {', '.join(bad)}",
                                        details={"values": bad}))
            return finish()
        jump_signals = self._impossible_jumps(st, tel.readings, now)
        if jump_signals:
            if not st.jump_streak or tel.seq != st.jump_streak[-1][0] + 1:
                st.jump_streak = []
            st.jump_streak.append((tel.seq, dict(tel.readings)))
            if len(st.jump_streak) >= 3 and self._consistent([r for _, r in st.jump_streak[-3:]]):
                # A sustained, self-consistent step (machine restarted cold after repair, sensor
                # re-mounted) is a real change of operating level, not injection: re-baseline.
                res.findings.append(Finding("baseline_shift", "low",
                                            f"Sustained step change accepted after 3 consistent consecutive readings: "
                                            f"{', '.join(jump_signals)}", drop=False, details={"signals": jump_signals}))
                st.jump_streak = []
                st.last_values = {}
            else:
                # medium: a loose or failing sensor produces this too, so it alone never quarantines a node
                res.findings.append(Finding("impossible_value_jump", "medium",
                                            f"Sensor values changed faster than physically possible: {', '.join(jump_signals)}",
                                            details={"signals": jump_signals}))
                return finish()
        else:
            st.jump_streak = []

        # --- accepted
        dev.last_seq, dev.last_ts = tel.seq, tel.ts
        self._update_value_stats(st, tel.readings, now)
        res.accepted = True
        return finish()

    # ------------------------------------------------------------------ value statistics
    def _value_stats(self, st: _DeviceTraffic, readings: dict, now: float) -> tuple[float, float]:
        z_max, jump = 0.0, 0.0
        for k in REQUIRED_SIGNALS:
            v = readings.get(k)
            if v is None:
                continue
            if k in st.stats:
                mean, var = st.stats[k]
                z_max = max(z_max, abs(v - mean) / math.sqrt(var + 1e-6))
            if k in st.last_values:
                prev = st.last_values[k]
                jump = max(jump, abs(v - prev) / (abs(prev) + 1.0))
        return min(z_max, 50.0), min(jump, 50.0)

    def _impossible_jumps(self, st: _DeviceTraffic, readings: dict, now: float) -> list[str]:
        if not st.last_values or now - st.last_value_time > 30:
            return []
        out = []
        t_prev, v_prev, c_prev = (st.last_values.get(k) for k in ("temperature", "vibration_rms", "current"))
        t, v, c = readings["temperature"], readings["vibration_rms"], readings["current"]
        if t_prev is not None and abs(t - t_prev) > 25:
            out.append(f"temperature {t_prev:.1f}->{t:.1f} °C")
        if v_prev is not None and abs(v - v_prev) > 8 and v > 6 * max(v_prev, 0.3):
            out.append(f"vibration {v_prev:.2f}->{v:.2f} mm/s")
        if c_prev is not None and abs(c - c_prev) > 25 and c > 4 * max(c_prev, 1.0):
            out.append(f"current {c_prev:.1f}->{c:.1f} A")
        return out

    @staticmethod
    def _consistent(rows: list[dict]) -> bool:
        def spread(key: str) -> tuple[float, float]:
            vals = [r[key] for r in rows]
            return min(vals), max(vals)

        t_lo, t_hi = spread("temperature")
        v_lo, v_hi = spread("vibration_rms")
        c_lo, c_hi = spread("current")
        return (t_hi - t_lo <= 8.0 and v_hi <= 2.0 * max(v_lo, 0.3) and c_hi <= 1.5 * max(c_lo, 1.0))

    def _update_value_stats(self, st: _DeviceTraffic, readings: dict, now: float) -> None:
        for k in REQUIRED_SIGNALS:
            v = readings[k]
            if k not in st.stats:
                st.stats[k] = (v, max((0.05 * abs(v)) ** 2, 0.01))
            else:
                mean, var = st.stats[k]
                a = 0.05
                diff = v - mean
                mean += a * diff
                var = (1 - a) * (var + a * diff * diff)
                st.stats[k] = (mean, max(var, 1e-4))
            st.last_values[k] = v
        st.last_value_time = now

    @staticmethod
    def _count_recent(events: deque, now: float, window: float | None = None) -> int:
        window = window or 120
        return sum(1 for t in events if now - t <= window)

    # ------------------------------------------------------------------ ML layer
    def _ml_evaluate(self, device_id: str, st: _DeviceTraffic, now: float, res: Inspection) -> None:
        if self.model is None or now - st.last_ml_eval < 5.0:
            return
        recent = [r for r in st.records if now - r.t <= self.ML_WINDOW_S]
        if len(recent) < 5:
            return
        st.last_ml_eval = now
        baseline = float(np.median(st.iat_history)) if len(st.iat_history) >= 10 else 2.0
        # baseline must describe *normal* cadence: never let a flood shrink it
        baseline = max(baseline, 0.5)
        feats = traffic_features(recent, self.ML_WINDOW_S, baseline)[None, :]
        clf, iso = self.model["classifier"], self.model["isolation_forest"]
        proba = clf.predict_proba(feats)[0]
        classes = list(clf.classes_)
        best = int(np.argmax(proba))
        label, conf = classes[best], float(proba[best])
        anomalous = bool(iso.predict(feats)[0] == -1)
        anomaly_score = float(-iso.score_samples(feats)[0])
        if label == "normal" or conf < 0.6 or (conf < 0.8 and not anomalous):
            return
        key = (device_id, label)
        if now - self._dedupe.get(key, 0) < 60:
            return
        self._dedupe[key] = now
        res.findings.append(Finding(
            f"ml_{label}", ATTACK_SEVERITY.get(label, "medium"),
            f"ML traffic analysis: {ATTACK_DESCRIPTIONS.get(label, label)} (confidence {conf:.0%}"
            f"{', anomalous traffic' if anomalous else ''})",
            drop=False, source="ids-ml",
            details={"confidence": round(conf, 3), "isolation_forest_anomaly": anomalous,
                     "anomaly_score": round(anomaly_score, 4),
                     "features": {n: round(float(v), 3) for n, v in zip(self.model["features"], feats[0])}},
        ))
