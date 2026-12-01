"""Fleet overview, machines, time-series history."""
from __future__ import annotations

import time
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import Integer, cast, func, select
from sqlalchemy.orm import Session

from intellimaintain.api.deps import current_user, require
from intellimaintain.db.database import engine, get_db
from intellimaintain.db.models import Alert, Device, Machine, MaintenanceLog, Prediction, SecurityEvent, SensorReading, User, utcnow
from intellimaintain.ml.physics import FAULT_LABELS, ISO_LIMITS

router = APIRouter(prefix="/api", tags=["fleet"])

MACHINE_FIELDS = ("id", "name", "machine_type", "location", "criticality", "manufacturer", "model_number",
                  "rated_power_kw", "rated_current_a", "rated_rpm", "rated_voltage_v", "iso_class",
                  "temp_warning_c", "temp_critical_c", "installed_on", "notes")


def machine_dict(m: Machine, app_state=None, db: Session | None = None) -> dict:
    d = {f: getattr(m, f) for f in MACHINE_FIELDS}
    d["iso_limits"] = dict(zip(("ab", "bc", "cd"), ISO_LIMITS.get(m.iso_class, ISO_LIMITS["II"])))
    if app_state is not None:
        pipeline = app_state.pipeline
        live = pipeline.live.get(m.id, {})
        d["reading"] = live.get("reading")
        d["prediction"] = live.get("prediction")
        devices = [dev for dev in m.devices] if db is not None else []
        d["devices"] = [{"id": dev.id, "kind": dev.kind, "status": dev.status,
                         "connection": "online" if pipeline.device_online.get(dev.id) else "offline"
                         if pipeline.device_online.get(dev.id) is False else dev.connection,
                         "last_seen": dev.last_seen} for dev in devices]
        d["monitored"] = any(x["status"] == "active" and x["connection"] == "online" for x in d["devices"])
    return d


@router.get("/overview")
def overview(request: Request, db: Session = Depends(get_db), _: User = Depends(current_user)):
    st = request.app.state
    machines = db.scalars(select(Machine).order_by(Machine.criticality, Machine.id)).all()
    rows = [machine_dict(m, st, db) for m in machines]
    for r in rows:
        r["open_alerts"] = db.scalar(select(func.count()).select_from(Alert)
                                     .where(Alert.machine_id == r["id"], Alert.status != "resolved"))
    statuses = [((r.get("prediction") or {}).get("status") or "unknown") for r in rows]
    his = [r["prediction"]["health_index"] for r in rows if r.get("prediction")]
    since24 = utcnow() - timedelta(hours=24)
    open_alerts = db.scalars(select(Alert).where(Alert.status != "resolved").order_by(Alert.created_at.desc())).all()
    sev = {s: sum(1 for a in open_alerts if a.severity == s) for s in ("critical", "warning", "info")}
    return {
        "plant": st.settings.plant_name,
        "kpis": {
            "machines": len(rows),
            "healthy": statuses.count("healthy"), "warning": statuses.count("warning"),
            "critical": statuses.count("critical"),
            "avg_health": round(sum(his) / len(his), 1) if his else None,
            "open_alerts": len(open_alerts), "alerts_by_severity": sev,
            "security_events_24h": db.scalar(select(func.count()).select_from(SecurityEvent)
                                             .where(SecurityEvent.ts >= since24, SecurityEvent.severity.in_(["high", "critical", "medium"]))),
            "blocked_devices": db.scalar(select(func.count()).select_from(Device).where(Device.status == "blocked")),
            "devices_online": sum(1 for v in st.pipeline.device_online.values() if v),
            "devices_total": db.scalar(select(func.count()).select_from(Device)),
            "open_work_orders": db.scalar(select(func.count()).select_from(MaintenanceLog)
                                          .where(MaintenanceLog.kind == "work_order", MaintenanceLog.status != "done")),
            "at_risk_7d": sum(1 for r in rows if r.get("prediction") and r["prediction"]["failure_probability"] >= 0.5),
        },
        "machines": rows,
        "recent_alerts": [
            {"id": a.id, "severity": a.severity, "category": a.category, "title": a.title, "machine_id": a.machine_id,
             "device_id": a.device_id, "status": a.status, "created_at": a.created_at} for a in open_alerts[:8]],
        "system": {"mqtt_connected": st.pipeline.mqtt_connected, "ids": dict(st.pipeline.ids.stats),
                   "model_version": st.pipeline.predictor.version, "agent": st.agent.status["mode"],
                   "llm_provider": st.agent.info.provider, "server_time": time.time()},
    }


@router.get("/machines")
def list_machines(request: Request, db: Session = Depends(get_db), _: User = Depends(current_user)):
    return [machine_dict(m, request.app.state, db) for m in db.scalars(select(Machine).order_by(Machine.id)).all()]


@router.get("/machines/{machine_id}")
def get_machine(machine_id: str, request: Request, db: Session = Depends(get_db), _: User = Depends(current_user)):
    m = db.get(Machine, machine_id)
    if not m:
        raise HTTPException(404, "machine not found")
    d = machine_dict(m, request.app.state, db)
    d["fault_labels"] = FAULT_LABELS
    return d


