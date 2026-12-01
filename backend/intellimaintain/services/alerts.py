"""Alert engine: turns predictions, security events and connectivity changes into
de-duplicated, escalating, auto-resolving alerts.

Each (machine|device, rule) pair has at most one active alert. Conditions must persist
for RAISE_AFTER consecutive evaluations before an alert opens (debounce) and must stay
clear for RESOLVE_AFTER evaluations before it auto-resolves (hysteresis).
"""
from __future__ import annotations

import logging
from collections import defaultdict
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from intellimaintain.common.config import Settings
from intellimaintain.db.models import Alert, utcnow
from intellimaintain.ml.physics import FAULT_LABELS, ISO_LIMITS
from intellimaintain.ml.predictor import PredictionResult
from intellimaintain.services.events import EventBus
from intellimaintain.services.notifier import Notifier
from intellimaintain.services.registry import MachineInfo

log = logging.getLogger("alerts")
SEV_RANK = {"info": 0, "warning": 1, "critical": 2}
RAISE_AFTER, RESOLVE_AFTER = 2, 6

RECOMMENDATIONS = {
    "vibration_zone": "Inspect mounting bolts, coupling alignment and bearing condition; plan a detailed vibration spectrum check.",
    "temperature": "Check cooling (fan, fins, oil cooler), lubrication and load; reduce load if temperature keeps rising.",
    "current_overload": "Verify mechanical load, supply voltage balance and winding condition; check for jammed driven equipment.",
    "failure_prediction": "Schedule maintenance before the predicted failure window; prepare spare parts and a shutdown slot.",
    "fault_signature": "Ask the AI assistant for the diagnostic checklist for this fault mode and plan an inspection.",
    "anomaly": "Operating pattern differs from normal behaviour - verify sensor mounting and machine operating conditions.",
}


def alert_to_dict(a: Alert) -> dict:
    return {
        "id": a.id, "created_at": a.created_at, "updated_at": a.updated_at, "machine_id": a.machine_id,
        "device_id": a.device_id, "severity": a.severity, "category": a.category, "rule": a.rule,
        "title": a.title, "message": a.message, "status": a.status, "acknowledged_by": a.acknowledged_by,
        "acknowledged_at": a.acknowledged_at, "resolved_at": a.resolved_at, "resolution_note": a.resolution_note,
        "ai_summary": a.ai_summary, "occurrences": a.occurrences, "data": a.data,
    }


