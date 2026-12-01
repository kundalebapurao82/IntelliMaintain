"""Authentication/ACL webhook for Eclipse Mosquitto (mosquitto-go-auth HTTP backend).

Lets a production Mosquitto broker use the IntelliMaintain device registry as its single
source of truth for credentials, blocking and topic ACLs - the same rules the built-in
broker enforces. Enable with BROKER_AUTH_WEBHOOK=true and expose only on the internal
Docker network (see deploy/docker-compose.yml).
"""
from __future__ import annotations

import hmac

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from intellimaintain.api.deps import login_limiter
from intellimaintain.broker.server import Identity, SecureBroker
from intellimaintain.common.security import verify_password
from intellimaintain.db.database import session_scope
from intellimaintain.db.models import Device, SecurityEvent, utcnow

router = APIRouter(prefix="/api/broker-auth", tags=["broker-auth"], include_in_schema=False)
_acl = SecureBroker.__new__(SecureBroker)   # reuse ACL methods without starting a broker


def _enabled(request: Request) -> None:
    if not request.app.state.settings.broker_auth_webhook:
        raise HTTPException(404)


async def _body(request: Request) -> dict:
    try:
        return await request.json()
    except Exception:
        form = await request.form()
        return dict(form)


def _identity(request: Request, username: str) -> Identity | None:
    s = request.app.state.settings
    if username == s.backend_mqtt_user:
        return Identity(username, "backend")
    if username == s.simulator_mqtt_user:
        return Identity(username, "simulator")
    return Identity(username, "device")


@router.post("/user")
async def user(request: Request):
    _enabled(request)
    b = await _body(request)
    username, password = str(b.get("username", "")), str(b.get("password", ""))
    s = request.app.state.settings
    key = f"mqtt|{username}"
    if login_limiter.blocked(key):
        raise HTTPException(403)
    ok = False
    if username == s.backend_mqtt_user:
        ok = hmac.compare_digest(password, s.backend_mqtt_password)
    elif username == s.simulator_mqtt_user:
        ok = hmac.compare_digest(password, s.simulator_mqtt_password)
    else:
        with session_scope() as db:
            dev = db.scalar(select(Device).where(Device.id == username))
            ok = bool(dev and dev.status == "active" and verify_password(password, dev.password_hash))
    if not ok:
        if login_limiter.fail(key) == login_limiter.limit:
            with session_scope() as db:
                db.add(SecurityEvent(ts=utcnow(), source="broker", event_type="brute_force_attack", severity="critical",
                                     device_id=None, description=f"Repeated MQTT login failures for '{username}' (Mosquitto)",
                                     action_taken="account locked"))
        raise HTTPException(403)
    login_limiter.reset(key)
    return {"ok": True}


@router.post("/superuser")
async def superuser(request: Request):
    _enabled(request)
    raise HTTPException(403)


@router.post("/acl")
async def acl(request: Request):
    _enabled(request)
    b = await _body(request)
    ident = _identity(request, str(b.get("username", "")))
    topic, acc = str(b.get("topic", "")), int(b.get("acc", 0))
    allowed = _acl.can_publish(ident, topic) if acc == 2 else _acl.can_subscribe(ident, topic)
    if acc == 3:
        allowed = _acl.can_publish(ident, topic) and _acl.can_subscribe(ident, topic)
    if not allowed:
        raise HTTPException(403)
    return {"ok": True}
