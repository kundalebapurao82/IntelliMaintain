"""In-memory cache of devices and machines (source of truth: the database).

The ingestion pipeline handles many messages per second; it must not hit the database
for every credential/signature lookup. The cache is refreshed periodically and
immediately after API changes (device provisioning, block/unblock).
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from sqlalchemy import select

from intellimaintain.db.database import session_scope
from intellimaintain.db.models import Device, Machine
from intellimaintain.ml.features import SpecView


@dataclass
class DeviceInfo:
    id: str
    machine_id: str | None
    kind: str
    hmac_key: str
    require_signature: bool
    status: str
    calibration: dict = field(default_factory=dict)
    last_seq: int = -1
    last_ts: int = 0


@dataclass
class MachineInfo:
    id: str
    name: str
    machine_type: str
    location: str
    criticality: str
    iso_class: str
    rated_current_a: float
    temp_warning_c: float
    temp_critical_c: float
    spec: SpecView


class Registry:
    def __init__(self, refresh_interval_s: float = 15.0):
        self._lock = threading.RLock()
        self._devices: dict[str, DeviceInfo] = {}
        self._machines: dict[str, MachineInfo] = {}
        self._refreshed = 0.0
        self.refresh_interval_s = refresh_interval_s

    def refresh(self) -> None:
        with session_scope() as db:
            devices = db.scalars(select(Device)).all()
            machines = db.scalars(select(Machine)).all()
            with self._lock:
                old = self._devices
                self._devices = {}
                for d in devices:
                    prev = old.get(d.id)
                    self._devices[d.id] = DeviceInfo(
                        id=d.id, machine_id=d.machine_id, kind=d.kind, hmac_key=d.hmac_key,
                        require_signature=d.require_signature, status=d.status,
                        calibration=d.calibration or {},
                        # keep the live replay-protection counters (DB copy may lag behind)
                        last_seq=max(prev.last_seq, d.last_seq) if prev else d.last_seq,
                        last_ts=max(prev.last_ts, d.last_ts) if prev else d.last_ts,
                    )
                self._machines = {
                    m.id: MachineInfo(
                        id=m.id, name=m.name, machine_type=m.machine_type, location=m.location,
                        criticality=m.criticality, iso_class=m.iso_class, rated_current_a=m.rated_current_a,
                        temp_warning_c=m.temp_warning_c, temp_critical_c=m.temp_critical_c,
                        spec=SpecView.from_obj(m),
                    )
                    for m in machines
                }
                self._refreshed = time.time()

    def _maybe_refresh(self) -> None:
        if time.time() - self._refreshed > self.refresh_interval_s:
            self.refresh()

    def device(self, device_id: str) -> DeviceInfo | None:
        self._maybe_refresh()
        with self._lock:
            return self._devices.get(device_id)

    def machine(self, machine_id: str | None) -> MachineInfo | None:
        if not machine_id:
            return None
        self._maybe_refresh()
        with self._lock:
            return self._machines.get(machine_id)

    def machines(self) -> list[MachineInfo]:
        self._maybe_refresh()
        with self._lock:
            return list(self._machines.values())

    def devices(self) -> list[DeviceInfo]:
        self._maybe_refresh()
        with self._lock:
            return list(self._devices.values())

    def set_status(self, device_id: str, status: str) -> None:
        with self._lock:
            if device_id in self._devices:
                self._devices[device_id].status = status


registry = Registry()
