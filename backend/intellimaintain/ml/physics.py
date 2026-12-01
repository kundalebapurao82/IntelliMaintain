"""Physics-informed degradation model of a motor-driven rotating machine.

The same model powers
  * the live device simulator (virtual ESP32 nodes), and
  * the synthetic run-to-failure dataset used to train the ML models,
so the software can be built and validated before the physical sensors are attached.

Model summary
-------------
A hidden health state h in [0, 1] decays as h(t) = 1 - (t / T)^p for an active fault
mode (T = time-to-failure in hours, p > 1 = accelerating wear). Degradation d = 1 - h is
mapped through a convex signature curve and added on top of load/ambient dependent
baseline behaviour:

    fault mode               vibration        kurtosis/crest     temperature      current
    bearing_wear             strong rise      strong rise        late rise        slight rise
    imbalance_misalignment   strong rise      falls (sinusoid)   slight           slight
    overheating              late, mild       normal             strong rise      slight
    electrical_fault         mild (2x line)   normal             moderate rise    strong + unstable

Vibration severity limits follow ISO 10816-1 velocity RMS zones.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

FAULT_TYPES = ["normal", "bearing_wear", "imbalance_misalignment", "overheating", "electrical_fault"]

FAULT_LABELS = {
    "normal": "Normal operation",
    "bearing_wear": "Bearing wear",
    "imbalance_misalignment": "Imbalance / misalignment",
    "overheating": "Overheating / cooling failure",
    "electrical_fault": "Electrical fault",
}

# ISO 10816-1 zone boundaries (velocity RMS, mm/s): A/B, B/C, C/D
ISO_LIMITS = {
    "I": (0.71, 1.8, 4.5),
    "II": (1.12, 2.8, 7.1),
    "III": (1.8, 4.5, 11.2),
    "IV": (2.8, 7.1, 18.0),
}
HEALTHY_VIBRATION = {"I": 0.42, "II": 0.70, "III": 1.10, "IV": 1.70}


def iso_zone(vibration_rms: float, iso_class: str = "II") -> str:
    ab, bc, cd = ISO_LIMITS.get(iso_class, ISO_LIMITS["II"])
    if vibration_rms < ab:
        return "A"
    if vibration_rms < bc:
        return "B"
    if vibration_rms < cd:
        return "C"
    return "D"


def _signature(d: float, k: float = 2.6) -> float:
    """Convex 0..1 mapping of degradation to observable signature strength."""
    d = min(max(d, 0.0), 1.2)
    return (math.exp(k * d) - 1.0) / (math.exp(k) - 1.0)


@dataclass
class MachineSpec:
    rated_current_a: float = 14.0
    rated_rpm: float = 1450.0
    rated_voltage_v: float = 415.0
    iso_class: str = "II"
    temp_warning_c: float = 75.0
    temp_critical_c: float = 90.0
    base_vibration: float | None = None
    temp_rise_c: float = 32.0          # surface temperature rise over ambient at full load

    def __post_init__(self) -> None:
        if self.base_vibration is None:
            self.base_vibration = HEALTHY_VIBRATION.get(self.iso_class, 0.7)


@dataclass
class MachineState:
    fault: str = "normal"
    life_hours: float = 1000.0         # T: onset -> functional failure
    age_hours: float = 0.0             # time since fault onset
    shape: float = 2.0                 # p
    load: float = 0.75                 # 0..1 of rated load
    temperature: float | None = None   # thermal state (first order lag)
    sim_clock_h: float = 0.0           # simulated hours, drives daily cycles
    rng: np.random.Generator = field(default_factory=np.random.default_rng)

    # ------------------------------------------------------------------ health / RUL
    @property
    def health(self) -> float:
        if self.fault == "normal":
            return 1.0
        return max(0.0, 1.0 - (self.age_hours / self.life_hours) ** self.shape)

    @property
    def degradation(self) -> float:
        return 1.0 - self.health

    @property
    def failed(self) -> bool:
        return self.fault != "normal" and self.age_hours >= self.life_hours

    def rul_hours(self, cap: float = 1000.0) -> float:
        if self.fault == "normal":
            return cap
        return float(min(cap, max(0.0, self.life_hours - self.age_hours)))

    def set_health(self, health: float) -> None:
        """Position the fault so that current health equals `health`."""
        health = min(max(health, 0.0), 1.0)
        self.age_hours = self.life_hours * (1.0 - health) ** (1.0 / self.shape)

    def start_fault(self, fault: str, life_hours: float, shape: float | None = None,
                    health: float = 1.0) -> None:
        self.fault = fault
        self.life_hours = max(life_hours, 1.0)
        self.shape = shape if shape is not None else float(self.rng.uniform(1.6, 2.8))
        self.set_health(health)

    def repair(self) -> None:
        self.fault, self.age_hours = "normal", 0.0


class MachinePhysics:
    """Generates sensor readings for a machine spec + evolving state."""

    THERMAL_TAU_H = 0.35  # thermal time constant (hours)

    def __init__(self, spec: MachineSpec, state: MachineState | None = None):
        self.spec = spec
        self.state = state or MachineState()

    # ------------------------------------------------------------------ environment
    def _ambient(self) -> float:
        hour = self.state.sim_clock_h % 24
        return 29.0 + 5.0 * math.sin((hour - 9.0) / 24.0 * 2 * math.pi) + self.state.rng.normal(0, 0.3)

    def _update_load(self, dt_h: float) -> None:
        s, rng = self.state, self.state.rng
        hour = s.sim_clock_h % 24
        shift_target = 0.82 if 7 <= hour < 23 else 0.55          # two production shifts
        s.load += (shift_target - s.load) * min(1.0, dt_h / 1.5) + rng.normal(0, 0.03 * math.sqrt(max(dt_h, 1e-3)) + 0.004)
        s.load = float(min(max(s.load, 0.3), 1.05))

    # ------------------------------------------------------------------ step
    def step(self, dt_hours: float) -> dict[str, float]:
        """Advance the simulation by dt_hours and return one set of readings."""
        s, spec, rng = self.state, self.spec, self.state.rng
        s.sim_clock_h += dt_hours
        if s.fault != "normal":
            s.age_hours = min(s.age_hours + dt_hours, s.life_hours * 1.08)
        self._update_load(dt_hours)

        d = s.degradation
        sig = _signature(d)
        ab, bc, cd = ISO_LIMITS.get(spec.iso_class, ISO_LIMITS["II"])
        L = s.load
        ambient = self._ambient()

        # ---------------- vibration (mm/s RMS)
        vib = spec.base_vibration * (0.85 + 0.3 * L)
        kurt, crest = 3.0, 3.1
        cur_factor, cur_jitter, heat = 0.0, 0.0, 0.0
        if s.fault == "bearing_wear":
            vib += sig * 1.25 * cd
            kurt += 11.0 * sig ** 0.9
            crest += 3.8 * sig ** 0.9
            heat += 16.0 * sig ** 1.4
            cur_factor += 0.07 * sig
        elif s.fault == "imbalance_misalignment":
            vib += sig * 1.35 * cd
            kurt -= 0.9 * sig
            crest -= 1.3 * sig
            heat += 7.0 * sig
            cur_factor += 0.05 * sig
        elif s.fault == "overheating":
            steady = ambient + spec.temp_rise_c * (0.35 + 0.65 * L * L)
            heat += max(6.0, spec.temp_critical_c + 14.0 - steady) * sig
            vib += 0.30 * cd * sig ** 2.2
            cur_factor += 0.05 * sig
        elif s.fault == "electrical_fault":
            vib += 0.28 * cd * sig
            heat += 24.0 * sig ** 1.1
            cur_factor += 0.30 * sig
            cur_jitter = 0.05 * sig

        vib *= float(rng.lognormal(0.0, 0.055))
        vib = max(0.05, vib + rng.normal(0, 0.02))
        kurt = max(1.4, kurt + rng.normal(0, 0.18 + 0.05 * kurt / 3))
        crest = max(1.35, crest + rng.normal(0, 0.12))
        peak = vib * (1.41 + 0.09 * (kurt - 3.0) + rng.normal(0, 0.05))

        # ---------------- temperature (first-order thermal lag)
        target = ambient + spec.temp_rise_c * (0.35 + 0.65 * L * L) + heat
        if s.temperature is None:
            s.temperature = target
        else:
            alpha = 1.0 - math.exp(-dt_hours / self.THERMAL_TAU_H)
            s.temperature += (target - s.temperature) * alpha
        temp = s.temperature + rng.normal(0, 0.35)

        # ---------------- current (A RMS)
        current = spec.rated_current_a * (0.30 + 0.62 * L) * (1.0 + cur_factor)
        current *= 1.0 + rng.normal(0, 0.012 + cur_jitter)

        voltage = spec.rated_voltage_v * (1.0 + rng.normal(0, 0.008) - 0.02 * sig * (s.fault == "electrical_fault"))
        slip = 0.018 + 0.022 * L + 0.03 * sig * (s.fault == "electrical_fault")
        rpm = spec.rated_rpm * (1.0 - slip) + rng.normal(0, 2.0)

        return {
            "vibration_rms": round(vib, 3),
            "temperature": round(temp, 2),
            "current": round(max(0.0, current), 3),
            "vibration_peak": round(max(peak, vib), 3),
            "vibration_kurtosis": round(kurt, 3),
            "crest_factor": round(crest, 3),
            "ambient_temperature": round(ambient, 2),
            "voltage": round(voltage, 1),
            "rpm": round(rpm, 0),
        }


def random_spec(rng: np.random.Generator) -> MachineSpec:
    """Random but realistic machine spec (used for dataset domain randomisation)."""
    power_kw = float(rng.choice([2.2, 3.7, 5.5, 7.5, 11, 15, 22, 30, 45]))
    iso_class = "I" if power_kw <= 15 else ("II" if power_kw <= 75 else "III")
    if rng.random() < 0.25:
        iso_class = str(rng.choice(["I", "II"]))
    rated_current = power_kw * 1.9 * float(rng.uniform(0.9, 1.1))  # ~415 V, 3 phase
    warn = float(rng.uniform(70, 80))
    return MachineSpec(
        rated_current_a=round(rated_current, 1),
        rated_rpm=float(rng.choice([960, 1440, 1460, 2900])),
        rated_voltage_v=415.0,
        iso_class=iso_class,
        temp_warning_c=warn,
        temp_critical_c=warn + float(rng.uniform(12, 18)),
        base_vibration=HEALTHY_VIBRATION[iso_class] * float(rng.uniform(0.7, 1.3)),
        temp_rise_c=float(rng.uniform(24, 38)),
    )
