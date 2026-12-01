"""Initialise the database with the demo plant.

* users (admin / engineer / viewer)
* machines + edge devices (credentials written to data/device_credentials.json, which
  plays the role of the provisioning sheet used when flashing real ESP32 nodes)
* maintenance history (also indexed by the RAG agent)
* a few hours of back-filled sensor history and predictions so dashboards are populated

Usage:  python -m intellimaintain.db.seed [--reset] [--no-history]
"""
from __future__ import annotations

import argparse
import json
from collections import deque
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import select

from intellimaintain.common.config import get_settings
from intellimaintain.common.security import generate_device_password, generate_hmac_key, hash_password
from intellimaintain.db.database import engine, init_db, session_scope
from intellimaintain.db.models import (
    Alert,
    Base,
    Device,
    Machine,
    MaintenanceLog,
    Prediction,
    SensorReading,
    User,
    utcnow,
)
from intellimaintain.ml.features import SpecView
from intellimaintain.ml.physics import MachinePhysics, MachineSpec, MachineState
from intellimaintain.ml.predictor import PredictionService
from intellimaintain.simulator.fleet import DEMO_FLEET

USERS = [
    ("admin", "admin123", "admin", "Plant Administrator", "admin@plant.local"),
    ("engineer", "engineer123", "engineer", "Maintenance Engineer", "maintenance@plant.local"),
    ("viewer", "viewer123", "viewer", "Shift Supervisor", "supervisor@plant.local"),
]

MAINTENANCE_HISTORY = [
    ("MTR-101", 120, "lubrication", "Re-greased DE/NDE bearings", "Added 25 g lithium complex grease per bearing. No abnormal noise.", "", 0.5),
    ("MTR-101", 400, "inspection", "Quarterly vibration survey", "Overall velocity 0.9 mm/s (zone B). Bearing temperature 58 °C. Belt tension OK.", "", 0.0),
    ("PMP-201", 60, "repair", "Mechanical seal replaced", "Seal leakage at 2 drops/min. Replaced type 21 seal; checked shaft sleeve wear.", "Mechanical seal 35 mm", 3.0),
    ("PMP-201", 210, "calibration", "Laser shaft alignment", "Pump-motor misalignment corrected from 0.21 mm to 0.03 mm offset.", "", 2.0),
    ("CMP-301", 45, "inspection", "Oil cooler cleaning", "Oil cooler fins partially clogged with cotton fly; cleaned with compressed air. Discharge temp reduced 6 °C.", "", 1.0),
    ("CMP-301", 330, "replacement", "Air/oil separator replaced", "Differential pressure across separator was 1.1 bar. Replaced separator element and oil filter.", "Separator element, oil filter", 4.0),
    ("FAN-401", 365, "replacement", "Fan bearings replaced", "NDE bearing failure (outer race spalling). Replaced both 6310 bearings.", "2x 6310-2RS", 6.0),
    ("FAN-401", 90, "repair", "Impeller cleaned and dynamically balanced", "Cotton fly build-up on blades caused 1x vibration of 4.1 mm/s. Balanced to G6.3.", "Balancing weights", 3.5),
    ("CNV-501", 150, "lubrication", "Gearbox oil top-up", "Topped up ISO VG 220 gear oil. No leakage observed.", "Gear oil 1 L", 0.5),
    ("MTR-102", 540, "repair", "Stator rewinding", "Winding failure (phase-to-phase short). Motor rewound with class F insulation.", "Copper wire, varnish", 48.0),
    ("MTR-102", 30, "inspection", "Insulation resistance test", "IR at 500 V DC: 180 MΩ (phase-earth). Polarisation index 2.1 - acceptable.", "", 0.5),
]
FAULT_OF_LOG = {"Fan bearings replaced": "bearing_wear", "Stator rewinding": "electrical_fault",
                "Impeller cleaned and dynamically balanced": "imbalance_misalignment"}


def write_credentials(creds: dict) -> None:
    s = get_settings()
    path = s.data_dir / "device_credentials.json"
    path.write_text(json.dumps(creds, indent=2))
    print(f"device provisioning sheet written to {path}")


