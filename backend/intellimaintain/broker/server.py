"""IntelliMaintain Secure MQTT Broker (MQTT 3.1.1, asyncio).

A compact broker with security built in, so the whole system runs with zero external
installs. For production deployments Eclipse Mosquitto can be used instead
(`deploy/mosquitto`); the backend works with any MQTT 3.1.1 broker.

Security features
    * TLS 1.2+ listener (8883); optional plain listener (1883) for bench bring-up only
    * username/password authentication against the device registry (bcrypt hashes)
    * blocked / disabled devices refused at CONNECT
    * per-identity topic ACLs:
        device        publish  intellimaintain/v1/<own id>/(telemetry|status)
                      subscribe intellimaintain/v1/<own id>/cmd
        svc-backend   publish/subscribe intellimaintain/#
        svc-simulator subscribe intellimaintain/_internal/simulator/#
    * connection-level IDS: authentication brute force (temporary IP ban), connection
      flooding, ACL violations, topic scanning (wildcard subscriptions), oversize packets
    * security events are published to intellimaintain/_internal/broker/security and
      consumed by the backend IDS pipeline

Usage:  python -m intellimaintain.broker.server
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import ssl
import struct
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, field

from sqlalchemy import select

from intellimaintain.common.config import get_settings
from intellimaintain.common.contract import BROKER_CONTROL_TOPIC, BROKER_EVENTS_TOPIC, TOPIC_ROOT
from intellimaintain.common.logging import setup_logging
from intellimaintain.common.security import verify_password
from intellimaintain.db.database import init_db, session_scope
from intellimaintain.db.models import Device

log = logging.getLogger("broker")

CONNECT, CONNACK, PUBLISH, PUBACK, PUBREC, PUBREL, PUBCOMP = 1, 2, 3, 4, 5, 6, 7
SUBSCRIBE, SUBACK, UNSUBSCRIBE, UNSUBACK, PINGREQ, PINGRESP, DISCONNECT = 8, 9, 10, 11, 12, 13, 14
MAX_PACKET = 64 * 1024
STATS_TOPIC = "intellimaintain/_internal/broker/stats"


# ============================================================================ helpers
def encode_remaining_length(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def packet(ptype: int, flags: int, body: bytes) -> bytes:
    return bytes([(ptype << 4) | flags]) + encode_remaining_length(len(body)) + body


def utf8(s: str) -> bytes:
    b = s.encode()
    return struct.pack("!H", len(b)) + b


def topic_matches(filter_: str, topic: str) -> bool:
    if topic.startswith("$") and not filter_.startswith("$"):
        return False
    f_parts, t_parts = filter_.split("/"), topic.split("/")
    for i, fp in enumerate(f_parts):
        if fp == "#":
            return True
        if i >= len(t_parts):
            return False
        if fp != "+" and fp != t_parts[i]:
            return False
    return len(f_parts) == len(t_parts)


def valid_filter(f: str) -> bool:
    if not f or "\x00" in f:
        return False
    parts = f.split("/")
    for i, p in enumerate(parts):
        if "#" in p and (p != "#" or i != len(parts) - 1):
            return False
        if "+" in p and p != "+":
            return False
    return True


class _Reader:
    def __init__(self, data: bytes):
        self.d, self.i = data, 0

    def u8(self) -> int:
        v = self.d[self.i]
        self.i += 1
        return v

    def u16(self) -> int:
        v = struct.unpack_from("!H", self.d, self.i)[0]
        self.i += 2
        return v

    def blob(self) -> bytes:
        n = self.u16()
        v = self.d[self.i:self.i + n]
        if len(v) != n:
            raise ValueError("truncated field")
        self.i += n
        return v

    def string(self) -> str:
        return self.blob().decode("utf-8")

    def rest(self) -> bytes:
        return self.d[self.i:]


@dataclass
class Identity:
    username: str
    role: str  # device|backend|simulator


@dataclass
class Session:
    client_id: str
    identity: Identity
    writer: asyncio.StreamWriter
    peer_ip: str
    keepalive: int
    subscriptions: dict[str, int] = field(default_factory=dict)
    will: tuple[str, bytes, int, bool] | None = None
    last_activity: float = field(default_factory=time.time)
    next_pid: int = 1
    acl_violations: int = 0
    closed: bool = False

    def pid(self) -> int:
        self.next_pid = self.next_pid % 65535 + 1
        return self.next_pid


# ============================================================================ broker
class SecureBroker:
    def __init__(self) -> None:
        self.s = get_settings()
        self.sessions: dict[str, Session] = {}
        self.retained: dict[str, tuple[bytes, int]] = {}
        self.conn_attempts: dict[str, deque] = defaultdict(lambda: deque(maxlen=500))
        self.auth_failures: dict[str, deque] = defaultdict(lambda: deque(maxlen=100))
        self.banned_until: dict[str, float] = {}
        self._dedupe: dict[str, float] = {}
        self.stats = defaultdict(int)
        self.started = time.time()

    # ------------------------------------------------------------------ security events
    def security_event(self, event_type: str, severity: str, description: str, dedupe_key: str | None = None,
                       **details) -> None:
        if dedupe_key:  # e.g. a blocked node retrying every few seconds should not flood the event log
            now = time.time()
            if now - self._dedupe.get(dedupe_key, 0) < 60:
                self.stats["security_events_suppressed"] += 1
                return
            self._dedupe[dedupe_key] = now
        self.stats["security_events"] += 1
        log.warning("SECURITY %s [%s] %s", event_type, severity, description)
        payload = json.dumps({
            "ts": time.time(), "source": "broker", "event_type": event_type, "severity": severity,
            "description": description, "device_id": details.pop("device_id", None),
            "client_id": details.pop("client_id", None), "source_ip": details.pop("source_ip", None),
            "details": details,
        }).encode()
        self.route(BROKER_EVENTS_TOPIC, payload, qos=1, retain=False)

    # ------------------------------------------------------------------ authentication
    def _authenticate_sync(self, username: str, password: str) -> tuple[Identity | None, int, str]:
        s = self.s
        if username == s.backend_mqtt_user:
            return (Identity(username, "backend"), 0, "") if hmac.compare_digest(password, s.backend_mqtt_password) else (None, 4, "bad password")
        if username == s.simulator_mqtt_user:
            return (Identity(username, "simulator"), 0, "") if hmac.compare_digest(password, s.simulator_mqtt_password) else (None, 4, "bad password")
        with session_scope() as db:
            dev = db.scalar(select(Device).where(Device.id == username))
            if dev is None:
                return None, 4, "unknown username"
            if not verify_password(password, dev.password_hash):
                return None, 4, "bad password"
            if dev.status != "active":
                return None, 5, f"device is {dev.status}"
        return Identity(username, "device"), 0, ""

    # ------------------------------------------------------------------ ACL
    def can_publish(self, ident: Identity, topic: str) -> bool:
        if ident.role == "backend":
            return topic.startswith("intellimaintain/")
        if ident.role == "simulator":
            return topic.startswith("intellimaintain/_internal/simulator/")
        return topic in (f"{TOPIC_ROOT}/{ident.username}/telemetry", f"{TOPIC_ROOT}/{ident.username}/status")

    def can_subscribe(self, ident: Identity, filter_: str) -> bool:
        if ident.role == "backend":
            return filter_.startswith("intellimaintain/")
        if ident.role == "simulator":
            return filter_.startswith("intellimaintain/_internal/simulator/")
        return filter_ == f"{TOPIC_ROOT}/{ident.username}/cmd"

    # ------------------------------------------------------------------ routing
    def route(self, topic: str, payload: bytes, qos: int, retain: bool) -> None:
        self.stats["messages_routed"] += 1
        if retain:
            if payload:
                self.retained[topic] = (payload, qos)
            else:
                self.retained.pop(topic, None)
        for sess in list(self.sessions.values()):
            granted = -1
            for f, q in sess.subscriptions.items():
                if topic_matches(f, topic):
                    granted = max(granted, q)
            if granted >= 0:
                self.deliver(sess, topic, payload, min(qos, granted), retain=False)

    def deliver(self, sess: Session, topic: str, payload: bytes, qos: int, retain: bool) -> None:
        if sess.closed:
            return
        body = utf8(topic) + (struct.pack("!H", sess.pid()) if qos else b"") + payload
        try:
            sess.writer.write(packet(PUBLISH, (qos << 1) | (1 if retain else 0), body))
            self.stats["bytes_out"] += len(body)
            transport = sess.writer.transport
            if transport and transport.get_write_buffer_size() > 4 * 1024 * 1024:
                log.warning("slow consumer %s disconnected", sess.client_id)
                self._close(sess, publish_will=True)
        except Exception:
            self._close(sess, publish_will=True)

    def _close(self, sess: Session, publish_will: bool) -> None:
        if sess.closed:
            return
        sess.closed = True
        if self.sessions.get(sess.client_id) is sess:
            del self.sessions[sess.client_id]
        if publish_will and sess.will:
            topic, msg, qos, retain = sess.will
            if self.can_publish(sess.identity, topic):
                self.route(topic, msg, qos, retain)
        try:
            sess.writer.close()
        except Exception:
            pass

    # ------------------------------------------------------------------ connection handling
    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        peer = writer.get_extra_info("peername")
        ip = peer[0] if peer else "unknown"
        now = time.time()
        self.stats["connections_total"] += 1

        loopback = ip in ("127.0.0.1", "::1", "localhost")
        if self.banned_until.get(ip, 0) > now:
            writer.close()
            return
        attempts = self.conn_attempts[ip]
        attempts.append(now)
        recent = sum(1 for t in attempts if now - t < 60)
        if recent > self.s.broker_max_connections_per_ip_per_min:
            if recent == self.s.broker_max_connections_per_ip_per_min + 1:
                self.security_event("connection_flood", "high",
                                    f"{recent} connection attempts from {ip} within 60 s"
                                    + ("" if loopback else " - IP banned for 2 minutes"), source_ip=ip)
            if not loopback:   # loopback hosts the platform's own services
                self.banned_until[ip] = now + 120
                writer.close()
                return

        sess: Session | None = None
        try:
            ptype, flags, body = await asyncio.wait_for(self._read_packet(reader), timeout=10)
            if ptype != CONNECT:
                raise ConnectionError("first packet must be CONNECT")
            sess = await self._on_connect(body, writer, ip)
            if sess is None:
                return
            while not sess.closed:
                timeout = sess.keepalive * 1.5 if sess.keepalive else None
                try:
                    ptype, flags, body = await asyncio.wait_for(self._read_packet(reader), timeout=timeout)
                except asyncio.TimeoutError:
                    log.info("keepalive timeout: %s", sess.client_id)
                    break
                sess.last_activity = time.time()
                if ptype == PUBLISH:
                    self._on_publish(sess, flags, body)
                elif ptype == PUBACK or ptype == PUBCOMP:
                    pass
                elif ptype == PUBREL:
                    writer.write(packet(PUBCOMP, 0, body[:2]))
                elif ptype == SUBSCRIBE:
                    self._on_subscribe(sess, body)
                elif ptype == UNSUBSCRIBE:
                    self._on_unsubscribe(sess, body)
                elif ptype == PINGREQ:
                    writer.write(packet(PINGRESP, 0, b""))
                elif ptype == DISCONNECT:
                    sess.will = None
                    break
                else:
                    raise ConnectionError(f"unexpected packet type {ptype}")
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError, OSError, asyncio.TimeoutError, ssl.SSLError) as exc:
            if sess is None:
                log.debug("connection from %s closed before CONNECT: %s", ip, exc)
        except ValueError as exc:
            self.security_event("protocol_violation", "medium", f"Malformed MQTT packet from {ip}: {exc}",
                                source_ip=ip, client_id=sess.client_id if sess else None)
        finally:
            if sess is not None:
                if not sess.closed:
                    log.info("client disconnected: %s (%s)", sess.client_id, sess.identity.username)
                self._close(sess, publish_will=sess.will is not None)
            else:
                try:
                    writer.close()
                except Exception:
                    pass

    async def _read_packet(self, reader: asyncio.StreamReader) -> tuple[int, int, bytes]:
        head = await reader.readexactly(1)
        mult, length = 1, 0
        for _ in range(4):
            b = (await reader.readexactly(1))[0]
            length += (b & 0x7F) * mult
            if not b & 0x80:
                break
            mult *= 128
        else:
            raise ValueError("invalid remaining length")
        if length > MAX_PACKET:
            raise ValueError(f"packet of {length} bytes exceeds limit")
        body = await reader.readexactly(length) if length else b""
        self.stats["bytes_in"] += length + 2
        return head[0] >> 4, head[0] & 0x0F, body

    async def _on_connect(self, body: bytes, writer: asyncio.StreamWriter, ip: str) -> Session | None:
        r = _Reader(body)
        proto, level = r.string(), r.u8()
        if (proto, level) not in (("MQTT", 4), ("MQIsdp", 3)):
            writer.write(packet(CONNACK, 0, b"\x00\x01"))
            await writer.drain()
            writer.close()
            return None
        cflags, keepalive = r.u8(), r.u16()
        client_id = r.string()
        will = None
        if cflags & 0x04:
            will_topic, will_msg = r.string(), r.blob()
            will = (will_topic, will_msg, (cflags >> 3) & 0x03, bool(cflags & 0x20))
        username = r.string() if cflags & 0x80 else ""
        password = r.blob().decode(errors="replace") if cflags & 0x40 else ""
        if not client_id:
            client_id = f"auto-{uuid.uuid4().hex[:10]}"

        lock_key = f"{ip}|{username}"
        if self.banned_until.get(lock_key, 0) > time.time():
            self.security_event("locked_account_connect", "medium",
                                f"Connection attempt for locked account '{username}' from {ip} refused",
                                dedupe_key=f"locked|{lock_key}", source_ip=ip, client_id=client_id,
                                device_id=username if username and not username.startswith("svc-") else None)
            writer.write(packet(CONNACK, 0, bytes([0, 5])))
            await writer.drain()
            writer.close()
            return None
        ident, rc, reason = await asyncio.to_thread(self._authenticate_sync, username, password) if username else (None, 5, "no credentials")
        if ident is None:
            self.stats["auth_failures"] += 1
            now = time.time()
            fails = self.auth_failures[ip]
            fails.append(now)
            n = sum(1 for t in fails if now - t < 60)
            device_id = username if username and not username.startswith("svc-") else None
            if rc == 5 and "blocked" in reason:
                self.security_event("blocked_device_connect", "medium",
                                    f"Blocked device '{username}' tried to connect from {ip}",
                                    dedupe_key=f"blocked|{username}",
                                    device_id=device_id, client_id=client_id, source_ip=ip)
            elif n >= 5:
                loopback = ip in ("127.0.0.1", "::1")
                self.banned_until[f"{ip}|{username}" if loopback else ip] = now + 300
                self.security_event("brute_force_attack", "critical",
                                    f"{n} failed MQTT logins from {ip} within 60 s - "
                                    + (f"account '{username}' locked for this source" if loopback else "IP banned")
                                    + " for 5 minutes",
                                    device_id=device_id, client_id=client_id, source_ip=ip, attempts=n,
                                    last_username=username)
                fails.clear()
            else:
                self.security_event("auth_failure", "low",
                                    f"MQTT authentication failed for '{username or '<anonymous>'}' from {ip}: {reason}",
                                    device_id=device_id, client_id=client_id, source_ip=ip)
            writer.write(packet(CONNACK, 0, bytes([0, rc])))
            await writer.drain()
            writer.close()
            return None

        existing = self.sessions.get(client_id)
        if existing:
            log.info("client id takeover: %s", client_id)
            self._close(existing, publish_will=False)
        sess = Session(client_id=client_id, identity=ident, writer=writer, peer_ip=ip, keepalive=keepalive, will=will)
        self.sessions[client_id] = sess
        writer.write(packet(CONNACK, 0, b"\x00\x00"))
        await writer.drain()
        log.info("client connected: %s user=%s role=%s ip=%s tls=%s", client_id, ident.username, ident.role, ip,
                 writer.get_extra_info("ssl_object") is not None)
        return sess

    def _on_publish(self, sess: Session, flags: int, body: bytes) -> None:
        qos, retain = (flags >> 1) & 0x03, bool(flags & 0x01)
        r = _Reader(body)
        topic = r.string()
        pid = r.u16() if qos else None
        payload = r.rest()
        self.stats["messages_received"] += 1
        if qos == 1:
            sess.writer.write(packet(PUBACK, 0, struct.pack("!H", pid)))
        elif qos == 2:
            sess.writer.write(packet(PUBREC, 0, struct.pack("!H", pid)))
        if "+" in topic or "#" in topic or not topic:
            raise ValueError("wildcards are not allowed in PUBLISH topics")

        if topic == BROKER_CONTROL_TOPIC and sess.identity.role == "backend":
            self._on_control(payload)
            return
        if not self.can_publish(sess.identity, topic):
            sess.acl_violations += 1
            self.stats["acl_denied"] += 1
            self.security_event("acl_violation_publish", "high",
                                f"'{sess.identity.username}' attempted to publish to unauthorised topic '{topic}'",
                                device_id=sess.identity.username if sess.identity.role == "device" else None,
                                client_id=sess.client_id, source_ip=sess.peer_ip, topic=topic)
            if sess.acl_violations >= 5:
                self._close(sess, publish_will=False)
            return
        self.route(topic, payload, min(qos, 1), retain)

    def _on_subscribe(self, sess: Session, body: bytes) -> None:
        r = _Reader(body)
        pid = r.u16()
        codes = []
        while r.i < len(r.d):
            f, q = r.string(), r.u8() & 0x03
            if not valid_filter(f):
                codes.append(0x80)
                continue
            if not self.can_subscribe(sess.identity, f):
                codes.append(0x80)
                wildcard = "#" in f or "+" in f
                self.security_event("topic_scanning" if wildcard else "acl_violation_subscribe",
                                    "high" if wildcard else "medium",
                                    f"'{sess.identity.username}' attempted to subscribe to unauthorised filter '{f}'",
                                    device_id=sess.identity.username if sess.identity.role == "device" else None,
                                    client_id=sess.client_id, source_ip=sess.peer_ip, filter=f)
                continue
            granted = min(q, 1)
            sess.subscriptions[f] = granted
            codes.append(granted)
            for topic, (payload, rq) in list(self.retained.items()):
                if topic_matches(f, topic):
                    self.deliver(sess, topic, payload, min(rq, granted), retain=True)
        sess.writer.write(packet(SUBACK, 0, struct.pack("!H", pid) + bytes(codes)))

    def _on_unsubscribe(self, sess: Session, body: bytes) -> None:
        r = _Reader(body)
        pid = r.u16()
        while r.i < len(r.d):
            sess.subscriptions.pop(r.string(), None)
        sess.writer.write(packet(UNSUBACK, 0, struct.pack("!H", pid)))

    def _on_control(self, payload: bytes) -> None:
        try:
            cmd = json.loads(payload)
        except json.JSONDecodeError:
            return
        if cmd.get("action") == "unlock_device":
            device_id = cmd.get("device_id", "")
            for key in [k for k in self.banned_until if k.endswith(f"|{device_id}")]:
                del self.banned_until[key]
            log.info("lockouts cleared for %s", device_id)
        elif cmd.get("action") == "disconnect_device":
            device_id = cmd.get("device_id")
            for sess in list(self.sessions.values()):
                if sess.identity.username == device_id:
                    log.warning("disconnecting blocked device %s", device_id)
                    self._close(sess, publish_will=True)

    # ------------------------------------------------------------------ periodic stats
    async def stats_loop(self) -> None:
        while True:
            await asyncio.sleep(10)
            devices = sorted({s.identity.username for s in self.sessions.values() if s.identity.role == "device"})
            payload = json.dumps({
                "ts": time.time(), "uptime_s": int(time.time() - self.started),
                "clients_connected": len(self.sessions), "devices_connected": devices,
                "banned": [k for k, t in self.banned_until.items() if t > time.time()],
                **self.stats,
            }).encode()
            self.route(STATS_TOPIC, payload, qos=0, retain=True)

    async def serve(self) -> None:
        servers = []
        s = self.s
        if s.server_cert.exists() and s.server_key.exists():
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(s.server_cert, s.server_key)
            servers.append(await asyncio.start_server(self.handle, s.broker_bind, s.mqtt_tls_port, ssl=ctx))
            log.info("TLS listener on %s:%d", s.broker_bind, s.mqtt_tls_port)
        else:
            log.error("TLS certificates missing in %s - run: python -m intellimaintain.broker.certs", s.certs_dir)
        if s.broker_allow_plaintext or not servers:
            servers.append(await asyncio.start_server(self.handle, s.broker_bind, s.mqtt_plain_port))
            log.warning("PLAINTEXT listener on %s:%d (bench testing only)", s.broker_bind, s.mqtt_plain_port)
        asyncio.create_task(self.stats_loop())
        await asyncio.gather(*(srv.serve_forever() for srv in servers))


def main() -> None:
    s = get_settings()
    setup_logging("broker", s.log_level)
    init_db()
    try:
        asyncio.run(SecureBroker().serve())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
