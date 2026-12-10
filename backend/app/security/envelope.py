"""AES-256-GCM envelope encryption using X25519 ECDH + HKDF-SHA256."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MASTER_CHECK_CONTEXT = b"sentinel-master-x25519-check-v1"
HKDF_INFO = b"sentinel-dek-wrap-v1"


class EnvelopeDecryptionError(Exception):
    """Raised when unwrapping or decrypting an examination package fails."""


@dataclass(frozen=True)
class SealedPackage:
    ephemeral_pub_b64: str
    wrapped_dek_b64: str
    wrap_nonce_b64: str
    ciphertext_b64: str
    payload_nonce_b64: str
    watermark_sha256: str


def _b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64d(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"))


def generate_master_keypair() -> tuple[bytes, bytes, str]:
    """Generate a 32-byte X25519 master private key, its public key, and HMAC check value."""
    priv = X25519PrivateKey.generate()
    priv_bytes = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_bytes = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    check_hmac = hmac.new(priv_bytes, MASTER_CHECK_CONTEXT, hashlib.sha256).hexdigest()
    return priv_bytes, pub_bytes, check_hmac


def verify_master_private_key(priv_bytes: bytes, expected_check_hmac: str) -> bool:
    """Verify reconstructed master private key against its stored HMAC commitment."""
    if len(priv_bytes) != 32:
        return False
    actual = hmac.new(priv_bytes, MASTER_CHECK_CONTEXT, hashlib.sha256).hexdigest()
    return hmac.compare_digest(actual, expected_check_hmac)


def _derive_kek(shared_secret: bytes) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=HKDF_INFO,
    ).derive(shared_secret)


def seal_paper_package(
    *,
    master_public_key_b64: str,
    paper_payload_json: str,
    centre_code: str,
    paper_id: int,
) -> SealedPackage:
    """Encrypt a paper payload with a fresh AES-256-GCM DEK and wrap DEK to the master public key."""
    master_pub = X25519PublicKey.from_public_bytes(_b64d(master_public_key_b64))
    dek = AESGCM.generate_key(bit_length=256)
    payload_nonce = os.urandom(12)
    payload_aad = f"paper:{paper_id}:centre:{centre_code}".encode("utf-8")

    watermark_sha256 = hashlib.sha256(
        f"{paper_id}:{centre_code}:{paper_payload_json}".encode("utf-8")
    ).hexdigest()

    ciphertext = AESGCM(dek).encrypt(
        payload_nonce,
        paper_payload_json.encode("utf-8"),
        payload_aad,
    )

    ephemeral_priv = X25519PrivateKey.generate()
    ephemeral_pub_bytes = ephemeral_priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    kek = _derive_kek(ephemeral_priv.exchange(master_pub))
    wrap_nonce = os.urandom(12)
    wrap_aad = f"wrap:paper:{paper_id}:centre:{centre_code}".encode("utf-8")
    wrapped_dek = AESGCM(kek).encrypt(wrap_nonce, dek, wrap_aad)

    return SealedPackage(
        ephemeral_pub_b64=_b64e(ephemeral_pub_bytes),
        wrapped_dek_b64=_b64e(wrapped_dek),
        wrap_nonce_b64=_b64e(wrap_nonce),
        ciphertext_b64=_b64e(ciphertext),
        payload_nonce_b64=_b64e(payload_nonce),
        watermark_sha256=watermark_sha256,
    )


def unseal_paper_package(
    *,
    master_private_bytes: bytes,
    sealed: SealedPackage,
    centre_code: str,
    paper_id: int,
) -> str:
    """Unwrap DEK using reconstructed master private key and decrypt paper package."""
    try:
        master_priv = X25519PrivateKey.from_private_bytes(master_private_bytes)
        ephemeral_pub = X25519PublicKey.from_public_bytes(
            _b64d(sealed.ephemeral_pub_b64)
        )
        kek = _derive_kek(master_priv.exchange(ephemeral_pub))
        wrap_aad = f"wrap:paper:{paper_id}:centre:{centre_code}".encode("utf-8")
        dek = AESGCM(kek).decrypt(
            _b64d(sealed.wrap_nonce_b64),
            _b64d(sealed.wrapped_dek_b64),
            wrap_aad,
        )
        payload_aad = f"paper:{paper_id}:centre:{centre_code}".encode("utf-8")
        plaintext = AESGCM(dek).decrypt(
            _b64d(sealed.payload_nonce_b64),
            _b64d(sealed.ciphertext_b64),
            payload_aad,
        )
        return plaintext.decode("utf-8")
    except (InvalidTag, ValueError) as exc:
        raise EnvelopeDecryptionError(
            "Failed to unwrap or authenticate sealed examination package"
        ) from exc
