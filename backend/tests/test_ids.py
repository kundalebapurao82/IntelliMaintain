import time

import pytest

from intellimaintain.common.config import get_settings
from intellimaintain.common.contract import build_telemetry, telemetry_topic
from intellimaintain.ids.engine import IDSEngine
from intellimaintain.services.registry import DeviceInfo

KEY = "k" * 64
DEV = "esp32-test-01"
R = {"vibration_rms": 0.9, "temperature": 45.0, "current": 9.0}


class StubRegistry:
    def __init__(self):
        self.devices = {DEV: DeviceInfo(id=DEV, machine_id="MTR-T", kind="esp32", hmac_key=KEY,
                                        require_signature=True, status="active")}

    def device(self, device_id):
        return self.devices.get(device_id)


@pytest.fixture()
def ids():
    s = get_settings().model_copy(update={"ids_ml_enabled": False, "ids_auto_block_threshold": 5})
    return IDSEngine(s, StubRegistry())


def send(ids, seq, readings=R, key=KEY, ts=None, now=None, topic_device=DEV, device_id=DEV):
    raw = build_telemetry(device_id, seq, readings, key, ts=ts)
    return ids.inspect(telemetry_topic(topic_device), raw, now=now)


def types(res):
    return [f.event_type for f in res.findings]


def test_valid_message_accepted(ids):
    res = send(ids, 1)
    assert res.accepted and not res.findings


def test_invalid_signature(ids):
    res = send(ids, 1, key="attacker-key")
    assert not res.accepted and "invalid_signature" in types(res)


def test_missing_signature(ids):
    raw = build_telemetry(DEV, 1, R)
    res = ids.inspect(telemetry_topic(DEV), raw)
    assert not res.accepted and "missing_signature" in types(res)


def test_replay_and_reboot(ids):
    now = time.time()
    assert send(ids, 20, now=now).accepted
    res = send(ids, 20, now=now + 1)
    assert not res.accepted and "replay_attack" in types(res)
    reboot = send(ids, 1, ts=int(now) + 5, now=now + 5)   # low seq + newer timestamp = device restart
    assert reboot.accepted and reboot.reboot_detected


def test_stale_timestamp(ids):
    res = send(ids, 1, ts=int(time.time()) - 3600)
    assert not res.accepted and "stale_timestamp" in types(res)


def test_spoofing_and_unknown_device(ids):
    res = send(ids, 1, topic_device=DEV, device_id="esp32-other-02")
    assert "device_spoofing" in types(res)
    res = send(ids, 1, topic_device="esp32-ghost-99", device_id="esp32-ghost-99")
    assert "unknown_device" in types(res)


def test_data_injection_and_impossible_jump(ids):
    now = time.time()
    res = send(ids, 1, readings={**R, "temperature": 260.0}, now=now)
    assert not res.accepted and "data_injection" in types(res)
    assert send(ids, 2, now=now + 1).accepted
    res = send(ids, 3, readings={**R, "temperature": 95.0}, now=now + 2)
    assert not res.accepted and "impossible_value_jump" in types(res)


def test_sustained_step_change_is_rebaselined_not_blocked(ids):
    """Regression: a machine restarted cold after repair must not be quarantined."""
    now = time.time()
    assert send(ids, 1, readings={**R, "temperature": 109.0}, now=now).accepted
    results = [send(ids, 2 + i, readings={**R, "temperature": 60.0 + i * 0.5}, now=now + 2 + i * 2) for i in range(6)]
    assert not results[0].accepted and not results[1].accepted
    assert results[2].accepted and "baseline_shift" in types(results[2])
    assert all(r.accepted for r in results[3:])
    assert not any(r.block_device for r in results)


def test_interleaved_injection_is_not_rebaselined(ids):
    now = time.time()
    assert send(ids, 1, now=now).accepted
    seq, accepted_fakes = 2, 0
    for i in range(6):
        fake = send(ids, seq, readings={**R, "temperature": 110.0}, now=now + 1 + i * 2)
        accepted_fakes += fake.accepted
        seq += 2        # attacker messages are not consecutive with each other
    assert accepted_fakes == 0


def test_flood_is_rate_limited(ids):
    now = time.time()
    results = [send(ids, i + 1, now=now + i * 0.01) for i in range(60)]
    assert sum(r.accepted for r in results) < 25
    assert any("flooding_dos" in types(r) for r in results)


def test_malformed_payload(ids):
    res = ids.inspect(telemetry_topic(DEV), b"{garbage")
    assert not res.accepted and "malformed_payload" in types(res)


def test_auto_block_after_repeated_attacks(ids):
    blocked = False
    for i in range(6):
        res = send(ids, i + 1, key="forged")
        blocked = blocked or res.block_device
    assert blocked
