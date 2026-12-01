"""Relational + time-series schema (SQLAlchemy 2.0).

SQLite is used out of the box. The same models run unchanged on PostgreSQL; on
TimescaleDB `sensor_readings` and `predictions` are converted to hypertables
(see `database.init_db`).
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    full_name: Mapped[str] = mapped_column(String(128), default="")
    email: Mapped[str] = mapped_column(String(128), default="")
    role: Mapped[str] = mapped_column(String(16), default="viewer")  # admin|engineer|viewer
    password_hash: Mapped[str] = mapped_column(String(128))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Machine(Base):
    __tablename__ = "machines"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # e.g. MTR-101
    name: Mapped[str] = mapped_column(String(128))
    machine_type: Mapped[str] = mapped_column(String(32))  # induction_motor|pump|compressor|fan|conveyor
    location: Mapped[str] = mapped_column(String(128), default="")
    criticality: Mapped[str] = mapped_column(String(1), default="B")  # A (critical) .. C
    manufacturer: Mapped[str] = mapped_column(String(64), default="")
    model_number: Mapped[str] = mapped_column(String(64), default="")
    rated_power_kw: Mapped[float] = mapped_column(Float, default=7.5)
    rated_current_a: Mapped[float] = mapped_column(Float, default=14.0)
    rated_rpm: Mapped[float] = mapped_column(Float, default=1450)
    rated_voltage_v: Mapped[float] = mapped_column(Float, default=415)
    iso_class: Mapped[str] = mapped_column(String(3), default="II")  # ISO 10816-1 class I..IV
    temp_warning_c: Mapped[float] = mapped_column(Float, default=75)
    temp_critical_c: Mapped[float] = mapped_column(Float, default=90)
    installed_on: Mapped[str] = mapped_column(String(10), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    devices: Mapped[list["Device"]] = relationship(back_populates="machine")


class Device(Base):
    """An edge node (ESP32 / Raspberry Pi / simulator) bound to one machine."""

    __tablename__ = "devices"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)  # also the MQTT username
    machine_id: Mapped[str | None] = mapped_column(ForeignKey("machines.id"), nullable=True)
    kind: Mapped[str] = mapped_column(String(16), default="esp32")  # esp32|rpi|simulator
    description: Mapped[str] = mapped_column(String(255), default="")
    password_hash: Mapped[str] = mapped_column(String(128))
    hmac_key: Mapped[str] = mapped_column(String(128))
    require_signature: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|blocked|disabled
    blocked_reason: Mapped[str] = mapped_column(String(255), default="")
    connection: Mapped[str] = mapped_column(String(16), default="unknown")  # online|offline|unknown
    last_seen: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_seq: Mapped[int] = mapped_column(Integer, default=-1)
    last_ts: Mapped[int] = mapped_column(Integer, default=0)
    fw_version: Mapped[str] = mapped_column(String(32), default="")
    ip_address: Mapped[str] = mapped_column(String(64), default="")
    rssi: Mapped[int | None] = mapped_column(Integer, nullable=True)
    messages_total: Mapped[int] = mapped_column(Integer, default=0)
    messages_rejected: Mapped[int] = mapped_column(Integer, default=0)
    # per-signal linear calibration {"temperature": {"scale": 1.0, "offset": -1.5}}
    calibration: Mapped[dict] = mapped_column(JSON, default=dict)
    # which sensors are physically attached: ["vibration","temperature","current"]
    sensor_types: Mapped[list] = mapped_column(JSON, default=lambda: ["vibration", "temperature", "current"])
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    machine: Mapped[Machine | None] = relationship(back_populates="devices")


class SensorReading(Base):
    __tablename__ = "sensor_readings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)
    machine_id: Mapped[str] = mapped_column(String(32))
    device_id: Mapped[str] = mapped_column(String(64))
    vibration_rms: Mapped[float] = mapped_column(Float)
    temperature: Mapped[float] = mapped_column(Float)
    current: Mapped[float] = mapped_column(Float)
    vibration_peak: Mapped[float | None] = mapped_column(Float, nullable=True)
    vibration_kurtosis: Mapped[float | None] = mapped_column(Float, nullable=True)
    crest_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    ambient_temperature: Mapped[float | None] = mapped_column(Float, nullable=True)
    voltage: Mapped[float | None] = mapped_column(Float, nullable=True)
    rpm: Mapped[float | None] = mapped_column(Float, nullable=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    source: Mapped[str] = mapped_column(String(8), default="mqtt")  # mqtt|http|seed

    __table_args__ = (Index("ix_readings_machine_ts", "machine_id", "ts"),)


class Prediction(Base):
    __tablename__ = "predictions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime, index=True)
    machine_id: Mapped[str] = mapped_column(String(32))
    health_index: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16))  # healthy|warning|critical
    failure_probability: Mapped[float] = mapped_column(Float)
    risk_level: Mapped[str] = mapped_column(String(16))  # low|medium|high|critical
    rul_hours: Mapped[float] = mapped_column(Float)
    fault_type: Mapped[str] = mapped_column(String(32))
    fault_confidence: Mapped[float] = mapped_column(Float)
    fault_probabilities: Mapped[dict] = mapped_column(JSON, default=dict)
    anomaly_score: Mapped[float] = mapped_column(Float, default=0.0)
    iso_zone: Mapped[str] = mapped_column(String(1), default="A")
    model_version: Mapped[str] = mapped_column(String(64), default="")
    contributing_factors: Mapped[list] = mapped_column(JSON, default=list)

    __table_args__ = (Index("ix_predictions_machine_ts", "machine_id", "ts"),)


class Alert(Base):
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    machine_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    device_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    severity: Mapped[str] = mapped_column(String(16))  # info|warning|critical
    category: Mapped[str] = mapped_column(String(16))  # condition|prediction|security|connectivity
    rule: Mapped[str] = mapped_column(String(48))
    title: Mapped[str] = mapped_column(String(160))
    message: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open|acknowledged|resolved
    acknowledged_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolution_note: Mapped[str] = mapped_column(Text, default="")
    ai_summary: Mapped[str] = mapped_column(Text, default="")
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class SecurityEvent(Base):
    __tablename__ = "security_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    source: Mapped[str] = mapped_column(String(16))  # broker|ids-rules|ids-ml|api
    event_type: Mapped[str] = mapped_column(String(48), index=True)
    severity: Mapped[str] = mapped_column(String(16))  # low|medium|high|critical
    device_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    client_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    description: Mapped[str] = mapped_column(Text)
    action_taken: Mapped[str] = mapped_column(String(64), default="logged")
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class MaintenanceLog(Base):
    """Maintenance history and work orders (also indexed into the RAG knowledge base)."""

    __tablename__ = "maintenance_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    machine_id: Mapped[str] = mapped_column(String(32), index=True)
    kind: Mapped[str] = mapped_column(String(24))  # work_order|inspection|repair|replacement|lubrication|calibration|failure
    title: Mapped[str] = mapped_column(String(160))
    # root-cause fault mode confirmed by the technician; doubles as a supervised label
    # when retraining the models on real plant data
    fault_type: Mapped[str] = mapped_column(String(32), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[str] = mapped_column(String(16), default="medium")  # low|medium|high|urgent
    status: Mapped[str] = mapped_column(String(16), default="done")  # open|in_progress|done
    author: Mapped[str] = mapped_column(String(64), default="")
    parts_used: Mapped[str] = mapped_column(String(255), default="")
    downtime_hours: Mapped[float] = mapped_column(Float, default=0.0)
    alert_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    session_id: Mapped[str] = mapped_column(String(64), index=True)
    username: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(16))  # user|assistant
    content: Mapped[str] = mapped_column(Text)
    tool_calls: Mapped[list] = mapped_column(JSON, default=list)
    provider: Mapped[str] = mapped_column(String(32), default="")
