"""Generate offline local Root CA and per-centre SAN TLS certificate for LAN HTTPS deployment."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import ipaddress
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def generate_lan_pki(
    *,
    output_dir: Path,
    centre_code: str = "CEN-LAN",
    lan_ips: tuple[str, ...] = ("127.0.0.1",),
    hostnames: tuple[str, ...] = ("localhost",),
    ca_days: int = 1825,
    server_days: int = 90,
) -> dict[str, Path]:
    """Create a local offline Root CA and a SAN-enabled server certificate signed by that CA."""
    output_dir.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)

    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=3072)
    ca_name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SentinelExam Offline Authority"),
            x509.NameAttribute(NameOID.COMMON_NAME, f"SentinelExam Local Root CA ({centre_code})"),
        ]
    )
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=ca_days))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    srv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    srv_name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SentinelExam Centre Server"),
            x509.NameAttribute(NameOID.COMMON_NAME, hostnames[0] if hostnames else "localhost"),
        ]
    )
    san_entries: list[x509.GeneralName] = [
        x509.DNSName(h.strip()) for h in hostnames if h.strip()
    ]
    for ip_str in lan_ips:
        if ip_str.strip():
            san_entries.append(x509.IPAddress(ipaddress.ip_address(ip_str.strip())))

    srv_cert = (
        x509.CertificateBuilder()
        .subject_name(srv_name)
        .issuer_name(ca_name)
        .public_key(srv_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=server_days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    ca_key_path = output_dir / "ca-key.pem"
    ca_cert_path = output_dir / "ca-cert.pem"
    srv_key_path = output_dir / "server-key.pem"
    srv_cert_path = output_dir / "server-cert.pem"

    ca_key_path.write_bytes(
        ca_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    ca_cert_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    srv_key_path.write_bytes(
        srv_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    srv_cert_path.write_bytes(srv_cert.public_bytes(serialization.Encoding.PEM))

    return {
        "ca_key": ca_key_path,
        "ca_cert": ca_cert_path,
        "server_key": srv_key_path,
        "server_cert": srv_cert_path,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate local Root CA and SAN TLS cert for offline exam centre LAN."
    )
    parser.add_argument("--out-dir", default="certs", help="Output certificate directory")
    parser.add_argument("--centre-code", default="CEN-LAN", help="Centre code label")
    parser.add_argument(
        "--lan-ip",
        action="append",
        dest="lan_ips",
        default=[],
        help="LAN IP for SAN (repeatable; 127.0.0.1 included automatically)",
    )
    parser.add_argument(
        "--hostname",
        action="append",
        dest="hostnames",
        default=[],
        help="LAN DNS hostname for SAN (repeatable; localhost included automatically)",
    )
    parser.add_argument("--server-days", type=int, default=90, help="Server cert lifetime in days")
    args = parser.parse_args()

    ips = tuple(dict.fromkeys(["127.0.0.1", *args.lan_ips]))
    hosts = tuple(dict.fromkeys(["localhost", *args.hostnames]))
    paths = generate_lan_pki(
        output_dir=Path(args.out_dir),
        centre_code=args.centre_code,
        lan_ips=ips,
        hostnames=hosts,
        server_days=args.server_days,
    )
    for label, path in paths.items():
        print(f"{label}: {path}")


if __name__ == "__main__":
    main()
