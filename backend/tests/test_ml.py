import numpy as np
import pytest

from intellimaintain.common.config import get_settings
from intellimaintain.ml.features import FEATURE_NAMES, SpecView, compute_features
from intellimaintain.ml.physics import ISO_LIMITS, MachinePhysics, MachineSpec, MachineState, iso_zone
from intellimaintain.ml.predictor import PredictionService, condition_assessment

SPEC = MachineSpec(rated_current_a=28.5, iso_class="I", temp_warning_c=75, temp_critical_c=90)
VIEW = SpecView(28.5, "I", 75, 90)


def window_at(fault: str, health: float, n: int = 30, seed: int = 1):
    state = MachineState(rng=np.random.default_rng(seed))
    if fault != "normal":
        state.start_fault(fault, life_hours=800, shape=2.0, health=health)
    phys = MachinePhysics(SPEC, state)
    for _ in range(5):
        phys.step(0.01)
    return [phys.step(0.01) for _ in range(n)]


def mean(w, key):
    return float(np.mean([r[key] for r in w]))


def test_iso_zones():
    ab, bc, cd = ISO_LIMITS["II"]
    assert iso_zone(ab - 0.01, "II") == "A" and iso_zone(bc, "II") == "C" and iso_zone(cd + 1, "II") == "D"


@pytest.mark.parametrize("fault,signal,direction", [
    ("bearing_wear", "vibration_kurtosis", 1),
    ("bearing_wear", "vibration_rms", 1),
    ("imbalance_misalignment", "vibration_rms", 1),
    ("overheating", "temperature", 1),
    ("electrical_fault", "current", 1),
])
def test_fault_signatures_grow_with_degradation(fault, signal, direction):
    early = window_at(fault, 0.95)
    late = window_at(fault, 0.05)
    assert (mean(late, signal) - mean(early, signal)) * direction > 0


def test_feature_vector_shape_and_imputation():
    w = [{"vibration_rms": 1.0, "temperature": 50.0, "current": 10.0} for _ in range(12)]   # no optional signals
    x = compute_features(w, VIEW)
    assert x.shape == (len(FEATURE_NAMES),) and np.isfinite(x).all()


def test_condition_assessment_flags_late_bearing_fault():
    healthy = condition_assessment(window_at("normal", 1.0), VIEW)
    failing = condition_assessment(window_at("bearing_wear", 0.02), VIEW)
    assert healthy["zone"] in ("A", "B") and failing["zone"] in ("C", "D")
    assert failing["condition"] < healthy["condition"]


def test_predictor_ranks_failing_machine_higher():
    svc = PredictionService(get_settings())
    healthy = svc.predict(window_at("normal", 1.0), VIEW)
    failing = svc.predict(window_at("bearing_wear", 0.03), VIEW)
    assert failing.failure_probability > healthy.failure_probability
    assert failing.health_index < healthy.health_index
    assert failing.status in ("warning", "critical") and healthy.status == "healthy"
    if svc.ready:
        assert failing.fault_type == "bearing_wear"
        assert failing.rul_hours < healthy.rul_hours
