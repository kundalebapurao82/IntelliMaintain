"""Password hashing and credential generation shared by the API and the broker."""
from __future__ import annotations

import secrets

import bcrypt


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt(rounds=10)).decode()


def verify_password(password: str, hashed: str | None) -> bool:
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(password.encode()[:72], hashed.encode())
    except ValueError:
        return False


def generate_device_password() -> str:
    return secrets.token_urlsafe(18)


def generate_hmac_key() -> str:
    return secrets.token_hex(32)
