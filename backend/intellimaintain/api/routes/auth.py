from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session

from intellimaintain.api.deps import create_token, current_user, login_limiter, require
from intellimaintain.common.security import hash_password, verify_password
from intellimaintain.db.database import get_db
from intellimaintain.db.models import SecurityEvent, User, utcnow

router = APIRouter(prefix="/api/auth", tags=["auth"])


def user_dict(u: User) -> dict:
    return {"id": u.id, "username": u.username, "full_name": u.full_name, "email": u.email, "role": u.role}


@router.post("/login")
def login(request: Request, form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "unknown"
    key = f"{ip}|{form.username}"
    if login_limiter.blocked(key):
        raise HTTPException(429, "Too many failed login attempts. Try again in a few minutes.")
    user = db.scalar(select(User).where(User.username == form.username))
    if not user or not user.is_active or not verify_password(form.password, user.password_hash):
        n = login_limiter.fail(key)
        if n == login_limiter.limit:
            db.add(SecurityEvent(ts=utcnow(), source="api", event_type="web_login_brute_force", severity="high",
                                 source_ip=ip, description=f"{n} failed dashboard logins for '{form.username}' from {ip}",
                                 action_taken="login temporarily locked"))
            db.commit()
        raise HTTPException(401, "Incorrect username or password")
    login_limiter.reset(key)
    return {"access_token": create_token(user), "token_type": "bearer", "user": user_dict(user)}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return user_dict(user)


@router.get("/users")
def list_users(db: Session = Depends(get_db), _: User = Depends(require("admin"))):
    return [user_dict(u) for u in db.scalars(select(User).order_by(User.id)).all()]


@router.post("/users")
def create_user(body: dict, db: Session = Depends(get_db), _: User = Depends(require("admin"))):
    if body.get("role") not in ("admin", "engineer", "viewer") or not body.get("username") or len(body.get("password", "")) < 8:
        raise HTTPException(400, "username, role (admin|engineer|viewer) and password (min 8 chars) required")
    if db.scalar(select(User).where(User.username == body["username"])):
        raise HTTPException(409, "username already exists")
    u = User(username=body["username"], role=body["role"], full_name=body.get("full_name", ""),
             email=body.get("email", ""), password_hash=hash_password(body["password"]))
    db.add(u)
    db.commit()
    return user_dict(u)


@router.post("/change-password")
def change_password(body: dict, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not verify_password(body.get("current_password", ""), user.password_hash):
        raise HTTPException(400, "current password is incorrect")
    if len(body.get("new_password", "")) < 8:
        raise HTTPException(400, "new password must have at least 8 characters")
    u = db.get(User, user.id)
    u.password_hash = hash_password(body["new_password"])
    db.commit()
    return {"ok": True}
