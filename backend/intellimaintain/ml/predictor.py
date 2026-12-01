"""Online prediction service: failure risk, RUL, fault type, anomaly score, health index.

Combines trained models with engineering rules (ISO 10816 vibration zones, temperature
and current limits) into an explainable health assessment for each machine.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Sequence

import joblib
import numpy as np

from intellimaintain.common.config import Settings
from intellimaintain.ml.features import FEATURE_NAMES, SpecView, compute_features, sequence_tensor
from intellimaintain.ml.physics import FAULT_LABELS, ISO_LIMITS, iso_zone

log = logging.getLogger("predictor")

ZONE_TEXT = {"A": "good", "B": "acceptable", "C": "unsatisfactory", "D": "unacceptable - damage likely"}


@dataclass
class PredictionResult:
    health_index: float
    status: str
    failure_probability: float
    risk_level: str
    rul_hours: float
    fault_type: str
    fault_confidence: float
    fault_probabilities: dict[str, float]
    anomaly_score: float
    iso_zone: str
    condition_score: float
    contributing_factors: list[str] = field(default_factory=list)
    model_version: str = ""


def _lerp(x: float, x0: float, x1: float, y0: float, y1: float) -> float:
    if x1 == x0:
        return y1
    t = min(max((x - x0) / (x1 - x0), 0.0), 1.0)
    return y0 + t * (y1 - y0)


def risk_level(p: float) -> str:
    return "critical" if p >= 0.75 else "high" if p >= 0.5 else "medium" if p >= 0.25 else "low"


def condition_assessment(window: Sequence[Mapping[str, float]], spec: SpecView) -> dict:
    """Rule-based engineering assessment of the most recent readings."""
    recent = window[-5:]
    vib = float(np.mean([r["vibration_rms"] for r in recent]))
    temp = float(np.mean([r["temperature"] for r in recent]))
    cur_ratio = float(np.mean([r["current"] for r in recent])) / max(spec.rated_current_a, 0.1)
    kurt_vals = [r["vibration_kurtosis"] for r in recent if r.get("vibration_kurtosis") is not None]
    kurt = float(np.mean(kurt_vals)) if kurt_vals else None
    ab, bc, cd = ISO_LIMITS.get(spec.iso_class, ISO_LIMITS["II"])
    zone = iso_zone(vib, spec.iso_class)

    if zone == "A":
        vib_s = 1.0
    elif zone == "B":
        vib_s = _lerp(vib, ab, bc, 1.0, 0.75)
    elif zone == "C":
        vib_s = _lerp(vib, bc, cd, 0.75, 0.35)
    else:
        vib_s = _lerp(vib, cd, cd * 1.6, 0.35, 0.0)
    warn, crit = spec.temp_warning_c, spec.temp_critical_c
    if temp <= warn - 10:
        temp_s = 1.0
    elif temp <= warn:
        temp_s = _lerp(temp, warn - 10, warn, 1.0, 0.8)
    elif temp <= crit:
        temp_s = _lerp(temp, warn, crit, 0.8, 0.3)
    else:
        temp_s = _lerp(temp, crit, crit + 15, 0.3, 0.0)
    if cur_ratio <= 1.0:
        cur_s = 1.0
    elif cur_ratio <= 1.15:
        cur_s = _lerp(cur_ratio, 1.0, 1.15, 1.0, 0.6)
    else:
        cur_s = _lerp(cur_ratio, 1.15, 1.35, 0.6, 0.1)
    scores = [vib_s, temp_s, cur_s]
    if kurt is not None:
        scores.append(1.0 if kurt <= 4.5 else _lerp(kurt, 4.5, 12, 1.0, 0.4))
    condition = 0.5 * min(scores) + 0.5 * float(np.mean(scores))

    factors = []
    if zone != "A":
        factors.append(f"Vibration {vib:.2f} mm/s is in ISO 10816 zone {zone} ({ZONE_TEXT[zone]}; "
                       f"class {spec.iso_class} limits {ab}/{bc}/{cd} mm/s)")
    if kurt is not None and kurt > 4.5:
        factors.append(f"Vibration kurtosis {kurt:.1f} (normal ≈3) indicates impulsive impacts typical of bearing defects")
    if temp > warn:
        factors.append(f"Temperature {temp:.1f} °C exceeds the {'critical' if temp > crit else 'warning'} limit "
                       f"({crit if temp > crit else warn:.0f} °C)")
    elif temp > warn - 10:
        factors.append(f"Temperature {temp:.1f} °C is approaching the warning limit ({warn:.0f} °C)")
    if cur_ratio > 1.0:
        factors.append(f"Current draw at {cur_ratio:.0%} of rated ({spec.rated_current_a:.1f} A) - overload")
    elif cur_ratio > 0.95:
        factors.append(f"Current draw at {cur_ratio:.0%} of rated - near full load")
    return {"zone": zone, "condition": condition, "factors": factors, "vibration": vib,
            "temperature": temp, "current_ratio": cur_ratio, "kurtosis": kurt}


class PredictionService:
    def __init__(self, settings: Settings):
        self.s = settings
        self.bundle = None
        self.dl = None
        self.version = "rules-only"
        self.load()

    def load(self) -> None:
        path = self.s.models_dir / "predictive_model.joblib"
        if path.exists():
            self.bundle = joblib.load(path)
            self.version = self.bundle["version"]
            log.info("predictive models loaded: %s", self.version)
        else:
            log.warning("no trained model at %s - using rule-based assessment only", path)
        if self.s.prediction_backend in ("dl", "ensemble"):
            dl_path = self.s.models_dir / "predictive_dl.pt"
            try:
                from intellimaintain.ml.deep import DeepPredictor

                self.dl = DeepPredictor(dl_path)
                log.info("deep-learning model loaded (%s mode)", self.s.prediction_backend)
            except Exception as exc:
                log.warning("deep-learning model unavailable (%s) - using sklearn", exc)

    @property
    def ready(self) -> bool:
        return self.bundle is not None

    def metrics(self) -> dict:
        out = {}
        for name in ("predictive_metrics.json", "predictive_dl_metrics.json", "ids_metrics.json"):
            p: Path = self.s.models_dir / name
            if p.exists():
                out[name.replace("_metrics.json", "")] = json.loads(p.read_text())
        return out

    def predict(self, window: Sequence[Mapping[str, float]], spec: SpecView) -> PredictionResult:
        cond = condition_assessment(window, spec)
        cap = float(self.s.rul_cap_hours)
        if self.bundle is None:
            fail_p = float(np.clip(1.0 - cond["condition"], 0, 1)) ** 1.5
            rul = cap * cond["condition"] ** 2
            fault_probs = {"normal": 1.0}
            anomaly = 0.0
        else:
            x = compute_features(window, spec)[None, :]
            fail_p = float(self.bundle["failure_model"].predict_proba(x)[0, 1])
            rul = float(np.clip(self.bundle["rul_model"].predict(x)[0], 0, cap))
            fm = self.bundle["fault_model"]
            fault_probs = {str(c): float(p) for c, p in zip(fm.classes_, fm.predict_proba(x)[0])}
            raw = float(-self.bundle["anomaly_model"].score_samples(x)[0])
            cal = self.bundle["anomaly_calibration"]
            anomaly = float(np.clip((raw - cal["p50"]) / max(cal["p995"] - cal["p50"], 1e-6), 0, 3) / 3)
            if self.dl is not None:
                seq = sequence_tensor(window, spec, self.dl.window)
                d = self.dl.predict(x[0], seq)
                w = 1.0 if self.s.prediction_backend == "dl" else 0.5
                fail_p = (1 - w) * fail_p + w * d["failure_probability"]
                rul = (1 - w) * rul + w * d["rul_hours"]
                fault_probs = {k: (1 - w) * fault_probs.get(k, 0) + w * v for k, v in d["fault_probabilities"].items()}

        fault_type = max(fault_probs, key=fault_probs.get)
        fault_conf = fault_probs[fault_type]
        hi = 100.0 * (0.55 * (1.0 - fail_p) + 0.45 * cond["condition"])
        status = "healthy" if hi >= 75 else "warning" if hi >= 50 else "critical"
        if cond["zone"] == "D" or cond["temperature"] > spec.temp_critical_c:
            status = "critical"
        elif status == "healthy" and (cond["zone"] == "C" or cond["temperature"] > spec.temp_warning_c):
            status = "warning"

        factors = list(cond["factors"])
        if fail_p >= 0.25:
            factors.append(f"Model estimates {fail_p:.0%} probability of functional failure within "
                           f"{self.s.failure_horizon_hours // 24} days")
        if fault_type != "normal" and fault_conf >= 0.5:
            factors.append(f"Fault signature matches {FAULT_LABELS.get(fault_type, fault_type).lower()} "
                           f"({fault_conf:.0%} confidence)")
        if rul < 0.3 * cap:
            factors.append(f"Estimated remaining useful life ≈ {rul:.0f} operating hours")
        if anomaly > 0.5:
            factors.append("Operating pattern deviates strongly from learned healthy behaviour")

        return PredictionResult(
            health_index=round(float(np.clip(hi, 0, 100)), 1),
            status=status,
            failure_probability=round(fail_p, 4),
            risk_level=risk_level(fail_p),
            rul_hours=round(rul, 1),
            fault_type=fault_type,
            fault_confidence=round(fault_conf, 4),
            fault_probabilities={k: round(v, 4) for k, v in fault_probs.items()},
            anomaly_score=round(anomaly, 4),
            iso_zone=cond["zone"],
            condition_score=round(cond["condition"], 4),
            contributing_factors=factors,
            model_version=self.version + (f"+dl-{self.s.prediction_backend}" if self.dl else ""),
        )


__all__ = ["PredictionService", "PredictionResult", "condition_assessment", "FEATURE_NAMES"]
