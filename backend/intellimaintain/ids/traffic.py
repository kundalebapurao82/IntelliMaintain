"""MQTT traffic features and ML models for the anomaly-based IDS.

Following the MQTT-IDS literature (Khan et al. 2021; Al Hanif & Ilyas 2024), a small,
well-chosen feature set is computed over a sliding window of each device's messages:

    msg_rate, rate_ratio, iat_cv, payload_mean_kb, payload_cv, invalid_ratio,
    sig_fail_ratio, seq_anomaly_ratio, seq_gap_mean, skew_log, value_z_max, value_jump_max

Two models are trained on synthetic labelled traffic:
  * IsolationForest  - unsupervised, fitted on normal traffic only (zero-day anomalies)
  * RandomForest     - supervised attack classifier: normal | flooding | replay |
                       injection | spoofing | fuzzing

Usage:  python -m intellimaintain.ids.traffic
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import accuracy_score, classification_report, confusion_matrix, f1_score
from sklearn.model_selection import train_test_split

TRAFFIC_FEATURES = [
    "msg_rate",
    "rate_ratio",
    "iat_cv",
    "payload_mean_kb",
    "payload_cv",
    "invalid_ratio",
    "sig_fail_ratio",
    "seq_anomaly_ratio",
    "seq_gap_mean",
    "skew_log",
    "value_z_max",
    "value_jump_max",
]
ATTACK_CLASSES = ["normal", "flooding", "replay", "injection", "spoofing", "fuzzing"]
ATTACK_SEVERITY = {"flooding": "high", "replay": "high", "injection": "high", "spoofing": "critical", "fuzzing": "medium"}
ATTACK_DESCRIPTIONS = {
    "flooding": "Message flooding / denial-of-service pattern",
    "replay": "Replay of previously captured messages",
    "injection": "False data injection (implausible sensor values)",
    "spoofing": "Device spoofing / message tampering (signature failures)",
    "fuzzing": "Protocol fuzzing / malformed payload stream",
}


@dataclass
class TrafficRecord:
    t: float                 # arrival time (s)
    size: int                # payload bytes
    schema_ok: bool
    sig_state: int           # 1 valid, 0 invalid, -1 absent
    seq_delta: int           # seq - previous seq (1 == normal)
    skew_s: float            # |now - ts|
    z_max: float             # max |z| of readings vs device baseline
    jump_rel: float          # max relative change vs previous reading


def traffic_features(records: Sequence[TrafficRecord], window_s: float, baseline_interval_s: float) -> np.ndarray:
    n = len(records)
    t = np.array([r.t for r in records])
    iat = np.diff(np.sort(t)) if n > 1 else np.array([window_s])
    sizes = np.array([r.size for r in records], dtype=float)
    ok = np.array([r.schema_ok for r in records])
    seq_d = np.array([r.seq_delta for r in records if r.schema_ok] or [1])
    rate = n / window_s
    return np.array(
        [
            rate,
            rate * max(baseline_interval_s, 0.05),
            float(np.std(iat) / (np.mean(iat) + 1e-6)),
            float(np.mean(sizes) / 1000.0),
            float(np.std(sizes) / (np.mean(sizes) + 1e-6)),
            float(1.0 - np.mean(ok)),
            float(np.mean([r.sig_state == 0 for r in records])),
            float(np.mean(seq_d <= 0)),
            float(min(50.0, np.mean(np.maximum(seq_d - 1, 0)))),
            float(math.log1p(np.mean([abs(r.skew_s) for r in records]))),
            float(min(50.0, max(r.z_max for r in records))),
            float(min(50.0, max(r.jump_rel for r in records))),
        ],
        dtype=np.float32,
    )


# ============================================================================ synthesis
def _window(kind: str, rng: np.random.Generator, window_s: float = 30.0):
    interval = float(rng.uniform(1.0, 10.0))
    baseline = interval * float(rng.uniform(0.9, 1.1))
    size0 = float(rng.uniform(220, 420))
    records: list[TrafficRecord] = []

    def arrivals(rate_hz: float, poisson: bool):
        if poisson:
            n = rng.poisson(rate_hz * window_s)
            return np.sort(rng.uniform(0, window_s, max(n, 2)))
        start = rng.uniform(0, 1 / rate_hz)
        ts = np.arange(start, window_s, 1 / rate_hz)
        return ts + rng.normal(0, 0.03 / rate_hz, len(ts))

    if kind == "normal":
        degrading = rng.random() < 0.35     # genuine machine fault: values drift, cadence normal
        drift = float(rng.uniform(0, 45)) if rng.random() < 0.15 else 0.0   # poor NTP sync
        ts = list(arrivals(1 / interval, poisson=False))
        if rng.random() < 0.12:             # reconnect: QoS1 backlog delivered in a burst
            burst_at = float(rng.uniform(0, window_s))
            ts += list(burst_at + np.sort(rng.uniform(0, 1.5, int(rng.integers(3, 12)))))
        for t in sorted(ts):
            records.append(TrafficRecord(
                t=float(t), size=int(size0 + rng.normal(0, 4)),
                schema_ok=rng.random() > 0.002, sig_state=1 if rng.random() > 0.001 else 0,
                seq_delta=int(rng.choice([1, 2, 3], p=[0.96, 0.03, 0.01])), skew_s=drift + abs(rng.normal(0, 1.5)),
                z_max=abs(rng.normal(0, 1.2)) + (rng.uniform(1, 9) if degrading else 0.0),
                jump_rel=abs(rng.normal(0, 0.05)) + (rng.uniform(0, 0.6) if degrading else 0.0)))
    elif kind == "flooding":
        mult = float(np.exp(rng.uniform(math.log(1.8), math.log(120))))   # includes low-rate floods
        valid_device = rng.random() < 0.6
        for t in arrivals(mult / interval, poisson=True):
            records.append(TrafficRecord(
                t=float(t), size=int(size0 + rng.normal(0, 4)), schema_ok=True,
                sig_state=1 if valid_device else int(rng.choice([0, -1])),
                seq_delta=1 if rng.random() < 0.7 else int(rng.choice([0, -3])),
                skew_s=abs(rng.normal(0, 2)), z_max=abs(rng.normal(0, 1.5)), jump_rel=abs(rng.normal(0, 0.1))))
    elif kind == "replay":
        old = rng.random() < 0.6
        for t in arrivals(float(rng.uniform(1, 3)) / interval, poisson=rng.random() < 0.5):
            records.append(TrafficRecord(
                t=float(t), size=int(size0), schema_ok=True, sig_state=1,
                seq_delta=int(rng.choice([0, -1, -5, -40, 1], p=[0.2, 0.15, 0.1, 0.1, 0.45])),
                skew_s=float(rng.uniform(60, 20000)) if old else abs(rng.normal(0, 3)),
                z_max=abs(rng.normal(0, 2)), jump_rel=float(rng.uniform(0, 0.6))))
    elif kind == "injection":
        signed = rng.random() < 0.4          # stolen key vs forged unsigned data
        for t in arrivals(1 / interval * float(rng.uniform(0.8, 2.0)), poisson=False):
            records.append(TrafficRecord(
                t=float(t), size=int(size0 + rng.normal(0, 15)), schema_ok=True,
                sig_state=1 if signed else int(rng.choice([0, -1])),
                seq_delta=1, skew_s=abs(rng.normal(0, 2)),
                z_max=float(rng.uniform(4, 50)), jump_rel=float(rng.uniform(0.5, 30.0))))
    elif kind == "spoofing":
        fail = float(rng.uniform(0.1, 1.0))
        for t in arrivals(1 / interval * float(rng.uniform(0.8, 3.0)), poisson=rng.random() < 0.5):
            records.append(TrafficRecord(
                t=float(t), size=int(size0 * rng.uniform(0.7, 1.3)), schema_ok=True,
                sig_state=0 if rng.random() < fail else 1,
                seq_delta=int(rng.choice([1, 1, 0, 7, -2])), skew_s=abs(rng.normal(0, 30)),
                z_max=float(rng.uniform(0, 12)), jump_rel=float(rng.uniform(0, 3))))
    elif kind == "fuzzing":
        bad = float(rng.uniform(0.1, 1.0))
        for t in arrivals(1 / interval * float(rng.uniform(1, 15)), poisson=True):
            is_bad = rng.random() < bad
            records.append(TrafficRecord(
                t=float(t), size=int(rng.uniform(5, 4000)) if is_bad else int(size0),
                schema_ok=not is_bad, sig_state=-1 if is_bad else 1, seq_delta=1,
                skew_s=abs(rng.normal(0, 2)), z_max=abs(rng.normal(0, 2)), jump_rel=abs(rng.normal(0, 0.2))))
    if len(records) < 3:
        return None
    return traffic_features(records, window_s, baseline)


def generate_traffic_dataset(per_class: int = 2500, seed: int = 7):
    rng = np.random.default_rng(seed)
    X, y = [], []
    weights = {"normal": 2.0}
    for cls in ATTACK_CLASSES:
        target = int(per_class * weights.get(cls, 1.0))
        while sum(1 for v in y if v == cls) < target:
            f = _window(cls, rng)
            if f is not None:
                X.append(f)
                y.append(cls)
    return np.stack(X), np.array(y)


def train_ids_models(out_dir: Path, per_class: int = 2500, log=print) -> dict:
    log("Training IDS models on synthetic MQTT traffic ...")
    X, y = generate_traffic_dataset(per_class)
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.25, stratify=y, random_state=7)
    clf = RandomForestClassifier(n_estimators=300, min_samples_leaf=2, n_jobs=-1, random_state=7,
                                 class_weight="balanced")
    clf.fit(Xtr, ytr)
    pred = clf.predict(Xte)
    iso = IsolationForest(n_estimators=300, contamination=0.01, random_state=7)
    iso.fit(Xtr[ytr == "normal"])
    iso_flag = iso.predict(Xte) == -1
    is_attack = yte != "normal"
    metrics = {
        "samples": int(len(X)),
        "classes": ATTACK_CLASSES,
        "random_forest": {
            "accuracy": round(float(accuracy_score(yte, pred)), 4),
            "macro_f1": round(float(f1_score(yte, pred, average="macro")), 4),
            "report": classification_report(yte, pred, output_dict=True, zero_division=0),
            "confusion_matrix": confusion_matrix(yte, pred, labels=ATTACK_CLASSES).tolist(),
        },
        "isolation_forest": {
            "detection_rate": round(float(np.mean(iso_flag[is_attack])), 4),
            "false_positive_rate": round(float(np.mean(iso_flag[~is_attack])), 4),
        },
        "feature_importance": {n: round(float(v), 4) for n, v in
                               sorted(zip(TRAFFIC_FEATURES, clf.feature_importances_), key=lambda t: -t[1])},
        "trained_at": datetime.now(timezone.utc).isoformat(),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump({"classifier": clf, "isolation_forest": iso, "features": TRAFFIC_FEATURES,
                 "classes": ATTACK_CLASSES, "trained_at": metrics["trained_at"]},
                out_dir / "ids_model.joblib", compress=3)
    (out_dir / "ids_metrics.json").write_text(json.dumps(metrics, indent=2))
    log(f"  RandomForest accuracy={metrics['random_forest']['accuracy']} "
        f"macro-F1={metrics['random_forest']['macro_f1']}")
    log(f"  IsolationForest detection={metrics['isolation_forest']['detection_rate']} "
        f"FPR={metrics['isolation_forest']['false_positive_rate']}")
    return metrics


if __name__ == "__main__":
    from intellimaintain.common.config import get_settings

    train_ids_models(get_settings().models_dir)
