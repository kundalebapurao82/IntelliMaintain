"""Generate a private CA and a TLS server certificate for the MQTT broker.

The server certificate includes every local IPv4 address and hostname as Subject
Alternative Names so that ESP32 / Raspberry Pi nodes on the LAN can verify the broker.
Copy `certs/ca.crt` onto each device (see hardware/ docs). Private keys never leave the
server.

Usage:  python -m intellimaintain.broker.certs [--san 192.168.1.50] [--force]
"""
from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import socket
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def _local_names() -> tuple[set[str], set[str]]:
    dns = {"localhost", socket.gethostname()}
    ips = {"127.0.0.1"}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except socket.gaierror:
        pass
    try:  # primary outbound interface
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    return dns, ips


def _write_key(key, path: Path) -> None:
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                       serialization.NoEncryption()))


def generate(certs_dir: Path, extra_sans: list[str] | None = None, force: bool = False) -> None:
    certs_dir.mkdir(parents=True, exist_ok=True)
    ca_crt, ca_key = certs_dir / "ca.crt", certs_dir / "ca.key"
    srv_crt, srv_key = certs_dir / "server.crt", certs_dir / "server.key"
    if srv_crt.exists() and ca_crt.exists() and not force:
        print(f"certificates already exist in {certs_dir} (use --force to regenerate)")
        return
    now = dt.datetime.now(dt.timezone.utc)

    # ---- CA (ECDSA P-256: fast handshakes on ESP32 mbedTLS)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "IntelliMaintain"),
                      x509.NameAttribute(NameOID.COMMON_NAME, "IntelliMaintain Root CA")])
    ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
          .not_valid_after(now + dt.timedelta(days=3650))
          .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                       content_commitment=False, key_encipherment=False, data_encipherment=False,
                                       key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
          .sign(key, hashes.SHA256()))
    _write_key(key, ca_key)
    ca_crt.write_bytes(ca.public_bytes(serialization.Encoding.PEM))

    # ---- server certificate
    dns, ips = _local_names()
    for san in extra_sans or []:
        try:
            ipaddress.ip_address(san)
            ips.add(san)
        except ValueError:
            dns.add(san)
    skey = ec.generate_private_key(ec.SECP256R1())
    sans = [x509.DNSName(d) for d in sorted(dns)] + [x509.IPAddress(ipaddress.ip_address(i)) for i in sorted(ips)]
    srv = (x509.CertificateBuilder()
           .subject_name(x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "IntelliMaintain"),
                                    x509.NameAttribute(NameOID.COMMON_NAME, "intellimaintain-broker")]))
           .issuer_name(ca.subject).public_key(skey.public_key()).serial_number(x509.random_serial_number())
           .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=825))
           .add_extension(x509.SubjectAlternativeName(sans), critical=False)
           .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
           .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
           .sign(key, hashes.SHA256()))
    _write_key(skey, srv_key)
    srv_crt.write_bytes(srv.public_bytes(serialization.Encoding.PEM))
    print(f"generated CA + server certificate in {certs_dir}")
    print(f"  SANs: {', '.join(sorted(dns) + sorted(ips))}")


def main() -> None:
    from intellimaintain.common.config import get_settings

    ap = argparse.ArgumentParser()
    ap.add_argument("--san", action="append", default=[], help="extra IP/DNS name for the server cert")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    generate(get_settings().certs_dir, args.san, args.force)


if __name__ == "__main__":
    main()
