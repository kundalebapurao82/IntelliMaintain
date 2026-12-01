"""Engine / session management."""
from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from datetime import date, datetime
from typing import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from intellimaintain.common.config import get_settings
from intellimaintain.db.models import Base

log = logging.getLogger("db")
_settings = get_settings()
_url = _settings.resolved_database_url
_is_sqlite = _url.startswith("sqlite")

def _json_default(o):
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    if hasattr(o, "item"):  # numpy scalars
        return o.item()
    return str(o)


engine = create_engine(
    _url,
    future=True,
    json_serializer=lambda obj: json.dumps(obj, default=_json_default),
    pool_pre_ping=True,
    connect_args={"check_same_thread": False, "timeout": 30} if _is_sqlite else {},
)

if _is_sqlite:

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):  # pragma: no cover - driver hook
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")      # concurrent readers + one writer
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


@contextmanager
def session_scope() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def init_db() -> None:
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        try:
            if engine.dialect.name == "sqlite":
                cols = [row[1] for row in conn.execute(text("PRAGMA table_info(devices)")).fetchall()]
                if cols and "sensor_types" not in cols:
                    conn.execute(text("ALTER TABLE devices ADD COLUMN sensor_types JSON"))
            elif engine.dialect.name == "postgresql":
                conn.execute(text("ALTER TABLE devices ADD COLUMN IF NOT EXISTS sensor_types JSON DEFAULT '[\"vibration\", \"temperature\", \"current\"]'::json"))
        except Exception as exc:
            log.warning("devices.sensor_types migration: %s", exc)
    if engine.dialect.name == "postgresql":
        with engine.begin() as conn:
            has_timescale = conn.execute(
                text("SELECT 1 FROM pg_extension WHERE extname='timescaledb'")
            ).first()
        if has_timescale:
            for table in ("sensor_readings", "predictions"):
                try:
                    with engine.begin() as conn:
                        # hypertables need the time column inside every unique index
                        conn.execute(text(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS {table}_pkey"))
                        conn.execute(
                            text(
                                f"SELECT create_hypertable('{table}', 'ts', if_not_exists => TRUE, "
                                "migrate_data => TRUE)"
                            )
                        )
                except Exception as exc:  # pragma: no cover - depends on server setup
                    log.warning("hypertable for %s not created: %s", table, exc)
            log.info("TimescaleDB hypertables ensured")