class AlertEngine:
    def __init__(self, settings: Settings, bus: EventBus, notifier: Notifier):
        self.s = settings
        self.bus = bus
        self.notifier = notifier
        self._pending: dict[tuple, int] = defaultdict(int)
        self._clear: dict[tuple, int] = defaultdict(int)
        self.on_critical: list[Callable[[int], None]] = []   # e.g. AI incident report generation

    # ------------------------------------------------------------------ core
    def _active(self, db: Session, machine_id: str | None, device_id: str | None, rule: str) -> Alert | None:
        q = select(Alert).where(Alert.rule == rule, Alert.status != "resolved")
        q = q.where(Alert.machine_id == machine_id) if machine_id else q.where(Alert.device_id == device_id)
        return db.scalar(q.order_by(Alert.id.desc()).limit(1))

    def raise_alert(self, db: Session, *, rule: str, severity: str, category: str, title: str, message: str,
                    machine_id: str | None = None, device_id: str | None = None, data: dict | None = None,
                    debounce: bool = True) -> Alert | None:
        key = (machine_id or device_id, rule)
        self._clear[key] = 0
        if debounce:
            self._pending[key] += 1
            if self._pending[key] < RAISE_AFTER:
                return None
        existing = self._active(db, machine_id, device_id, rule)
        now = utcnow()
        if existing:
            escalated = SEV_RANK[severity] > SEV_RANK.get(existing.severity, 0)
            existing.occurrences += 1
            if escalated or existing.title != title:
                existing.updated_at = now
                existing.title, existing.message = title, message
                existing.data = data or {}
            if escalated:
                existing.severity = severity
                if existing.status == "acknowledged":
                    existing.status = "open"
                db.flush()
                self._emit(existing, "alert_updated", notify=True)
            return existing
        alert = Alert(created_at=now, updated_at=now, machine_id=machine_id, device_id=device_id, severity=severity,
                      category=category, rule=rule, title=title, message=message, data=data or {})
        db.add(alert)
        db.flush()
        log.info("ALERT %s [%s] %s", alert.id, severity, title)
        self._emit(alert, "alert_created", notify=True)
        return alert

    def clear_condition(self, db: Session, rule: str, machine_id: str | None = None, device_id: str | None = None,
                        immediate: bool = False) -> None:
        key = (machine_id or device_id, rule)
        self._pending[key] = 0
        self._clear[key] += 1
        if not immediate and self._clear[key] < RESOLVE_AFTER:
            return
        existing = self._active(db, machine_id, device_id, rule)
        if existing:
            existing.status = "resolved"
            existing.resolved_at = existing.updated_at = utcnow()
            existing.resolution_note = existing.resolution_note or "Auto-resolved: condition returned to normal."
            db.flush()
            self._emit(existing, "alert_updated", notify=False)

    def _emit(self, alert: Alert, event: str, notify: bool) -> None:
        payload = alert_to_dict(alert)
        self.bus.publish(event, payload)
        if notify and alert.status != "resolved":
            self.notifier.notify(f"{alert.machine_id or alert.device_id}:{alert.rule}", alert.severity,
                                 alert.title, alert.message, {"alert_id": alert.id, "machine_id": alert.machine_id})
            if alert.severity == "critical" and not alert.ai_summary:
                for cb in self.on_critical:
                    try:
                        cb(alert.id)
                    except Exception as exc:  # pragma: no cover
                        log.warning("critical-alert hook failed: %s", exc)

    # ------------------------------------------------------------------ rule sets
    def evaluate_prediction(self, db: Session, m: MachineInfo, p: PredictionResult, latest: dict) -> None:
        mid, name = m.id, m.name
        ab, bc, cd = ISO_LIMITS.get(m.iso_class, ISO_LIMITS["II"])
        vib, temp = latest["vibration_rms"], latest["temperature"]
        cur_ratio = latest["current"] / max(m.rated_current_a, 0.1)
        base = {"health_index": p.health_index, "failure_probability": p.failure_probability, "rul_hours": p.rul_hours,
                "fault_type": p.fault_type, "vibration_rms": vib, "temperature": temp, "current": latest["current"]}

        # vibration severity (ISO 10816)
        if p.iso_zone in ("C", "D"):
            sev = "critical" if p.iso_zone == "D" else "warning"
            limit = cd if p.iso_zone == "D" else bc
            self.raise_alert(db, rule="vibration_zone", severity=sev, category="condition", machine_id=mid,
                             title=f"{mid} vibration in ISO 10816 zone {p.iso_zone}",
                             message=f"{name}: vibration {vib:.2f} mm/s exceeds the zone {p.iso_zone} limit "
                                     f"({limit} mm/s, class {m.iso_class}). {RECOMMENDATIONS['vibration_zone']}",
                             data=base)
        else:
            self.clear_condition(db, "vibration_zone", machine_id=mid)

        # temperature
        if temp > m.temp_warning_c:
            crit = temp > m.temp_critical_c
            self.raise_alert(db, rule="temperature", severity="critical" if crit else "warning", category="condition",
                             machine_id=mid, title=f"{mid} {'critical' if crit else 'high'} temperature {temp:.0f} °C",
                             message=f"{name}: temperature {temp:.1f} °C exceeds the "
                                     f"{'critical' if crit else 'warning'} limit "
                                     f"({m.temp_critical_c if crit else m.temp_warning_c:.0f} °C). "
                                     f"{RECOMMENDATIONS['temperature']}", data=base)
        elif temp < m.temp_warning_c - 3:
            self.clear_condition(db, "temperature", machine_id=mid)

        # current overload
        if cur_ratio > 1.10:
            crit = cur_ratio > 1.25
            self.raise_alert(db, rule="current_overload", severity="critical" if crit else "warning",
                             category="condition", machine_id=mid,
                             title=f"{mid} current overload {cur_ratio:.0%} of rated",
                             message=f"{name}: current {latest['current']:.1f} A is {cur_ratio:.0%} of rated "
                                     f"{m.rated_current_a:.1f} A. {RECOMMENDATIONS['current_overload']}", data=base)
        elif cur_ratio < 1.05:
            self.clear_condition(db, "current_overload", machine_id=mid)

        # ML failure prediction
        horizon_days = self.s.failure_horizon_hours // 24
        if p.failure_probability >= 0.5 or p.rul_hours < 120:
            crit = p.failure_probability >= 0.8 or p.rul_hours < 48
            self.raise_alert(db, rule="failure_prediction", severity="critical" if crit else "warning",
                             category="prediction", machine_id=mid,
                             title=f"{mid} failure predicted (RUL ≈ {p.rul_hours:.0f} h)",
                             message=f"{name}: {p.failure_probability:.0%} probability of failure within {horizon_days} days; "
                                     f"estimated remaining useful life {p.rul_hours:.0f} operating hours. Likely cause: "
                                     f"{FAULT_LABELS.get(p.fault_type, p.fault_type).lower()}. "
                                     f"{RECOMMENDATIONS['failure_prediction']}", data=base)
        elif p.failure_probability < 0.35 and p.rul_hours > 200:
            self.clear_condition(db, "failure_prediction", machine_id=mid)

        # developing fault signature (early warning)
        if p.fault_type != "normal" and p.fault_confidence >= 0.7:
            self.raise_alert(db, rule="fault_signature", severity="info" if p.status == "healthy" else "warning",
                             category="prediction", machine_id=mid,
                             title=f"{mid}: {FAULT_LABELS.get(p.fault_type, p.fault_type).lower()} signature detected",
                             message=f"{name}: the fault classifier identifies a developing "
                                     f"{FAULT_LABELS.get(p.fault_type, p.fault_type).lower()} pattern "
                                     f"({p.fault_confidence:.0%} confidence). {RECOMMENDATIONS['fault_signature']}",
                             data=base)
        elif p.fault_type == "normal":
            self.clear_condition(db, "fault_signature", machine_id=mid)

    def security_alert(self, db: Session, event: dict) -> None:
        if event["severity"] not in ("high", "critical"):
            return
        device = event.get("device_id")
        self.raise_alert(
            db, rule=f"sec_{event['event_type']}", severity="critical" if event["severity"] == "critical" else "warning",
            category="security", device_id=device or event.get("source_ip") or "broker",
            machine_id=event.get("machine_id"),
            title=f"Security: {event['event_type'].replace('_', ' ')}" + (f" ({device})" if device else ""),
            message=event["description"], data={"event": event}, debounce=False)

    def connectivity(self, db: Session, device_id: str, machine_id: str | None, online: bool) -> None:
        if online:
            self.clear_condition(db, "device_offline", machine_id=machine_id, device_id=device_id, immediate=True)
        else:
            self.raise_alert(db, rule="device_offline", severity="warning", category="connectivity",
                             machine_id=machine_id, device_id=device_id,
                             title=f"Sensor node {device_id} offline" + (f" ({machine_id})" if machine_id else ""),
                             message=f"No telemetry from {device_id} for more than {self.s.device_offline_after_s} s. "
                                     "Check power, Wi-Fi coverage and broker connectivity of the edge node. "
                                     "The machine is currently NOT monitored.", debounce=False)
