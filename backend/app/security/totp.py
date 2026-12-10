"""RFC 6238 TOTP (SHA-1, 6 digits, 30s step, +/-1 window), AES-256-GCM secret sealing, and recovery codes."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import struct
import time
from urllib.parse import quote

from app.core.auth import hash_password, verify_password
from app.security.envelope import seal_blob_with_hkdf_key, unwrap_blob_with_hkdf_key

TOTP_PERIOD_SECONDS = 30
TOTP_DIGITS = 6
TOTP_ISSUER = "SentinelExam"
TOTP_HKDF_INFO = b"sentinel-admin-totp-secret-v1"
RECOVERY_CODE_COUNT = 8


def generate_totp_secret_b32() -> str:
    """Generate a 160-bit random RFC 4648 Base32 secret (no padding)."""
    raw = secrets.token_bytes(20)
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def build_otpauth_uri(*, username: str, secret_b32: str, issuer: str = TOTP_ISSUER) -> str:
    """Build standard otpauth://totp URI for authenticator apps."""
    label = quote(f"{issuer}:{username}", safe=":")
    issuer_q = quote(issuer, safe="")
    return (
        f"otpauth://totp/{label}"
        f"?secret={secret_b32}&issuer={issuer_q}&algorithm=SHA1&digits={TOTP_DIGITS}&period={TOTP_PERIOD_SECONDS}"
    )


def _decode_b32_secret(secret_b32: str) -> bytes:
    cleaned = secret_b32.strip().upper().replace(" ", "")
    pad = (-len(cleaned)) % 8
    return base64.b32decode(cleaned + ("=" * pad), casefold=False)


def compute_totp_code(secret_b32: str, *, for_time: float | None = None, step_offset: int = 0) -> str:
    """Compute a 6-digit RFC 6238 HMAC-SHA1 code for the given Unix timestamp and step offset."""
    t = int(for_time if for_time is not None else time.time())
    counter = (t // TOTP_PERIOD_SECONDS) + step_offset
    key = _decode_b32_secret(secret_b32)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10**TOTP_DIGITS)).zfill(TOTP_DIGITS)


def verify_totp_code(
    secret_b32: str,
    code: str,
    *,
    last_used_step: int | None = None,
    for_time: float | None = None,
    window: int = 1,
) -> int | None:
    """Verify 6-digit TOTP within +/-window steps and reject replay of already-used steps.

    Returns the matched integer time-step counter on success, or None on failure/replay.
    """
    cleaned = code.strip().replace(" ", "").replace("-", "")
    if not cleaned.isdigit() or len(cleaned) != TOTP_DIGITS:
        return None

    t = int(for_time if for_time is not None else time.time())
    base_step = t // TOTP_PERIOD_SECONDS
    matched_step: int | None = None

    for delta in range(-window, window + 1):
        step = base_step + delta
        if step < 0:
            continue
        expected = compute_totp_code(
            secret_b32, for_time=step * TOTP_PERIOD_SECONDS, step_offset=0
        )
        if hmac.compare_digest(cleaned, expected):
            matched_step = step
            break

    if matched_step is None:
        return None
    if last_used_step is not None and matched_step <= last_used_step:
        return None
    return matched_step


def encrypt_totp_secret(
    *,
    secret_b32: str,
    user_id: int,
    username: str,
    base_secret: bytes,
) -> str:
    """Seal TOTP secret at rest using existing AES-256-GCM envelope + HKDF helper."""
    aad = f"totp:{user_id}:{username}".encode("utf-8")
    sealed = seal_blob_with_hkdf_key(
        base_secret=base_secret,
        plaintext_bytes=secret_b32.encode("utf-8"),
        aad_bytes=aad,
        hkdf_info=TOTP_HKDF_INFO,
        recipient_key_ref=f"totp-user-{user_id}",
    )
    return json.dumps(
        {
            "wrapped_dek_b64": sealed.wrapped_dek_b64,
            "wrap_nonce_b64": sealed.wrap_nonce_b64,
            "payload_nonce_b64": sealed.payload_nonce_b64,
            "ciphertext_b64": sealed.ciphertext_b64,
            "recipient_key_ref": sealed.recipient_key_ref,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def decrypt_totp_secret(
    *,
    encrypted_blob_json: str,
    user_id: int,
    username: str,
    base_secret: bytes,
) -> bytearray:
    """Decrypt TOTP secret into a wipeable bytearray; caller should zero after verification."""
    blob = json.loads(encrypted_blob_json)
    aad = f"totp:{user_id}:{username}".encode("utf-8")
    return unwrap_blob_with_hkdf_key(
        base_secret=base_secret,
        wrapped_dek_b64=blob["wrapped_dek_b64"],
        wrap_nonce_b64=blob["wrap_nonce_b64"],
        payload_nonce_b64=blob["payload_nonce_b64"],
        ciphertext_b64=blob["ciphertext_b64"],
        aad_bytes=aad,
        hkdf_info=TOTP_HKDF_INFO,
    )


def generate_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> list[tuple[str, str]]:
    """Generate `count` one-time recovery codes as `(plaintext_display, argon2id_hash)` tuples."""
    codes: list[tuple[str, str]] = []
    for _ in range(count):
        raw = secrets.token_hex(6).upper()
        formatted = f"{raw[:4]}-{raw[4:8]}-{raw[8:12]}"
        codes.append((formatted, hash_password(formatted.replace("-", ""))))
    return codes


def verify_recovery_code_hash(candidate_code: str, stored_hash: str) -> bool:
    """Normalize hyphens/spaces/case and verify against stored Argon2id recovery code hash."""
    normalized = candidate_code.strip().upper().replace("-", "").replace(" ", "")
    if not normalized:
        return False
    return verify_password(normalized, stored_hash)
