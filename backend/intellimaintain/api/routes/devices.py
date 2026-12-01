"""Edge device management, provisioning and HTTP ingestion."""
from __future__ import annotations

import base64

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from intellimaintain.api.deps import current_user, require
from intellimaintain.common.contract import TOPIC_ROOT, telemetry_topic, valid_device_id
from intellimaintain.common.security import generate_device_password, generate_hmac_key, hash_password, verify_password
from intellimaintain.db.database import get_db
from intellimaintain.db.models import Device, User

router = APIRouter(prefix="/api", tags=["devices"])


def device_dict(d: Device, pipeline=None) -> dict:
    online = pipeline.device_online.get(d.id) if pipeline else None
    return {"id": d.id, "machine_id": d.machine_id, "kind": d.kind, "description": d.description,
            "require_signature": d.require_signature, "status": d.status, "blocked_reason": d.blocked_reason,
            "connection": "online" if online else ("offline" if online is False else d.connection),
            "last_seen": d.last_seen, "last_seq": d.last_seq, "fw_version": d.fw_version, "ip_address": d.ip_address,
            "rssi": d.rssi, "messages_total": d.messages_total, "messages_rejected": d.messages_rejected,
            "calibration": d.calibration, "sensor_types": d.sensor_types or ["vibration", "temperature", "current"],
            "created_at": d.created_at,
            "topics": {"telemetry": telemetry_topic(d.id), "status": f"{TOPIC_ROOT}/{d.id}/status",
                       "command": f"{TOPIC_ROOT}/{d.id}/cmd"}}


def provisioning_bundle(request: Request, device: Device, password: str, hmac_key: str) -> dict:
    s = request.app.state.settings
    host = request.url.hostname or "YOUR_SERVER_IP"
    ca = s.ca_cert.read_text() if s.ca_cert.exists() else ""
    ca_c = "\n".join(f'"{line}\\n"' for line in ca.strip().splitlines())
    config_h = f"""// IntelliMaintain node configuration - generated for {device.id}
#pragma once
#define WIFI_SSID        "YOUR_WIFI_SSID"
#define WIFI_PASSWORD    "YOUR_WIFI_PASSWORD"
#define MQTT_HOST        "{host}"
#define MQTT_PORT        {s.mqtt_tls_port}
#define DEVICE_ID        "{device.id}"
#define MQTT_PASSWORD    "{password}"
#define HMAC_KEY         "{hmac_key}"
#define PUBLISH_INTERVAL_MS 5000
static const char CA_CERT[] =
{ca_c};
"""
    gateway_env = (f"MQTT_HOST={host}\nMQTT_PORT={s.mqtt_tls_port}\nDEVICE_ID={device.id}\nMQTT_PASSWORD={password}\n"
                   f"HMAC_KEY={hmac_key}\nCA_CERT=./ca.crt\nPUBLISH_INTERVAL_S=5\n")
    return {"device": device_dict(device), "credentials": {"username": device.id, "password": password, "hmac_key": hmac_key},
            "mqtt": {"host": host, "port": s.mqtt_tls_port, "tls": True, "topic": telemetry_topic(device.id)},
            "esp32_config_h": config_h, "raspberry_pi_env": gateway_env, "ca_cert": ca,
            "warning": "Credentials are shown only once. Store them securely."}


@router.get("/devices")
def list_devices(request: Request, db: Session = Depends(get_db), _: User = Depends(current_user)):
    return [device_dict(d, request.app.state.pipeline) for d in db.scalars(select(Device).order_by(Device.id)).all()]


@router.get("/devices/unassigned/live")
def unassigned_live(request: Request, _: User = Depends(current_user)):
    return list(request.app.state.pipeline.unassigned.values())


@router.post("/devices")
def create_device(body: dict, request: Request, db: Session = Depends(get_db), _: User = Depends(require("admin"))):
    device_id = body.get("id", "")
    if not valid_device_id(device_id) or device_id.startswith("svc-"):
        raise HTTPException(400, "device id must be 3-64 chars of letters, digits, '-', '_' or '.'")
    if db.get(Device, device_id):
        raise HTTPException(409, "device already exists")
    password, key = generate_device_password(), generate_hmac_key()
    sensor_types = body.get("sensor_types") or ["vibration", "temperature", "current"]
    d = Device(id=device_id, machine_id=body.get("machine_id") or None, kind=body.get("kind", "esp32"),
               description=body.get("description", ""), password_hash=hash_password(password), hmac_key=key,
               require_signature=bool(body.get("require_signature", True)),
               sensor_types=sensor_types)
    db.add(d)
    db.commit()
    request.app.state.pipeline.registry.refresh()
    return provisioning_bundle(request, d, password, key)


