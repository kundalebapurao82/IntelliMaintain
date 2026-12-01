"""Synthetic run-to-failure dataset generation.

Each sample is a *window* of consecutive readings captured at some point of a machine's
life, exactly like the online inference window. Domain randomisation (machine size, ISO
class, time-to-failure, wear shape, load, ambient, sampling interval) makes the models
robust when real sensors replace the simulator.

Labels per window
  * rul_hours          remaining useful life (capped)
  * failure_soon       1 if RUL <= failure horizon (default 168 h = 7 days)
  * fault_type         active fault mode once it is observable, else "normal"
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from intellimaintain.ml.features import FEATURE_NAMES, SEQUENCE_CHANNELS, SpecView, compute_features, sequence_tensor
from intellimaintain.ml.physics import FAULT_TYPES, MachinePhysics, MachineState, random_spec

OBSERVABLE_DEGRADATION = 0.2


@dataclass
class DatasetConfig:
    trajectories: int = 700
    snapshots_per_trajectory: int = 36
    window: int = 30
    horizon_hours: float = 168.0
    rul_cap_hours: float = 1000.0
    seed: int = 42


def generate(cfg: DatasetConfig, progress: bool = True):
    """Return (features DataFrame, sequences array [N, window, C])."""
    rng = np.random.default_rng(cfg.seed)
    rows, seqs = [], []
    fault_probs = [0.2, 0.2, 0.2, 0.2, 0.2]
    for traj in range(cfg.trajectories):
        spec = random_spec(rng)
        view = SpecView(spec.rated_current_a, spec.iso_class, spec.temp_warning_c, spec.temp_critical_c)
        fault = str(rng.choice(FAULT_TYPES, p=fault_probs))
        life = float(np.clip(rng.lognormal(math.log(900), 0.55), 150, 3500))
        shape = float(rng.uniform(1.6, 2.8))
        for _ in range(cfg.snapshots_per_trajectory):
            # sampling interval between 2 s and 20 min: covers real hardware (5-10 s)
            # and the time-accelerated simulator
            dt_h = float(np.exp(rng.uniform(math.log(2 / 3600), math.log(20 / 60))))
            state = MachineState(rng=np.random.default_rng(rng.integers(1 << 32)))
            state.sim_clock_h = float(rng.uniform(0, 24))
            state.load = float(rng.uniform(0.45, 1.0))
            if fault == "normal":
                state.fault = "normal"
            else:
                state.fault, state.life_hours, state.shape = fault, life, shape
                if rng.random() < 0.5:
                    target_age = rng.uniform(0, life)
                else:  # uniform in health -> more samples in the informative late stage
                    target_age = life * rng.uniform(0, 1) ** (1 / shape)
                target_age = float(np.clip(target_age, 0, life * 0.999))
                state.age_hours = max(0.0, target_age - (cfg.window + 6) * dt_h)
            phys = MachinePhysics(spec, state)
            for _ in range(6):
                phys.step(dt_h)
            window = [phys.step(dt_h) for _ in range(cfg.window)]

            rul = state.rul_hours(cfg.rul_cap_hours)
            observable = state.fault != "normal" and state.degradation >= OBSERVABLE_DEGRADATION
            row = dict(zip(FEATURE_NAMES, compute_features(window, view).tolist()))
            row.update(
                trajectory=traj,
                fault_mode=state.fault,
                fault_type=state.fault if observable else "normal",
                health=state.health,
                rul_hours=rul,
                failure_soon=int(state.fault != "normal" and rul <= cfg.horizon_hours),
                iso_class=spec.iso_class,
                dt_seconds=dt_h * 3600,
            )
            rows.append(row)
            seqs.append(sequence_tensor(window, view, cfg.window))
        if progress and (traj + 1) % 100 == 0:
            print(f"  generated {traj + 1}/{cfg.trajectories} trajectories")
    df = pd.DataFrame(rows)
    return df, np.stack(seqs).astype(np.float32)


__all__ = ["DatasetConfig", "generate", "FEATURE_NAMES", "SEQUENCE_CHANNELS"]
