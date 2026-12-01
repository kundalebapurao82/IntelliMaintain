"""Broker protocol/ACL tests against a live in-process broker, and API smoke tests."""
import asyncio
import json
import threading
import time

import paho.mqtt.client as mqtt
import pytest

from intellimaintain.broker.server import Identity, SecureBroker, topic_matches, valid_filter
from intellimaintain.common.config import get_settings


def test_topic_matching():
    assert topic_matches("intellimaintain/v1/+/telemetry", "intellimaintain/v1/esp32-a/telemetry")
    assert topic_matches("intellimaintain/#", "intellimaintain/v1/x/status")
    assert not topic_matches("intellimaintain/v1/+/telemetry", "intellimaintain/v1/x/status")
    assert not topic_matches("#", "$SYS/broker")
    assert valid_filter("a/+/b/#") and not valid_filter("a/#/b") and not valid_filter("a/b+")


def test_acl_rules():
    b = SecureBroker()
    dev = Identity("esp32-a", "device")
    assert b.can_publish(dev, "intellimaintain/v1/esp32-a/telemetry")
    assert not b.can_publish(dev, "intellimaintain/v1/esp32-b/telemetry")
    assert b.can_subscribe(dev, "intellimaintain/v1/esp32-a/cmd")
    assert not b.can_subscribe(dev, "#")
    assert b.can_subscribe(Identity("svc-backend", "backend"), "intellimaintain/#")


@pytest.fixture(scope="module")
def broker():
    from intellimaintain.db.database import init_db

    init_db()
    s = get_settings()
    b = SecureBroker()
    loop = asyncio.new_event_loop()

    async def run():
        server = await asyncio.start_server(b.handle, "127.0.0.1", s.mqtt_plain_port)
        async with server:
            await server.serve_forever()

    t = threading.Thread(target=lambda: loop.run_until_complete(run()), daemon=True)
    t.start()
    time.sleep(0.5)
    yield b


def _client(user, pw, cid):
    s = get_settings()
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid, protocol=mqtt.MQTTv311)
    c.username_pw_set(user, pw)
    result = {}
    c.on_connect = lambda cl, u, f, rc, p=None: result.setdefault("rc", rc)
    c.connect("127.0.0.1", s.mqtt_plain_port, keepalive=10)
    c.loop_start()
    for _ in range(50):
        if "rc" in result:
            break
        time.sleep(0.05)
    return c, result.get("rc")


def test_broker_auth_pubsub_and_security_events(broker):
    s = get_settings()
    received = []
    sub, rc = _client(s.backend_mqtt_user, s.backend_mqtt_password, "svc-sub")
    assert rc == 0
    sub.on_message = lambda c, u, m: received.append((m.topic, m.payload))
    sub.subscribe("intellimaintain/#", qos=1)
    time.sleep(0.3)

    bad, rc_bad = _client("esp32-nobody", "wrong", "bad-client")
    assert rc_bad != 0
    bad.loop_stop()

    sub.publish("intellimaintain/v1/test/cmd", json.dumps({"cmd": "identify"}), qos=1)
    time.sleep(0.5)
    topics = [t for t, _ in received]
    assert "intellimaintain/v1/test/cmd" in topics
    events = [json.loads(p) for t, p in received if t.endswith("broker/security")]
    assert any(e["event_type"] == "auth_failure" for e in events)
    sub.loop_stop()


def test_api_auth_roles_and_overview():
    from fastapi.testclient import TestClient

    from intellimaintain.api.app import create_app
    from intellimaintain.db.seed import seed

    seed(history=False)
    with TestClient(create_app()) as client:
        assert client.get("/api/overview").status_code == 401
        assert client.post("/api/auth/login", data={"username": "admin", "password": "nope"}).status_code == 401
        tok = client.post("/api/auth/login", data={"username": "viewer", "password": "viewer123"}).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        ov = client.get("/api/overview", headers=h)
        assert ov.status_code == 200 and ov.json()["kpis"]["machines"] == 6
        assert client.post("/api/devices", headers=h, json={"id": "esp32-x"}).status_code == 403
        admin = client.post("/api/auth/login", data={"username": "admin", "password": "admin123"}).json()["access_token"]
        created = client.post("/api/devices", headers={"Authorization": f"Bearer {admin}"},
                              json={"id": "esp32-api-test", "kind": "esp32"})
        assert created.status_code == 200
        bundle = created.json()
        assert "DEVICE_ID" in bundle["esp32_config_h"] and len(bundle["credentials"]["hmac_key"]) == 64
        # HTTP ingest goes through the same IDS pipeline
        from intellimaintain.common.contract import build_telemetry

        body = build_telemetry("esp32-api-test", 1, {"vibration_rms": 1, "temperature": 40, "current": 5},
                               bundle["credentials"]["hmac_key"])
        r = client.post("/api/ingest", content=body, auth=("esp32-api-test", bundle["credentials"]["password"]))
        assert r.status_code == 202
        assert client.post("/api/ingest", content=body, auth=("esp32-api-test", "wrong")).status_code == 401
