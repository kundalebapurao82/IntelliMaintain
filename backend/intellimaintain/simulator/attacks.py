"""Cyber-attack scenarios for demonstrating and testing the IDS (lab use only).

Every scenario targets the local IntelliMaintain broker using the *simulated* fleet's
credentials (modelling a compromised sensor node or a network attacker). They exist to
validate that the security layer detects and blocks each attack class described in the
project proposal.

    flood        compromised node publishes ~40 msg/s               -> rate limiting, flooding_dos, ML flooding
    replay       previously captured messages re-sent               -> replay_attack, auto-block
    injection    signed but physically implausible values           -> data_injection / impossible_value_jump
    tampering    values modified in transit (signature broken)      -> invalid_signature
    spoofing     node claims another identity / foreign topic       -> device_spoofing, broker ACL violation
    brute_force  password guessing against the broker               -> brute_force_attack (lockout)
    topic_scan   wildcard subscription to sniff all traffic         -> topic_scanning
    malformed    fuzzing with invalid payloads                      -> malformed_payload, ML fuzzing

CLI:  python -m intellimaintain.simulator.attacks flood --machine CNV-501
"""
from __future__ import annotations

import argparse
import json
import logging
import random
import time

from intellimaintain.common.contract import build_telemetry, telemetry_topic

log = logging.getLogger("attack")
SCENARIOS = ["flood", "replay", "injection", "tampering", "spoofing", "brute_force", "topic_scan", "malformed"]


def _client(node, settings, suffix: str, password: str | None = None):
    from intellimaintain.simulator.device_sim import make_client

    c = make_client(f"{node.device_id}-{suffix}-{random.randint(1000, 9999)}", node.device_id,
                    password if password is not None else node.password, settings)
    result = {"rc": None}
    c.on_connect = lambda cl, u, f, rc, p=None: result.__setitem__("rc", rc)
    c.connect(settings.mqtt_host, c._im_port, keepalive=15)
    c.loop_start()
    for _ in range(50):
        if result["rc"] is not None:
            break
        time.sleep(0.1)
    return c, result["rc"]


def _snapshot(node) -> dict:
    with node.lock:
        return node.physics.step(0.0)


def _next_seq(node) -> int:
    with node.lock:
        node.seq += 1
        return node.seq


def run_attack(scenario: str, node, settings) -> None:
    log.warning("ATTACK SIMULATION '%s' against %s (%s)", scenario, node.device_id, node.machine_id)
    topic = telemetry_topic(node.device_id)
    try:
        if scenario == "flood":
            c, _ = _client(node, settings, "flood")
            base = _snapshot(node)
            for _ in range(300):
                c.publish(topic, build_telemetry(node.device_id, _next_seq(node), base, node.hmac_key), qos=0)
                time.sleep(0.025)
            c.disconnect()
        elif scenario == "replay":
            captured = list(node.sent)[-20:]
            time.sleep(3)
            c, _ = _client(node, settings, "replay")
            for raw in captured:
                c.publish(topic, raw, qos=1)
                time.sleep(0.4)
            c.disconnect()
        elif scenario == "injection":
            c, _ = _client(node, settings, "inject")
            base = _snapshot(node)
            fakes = [dict(base, temperature=245.0), dict(base, vibration_rms=-3.0),
                     dict(base, current=base["current"] * 9), dict(base, temperature=base["temperature"] + 60)]
            for i in range(12):
                c.publish(topic, build_telemetry(node.device_id, _next_seq(node), fakes[i % len(fakes)], node.hmac_key), qos=1)
                time.sleep(0.8)
            c.disconnect()
        elif scenario == "tampering":
            c, _ = _client(node, settings, "mitm")
            for _ in range(8):
                base = _snapshot(node)
                raw = build_telemetry(node.device_id, _next_seq(node), base, node.hmac_key)
                tampered = raw.replace(f'"temperature":{base["temperature"]}'.encode(), b'"temperature":35.0')
                if tampered == raw:
                    tampered = raw.replace(b'"seq":', b'"seq": ')  # any byte change breaks the MAC
                c.publish(topic, tampered, qos=1)
                time.sleep(1.0)
            c.disconnect()
        elif scenario == "spoofing":
            c, _ = _client(node, settings, "spoof")
            victim = "esp32-node-01" if node.device_id != "esp32-node-01" else "esp32-node-02"
            base = _snapshot(node)
            for _ in range(4):
                body = json.dumps({"device_id": victim, "seq": _next_seq(node), "ts": int(time.time()),
                                   "fw": "evil", "readings": base}).encode()
                c.publish(topic, body, qos=1)                     # identity mismatch on own topic
                c.publish(telemetry_topic(victim), body, qos=1)   # foreign topic -> broker ACL
                time.sleep(1.0)
            c.disconnect()
        elif scenario == "brute_force":
            for i in range(7):
                c, rc = _client(node, settings, "brute", password=f"guess-{i}-{random.randint(0, 99999)}")
                c.loop_stop()
                try:
                    c.disconnect()
                except Exception:
                    pass
                time.sleep(0.3)
        elif scenario == "topic_scan":
            c, _ = _client(node, settings, "scan")
            for f in ("#", "intellimaintain/#", "intellimaintain/v1/+/telemetry"):
                c.subscribe(f, qos=0)
                time.sleep(0.5)
            time.sleep(1)
            c.disconnect()
        elif scenario == "malformed":
            c, _ = _client(node, settings, "fuzz")
            junk = [b"{not json", b"\xff\xfe\x00garbage", json.dumps({"device_id": node.device_id}).encode(),
                    json.dumps({"device_id": node.device_id, "seq": "x", "ts": "now", "readings": {}}).encode(),
                    b"A" * 3000]
            for i in range(15):
                c.publish(topic, junk[i % len(junk)], qos=0)
                time.sleep(0.3)
            c.disconnect()
        else:
            log.error("unknown scenario %s", scenario)
            return
        log.warning("attack simulation '%s' finished", scenario)
    except Exception as exc:
        log.error("attack simulation '%s' failed: %s", scenario, exc)


def main() -> None:
    from intellimaintain.common.config import get_settings
    from intellimaintain.common.contract import SIM_CONTROL_TOPIC
    from intellimaintain.common.logging import setup_logging
    from intellimaintain.simulator.device_sim import make_client

    ap = argparse.ArgumentParser(description="Trigger an attack scenario through the running simulator")
    ap.add_argument("scenario", choices=SCENARIOS)
    ap.add_argument("--machine", default="CNV-501")
    args = ap.parse_args()
    s = get_settings()
    setup_logging("attack", s.log_level)
    # the backend service account is allowed to publish simulator control commands
    c = make_client(f"attack-cli-{random.randint(1000, 9999)}", s.backend_mqtt_user, s.backend_mqtt_password, s)
    c.connect(s.mqtt_host, c._im_port)
    c.loop_start()
    c.publish(SIM_CONTROL_TOPIC, json.dumps({"action": "attack", "scenario": args.scenario,
                                             "machine_id": args.machine}), qos=1).wait_for_publish(5)
    c.disconnect()
    print(f"attack '{args.scenario}' requested against {args.machine}")


if __name__ == "__main__":
    main()
