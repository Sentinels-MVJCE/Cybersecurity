"""Pure binary SEP3B v1.0 encrypted package container encoder and parser (no DB/FastAPI deps)."""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass

MAGIC = b"SEP3B"
FORMAT_MAJOR = 1
FORMAT_MINOR = 0
FORMAT_VERSION = "1.0"
HEADER_STRUCT = struct.Struct(">5sBBIIIIQ")
HEADER_SIZE = HEADER_STRUCT.size  # 31 bytes
ED25519_SIG_LEN = 64
GCM_NONCE_LEN = 12
GCM_TAG_MIN_LEN = 16


class ContainerFormatError(Exception):
    """Raised when a SEP3B container fails structural, magic, version, or size checks."""


@dataclass(frozen=True)
class ParsedContainer:
    format_version: str
    manifest_bytes: bytes
    manifest: dict[str, object]
    signature_bytes: bytes
    wrapped_key_block_bytes: bytes
    wrapped_key_block: dict[str, object]
    payload_nonce: bytes
    ciphertext: bytes
    total_size: int


def canonical_json_bytes(payload: object) -> bytes:
    """Serialize payload into deterministic UTF-8 JSON bytes."""
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")


def encode_container(
    *,
    manifest_bytes: bytes,
    signature_bytes: bytes,
    wrapped_key_block_bytes: bytes,
    payload_nonce: bytes,
    ciphertext: bytes,
    max_bytes: int,
) -> bytes:
    """Encode manifest, signature, wrapped key block, nonce, and ciphertext into SEP3B v1.0 bytes."""
    if not manifest_bytes:
        raise ContainerFormatError("manifest_bytes cannot be empty")
    if len(signature_bytes) != ED25519_SIG_LEN:
        raise ContainerFormatError(f"Expected {ED25519_SIG_LEN}-byte Ed25519 signature")
    if not wrapped_key_block_bytes:
        raise ContainerFormatError("wrapped_key_block_bytes cannot be empty")
    if len(payload_nonce) != GCM_NONCE_LEN:
        raise ContainerFormatError(f"Expected {GCM_NONCE_LEN}-byte AES-GCM nonce")
    if len(ciphertext) < GCM_TAG_MIN_LEN:
        raise ContainerFormatError("Ciphertext too short to contain GCM authentication tag")

    header = HEADER_STRUCT.pack(
        MAGIC,
        FORMAT_MAJOR,
        FORMAT_MINOR,
        len(manifest_bytes),
        len(signature_bytes),
        len(wrapped_key_block_bytes),
        len(payload_nonce),
        len(ciphertext),
    )
    container = (
        header
        + manifest_bytes
        + signature_bytes
        + wrapped_key_block_bytes
        + payload_nonce
        + ciphertext
    )
    if len(container) > max_bytes:
        raise ContainerFormatError(
            f"Container size ({len(container)} bytes) exceeds max allowed ({max_bytes} bytes)"
        )
    return container


def parse_container(
    data: bytes, *, max_bytes: int | None = None
) -> ParsedContainer:
    """Parse and structurally validate a SEP3B v1.0 package container."""
    if max_bytes is not None and len(data) > max_bytes:
        raise ContainerFormatError(
            f"Container size ({len(data)} bytes) exceeds max allowed ({max_bytes} bytes)"
        )
    if len(data) < HEADER_SIZE:
        raise ContainerFormatError(
            f"Truncated container: expected at least {HEADER_SIZE} header bytes, got {len(data)}"
        )

    (
        magic,
        major,
        minor,
        manifest_len,
        sig_len,
        wrapped_key_len,
        nonce_len,
        ciphertext_len,
    ) = HEADER_STRUCT.unpack_from(data, 0)

    if magic != MAGIC:
        raise ContainerFormatError("Invalid container magic bytes (expected SEP3B)")
    if major != FORMAT_MAJOR or minor != FORMAT_MINOR:
        raise ContainerFormatError(f"Unsupported container format version {major}.{minor}")
    if manifest_len == 0 or wrapped_key_len == 0:
        raise ContainerFormatError("Container contains empty manifest or wrapped-key block")
    if sig_len != ED25519_SIG_LEN:
        raise ContainerFormatError(
            f"Invalid signature length {sig_len}; expected {ED25519_SIG_LEN}"
        )
    if nonce_len != GCM_NONCE_LEN:
        raise ContainerFormatError(
            f"Invalid payload nonce length {nonce_len}; expected {GCM_NONCE_LEN}"
        )
    if ciphertext_len < GCM_TAG_MIN_LEN:
        raise ContainerFormatError(
            f"Invalid ciphertext length {ciphertext_len}; expected >= {GCM_TAG_MIN_LEN}"
        )

    expected_total = (
        HEADER_SIZE
        + manifest_len
        + sig_len
        + wrapped_key_len
        + nonce_len
        + ciphertext_len
    )
    if len(data) != expected_total:
        raise ContainerFormatError(
            f"Container length mismatch: expected {expected_total} bytes, got {len(data)}"
        )

    cursor = HEADER_SIZE
    manifest_bytes = data[cursor : cursor + manifest_len]
    cursor += manifest_len
    signature_bytes = data[cursor : cursor + sig_len]
    cursor += sig_len
    wrapped_key_block_bytes = data[cursor : cursor + wrapped_key_len]
    cursor += wrapped_key_len
    payload_nonce = data[cursor : cursor + nonce_len]
    cursor += nonce_len
    ciphertext = data[cursor : cursor + ciphertext_len]

    try:
        manifest_obj = json.loads(manifest_bytes.decode("utf-8"))
        wrapped_obj = json.loads(wrapped_key_block_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ContainerFormatError(f"Corrupted JSON metadata inside container: {exc}") from exc

    if not isinstance(manifest_obj, dict) or not isinstance(wrapped_obj, dict):
        raise ContainerFormatError("Manifest and wrapped-key blocks must be JSON objects")

    return ParsedContainer(
        format_version=f"{major}.{minor}",
        manifest_bytes=manifest_bytes,
        manifest=manifest_obj,
        signature_bytes=signature_bytes,
        wrapped_key_block_bytes=wrapped_key_block_bytes,
        wrapped_key_block=wrapped_obj,
        payload_nonce=payload_nonce,
        ciphertext=ciphertext,
        total_size=len(data),
    )
