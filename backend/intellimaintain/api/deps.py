"""Shared API dependencies: authentication, role checks, access to running services."""
from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from intellimaintain.common.config import get_settings
from intellimaintain.db.database import get_db
from intellimaintain.db.models import User

oauth2 = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)
ROLE_RANK = {"viewer": 0, "engineer": 1, "admin": 2}


def create_token(user: User) -> str:
    s = get_settings()
    exp = datetime.now(timezone.utc) + timedelta(minutes=s.jwt_expire_minutes)
    return jwt.encode({"sub": user.username, "role": user.role, "exp": exp}, s.jwt_secret, algorithm="HS256")


def decode_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, get_settings().jwt_secret, algorithms=["HS256"])
    except JWTError:
        return None


def current_user(token: str | None = Depends(oauth2), db: Session = Depends(get_db)) -> User:
    payload = decode_token(token) if token else None
    if not payload:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    user = db.scalar(select(User).where(User.username == payload["sub"], User.is_active.is_(True)))
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not found")
    return user


def require(role: str):
    def checker(user: User = Depends(current_user)) -> User:
        if ROLE_RANK.get(user.role, -1) < ROLE_RANK[role]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"{role} role required")
        return user

    return checker


def services(request: Request):
    return request.app.state


class LoginLimiter:
    """Simple sliding-window limiter against password guessing on the web login."""

    def __init__(self, limit: int = 8, window_s: int = 300):
        self.limit, self.window = limit, window_s
        self.hits: dict[str, deque] = defaultdict(lambda: deque(maxlen=100))

    def blocked(self, key: str) -> bool:
        now = time.time()
        q = self.hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        return len(q) >= self.limit

    def fail(self, key: str) -> int:
        self.hits[key].append(time.time())
        return len(self.hits[key])

    def reset(self, key: str) -> None:
        self.hits.pop(key, None)


login_limiter = LoginLimiter()
