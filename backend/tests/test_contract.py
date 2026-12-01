import hashlib
import hmac
import json

import pytest

from intellimaintain.common.contract import (
    ContractError,
    build_telemetry,
    out_of_range,
    parse_telemetry,
    parse_topic,
    telemetry_topic,
    verify_signature,
)

KEY = "0123456789abcdef" * 4
READINGS = {"vibration_rms": 1.25, "temperature": 51.2, "current": 9.8}


def test_signed_roundtrip():
    raw = build_telemetry("esp32-node-01", 7, READINGS, KEY)
    assert verify_signature(raw, KEY) is True
    tel = parse_telemetry(raw)
    assert tel.device_id == "esp32-node-01" and tel.seq == 7
    assert tel.readings["temperature"] == 51.2


def test_tampered_payload_fails_signature():
    raw = build_telemetry("esp32-node-01", 7, READINGS, KEY)
    tampered = raw.replace(b'"temperature":51.2', b'"temperature":35.0')
    assert verify_signature(tampered, KEY) is False
    assert verify_signature(raw, "wrong-key") is False


def test_unsigned_payload_has_no_signature():
    raw = build_telemetry("esp32-node-01", 7, READINGS)
    assert verify_signature(raw, KEY) is None


def test_firmware_style_signature_is_compatible():
    """The ESP32 builds JSON with snprintf and appends "sig" as the last key."""
    body = ('{"device_id":"esp32-x","seq":3,"ts":1789560000,"fw":"1.0.0","readings":'
            '{"vibration_rms":1.234,"temperature":48.25,"current":9.876}}')
    sig = hmac.new(KEY.encode(), body.encode(), hashlib.sha256).hexdigest()
    payload = (body[:-1] + f',"sig":"{sig}"}}').encode()
    assert verify_signature(payload, KEY) is True
    assert parse_telemetry(payload).readings["current"] == 9.876


@pytest.mark.parametrize("payload,code", [
    (b"{not json", "malformed_json"),
    (b"[1,2,3]", "schema_violation"),
    (json.dumps({"device_id": "d1x", "seq": 1, "ts": 1, "readings": {"temperature": 1}}).encode(), "schema_violation"),
    (json.dumps({"device_id": "dev-1", "seq": -1, "ts": 1, "readings": READINGS}).encode(), "schema_violation"),
    (json.dumps({"device_id": "dev-1", "seq": 1, "ts": 1, "readings": {**READINGS, "current": "high"}}).encode(), "schema_violation"),
])
def test_schema_violations(payload, code):
    with pytest.raises(ContractError) as exc:
        parse_telemetry(payload)
    assert exc.value.code == code


def test_topics_and_ranges():
    assert parse_topic(telemetry_topic("esp32-node-01")) == ("esp32-node-01", "telemetry")
    assert parse_topic("other/v1/x/telemetry") is None
    assert out_of_range({"temperature": 250.0, "current": 5}) == ["temperature=250.0"]