@router.post("/machines")
def create_machine(body: dict, request: Request, db: Session = Depends(get_db), _: User = Depends(require("admin"))):
    if not body.get("id") or not body.get("name"):
        raise HTTPException(400, "id and name are required")
    if db.get(Machine, body["id"]):
        raise HTTPException(409, "machine id already exists")
    m = Machine(**{k: v for k, v in body.items() if k in MACHINE_FIELDS})
    db.add(m)
    db.commit()
    request.app.state.pipeline.registry.refresh()
    return machine_dict(m)


@router.put("/machines/{machine_id}")
def update_machine(machine_id: str, body: dict, request: Request, db: Session = Depends(get_db),
                   _: User = Depends(require("admin"))):
    m = db.get(Machine, machine_id)
    if not m:
        raise HTTPException(404, "machine not found")
    for k, v in body.items():
        if k in MACHINE_FIELDS and k != "id":
            setattr(m, k, v)
    db.commit()
    request.app.state.pipeline.registry.refresh()
    return machine_dict(m)


@router.delete("/machines/{machine_id}")
def delete_machine(machine_id: str, request: Request, db: Session = Depends(get_db),
                   _: User = Depends(require("admin"))):
    m = db.get(Machine, machine_id)
    if not m:
        raise HTTPException(404, "machine not found")
    # Unbind all devices (don't delete them - they can be reused)
    for dev in m.devices:
        dev.machine_id = None
    # Delete related time-series and operational data
    db.execute(SensorReading.__table__.delete().where(SensorReading.machine_id == machine_id))
    db.execute(Prediction.__table__.delete().where(Prediction.machine_id == machine_id))
    db.execute(Alert.__table__.delete().where(Alert.machine_id == machine_id))
    db.execute(MaintenanceLog.__table__.delete().where(MaintenanceLog.machine_id == machine_id))
    db.delete(m)
    db.commit()
    # Clean up live pipeline state
    pipeline = request.app.state.pipeline
    pipeline.live.pop(machine_id, None)
    pipeline.registry.refresh()
    return {"deleted": machine_id}


def _bucket_expr(column, seconds: int):
    if engine.dialect.name == "sqlite":
        return cast(func.strftime("%s", column), Integer) // seconds
    return func.floor(func.extract("epoch", column) / seconds)


@router.get("/machines/{machine_id}/readings")
def readings(machine_id: str, hours: float = Query(6, gt=0, le=24 * 90), max_points: int = Query(400, ge=10, le=5000),
             db: Session = Depends(get_db), _: User = Depends(current_user)):
    since = utcnow() - timedelta(hours=hours)
    bucket = max(1, int(hours * 3600 / max_points))
    b = _bucket_expr(SensorReading.ts, bucket).label("b")
    rows = db.execute(
        select(b, func.min(SensorReading.ts), func.avg(SensorReading.vibration_rms), func.max(SensorReading.vibration_rms),
               func.avg(SensorReading.temperature), func.avg(SensorReading.current),
               func.avg(SensorReading.vibration_kurtosis), func.avg(SensorReading.ambient_temperature),
               func.count())
        .where(SensorReading.machine_id == machine_id, SensorReading.ts >= since)
        .group_by(b).order_by(b)
    ).all()
    return {"machine_id": machine_id, "hours": hours, "bucket_seconds": bucket, "points": [
        {"ts": r[1], "vibration_rms": r[2], "vibration_max": r[3], "temperature": r[4], "current": r[5],
         "vibration_kurtosis": r[6], "ambient_temperature": r[7], "samples": r[8]} for r in rows]}


@router.get("/machines/{machine_id}/predictions")
def predictions(machine_id: str, hours: float = Query(6, gt=0, le=24 * 90), max_points: int = Query(300, ge=10, le=5000),
                db: Session = Depends(get_db), _: User = Depends(current_user)):
    since = utcnow() - timedelta(hours=hours)
    bucket = max(1, int(hours * 3600 / max_points))
    b = _bucket_expr(Prediction.ts, bucket).label("b")
    rows = db.execute(
        select(b, func.max(Prediction.ts), func.avg(Prediction.health_index), func.avg(Prediction.failure_probability),
               func.avg(Prediction.rul_hours), func.max(Prediction.fault_type), func.avg(Prediction.anomaly_score))
        .where(Prediction.machine_id == machine_id, Prediction.ts >= since).group_by(b).order_by(b)
    ).all()
    latest = db.scalar(select(Prediction).where(Prediction.machine_id == machine_id).order_by(Prediction.ts.desc()).limit(1))
    return {"machine_id": machine_id, "points": [
        {"ts": r[1], "health_index": r[2], "failure_probability": r[3], "rul_hours": r[4], "fault_type": r[5],
         "anomaly_score": r[6]} for r in rows],
        "latest": {c.name: getattr(latest, c.name) for c in Prediction.__table__.columns} if latest else None}
