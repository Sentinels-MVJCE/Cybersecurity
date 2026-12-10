"""Ed25519 manifest digital signing and verification utilities."""

from __future__ import annotations

import base64
import hashlib

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

SIGNING_ALGORITHM = "Ed25519"


class SigningKeyError(Exception):
    """Raised when an Ed25519 signing key is missing or malformed."""


def generate_ed25519_keypair() -> tuple[str, str]:
    """Generate a fresh 32-byte Ed25519 keypair returning (private_b64, public_b64)."""
    priv = Ed25519PrivateKey.generate()
    priv_bytes = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_bytes = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return (
        base64.b64encode(priv_bytes).decode("ascii"),
        base64.b64encode(pub_bytes).decode("ascii"),
    )


def derive_public_key_b64(private_key_b64: str) -> str:
    """Derive the raw base64 Ed25519 public key from a base64 private key."""
    try:
        raw = base64.b64decode(private_key_b64.encode("ascii"), validate=True)
        priv = Ed25519PrivateKey.from_private_bytes(raw)
        pub_bytes = priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        return base64.b64encode(pub_bytes).decode("ascii")
    except Exception as exc:
        raise SigningKeyError("Invalid Ed25519 signing private key") from exc


def compute_public_key_fingerprint(public_key_b64: str) -> str:
    """Return SHA-256 hex digest of raw Ed25519 public key bytes."""
    raw = base64.b64decode(public_key_b64.encode("ascii"), validate=True)
    return hashlib.sha256(raw).hexdigest()


def sign_manifest_bytes(manifest_bytes: bytes, *, private_key_b64: str) -> bytes:
    """Produce a 64-byte Ed25519 signature over canonical UTF-8 manifest bytes."""
    try:
        raw = base64.b64decode(private_key_b64.encode("ascii"), validate=True)
        priv = Ed25519PrivateKey.from_private_bytes(raw)
    except Exception as exc:
        raise SigningKeyError("Invalid Ed25519 signing private key") from exc
    return priv.sign(manifest_bytes)


def verify_manifest_signature(
    manifest_bytes: bytes,
    signature_bytes: bytes,
    *,
    public_key_b64: str,
) -> bool:
    """Verify an Ed25519 signature over canonical manifest bytes."""
    try:
        pub_raw = base64.b64decode(public_key_b64.encode("ascii"), validate=True)
        if len(pub_raw) != 32 or len(signature_bytes) != 64:
            return False
        pub = Ed25519PublicKey.from_public_bytes(pub_raw)
        pub.verify(signature_bytes, manifest_bytes)
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False
