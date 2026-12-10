"""Base32 Centre Authorization Code generation, checksum validation, and keyed HMAC verifier."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

CODE_VERSION = "V1"
TOKEN_ENTROPY_BYTES = 32  # 256 bits
CHECKSUM_BYTES = 5  # 40 bits (8 unpadded RFC 4648 Base32 chars for typo detection)
GROUP_SIZE = 5
_AUTH_HKDF_INFO = b"sentinel-centre-auth-hmac-v1"
_CHECKSUM_DOMAIN = b"SEP3C-AUTH-CSUM-V1:"


class AuthCodeFormatError(Exception):
    """Raised when a supplied centre authorization code has an invalid format or checksum."""


@dataclass(frozen=True)
class ParsedAuthCode:
    version: str
    token_bytes: bytes
    canonical_code: str


def resolve_auth_hmac_key(*, configured_key: str, jwt_secret_key: str) -> bytes:
    """Derive the 32-byte server HMAC key from CENTRE_AUTH_HMAC_KEY or HKDF subkey of JWT_SECRET_KEY."""
    cleaned = configured_key.strip()
    if cleaned:
        return hashlib.sha256(b"SEP3C-HMAC:" + cleaned.encode("utf-8")).digest()
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=_AUTH_HKDF_INFO,
    ).derive(jwt_secret_key.encode("utf-8"))


def _compute_checksum(token_bytes: bytes) -> bytes:
    return hashlib.sha256(_CHECKSUM_DOMAIN + token_bytes).digest()[:CHECKSUM_BYTES]


def _encode_base32_nopad(raw: bytes) -> str:
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def _decode_base32_nopad(text: str) -> bytes:
    pad_len = (-len(text)) % 8
    padded = text + ("=" * pad_len)
    return base64.b32decode(padded.encode("ascii"), casefold=False)


def _group_str(value: str, size: int = GROUP_SIZE) -> str:
    return "-".join(value[i : i + size] for i in range(0, len(value), size))


def generate_centre_auth_code() -> tuple[str, bytes]:
    """Generate a >=256-bit random Base32 grouped authorization code and its raw token bytes."""
    token_bytes = secrets.token_bytes(TOKEN_ENTROPY_BYTES)
    checksum_bytes = _compute_checksum(token_bytes)
    payload_b32 = _encode_base32_nopad(token_bytes)  # 52 chars
    checksum_b32 = _encode_base32_nopad(checksum_bytes)  # 8 chars
    formatted = f"{CODE_VERSION}-{_group_str(payload_b32)}-{checksum_b32}"
    return formatted, token_bytes


def parse_centre_auth_code(raw_code: str) -> ParsedAuthCode:
    """Normalize, Base32-decode, and checksum-validate a centre authorization code."""
    if not raw_code or not isinstance(raw_code, str):
        raise AuthCodeFormatError("Authorization code is required")

    cleaned = raw_code.strip().upper().replace(" ", "").replace("-", "")
    if not cleaned.startswith(CODE_VERSION):
        raise AuthCodeFormatError("Unsupported authorization code version")

    body = cleaned[len(CODE_VERSION) :]
    expected_b32_len = 52 + 8  # 32 bytes -> 52 b32 chars, 5 bytes -> 8 b32 chars
    if len(body) != expected_b32_len:
        raise AuthCodeFormatError("Malformed authorization code length")

    payload_b32 = body[:52]
    checksum_b32 = body[52:]
    try:
        token_bytes = _decode_base32_nopad(payload_b32)
        supplied_checksum = _decode_base32_nopad(checksum_b32)
    except Exception as exc:
        raise AuthCodeFormatError("Authorization code contains invalid Base32 characters") from exc

    if len(token_bytes) != TOKEN_ENTROPY_BYTES or len(supplied_checksum) != CHECKSUM_BYTES:
        raise AuthCodeFormatError("Invalid decoded authorization code length")

    # Verify checksum (constant-time comparison; typo detection only)
    expected_checksum = _compute_checksum(token_bytes)
    if not hmac.compare_digest(supplied_checksum, expected_checksum):
        raise AuthCodeFormatError("Authorization code checksum mismatch")

    canonical = f"{CODE_VERSION}-{_group_str(payload_b32)}-{checksum_b32}"
    return ParsedAuthCode(
        version=CODE_VERSION,
        token_bytes=token_bytes,
        canonical_code=canonical,
    )


def build_auth_binding_context(
    *,
    centre_public_id: str,
    session_public_id: str,
    assignment_public_id: str,
    package_version: int,
) -> bytes:
    """Build deterministic context string binding an auth code verifier to its exact deployment target."""
    return (
        f"v1|{centre_public_id}|{session_public_id}|{assignment_public_id}|{int(package_version)}"
    ).encode("utf-8")


def compute_auth_code_verifier_hmac(
    *,
    hmac_key: bytes,
    token_bytes: bytes,
    centre_public_id: str,
    session_public_id: str,
    assignment_public_id: str,
    package_version: int,
) -> str:
    """Compute context-bound HMAC-SHA256 hex verifier digest (never reversible to raw code)."""
    ctx = build_auth_binding_context(
        centre_public_id=centre_public_id,
        session_public_id=session_public_id,
        assignment_public_id=assignment_public_id,
        package_version=package_version,
    )
    msg = CODE_VERSION.encode("ascii") + b":" + token_bytes + b":" + ctx
    return hmac.new(hmac_key, msg, hashlib.sha256).hexdigest()


def verify_auth_code_verifier_hmac(
    *,
    hmac_key: bytes,
    expected_verifier_hmac: str,
    token_bytes: bytes,
    centre_public_id: str,
    session_public_id: str,
    assignment_public_id: str,
    package_version: int,
) -> bool:
    """Constant-time verification of a parsed authorization code against the bound stored HMAC."""
    candidate = compute_auth_code_verifier_hmac(
        hmac_key=hmac_key,
        token_bytes=token_bytes,
        centre_public_id=centre_public_id,
        session_public_id=session_public_id,
        assignment_public_id=assignment_public_id,
        package_version=package_version,
    )
    return hmac.compare_digest(candidate, expected_verifier_hmac)