@router.put("/devices/{device_id}")
def update_device(device_id: str, body: dict, request: Request, db: Session = Depends(get_db),
                  _: User = Depends(require("admin"))):
    d = db.get(Device, device_id)
    if not d:
        raise HTTPException(404, "device not found")
    if "machine_id" in body:
        d.machine_id = body["machine_id"] or None
    for k in ("description", "require_signature", "calibration", "kind", "sensor_types"):
        if k in body:
            setattr(d, k, body[k])
    if body.get("status") in ("active", "disabled"):
        d.status = body["status"]
    db.commit()
    request.app.state.pipeline.registry.refresh()
    return device_dict(d, request.app.state.pipeline)


@router.delete("/devices/{device_id}")
def delete_device(device_id: str, request: Request, db: Session = Depends(get_db), _: User = Depends(require("admin"))):
    d = db.get(Device, device_id)
    if not d:
        raise HTTPException(404, "device not found")
    db.delete(d)
    db.commit()
    pipeline = request.app.state.pipeline
    pipeline.publish("intellimaintain/_internal/broker/control", {"action": "disconnect_device", "device_id": device_id})
    pipeline.unassigned.pop(device_id, None)
    pipeline.registry.refresh()
    request.app.state.ingest_auth_cache.pop(device_id, None)
    return {"deleted": device_id}


@router.post("/devices/{device_id}/rotate-credentials")
def rotate(device_id: str, request: Request, db: Session = Depends(get_db), _: User = Depends(require("admin"))):
    d = db.get(Device, device_id)
    if not d:
        raise HTTPException(404, "device not found")
    password, key = generate_device_password(), generate_hmac_key()
    d.password_hash, d.hmac_key = hash_password(password), key
    db.commit()
    request.app.state.ingest_auth_cache.pop(device_id, None)
    pipeline = request.app.state.pipeline
    pipeline.registry.refresh()
    pipeline.publish("intellimaintain/_internal/broker/control", {"action": "disconnect_device", "device_id": device_id})
    if d.kind == "simulator":  # keep the virtual fleet's provisioning sheet in sync
        import json

        path = request.app.state.settings.data_dir / "device_credentials.json"
        creds = json.loads(path.read_text()) if path.exists() else {}
        creds[device_id] = {"password": password, "hmac_key": key, "machine_id": d.machine_id}
        path.write_text(json.dumps(creds, indent=2))
        pipeline.simulator_control({"action": "reload_credentials", "device_id": device_id})
    return provisioning_bundle(request, d, password, key)


@router.post("/devices/{device_id}/block")
def block(device_id: str, request: Request, body: dict | None = None, user: User = Depends(require("admin"))):
    request.app.state.pipeline.block_device(device_id, (body or {}).get("reason") or f"Blocked manually by {user.username}")
    return {"ok": True}


@router.post("/devices/{device_id}/unblock")
def unblock(device_id: str, request: Request, _: User = Depends(require("admin"))):
    request.app.state.pipeline.unblock_device(device_id)
    return {"ok": True}


@router.post("/devices/{device_id}/command")
def command(device_id: str, body: dict, request: Request, _: User = Depends(require("engineer"))):
    if body.get("cmd") not in ("set_interval", "reboot", "identify"):
        raise HTTPException(400, "cmd must be set_interval | reboot | identify")
    ok = request.app.state.pipeline.send_device_command(device_id, body)
    if not ok:
        raise HTTPException(503, "MQTT broker not connected")
    return {"sent": True}


# ============================================================================ HTTP ingestion
@router.post("/ingest", status_code=202, tags=["ingest"])
async def ingest(request: Request):
    """Alternative to MQTT for gateways that can only speak HTTPS.

    Authenticate with HTTP Basic auth (device id / device password) and POST the exact v1
    telemetry JSON. The payload passes through the same IDS and pipeline as MQTT traffic.
    """
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("basic "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "device basic auth required",
                            headers={"WWW-Authenticate": "Basic"})
    try:
        device_id, password = base64.b64decode(auth[6:]).decode().split(":", 1)
    except Exception:
        raise HTTPException(401, "malformed authorization header")
    cache = request.app.state.ingest_auth_cache
    pipeline = request.app.state.pipeline
    dev = pipeline.registry.device(device_id)
    cached = cache.get(device_id)
    if not (dev and cached == password):
        from intellimaintain.db.database import session_scope

        with session_scope() as db:
            row = db.get(Device, device_id)
            ok = bool(row and row.status == "active" and verify_password(password, row.password_hash))
        if not ok:
            raise HTTPException(401, "invalid device credentials")
        cache[device_id] = password
    body = await request.body()
    ip = request.client.host if request.client else None
    if not pipeline.submit(telemetry_topic(device_id), body, "http", source_ip=ip):
        raise HTTPException(503, "ingestion queue full")
    return {"accepted": True}
