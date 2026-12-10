"""AES-256-GCM envelope encryption using X25519 ECDH + HKDF-SHA256."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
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


@dataclass(frozen=True)
class Phase3BEnvelopeResult:
    ephemeral_pub_b64: str
    wrapped_dek_b64: str
    wrap_nonce_b64: str
    payload_nonce: bytes
    ciphertext: bytes
    recipient_key_ref: str
    aad_context: dict[str, object]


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


def verify_master_private_and_public_key(
    priv_bytes: bytes | bytearray,
    *,
    expected_public_key_b64: str,
    expected_check_hmac: str,
) -> bool:
    """Verify reconstructed X25519 private key by deriving its public key AND checking HMAC."""
    raw = bytes(priv_bytes)
    if len(raw) != 32:
        return False
    try:
        priv = X25519PrivateKey.from_private_bytes(raw)
        derived_pub = priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        expected_pub = _b64d(expected_public_key_b64)
        pub_ok = hmac.compare_digest(derived_pub, expected_pub)
        hmac_ok = verify_master_private_key(raw, expected_check_hmac)
        return pub_ok and hmac_ok
    except Exception:
        return False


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


def build_phase3b_aad_context(
    *,
    centre_id: str,
    session_id: str,
    assignment_id: str,
    paper_id: str,
    paper_batch_id: str,
    package_id: str,
    package_version: int,
    format_version: str,
) -> dict[str, object]:
    """Build deterministic AAD binding context covering all required Phase 3B identifiers."""
    return {
        "assignment_id": assignment_id,
        "centre_id": centre_id,
        "format_version": format_version,
        "package_id": package_id,
        "package_version": int(package_version),
        "paper_batch_id": paper_batch_id,
        "paper_id": paper_id,
        "session_id": session_id,
    }


def serialize_phase3b_aad(
    aad_context: dict[str, object], *, purpose: str
) -> bytes:
    """Canonical UTF-8 AAD bytes used for AES-256-GCM encryption and DEK wrapping."""
    payload = {"aad": aad_context, "purpose": purpose}
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")


def compute_recipient_key_ref(master_public_key_b64: str) -> str:
    """Compute stable non-secret identifier for the recipient X25519 master key."""
    digest = hashlib.sha256(_b64d(master_public_key_b64)).hexdigest()[:16]
    return f"system-master-x25519-{digest}"


def _wipe_bytearray(buf: bytearray | None) -> None:
    if buf is not None:
        for i in range(len(buf)):
            buf[i] = 0


def seal_phase3b_package_bytes(
    *,
    master_public_key_b64: str,
    plaintext_buffer: bytearray,
    centre_id: str,
    session_id: str,
    assignment_id: str,
    paper_id: str,
    paper_batch_id: str,
    package_id: str,
    package_version: int,
    format_version: str,
) -> Phase3BEnvelopeResult:
    """Encrypt an in-memory delivery payload with a fresh 256-bit DEK and wrap DEK via X25519+HKDF."""
    dek_buf: bytearray | None = None
    kek_buf: bytearray | None = None
    shared_buf: bytearray | None = None
    try:
        master_pub = X25519PublicKey.from_public_bytes(_b64d(master_public_key_b64))
        aad_context = build_phase3b_aad_context(
            centre_id=centre_id,
            session_id=session_id,
            assignment_id=assignment_id,
            paper_id=paper_id,
            paper_batch_id=paper_batch_id,
            package_id=package_id,
            package_version=package_version,
            format_version=format_version,
        )
        payload_aad = serialize_phase3b_aad(aad_context, purpose="paper_payload")
        wrap_aad = serialize_phase3b_aad(aad_context, purpose="dek_wrap")

        dek_buf = bytearray(AESGCM.generate_key(bit_length=256))
        payload_nonce = os.urandom(12)
        ciphertext = AESGCM(bytes(dek_buf)).encrypt(
            payload_nonce,
            bytes(plaintext_buffer),
            payload_aad,
        )

        ephemeral_priv = X25519PrivateKey.generate()
        ephemeral_pub_bytes = ephemeral_priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        shared_buf = bytearray(ephemeral_priv.exchange(master_pub))
        kek_buf = bytearray(_derive_kek(bytes(shared_buf)))
        wrap_nonce = os.urandom(12)
        wrapped_dek = AESGCM(bytes(kek_buf)).encrypt(
            wrap_nonce,
            bytes(dek_buf),
            wrap_aad,
        )

        return Phase3BEnvelopeResult(
            ephemeral_pub_b64=_b64e(ephemeral_pub_bytes),
            wrapped_dek_b64=_b64e(wrapped_dek),
            wrap_nonce_b64=_b64e(wrap_nonce),
            payload_nonce=payload_nonce,
            ciphertext=ciphertext,
            recipient_key_ref=compute_recipient_key_ref(master_public_key_b64),
            aad_context=aad_context,
        )
    finally:
        _wipe_bytearray(dek_buf)
        _wipe_bytearray(kek_buf)
        _wipe_bytearray(shared_buf)
        _wipe_bytearray(plaintext_buffer)


def unwrap_and_decrypt_phase3b_package(
    *,
    master_private_bytes: bytes | bytearray,
    wrapped_key_block: dict[str, object],
    payload_nonce: bytes,
    ciphertext: bytes,
    centre_id: str,
    session_id: str,
    assignment_id: str,
    paper_id: str,
    paper_batch_id: str,
    package_id: str,
    package_version: int,
    format_version: str,
) -> bytearray:
    """Unwrap DEK via X25519+HKDF and decrypt Phase 3B payload in memory using strict AAD binding."""
    shared_buf: bytearray | None = None
    kek_buf: bytearray | None = None
    dek_buf: bytearray | None = None
    try:
        aad_context = build_phase3b_aad_context(
            centre_id=centre_id,
            session_id=session_id,
            assignment_id=assignment_id,
            paper_id=paper_id,
            paper_batch_id=paper_batch_id,
            package_id=package_id,
            package_version=package_version,
            format_version=format_version,
        )
        if wrapped_key_block.get("aad_context") != aad_context:
            raise EnvelopeDecryptionError("Wrapped-key AAD context mismatch")

        master_priv = X25519PrivateKey.from_private_bytes(bytes(master_private_bytes))
        ephemeral_pub = X25519PublicKey.from_public_bytes(
            _b64d(str(wrapped_key_block["ephemeral_pub_b64"]))
        )
        shared_buf = bytearray(master_priv.exchange(ephemeral_pub))
        kek_buf = bytearray(_derive_kek(bytes(shared_buf)))
        wrap_aad = serialize_phase3b_aad(aad_context, purpose="dek_wrap")
        dek_buf = bytearray(
            AESGCM(bytes(kek_buf)).decrypt(
                _b64d(str(wrapped_key_block["wrap_nonce_b64"])),
                _b64d(str(wrapped_key_block["wrapped_dek_b64"])),
                wrap_aad,
            )
        )
        payload_aad = serialize_phase3b_aad(aad_context, purpose="paper_payload")
        plaintext = AESGCM(bytes(dek_buf)).decrypt(
            payload_nonce,
            ciphertext,
            payload_aad,
        )
        return bytearray(plaintext)
    except (InvalidTag, ValueError, KeyError, TypeError) as exc:
        raise EnvelopeDecryptionError(
            "Failed to unwrap DEK or decrypt AAD-bound SEP3B package"
        ) from exc
    finally:
        _wipe_bytearray(shared_buf)
        _wipe_bytearray(kek_buf)
        _wipe_bytearray(dek_buf)


@dataclass(frozen=True)
class GenericSealedBlob:
    ephemeral_pub_b64: str | None
    wrapped_dek_b64: str
    wrap_nonce_b64: str
    payload_nonce_b64: str
    ciphertext_b64: str
    recipient_key_ref: str


def _derive_purpose_kek(shared_secret: bytes, *, info: bytes) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=info,
    ).derive(shared_secret)


def seal_blob_to_master_pub(
    *,
    master_public_key_b64: str,
    plaintext_bytes: bytes,
    aad_bytes: bytes,
    hkdf_info: bytes,
) -> GenericSealedBlob:
    """Encrypt bytes with a fresh 256-bit DEK and wrap DEK via X25519+HKDF to master public key."""
    dek_buf: bytearray | None = None
    shared_buf: bytearray | None = None
    kek_buf: bytearray | None = None
    try:
        master_pub = X25519PublicKey.from_public_bytes(_b64d(master_public_key_b64))
        dek_buf = bytearray(AESGCM.generate_key(bit_length=256))
        payload_nonce = os.urandom(12)
        ciphertext = AESGCM(bytes(dek_buf)).encrypt(
            payload_nonce, plaintext_bytes, aad_bytes
        )
        ephemeral_priv = X25519PrivateKey.generate()
        ephemeral_pub_bytes = ephemeral_priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        shared_buf = bytearray(ephemeral_priv.exchange(master_pub))
        kek_buf = bytearray(_derive_purpose_kek(bytes(shared_buf), info=hkdf_info))
        wrap_nonce = os.urandom(12)
        wrapped_dek = AESGCM(bytes(kek_buf)).encrypt(
            wrap_nonce, bytes(dek_buf), aad_bytes
        )
        return GenericSealedBlob(
            ephemeral_pub_b64=_b64e(ephemeral_pub_bytes),
            wrapped_dek_b64=_b64e(wrapped_dek),
            wrap_nonce_b64=_b64e(wrap_nonce),
            payload_nonce_b64=_b64e(payload_nonce),
            ciphertext_b64=_b64e(ciphertext),
            recipient_key_ref=compute_recipient_key_ref(master_public_key_b64),
        )
    finally:
        _wipe_bytearray(dek_buf)
        _wipe_bytearray(shared_buf)
        _wipe_bytearray(kek_buf)


def unwrap_blob_with_master_priv(
    *,
    master_private_bytes: bytes | bytearray,
    ephemeral_pub_b64: str,
    wrapped_dek_b64: str,
    wrap_nonce_b64: str,
    payload_nonce_b64: str,
    ciphertext_b64: str,
    aad_bytes: bytes,
    hkdf_info: bytes,
) -> bytearray:
    """Unwrap DEK using reconstructed X25519 master private key and decrypt AES-256-GCM blob."""
    shared_buf: bytearray | None = None
    kek_buf: bytearray | None = None
    dek_buf: bytearray | None = None
    try:
        master_priv = X25519PrivateKey.from_private_bytes(bytes(master_private_bytes))
        ephemeral_pub = X25519PublicKey.from_public_bytes(_b64d(ephemeral_pub_b64))
        shared_buf = bytearray(master_priv.exchange(ephemeral_pub))
        kek_buf = bytearray(_derive_purpose_kek(bytes(shared_buf), info=hkdf_info))
        dek_buf = bytearray(
            AESGCM(bytes(kek_buf)).decrypt(
                _b64d(wrap_nonce_b64), _b64d(wrapped_dek_b64), aad_bytes
            )
        )
        plaintext = AESGCM(bytes(dek_buf)).decrypt(
            _b64d(payload_nonce_b64), _b64d(ciphertext_b64), aad_bytes
        )
        return bytearray(plaintext)
    except (InvalidTag, ValueError, TypeError) as exc:
        raise EnvelopeDecryptionError("Failed to unwrap or decrypt sealed blob") from exc
    finally:
        _wipe_bytearray(shared_buf)
        _wipe_bytearray(kek_buf)
        _wipe_bytearray(dek_buf)


def seal_blob_with_hkdf_key(
    *,
    base_secret: bytes,
    plaintext_bytes: bytes,
    aad_bytes: bytes,
    hkdf_info: bytes,
    recipient_key_ref: str,
) -> GenericSealedBlob:
    """Encrypt bytes with a fresh 256-bit DEK and wrap DEK using a server-env HKDF transport key."""
    dek_buf: bytearray | None = None
    kek_buf: bytearray | None = None
    try:
        dek_buf = bytearray(AESGCM.generate_key(bit_length=256))
        payload_nonce = os.urandom(12)
        ciphertext = AESGCM(bytes(dek_buf)).encrypt(
            payload_nonce, plaintext_bytes, aad_bytes
        )
        kek_buf = bytearray(_derive_purpose_kek(base_secret, info=hkdf_info))
        wrap_nonce = os.urandom(12)
        wrapped_dek = AESGCM(bytes(kek_buf)).encrypt(
            wrap_nonce, bytes(dek_buf), aad_bytes
        )
        return GenericSealedBlob(
            ephemeral_pub_b64=None,
            wrapped_dek_b64=_b64e(wrapped_dek),
            wrap_nonce_b64=_b64e(wrap_nonce),
            payload_nonce_b64=_b64e(payload_nonce),
            ciphertext_b64=_b64e(ciphertext),
            recipient_key_ref=recipient_key_ref,
        )
    finally:
        _wipe_bytearray(dek_buf)
        _wipe_bytearray(kek_buf)


def unwrap_blob_with_hkdf_key(
    *,
    base_secret: bytes,
    wrapped_dek_b64: str,
    wrap_nonce_b64: str,
    payload_nonce_b64: str,
    ciphertext_b64: str,
    aad_bytes: bytes,
    hkdf_info: bytes,
) -> bytearray:
    """Unwrap DEK via server-env HKDF transport key and decrypt AES-256-GCM payload."""
    kek_buf: bytearray | None = None
    dek_buf: bytearray | None = None
    try:
        kek_buf = bytearray(_derive_purpose_kek(base_secret, info=hkdf_info))
        dek_buf = bytearray(
            AESGCM(bytes(kek_buf)).decrypt(
                _b64d(wrap_nonce_b64), _b64d(wrapped_dek_b64), aad_bytes
            )
        )
        plaintext = AESGCM(bytes(dek_buf)).decrypt(
            _b64d(payload_nonce_b64), _b64d(ciphertext_b64), aad_bytes
        )
        return bytearray(plaintext)
    except (InvalidTag, ValueError, TypeError) as exc:
        raise EnvelopeDecryptionError("Failed to unwrap or decrypt transport blob") from exc
    finally:
        _wipe_bytearray(kek_buf)
        _wipe_bytearray(dek_buf)
