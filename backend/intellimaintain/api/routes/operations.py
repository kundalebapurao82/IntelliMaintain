"""Alerts, security, maintenance / work orders."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from intellimaintain.api.deps import current_user, require
from intellimaintain.db.database import get_db
from intellimaintain.db.models import Alert, Device, MaintenanceLog, SecurityEvent, User, utcnow
from intellimaintain.services.alerts import alert_to_dict

router = APIRouter(prefix="/api", tags=["operations"])


# ============================================================================ alerts
@router.get("/alerts")
def list_alerts(status: str | None = None, severity: str | None = None, category: str | None = None,
                machine_id: str | None = None, limit: int = Query(100, le=500), db: Session = Depends(get_db),
                _: User = Depends(current_user)):
    q = select(Alert)
    if status == "active":
        q = q.where(Alert.status != "resolved")
    elif status:
        q = q.where(Alert.status == status)
    if severity:
        q = q.where(Alert.severity == severity)
    if category:
        q = q.where(Alert.category == category)
    if machine_id:
        q = q.where(Alert.machine_id == machine_id)
    return [alert_to_dict(a) for a in db.scalars(q.order_by(Alert.updated_at.desc()).limit(limit)).all()]


def _alert_or_404(db: Session, alert_id: int) -> Alert:
    a = db.get(Alert, alert_id)
    if not a:
        raise HTTPException(404, "alert not found")
    return a


@router.post("/alerts/{alert_id}/acknowledge")
def acknowledge(alert_id: int, request: Request, db: Session = Depends(get_db), user: User = Depends(require("engineer"))):
    a = _alert_or_404(db, alert_id)
    if a.status == "open":
        a.status, a.acknowledged_by, a.acknowledged_at = "acknowledged", user.username, utcnow()
        db.commit()
    request.app.state.bus.publish("alert_updated", alert_to_dict(a))
    return alert_to_dict(a)


@router.post("/alerts/{alert_id}/resolve")
def resolve(alert_id: int, body: dict, request: Request, db: Session = Depends(get_db),
            user: User = Depends(require("engineer"))):
    a = _alert_or_404(db, alert_id)
    a.status, a.resolved_at, a.updated_at = "resolved", utcnow(), utcnow()
    a.resolution_note = body.get("note") or f"Resolved by {user.username}"
    if not a.acknowledged_by:
        a.acknowledged_by, a.acknowledged_at = user.username, utcnow()
    db.commit()
    request.app.state.bus.publish("alert_updated", alert_to_dict(a))
    request.app.state.agent.knowledge.index_alert(a)
    return alert_to_dict(a)


@router.post("/alerts/{alert_id}/analyze")
def analyze(alert_id: int, request: Request, db: Session = Depends(get_db), _: User = Depends(require("engineer"))):
    a = _alert_or_404(db, alert_id)
    request.app.state.agent._last_report.pop(f"{a.machine_id or a.device_id or 'plant'}:{a.rule}", None)
    request.app.state.agent.request_incident_report(alert_id)
    return {"requested": True}


# ============================================================================ security
@router.get("/security/events")
def security_events(hours: float = Query(24, gt=0, le=24 * 90), severity: str | None = None,
                    event_type: str | None = None, device_id: str | None = None, limit: int = Query(200, le=1000),
                    db: Session = Depends(get_db), _: User = Depends(current_user)):
    q = select(SecurityEvent).where(SecurityEvent.ts >= utcnow() - timedelta(hours=hours))
    if severity:
        q = q.where(SecurityEvent.severity == severity)
    if event_type:
        q = q.where(SecurityEvent.event_type == event_type)
    if device_id:
        q = q.where(SecurityEvent.device_id == device_id)
    return [{"id": e.id, "ts": e.ts, "source": e.source, "event_type": e.event_type, "severity": e.severity,
             "device_id": e.device_id, "client_id": e.client_id, "source_ip": e.source_ip,
             "description": e.description, "action_taken": e.action_taken, "details": e.details}
            for e in db.scalars(q.order_by(SecurityEvent.ts.desc()).limit(limit)).all()]


@router.get("/security/summary")
def security_summary(request: Request, hours: float = Query(24, gt=0, le=24 * 90), db: Session = Depends(get_db),
                     _: User = Depends(current_user)):
    since = utcnow() - timedelta(hours=hours)
    by_type = db.execute(select(SecurityEvent.event_type, SecurityEvent.severity, SecurityEvent.source, func.count())
                         .where(SecurityEvent.ts >= since)
                         .group_by(SecurityEvent.event_type, SecurityEvent.severity, SecurityEvent.source)).all()
    events = db.execute(select(SecurityEvent.ts, SecurityEvent.severity).where(SecurityEvent.ts >= since)).all()
    bucket_min = 5 if hours <= 6 else 15 if hours <= 24 else 60
    timeline: dict[str, dict] = {}
    for ts, sev in events:
        key = ts.replace(minute=(ts.minute // bucket_min) * bucket_min, second=0, microsecond=0).isoformat()
        timeline.setdefault(key, {"ts": key, "low": 0, "medium": 0, "high": 0, "critical": 0})
        timeline[key][sev] = timeline[key].get(sev, 0) + 1
    pipeline = request.app.state.pipeline
    models = pipeline.predictor.metrics().get("ids", {})
    return {
        "hours": hours,
        "by_type": [{"event_type": t, "severity": s, "source": src, "count": c} for t, s, src, c in by_type],
        "timeline": sorted(timeline.values(), key=lambda r: r["ts"]),
        "bucket_minutes": bucket_min,
        "blocked_devices": [{"id": d.id, "machine_id": d.machine_id, "reason": d.blocked_reason}
                            for d in db.scalars(select(Device).where(Device.status == "blocked")).all()],
        "ids_stats": dict(pipeline.ids.stats),
        "ids_ml_loaded": pipeline.ids.model is not None,
        "broker": pipeline.broker_stats,
        "pipeline": dict(pipeline.stats),
        "controls": {
            "tls": pipeline.s.mqtt_use_tls, "plaintext_listener": pipeline.s.broker_allow_plaintext,
            "auto_block": pipeline.s.ids_auto_block, "auto_block_threshold": pipeline.s.ids_auto_block_threshold,
            "max_msgs_per_sec": pipeline.s.ids_max_msgs_per_sec, "max_clock_skew_s": pipeline.s.ids_max_clock_skew_s,
            "signed_devices": db.scalar(select(func.count()).select_from(Device).where(Device.require_signature.is_(True))),
            "devices_total": db.scalar(select(func.count()).select_from(Device)),
        },
        "ml_metrics": {"random_forest": {k: models.get("random_forest", {}).get(k) for k in ("accuracy", "macro_f1")},
                       "isolation_forest": models.get("isolation_forest")} if models else None,
    }


# ============================================================================ maintenance / work orders
def log_dict(l: MaintenanceLog) -> dict:
    return {"id": l.id, "created_at": l.created_at, "machine_id": l.machine_id, "kind": l.kind, "title": l.title,
            "description": l.description, "priority": l.priority, "status": l.status, "author": l.author,
            "parts_used": l.parts_used, "downtime_hours": l.downtime_hours, "alert_id": l.alert_id,
            "fault_type": l.fault_type, "completed_at": l.completed_at}


@router.get("/maintenance")
def list_maintenance(machine_id: str | None = None, status: str | None = None, kind: str | None = None,
                     limit: int = Query(200, le=1000), db: Session = Depends(get_db), _: User = Depends(current_user)):
    q = select(MaintenanceLog)
    if machine_id:
        q = q.where(MaintenanceLog.machine_id == machine_id)
    if status == "active":
        q = q.where(MaintenanceLog.status != "done")
    elif status:
        q = q.where(MaintenanceLog.status == status)
    if kind:
        q = q.where(MaintenanceLog.kind == kind)
    return [log_dict(l) for l in db.scalars(q.order_by(MaintenanceLog.created_at.desc()).limit(limit)).all()]


@router.post("/maintenance")
def create_maintenance(body: dict, request: Request, db: Session = Depends(get_db), user: User = Depends(require("engineer"))):
    if not body.get("machine_id") or not body.get("title"):
        raise HTTPException(400, "machine_id and title are required")
    kind = body.get("kind", "work_order")
    l = MaintenanceLog(machine_id=body["machine_id"], kind=kind, title=body["title"][:160],
                       description=body.get("description", ""), priority=body.get("priority", "medium"),
                       status=body.get("status", "open" if kind == "work_order" else "done"), author=user.username,
                       parts_used=body.get("parts_used", ""), downtime_hours=float(body.get("downtime_hours", 0) or 0),
                       alert_id=body.get("alert_id"), fault_type=body.get("fault_type", ""))
    if l.status == "done":
        l.completed_at = utcnow()
    db.add(l)
    db.commit()
    request.app.state.agent.knowledge.index_maintenance(l)
    request.app.state.bus.publish("work_order_created", log_dict(l))
    return log_dict(l)


@router.put("/maintenance/{log_id}")
def update_maintenance(log_id: int, body: dict, request: Request, db: Session = Depends(get_db),
                       user: User = Depends(require("engineer"))):
    l = db.get(MaintenanceLog, log_id)
    if not l:
        raise HTTPException(404, "record not found")
    for k in ("title", "description", "priority", "status", "parts_used", "downtime_hours", "fault_type"):
        if k in body:
            setattr(l, k, body[k])
    if l.status == "done" and not l.completed_at:
        l.completed_at = utcnow()
    db.commit()
    request.app.state.agent.knowledge.index_maintenance(l)
    # completing a repair on a simulated machine resets its physical condition
    if body.get("status") == "done" and body.get("reset_simulation"):
        request.app.state.pipeline.simulator_control({"action": "repair", "machine_id": l.machine_id})
    return log_dict(l)
