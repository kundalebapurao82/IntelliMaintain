"""Tools the diagnostic agent can call.

Each tool has a plain-Python implementation returning dicts (used directly by the
offline analyst) and a LangChain `@tool` wrapper returning compact JSON for the LLM.
Tools read live pipeline state (latest readings/predictions) and the database.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta

import numpy as np
from langchain_core.tools import tool
from sqlalchemy import func, select

from intellimaintain.common.config import get_settings
from intellimaintain.db.database import session_scope
from intellimaintain.db.models import Alert, Device, Machine, MaintenanceLog, Prediction, SecurityEvent, SensorReading, utcnow
from intellimaintain.ml.physics import FAULT_LABELS, ISO_LIMITS


class AgentContext:
    pipeline = None      # IngestionPipeline
    knowledge = None     # KnowledgeStore
    username = "assistant"


ctx = AgentContext()


# ============================================================================ helpers
def _machines() -> list[Machine]:
    with session_scope() as db:
        return list(db.scalars(select(Machine).order_by(Machine.id)).all())


GENERIC_WORDS = {
    "machine", "machines", "motor", "drive", "main", "status", "health", "plant", "fleet", "overview", "summary",
    "what", "which", "there", "today", "show", "give", "tell", "running", "check", "about", "with", "from",
    "line", "section", "room", "shed", "utilities", "unit", "need", "should", "does", "have", "into", "over",
    "last", "hours", "days", "alerts", "alert", "current", "temperature", "vibration", "work", "order",
}


def resolve_machine(text: str | None) -> Machine | None:
    """Resolve a machine from an ID ("MTR-101", "mtr101") or distinctive words of its name/type/location."""
    if not text:
        return None
    machines = _machines()
    norm = re.sub(r"[^a-z0-9]", "", text.lower())
    for m in machines:
        if re.sub(r"[^a-z0-9]", "", m.id.lower()) == norm:
            return m
    for m in machines:
        if re.sub(r"[^a-z0-9]", "", m.id.lower()) in norm:
            return m
    words = [w for w in re.findall(r"[a-z]{4,}", text.lower()) if w not in GENERIC_WORDS]
    best, best_score, tie = None, 0, False
    for m in machines:
        vocab = set(re.findall(r"[a-z]{4,}", f"{m.name} {m.machine_type} {m.location}".lower().replace("_", " ")))
        vocab -= GENERIC_WORDS
        score = sum(1 for w in words if w in vocab or w.rstrip("s") in vocab)
        if score > best_score:
            best, best_score, tie = m, score, False
        elif score == best_score and score > 0:
            tie = True
    if best is not None and not tie:
        return best
    if "motor" in text.lower():
        motors = [m for m in machines if m.machine_type == "induction_motor"]
        return motors[0] if len(motors) == 1 else None
    return None


def _not_found(text: str) -> dict:
    return {"error": f"machine '{text}' not found",
            "available_machines": [f"{m.id} ({m.name})" for m in _machines()]}


def _live(machine_id: str) -> dict:
    """Latest reading + prediction: in-memory pipeline state, or the database as fallback."""
    p = ctx.pipeline
    live = (p.live.get(machine_id) if p else None) or {}
    if live.get("prediction") and live.get("reading"):
        return live
    with session_scope() as db:
        pred = db.scalar(select(Prediction).where(Prediction.machine_id == machine_id).order_by(Prediction.ts.desc()).limit(1))
        rd = db.scalar(select(SensorReading).where(SensorReading.machine_id == machine_id)
                       .order_by(SensorReading.ts.desc()).limit(1))
        out = dict(live)
        if pred and "prediction" not in out:
            out["prediction"] = {c.name: getattr(pred, c.name) for c in Prediction.__table__.columns if c.name != "id"}
        if rd and "reading" not in out:
            out["reading"] = {c: getattr(rd, c) for c in ("ts", "vibration_rms", "temperature", "current", "vibration_peak",
                                                          "vibration_kurtosis", "crest_factor", "ambient_temperature",
                                                          "voltage", "rpm")}
        return out


def _open_alerts(db, machine_id: str | None = None) -> list[Alert]:
    q = select(Alert).where(Alert.status != "resolved")
    if machine_id:
        q = q.where(Alert.machine_id == machine_id)
    return list(db.scalars(q.order_by(Alert.created_at.desc())).all())


def _round(d: dict, n: int = 2) -> dict:
    return {k: (round(v, n) if isinstance(v, float) else v) for k, v in d.items()}


# ============================================================================ implementations
def fleet_overview() -> dict:
    s = get_settings()
    rows = []
    with session_scope() as db:
        machines = db.scalars(select(Machine).order_by(Machine.id)).all()
        for m in machines:
            live = _live(m.id)
            p = live.get("prediction") or {}
            dev = db.scalar(select(Device).where(Device.machine_id == m.id).limit(1))
            online = None
            if ctx.pipeline and dev:
                online = ctx.pipeline.device_online.get(dev.id)
            rows.append({
                "machine_id": m.id, "name": m.name, "type": m.machine_type, "location": m.location,
                "criticality": m.criticality, "status": p.get("status", "unknown"),
                "health_index": p.get("health_index"), "failure_probability_7d": p.get("failure_probability"),
                "risk_level": p.get("risk_level"), "rul_hours": p.get("rul_hours"),
                "fault_type": p.get("fault_type"), "iso_zone": p.get("iso_zone"),
                "open_alerts": len(_open_alerts(db, m.id)),
                "sensor_node": dev.id if dev else None,
                "sensor_node_status": ("blocked" if dev and dev.status == "blocked" else
                                       "online" if online else "offline" if online is False else "unknown"),
            })
    counts = {k: sum(1 for r in rows if r["status"] == k) for k in ("healthy", "warning", "critical")}
    return {"plant": s.plant_name, "time_utc": utcnow().isoformat(timespec="seconds"), "summary": counts, "machines": rows}


def machine_status(machine: str) -> dict:
    m = resolve_machine(machine)
    if not m:
        return _not_found(machine)
    live = _live(m.id)
    reading = live.get("reading") or {}
    p = live.get("prediction") or {}
    ab, bc, cd = ISO_LIMITS.get(m.iso_class, ISO_LIMITS["II"])
    with session_scope() as db:
        alerts = [{"id": a.id, "severity": a.severity, "title": a.title, "since": a.created_at.isoformat(timespec="minutes")}
                  for a in _open_alerts(db, m.id)]
        dev = db.scalar(select(Device).where(Device.machine_id == m.id).limit(1))
        device = {"id": dev.id, "status": dev.status, "connection": dev.connection,
                  "last_seen": dev.last_seen.isoformat(timespec="seconds") if dev.last_seen else None} if dev else None
    return {
        "machine": {"id": m.id, "name": m.name, "type": m.machine_type, "location": m.location, "criticality": m.criticality,
                    "rated_current_a": m.rated_current_a, "rated_power_kw": m.rated_power_kw, "iso_class": m.iso_class,
                    "iso_zone_limits_mm_s": {"A/B": ab, "B/C": bc, "C/D": cd},
                    "temp_warning_c": m.temp_warning_c, "temp_critical_c": m.temp_critical_c, "notes": m.notes},
        "latest_reading": _round({k: v for k, v in reading.items() if k != "ts" and v is not None}),
        "reading_time": str(reading.get("ts")) if reading else None,
        "current_ratio_of_rated": round(reading["current"] / m.rated_current_a, 3) if reading.get("current") else None,
        "prediction": {k: p.get(k) for k in ("status", "health_index", "failure_probability", "risk_level", "rul_hours",
                                              "fault_type", "fault_confidence", "fault_probabilities", "anomaly_score",
                                              "iso_zone", "contributing_factors", "model_version")} if p else None,
        "open_alerts": alerts,
        "sensor_node": device,
    }


def sensor_trends(machine: str, hours: float = 6.0) -> dict:
    m = resolve_machine(machine)
    if not m:
        return _not_found(machine)
    hours = float(min(max(hours, 0.1), 24 * 30))
    since = utcnow() - timedelta(hours=hours)
    with session_scope() as db:
        rows = db.execute(select(SensorReading.ts, SensorReading.vibration_rms, SensorReading.temperature,
                                 SensorReading.current, SensorReading.vibration_kurtosis)
                          .where(SensorReading.machine_id == m.id, SensorReading.ts >= since)
                          .order_by(SensorReading.ts)).all()
        preds = db.execute(select(Prediction.ts, Prediction.health_index, Prediction.failure_probability,
                                  Prediction.rul_hours, Prediction.fault_type)
                           .where(Prediction.machine_id == m.id, Prediction.ts >= since).order_by(Prediction.ts)).all()
    if not rows:
        return {"machine_id": m.id, "hours": hours, "error": "no readings in this period"}

    def stats(values):
        v = np.array([x for x in values if x is not None], dtype=float)
        if len(v) == 0:
            return None
        k = max(1, len(v) // 10)
        first, last = float(np.mean(v[:k])), float(np.mean(v[-k:]))
        change = (last - first) / (abs(first) + 1e-9) * 100
        return {"min": round(float(v.min()), 2), "mean": round(float(v.mean()), 2), "max": round(float(v.max()), 2),
                "start": round(first, 2), "latest": round(last, 2), "change_pct": round(change, 1),
                "trend": "rising" if change > 8 else "falling" if change < -8 else "stable"}

    out = {"machine_id": m.id, "name": m.name, "period_hours": hours, "samples": len(rows),
           "vibration_rms_mm_s": stats([r[1] for r in rows]), "temperature_c": stats([r[2] for r in rows]),
           "current_a": stats([r[3] for r in rows]), "kurtosis": stats([r[4] for r in rows])}
    if preds:
        out["health_index"] = stats([p[1] for p in preds])
        out["failure_probability"] = stats([p[2] for p in preds])
        out["rul_hours"] = stats([p[3] for p in preds])
        faults = [p[4] for p in preds[-10:]]
        out["recent_fault_classification"] = max(set(faults), key=faults.count)
    return out


def alerts_list(machine: str | None = None, include_resolved: bool = False, hours: float = 72) -> dict:
    m = resolve_machine(machine) if machine else None
    if machine and not m:
        return _not_found(machine)
    with session_scope() as db:
        q = select(Alert).where(Alert.created_at >= utcnow() - timedelta(hours=hours))
        if not include_resolved:
            q = select(Alert).where(Alert.status != "resolved")
        if m:
            q = q.where(Alert.machine_id == m.id)
        alerts = db.scalars(q.order_by(Alert.created_at.desc()).limit(30)).all()
        return {"count": len(alerts), "alerts": [
            {"id": a.id, "machine_id": a.machine_id, "device_id": a.device_id, "severity": a.severity,
             "category": a.category, "status": a.status, "title": a.title, "message": a.message[:300],
             "created": a.created_at.isoformat(timespec="minutes"), "occurrences": a.occurrences,
             "acknowledged_by": a.acknowledged_by} for a in alerts]}


def security_events(hours: float = 24, device_id: str | None = None) -> dict:
    since = utcnow() - timedelta(hours=hours)
    with session_scope() as db:
        q = select(SecurityEvent).where(SecurityEvent.ts >= since)
        if device_id:
            q = q.where(SecurityEvent.device_id == device_id)
        events = db.scalars(q.order_by(SecurityEvent.ts.desc()).limit(25)).all()
        by_type = db.execute(select(SecurityEvent.event_type, SecurityEvent.severity, func.count())
                             .where(SecurityEvent.ts >= since).group_by(SecurityEvent.event_type, SecurityEvent.severity)).all()
        blocked = db.scalars(select(Device).where(Device.status == "blocked")).all()
        return {
            "period_hours": hours,
            "totals_by_type": [{"event_type": t, "severity": s, "count": c} for t, s, c in by_type],
            "blocked_devices": [{"device_id": d.id, "machine_id": d.machine_id, "reason": d.blocked_reason} for d in blocked],
            "recent_events": [{"time": e.ts.isoformat(timespec="seconds"), "type": e.event_type, "severity": e.severity,
                               "source": e.source, "device_id": e.device_id, "source_ip": e.source_ip,
                               "description": e.description, "action": e.action_taken} for e in events],
            "ids_stats": dict(ctx.pipeline.ids.stats) if ctx.pipeline else None,
        }


def knowledge_search(query: str, machine: str | None = None) -> dict:
    m = resolve_machine(machine) if machine else None
    if ctx.knowledge is None:
        return {"results": [], "note": "knowledge base not available"}
    docs = ctx.knowledge.search(query, machine_id=m.id if m else None)
    return {"query": query, "results": [{"source": d.metadata.get("source"), "type": d.metadata.get("doc_type"),
                                         "section": d.metadata.get("section", ""), "text": d.page_content[:1200]}
                                        for d in docs]}


def maintenance_history(machine: str, limit: int = 8) -> dict:
    m = resolve_machine(machine)
    if not m:
        return _not_found(machine)
    with session_scope() as db:
        logs = db.scalars(select(MaintenanceLog).where(MaintenanceLog.machine_id == m.id)
                          .order_by(MaintenanceLog.created_at.desc()).limit(limit)).all()
        return {"machine_id": m.id, "records": [
            {"id": l.id, "date": l.created_at.strftime("%Y-%m-%d"), "kind": l.kind, "title": l.title,
             "description": l.description, "status": l.status, "priority": l.priority, "parts": l.parts_used,
             "downtime_h": l.downtime_hours, "fault_type": l.fault_type} for l in logs]}


def work_order_create(machine: str, title: str, description: str, priority: str = "medium") -> dict:
    m = resolve_machine(machine)
    if not m:
        return _not_found(machine)
    priority = priority if priority in ("low", "medium", "high", "urgent") else "medium"
    with session_scope() as db:
        wo = MaintenanceLog(machine_id=m.id, kind="work_order", title=title[:160], description=description,
                            priority=priority, status="open", author=f"AI assistant (for {ctx.username})")
        db.add(wo)
        db.flush()
        result = {"created": True, "work_order_id": wo.id, "machine_id": m.id, "title": wo.title, "priority": priority}
        if ctx.knowledge:
            ctx.knowledge.index_maintenance(wo)
    if ctx.pipeline:
        ctx.pipeline.bus.publish("work_order_created", result)
    return result


# ============================================================================ LangChain tools
def _j(obj) -> str:
    return json.dumps(obj, default=str, ensure_ascii=False)


@tool
def get_fleet_overview() -> str:
    """Live health summary of every monitored machine: status, health index (0-100), 7-day failure
    probability, remaining useful life (hours), detected fault type, ISO vibration zone, open alert
    count and sensor-node connectivity. Use first for plant-wide questions."""
    return _j(fleet_overview())


@tool
def get_machine_status(machine: str) -> str:
    """Detailed live status of one machine: nameplate data and limits, latest sensor readings,
    ML prediction (health, failure probability, RUL, fault probabilities, contributing factors),
    open alerts and sensor-node state. `machine` accepts an ID (e.g. MTR-101) or a name/type
    such as 'compressor'."""
    return _j(machine_status(machine))


@tool
def get_sensor_trends(machine: str, hours: float = 6.0) -> str:
    """Statistical trend of vibration, temperature, current, kurtosis, health index, failure
    probability and RUL for one machine over the last `hours` (min/mean/max/start/latest,
    percent change and rising/falling/stable)."""
    return _j(sensor_trends(machine, hours))


@tool
def get_alerts(machine: str | None = None, include_resolved: bool = False, hours: float = 72) -> str:
    """List active alerts (optionally for one machine). Set include_resolved=true with `hours` to
    review alert history."""
    return _j(alerts_list(machine, include_resolved, hours))


@tool
def get_security_events(hours: float = 24, device_id: str | None = None) -> str:
    """Cyber-security events from the MQTT broker and intrusion detection system (authentication
    failures, brute force, replay, tampering, flooding, data injection), blocked devices and IDS
    statistics."""
    return _j(security_events(hours, device_id))


@tool
def search_knowledge_base(query: str, machine: str | None = None) -> str:
    """Semantic search (RAG) over maintenance manuals, ISO vibration guidance, troubleshooting
    procedures, safety SOPs, the security playbook, machine profiles, past maintenance records and
    incident reports. Use for root causes, recommended actions and procedures."""
    return _j(knowledge_search(query, machine))


@tool
def get_maintenance_history(machine: str, limit: int = 8) -> str:
    """Past maintenance records and work orders for a machine (repairs, replacements, lubrication,
    inspections, confirmed root causes)."""
    return _j(maintenance_history(machine, limit))


@tool
def create_work_order(machine: str, title: str, description: str, priority: str = "medium") -> str:
    """Create a maintenance work order. Only call this when the user explicitly asks to create or
    raise a work order. priority: low | medium | high | urgent. The description should include
    symptoms with measured values, suspected fault, actions, parts and safety precautions."""
    return _j(work_order_create(machine, title, description, priority))


ALL_TOOLS = [get_fleet_overview, get_machine_status, get_sensor_trends, get_alerts, get_security_events,
             search_knowledge_base, get_maintenance_history, create_work_order]
FAULT_NAMES = FAULT_LABELS
