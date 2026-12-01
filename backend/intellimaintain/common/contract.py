"""The device <-> cloud data contract (v1).

This module is the single source of truth for how an edge device (ESP32, Raspberry Pi,
or the software simulator) talks to IntelliMaintain. The real hardware firmware in
`hardware/` implements exactly this contract, so swapping the simulator for physical
sensors requires no backend changes.

Topics
------
    intellimaintain/v1/<device_id>/telemetry   device -> cloud   sensor readings (QoS 0/1)
    intellimaintain/v1/<device_id>/status      device -> cloud   online/offline (retained, LWT)
    intellimaintain/v1/<device_id>/cmd         cloud  -> device  configuration commands

Telemetry payload (UTF-8 JSON, <= 4 KB)
---------------------------------------
    {
      "device_id": "esp32-node-01",
      "seq": 1842,                     # monotonically increasing message counter
      "ts": 1758012345,                # UNIX epoch seconds (UTC, NTP synced)
      "fw": "1.0.0",
      "readings": {
        "vibration_rms": 2.31,         # mm/s  velocity RMS (10-1000 Hz)      REQUIRED
        "temperature": 54.2,           # degC  motor/bearing housing surface  REQUIRED
        "current": 7.8,                # A     RMS phase current              REQUIRED
        "vibration_peak": 6.1,         # mm/s  optional
        "vibration_kurtosis": 3.2,     # -     optional (impulsiveness, bearing faults)
        "crest_factor": 3.1,           # -     optional
        "ambient_temperature": 30.4,   # degC  optional
        "voltage": 412.0,              # V     optional
        "rpm": 1460                    # rpm   optional
      },
      "sig": "<64 hex chars>"          # optional HMAC-SHA256, MUST be the last key
    }

Signature scheme
----------------
The device serialises the JSON object *without* "sig", computes
HMAC-SHA256(device_hmac_key, those exact bytes), then inserts `,"sig":"<hex>"` before
the final `}`. The verifier strips that suffix from the raw bytes and recomputes the MAC,
so no JSON canonicalisation is needed on the microcontroller.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

TOPIC_ROOT = "intellimaintain/v1"
INTERNAL_ROOT = "intellimaintain/_internal"
SIM_CONTROL_TOPIC = "intellimaintain/_internal/simulator/control"
BROKER_EVENTS_TOPIC = "intellimaintain/_internal/broker/security"
BROKER_CONTROL_TOPIC = "intellimaintain/_internal/broker/control"

REQUIRED_SIGNALS = ("vibration_rms", "temperature", "current")
OPTIONAL_SIGNALS = (
    "vibration_peak",
    "vibration_kurtosis",
    "crest_factor",
    "ambient_temperature",
    "voltage",
    "rpm",
)
ALL_SIGNALS = REQUIRED_SIGNALS + OPTIONAL_SIGNALS

# Physically plausible sensor ranges. Values outside these cannot come from a healthy
# sensor and are treated by the IDS as possible data injection / sensor fault.
SIGNAL_RANGES: dict[str, tuple[float, float]] = {
    "vibration_rms": (0.0, 100.0),
    "temperature": (-40.0, 200.0),
    "current": (0.0, 500.0),
    "vibration_peak": (0.0, 300.0),
    "vibration_kurtosis": (0.0, 60.0),
    "crest_factor": (0.0, 30.0),
    "ambient_temperature": (-40.0, 70.0),
    "voltage": (0.0, 1000.0),
    "rpm": (0.0, 30000.0),
}

SIGNAL_UNITS = {
    "vibration_rms": "mm/s",
    "temperature": "°C",
    "current": "A",
    "vibration_peak": "mm/s",
    "vibration_kurtosis": "",
    "crest_factor": "",
    "ambient_temperature": "°C",
    "voltage": "V",
    "rpm": "rpm",
}

_SIG_SUFFIX = re.compile(rb',\s*"sig"\s*:\s*"([0-9a-fA-F]{64})"\s*\}\s*$')
_DEVICE_ID = re.compile(r"^[A-Za-z0-9_.\-]{3,64}$")


def telemetry_topic(device_id: str) -> str:
    return f"{TOPIC_ROOT}/{device_id}/telemetry"


def status_topic(device_id: str) -> str:
    return f"{TOPIC_ROOT}/{device_id}/status"


def command_topic(device_id: str) -> str:
    return f"{TOPIC_ROOT}/{device_id}/cmd"


def parse_topic(topic: str) -> tuple[str, str] | None:
    """Return (device_id, kind) for a device topic, else None."""
    parts = topic.split("/")
    if len(parts) != 4 or f"{parts[0]}/{parts[1]}" != TOPIC_ROOT:
        return None
    return parts[2], parts[3]


def valid_device_id(device_id: str) -> bool:
    return bool(_DEVICE_ID.match(device_id or ""))


# --------------------------------------------------------------------------- signing
def sign_body(body: bytes, key: str) -> str:
    return hmac.new(key.encode(), body, hashlib.sha256).hexdigest()


def build_telemetry(
    device_id: str,
    seq: int,
    readings: dict[str, float],
    hmac_key: str | None = None,
    ts: int | None = None,
    fw: str = "sim-1.0.0",
) -> bytes:
    """Serialise a telemetry message exactly as the firmware does."""
    obj = {
        "device_id": device_id,
        "seq": seq,
        "ts": int(ts if ts is not None else time.time()),
        "fw": fw,
        "readings": {k: round(float(v), 4) for k, v in readings.items() if v is not None},
    }
    body = json.dumps(obj, separators=(",", ":")).encode()
    if not hmac_key:
        return body
    sig = sign_body(body, hmac_key)
    return body[:-1] + f',"sig":"{sig}"}}'.encode()


def split_signature(raw: bytes) -> tuple[bytes, str | None]:
    """Split raw payload into (signed_body, signature)."""
    m = _SIG_SUFFIX.search(raw)
    if not m:
        return raw, None
    return raw[: m.start()] + b"}", m.group(1).decode().lower()


def verify_signature(raw: bytes, key: str) -> bool | None:
    """True/False when signed, None when no signature present."""
    body, sig = split_signature(raw)
    if sig is None:
        return None
    return hmac.compare_digest(sign_body(body, key), sig)


# --------------------------------------------------------------------------- parsing
class ContractError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass
class Telemetry:
    device_id: str
    seq: int
    ts: int
    fw: str
    readings: dict[str, float]
    signature: str | None
    raw_size: int
    extra: dict[str, Any] = field(default_factory=dict)


def parse_telemetry(raw: bytes) -> Telemetry:
    """Validate a telemetry payload against the v1 schema.

    Raises ContractError with a machine-readable code on violations; the IDS turns these
    into security events.
    """
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContractError("malformed_json", f"payload is not valid JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise ContractError("schema_violation", "payload must be a JSON object")

    device_id = obj.get("device_id")
    if not isinstance(device_id, str) or not valid_device_id(device_id):
        raise ContractError("schema_violation", "missing or invalid device_id")
    seq, ts = obj.get("seq"), obj.get("ts")
    if not isinstance(seq, int) or seq < 0:
        raise ContractError("schema_violation", "seq must be a non-negative integer")
    if not isinstance(ts, (int, float)) or ts <= 0:
        raise ContractError("schema_violation", "ts must be a positive UNIX timestamp")
    readings = obj.get("readings")
    if not isinstance(readings, dict):
        raise ContractError("schema_violation", "readings object missing")

    clean: dict[str, float] = {}
    for name, value in readings.items():
        if name not in ALL_SIGNALS:
            continue  # unknown signals are ignored (forward compatible)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ContractError("schema_violation", f"reading '{name}' must be numeric")
        if value != value:  # NaN
            raise ContractError("schema_violation", f"reading '{name}' is NaN")
        clean[name] = float(value)
    missing = [s for s in REQUIRED_SIGNALS if s not in clean]
    if missing:
        raise ContractError("schema_violation", f"required readings missing: {missing}")

    return Telemetry(
        device_id=device_id,
        seq=seq,
        ts=int(ts),
        fw=str(obj.get("fw", ""))[:32],
        readings=clean,
        signature=obj.get("sig"),
        raw_size=len(raw),
    )


def out_of_range(readings: dict[str, float]) -> list[str]:
    bad = []
    for name, value in readings.items():
        lo, hi = SIGNAL_RANGES.get(name, (float("-inf"), float("inf")))
        if not lo <= value <= hi:
            bad.append(f"{name}={value}")
    return bad
