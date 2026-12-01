# IIoT Security Incident Playbook (MQTT Sensor Network)

IntelliMaintain protects sensor data with TLS encryption, per-device authentication, topic access control lists (ACLs), HMAC message signatures with sequence numbers, and a two-layer intrusion detection system (rules plus machine learning).

## Event types and response
| Event | Meaning | Severity | Response |
|-------|---------|----------|----------|
| auth_failure | Wrong MQTT credentials | Low | Check whether a device was re-flashed with old credentials |
| brute_force_attack | Repeated login failures from one source | Critical | Account or IP locked automatically; identify the source host; rotate the device password |
| locked_account_connect | Attempts continue during a lockout | Medium | Investigate the source; consider a firewall block |
| connection_flood | Excessive connections from one IP | High | Check for firmware reconnect loops or denial of service; rate-limit at the firewall |
| acl_violation_publish / topic_scanning | Client tried to publish or subscribe outside its own topics | High | Treat the device credential as compromised; rotate credentials and inspect the node |
| invalid_signature | HMAC mismatch - data modified in transit or forged | Critical | Data discarded; check for man-in-the-middle, verify the device HMAC key, rotate the key |
| missing_signature | Unsigned data from a device that requires signing | High | Firmware downgrade or forged publisher - inspect the node |
| device_spoofing | Payload claims another device identity | High | Compromised credential; rotate and inspect |
| replay_attack / stale_timestamp | Previously captured messages re-sent | High | Data discarded; check NTP sync on the device; investigate network capture |
| flooding_dos | Message rate above limit | High | Excess messages dropped; check firmware publish interval or denial of service |
| data_injection | Values outside physical sensor ranges | High | Data discarded; check sensor wiring (a disconnected sensor can also cause this) or false data injection |
| impossible_value_jump | Reading changed faster than physically possible between consecutive messages | Medium | Data discarded; check for a loose or failing sensor. Repeated jumps from one node with valid signatures may indicate a compromised node |
| baseline_shift | A sustained step change confirmed by 3 consecutive consistent readings (e.g. machine restarted cold after repair, sensor re-mounted) was accepted as the new operating level | Low | Confirm the change matches a real event (maintenance, restart, sensor work); if not, investigate the node |
| malformed_payload / ml_fuzzing | Invalid JSON or schema | Medium | Firmware bug or fuzzing attempt |
| device_auto_blocked | Repeated high-severity events | Critical | Device quarantined. Investigate, rotate credentials, then unblock from the Devices page |

## Security incidents affect maintenance decisions
While a device is blocked, its machine is **not monitored**. Predictions for that machine are stale - arrange manual inspection rounds (handheld vibration meter, IR thermometer) until the node is trusted again.

## Credential rotation procedure
1. Devices page -> select the device -> "Rotate credentials" (generates a new password and HMAC key).
2. Update `config.h` on the ESP32 (or `gateway.env` on the Raspberry Pi) and re-flash.
3. Unblock the device and confirm telemetry is accepted with no new security events.