def backfill_history(hours: int, predictor: PredictionService) -> None:
    """Replay the physics model over the last `hours` so charts have history."""
    s = get_settings()
    rng = np.random.default_rng(2026)
    now = utcnow()
    step_min, sim_speed = 1, 40.0  # 1 reading per minute, 40x accelerated wear
    n_steps = hours * 60 // step_min
    with session_scope() as db:
        for entry in DEMO_FLEET:
            m, sc = entry["machine"], entry["scenario"]
            spec = MachineSpec(rated_current_a=m["rated_current_a"], rated_rpm=m["rated_rpm"], iso_class=m["iso_class"],
                               temp_warning_c=m["temp_warning_c"], temp_critical_c=m["temp_critical_c"])
            state = MachineState(rng=np.random.default_rng(rng.integers(1 << 32)))
            state.sim_clock_h = (now - timedelta(hours=hours)).hour
            if sc["fault"] != "normal":
                state.start_fault(sc["fault"], sc["life_hours"], sc["shape"], sc["health"])
                state.age_hours = max(0.0, state.age_hours - n_steps * step_min / 60 * sim_speed)
            phys = MachinePhysics(spec, state)
            view = SpecView.from_obj(type("M", (), m))
            window: deque = deque(maxlen=s.feature_window)
            readings, preds = [], []
            for i in range(n_steps):
                ts = now - timedelta(minutes=(n_steps - i) * step_min)
                r = phys.step(step_min / 60 * sim_speed)
                window.append(r)
                readings.append(SensorReading(ts=ts, machine_id=m["id"], device_id=entry["device"]["id"], seq=0,
                                              source="seed", **r))
                if len(window) >= 10 and i % 5 == 0:
                    p = predictor.predict(list(window), view)
                    preds.append(Prediction(
                        ts=ts, machine_id=m["id"], health_index=p.health_index, status=p.status,
                        failure_probability=p.failure_probability, risk_level=p.risk_level, rul_hours=p.rul_hours,
                        fault_type=p.fault_type, fault_confidence=p.fault_confidence,
                        fault_probabilities=p.fault_probabilities, anomaly_score=p.anomaly_score, iso_zone=p.iso_zone,
                        model_version=p.model_version, contributing_factors=p.contributing_factors))
            db.add_all(readings)
            db.add_all(preds)
            print(f"  {m['id']}: {len(readings)} readings, {len(preds)} predictions back-filled")


def seed(reset: bool = False, history: bool = True) -> None:
    s = get_settings()
    if reset:
        Base.metadata.drop_all(engine)
    init_db()
    creds: dict = {}
    cred_path = s.data_dir / "device_credentials.json"
    if cred_path.exists() and not reset:
        creds = json.loads(cred_path.read_text())

    with session_scope() as db:
        for username, pw, role, name, email in USERS:
            if not db.scalar(select(User).where(User.username == username)):
                db.add(User(username=username, password_hash=hash_password(pw), role=role, full_name=name, email=email))
        for entry in DEMO_FLEET:
            m = entry["machine"]
            if not db.get(Machine, m["id"]):
                db.add(Machine(**m))
            d = entry["device"]
            if not db.get(Device, d["id"]) or d["id"] not in creds:
                password, key = generate_device_password(), generate_hmac_key()
                existing = db.get(Device, d["id"])
                if existing:
                    existing.password_hash, existing.hmac_key = hash_password(password), key
                else:
                    db.add(Device(id=d["id"], machine_id=m["id"], kind="simulator", description=d["description"],
                                  password_hash=hash_password(password), hmac_key=key, require_signature=True))
                creds[d["id"]] = {"password": password, "hmac_key": key, "machine_id": m["id"]}
        if not db.scalar(select(MaintenanceLog).limit(1)):
            now = utcnow()
            for machine_id, days_ago, kind, title, desc, parts, downtime in MAINTENANCE_HISTORY:
                ts = now - timedelta(days=days_ago)
                db.add(MaintenanceLog(machine_id=machine_id, created_at=ts, completed_at=ts + timedelta(hours=downtime),
                                      kind=kind, title=title, description=desc, parts_used=parts,
                                      downtime_hours=downtime, author="engineer", status="done",
                                      fault_type=FAULT_OF_LOG.get(title, ""), priority="medium"))
            db.add(Alert(machine_id="FAN-401", created_at=now - timedelta(days=91), updated_at=now - timedelta(days=90),
                         severity="warning", category="condition", rule="vibration_zone", status="resolved",
                         title="FAN-401 vibration in ISO zone C",
                         message="Vibration 4.1 mm/s exceeded the zone C limit (1.8 mm/s, class I).",
                         resolved_at=now - timedelta(days=90), acknowledged_by="engineer",
                         resolution_note="Impeller cleaned and balanced - see maintenance log."))
    write_credentials(creds)

    if history:
        with session_scope() as db:
            has_history = db.scalar(select(SensorReading.id).limit(1))
        if not has_history:
            print(f"back-filling {s.sim_seed_history_hours} h of sensor history ...")
            backfill_history(s.sim_seed_history_hours, PredictionService(s))
    print("database ready:", s.resolved_database_url)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="drop all tables first")
    ap.add_argument("--no-history", action="store_true")
    args = ap.parse_args()
    seed(reset=args.reset, history=not args.no_history)


if __name__ == "__main__":
    main()
