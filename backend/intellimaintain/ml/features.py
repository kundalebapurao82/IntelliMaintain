"""Feature engineering shared by training and online inference (no train/serve skew).

A feature vector summarises a sliding window of raw readings from one machine. Features
are normalised by the machine's nameplate data (rated current, ISO class, temperature
limits) so one model generalises across motors, pumps, compressors and fans.
Optional signals (kurtosis, crest factor, ambient temperature) are imputed with healthy
defaults when a sensor node does not provide them.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

import numpy as np

from intellimaintain.ml.physics import ISO_LIMITS

FEATURE_NAMES = [
    "vib_norm_mean",
    "vib_norm_max",
    "vib_cv",
    "vib_trend",
    "kurtosis_mean",
    "crest_mean",
    "peak_ratio_mean",
    "temp_mean",
    "temp_rise",
    "temp_norm",
    "temp_std",
    "temp_trend",
    "current_ratio_mean",
    "current_ratio_max",
    "current_cv",
    "current_trend",
    "rise_per_load",
    "vib_per_load",
]

DEFAULTS = {"vibration_kurtosis": 3.0, "crest_factor": 3.1, "ambient_temperature": 30.0}
SEQUENCE_CHANNELS = ["vib_norm", "temp_norm", "current_ratio", "kurtosis", "crest", "rise"]


@dataclass(frozen=True)
class SpecView:
    """Nameplate data needed for normalisation."""

    rated_current_a: float
    iso_class: str
    temp_warning_c: float
    temp_critical_c: float

    @classmethod
    def from_obj(cls, obj) -> "SpecView":
        return cls(
            rated_current_a=float(obj.rated_current_a),
            iso_class=str(obj.iso_class),
            temp_warning_c=float(obj.temp_warning_c),
            temp_critical_c=float(obj.temp_critical_c),
        )


def _col(window: Sequence[Mapping[str, float]], key: str) -> np.ndarray:
    default = DEFAULTS.get(key)
    vals = [r.get(key) for r in window]
    arr = np.array([default if v is None else v for v in vals], dtype=float)
    return arr


def _trend(x: np.ndarray) -> float:
    n = len(x)
    if n < 6:
        return 0.0
    k = max(2, n // 3)
    denom = abs(float(np.mean(x))) + 1e-6
    return float((np.mean(x[-k:]) - np.mean(x[:k])) / denom)


def normalised_channels(window: Sequence[Mapping[str, float]], spec: SpecView) -> dict[str, np.ndarray]:
    ab, _, _ = ISO_LIMITS.get(spec.iso_class, ISO_LIMITS["II"])
    vib = _col(window, "vibration_rms")
    temp = _col(window, "temperature")
    cur = _col(window, "current")
    amb = _col(window, "ambient_temperature")
    span = max(spec.temp_critical_c - float(np.mean(amb)), 5.0)
    return {
        "vib": vib,
        "vib_norm": vib / ab,
        "temp": temp,
        "temp_norm": (temp - amb) / span,
        "rise": temp - amb,
        "current_ratio": cur / max(spec.rated_current_a, 0.1),
        "kurtosis": _col(window, "vibration_kurtosis"),
        "crest": _col(window, "crest_factor"),
        "peak": _col(window, "vibration_peak") if any(r.get("vibration_peak") is not None for r in window) else vib * 1.41,
        "cur": cur,
    }


def compute_features(window: Sequence[Mapping[str, float]], spec: SpecView) -> np.ndarray:
    if not window:
        raise ValueError("empty window")
    c = normalised_channels(window, spec)
    cur_ratio_mean = float(np.mean(c["current_ratio"]))
    load_est = float(np.clip((cur_ratio_mean - 0.30) / 0.62, 0.2, 1.1))
    load_factor = 0.35 + 0.65 * load_est ** 2
    vib_mean = float(np.mean(c["vib"]))
    feats = [
        float(np.mean(c["vib_norm"])),
        float(np.max(c["vib_norm"])),
        float(np.std(c["vib"]) / (vib_mean + 1e-6)),
        _trend(c["vib"]),
        float(np.mean(c["kurtosis"])),
        float(np.mean(c["crest"])),
        float(np.mean(c["peak"] / np.maximum(c["vib"], 1e-3))),
        float(np.mean(c["temp"])),
        float(np.mean(c["rise"])),
        float(np.mean(c["temp_norm"])),
        float(np.std(c["temp"])),
        _trend(c["temp"]),
        cur_ratio_mean,
        float(np.max(c["current_ratio"])),
        float(np.std(c["cur"]) / (float(np.mean(c["cur"])) + 1e-6)),
        _trend(c["cur"]),
        float(np.mean(c["rise"]) / load_factor),
        float(np.mean(c["vib_norm"]) / (0.85 + 0.3 * load_est)),
    ]
    return np.array(feats, dtype=np.float32)


def sequence_tensor(window: Sequence[Mapping[str, float]], spec: SpecView, length: int) -> np.ndarray:
    """(length, channels) array for the deep-learning model; left-padded with first row."""
    c = normalised_channels(window, spec)
    mat = np.stack([c[ch] for ch in SEQUENCE_CHANNELS], axis=1).astype(np.float32)
    if len(mat) >= length:
        return mat[-length:]
    pad = np.repeat(mat[:1], length - len(mat), axis=0)
    return np.concatenate([pad, mat], axis=0)
