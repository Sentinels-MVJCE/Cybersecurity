"""Standalone offline SEP3B package verification engine (zero DB or FastAPI dependencies)."""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.security import signing
from app.services.package_container import (
    FORMAT_VERSION,
    ContainerFormatError,
    canonical_json_bytes,
    parse_container,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(frozen=True)
class TrustedPackageMetadata:
    """Trusted out-of-band expectations provided by the verifier caller (never unauthenticated fields)."""

    expected_centre_id: str
    expected_centre_code: str
    expected_session_id: str
    expected_assignment_id: str
    expected_paper_id: str
    expected_batch_id: str
    expected_package_id: str
    expected_version: int
    expected_format_version: str = FORMAT_VERSION
    expected_manifest_sha256: str | None = None
    expected_content_sha256: str | None = None
    expected_recipient_key_ref: str | None = None
    expected_source_paper_content_hash: str | None = None
    expected_source_manifest_hash: str | None = None


@dataclass(frozen=True)
class VerificationCheckResult:
    name: str
    status: str  # PASS | FAIL | NOT CHECKED
    detail: str
    checked_at: str


@dataclass(frozen=True)
class OfflineVerificationResult:
    overall_status: str  # PASS | FAIL
    checks: list[VerificationCheckResult]
    failure_reason: str | None
    verified_at: str


def _compute_chunks_sha256(data: bytes, chunk_size: int) -> list[str]:
    if chunk_size <= 0:
        return []
    return [
        hashlib.sha256(data[offset : offset + chunk_size]).hexdigest()
        for offset in range(0, len(data), chunk_size)
    ]


def verify_package_file(
    *,
    package_path: str | Path,
    trusted_public_keys: Mapping[str, str],
    expected: TrustedPackageMetadata,
    max_bytes: int | None = None,
    online_status: Mapping[str, object] | None = None,
) -> OfflineVerificationResult:
    """Run all 11 SEP3B verification checks on a local .sep3b file with zero DB/web dependencies."""
    ts = _utc_now_iso()
    checks: list[VerificationCheckResult] = []
    path = Path(package_path)

    def add_check(name: str, passed: bool | None, detail: str) -> None:
        if passed is None:
            st = "NOT CHECKED"
        elif passed:
            st = "PASS"
        else:
            st = "FAIL"
        checks.append(VerificationCheckResult(name=name, status=st, detail=detail, checked_at=ts))

    # 1. Completeness and format validity
    parsed = None
    raw_bytes = b""
    if not path.is_file():
        add_check("completeness_and_format", False, f"Package file does not exist: {path.name}")
    else:
        try:
            raw_bytes = path.read_bytes()
            parsed = parse_container(raw_bytes, max_bytes=max_bytes)
            if canonical_json_bytes(parsed.manifest) != parsed.manifest_bytes:
                add_check(
                    "completeness_and_format",
                    False,
                    "Manifest JSON is not in canonical byte form",
                )
                parsed = None
            else:
                add_check(
                    "completeness_and_format",
                    True,
                    f"Valid SEP3B v{parsed.format_version} container ({len(raw_bytes)} bytes)",
                )
        except (OSError, ContainerFormatError) as exc:
            add_check("completeness_and_format", False, str(exc))

    if parsed is None:
        # Remaining format-dependent checks fail cleanly without trusting unparsed bytes
        for name in (
            "content_sha256",
            "manifest_sha256",
            "manifest_signature",
            "centre_identity",
            "session_identity",
            "assignment_identity",
            "paper_and_batch_references",
            "package_version",
            "encryption_metadata_and_aad",
        ):
            add_check(name, False, "Skipped because container failed format/completeness validation")
        if online_status is None:
            add_check(
                "revocation_and_supersession",
                None,
                "Offline verification mode: revocation/supersession not checked online",
            )
        else:
            st_val = str(online_status.get("status", "UNKNOWN"))
            is_cur = bool(online_status.get("is_current", False))
            ok_online = is_cur and st_val not in {"REVOKED", "SUPERSEDED", "FAILED"}
            add_check(
                "revocation_and_supersession",
                ok_online,
                f"Online status={st_val}, is_current={is_cur}",
            )
        failures = [f"{c.name}: {c.detail}" for c in checks if c.status == "FAIL"]
        return OfflineVerificationResult(
            overall_status="FAIL",
            checks=checks,
            failure_reason="; ".join(failures),
            verified_at=ts,
        )

    m = parsed.manifest
    wkb = parsed.wrapped_key_block

    # 2. Content SHA-256 + per-chunk hashes
    actual_content_sha = hashlib.sha256(parsed.ciphertext).hexdigest()
    manifest_content_sha = str(m.get("content_sha256", ""))
    expected_ct_size = m.get("ciphertext_size_bytes")
    chunk_size = m.get("chunk_size")
    manifest_chunks = m.get("ciphertext_chunk_hashes")
    content_ok = (
        actual_content_sha == manifest_content_sha
        and expected_ct_size == len(parsed.ciphertext)
        and isinstance(chunk_size, int)
        and chunk_size > 0
        and isinstance(manifest_chunks, list)
        and _compute_chunks_sha256(parsed.ciphertext, chunk_size) == manifest_chunks
        and (
            expected.expected_content_sha256 is None
            or actual_content_sha == expected.expected_content_sha256
        )
    )
    add_check(
        "content_sha256",
        content_ok,
        (
            f"Ciphertext SHA-256 and {len(manifest_chunks) if isinstance(manifest_chunks, list) else 0} chunk hashes verified"
            if content_ok
            else "Ciphertext SHA-256, byte length, or chunk hashes do not match manifest/expected digest"
        ),
    )

    # 3. Manifest SHA-256
    actual_manifest_sha = hashlib.sha256(parsed.manifest_bytes).hexdigest()
    manifest_sha_ok = (
        expected.expected_manifest_sha256 is None
        or actual_manifest_sha == expected.expected_manifest_sha256
    )
    add_check(
        "manifest_sha256",
        manifest_sha_ok,
        (
            f"Canonical manifest SHA-256 verified ({actual_manifest_sha[:16]}...)"
            if manifest_sha_ok
            else "Canonical manifest SHA-256 does not match trusted expected digest"
        ),
    )

    # 4. Manifest signature (Ed25519 against caller-supplied trusted public keys only)
    sig_alg = str(m.get("signing_algorithm", ""))
    signing_key_id = str(m.get("signing_key_id", ""))
    trusted_pub = trusted_public_keys.get(signing_key_id)
    if sig_alg != signing.SIGNING_ALGORITHM:
        add_check("manifest_signature", False, f"Unsupported signing algorithm '{sig_alg}'")
    elif not trusted_pub:
        add_check(
            "manifest_signature",
            False,
            f"Signing key_id '{signing_key_id}' is not in trusted public key set",
        )
    else:
        sig_ok = signing.verify_manifest_signature(
            parsed.manifest_bytes,
            parsed.signature_bytes,
            public_key_b64=trusted_pub,
        )
        add_check(
            "manifest_signature",
            sig_ok,
            (
                f"Valid Ed25519 signature under trusted key '{signing_key_id}'"
                if sig_ok
                else f"Invalid Ed25519 signature under key '{signing_key_id}'"
            ),
        )

    # 5. Centre identity
    centre_ok = (
        str(m.get("centre_id", "")) == expected.expected_centre_id
        and str(m.get("centre_code", "")) == expected.expected_centre_code
    )
    add_check(
        "centre_identity",
        centre_ok,
        (
            f"Bound to centre {expected.expected_centre_code}"
            if centre_ok
            else f"Centre mismatch: manifest has '{m.get('centre_code')}', expected '{expected.expected_centre_code}'"
        ),
    )

    # 6. Session identity
    session_ok = str(m.get("session_id", "")) == expected.expected_session_id
    add_check(
        "session_identity",
        session_ok,
        (
            "Exam session ID matches trusted expectation"
            if session_ok
            else "Exam session ID mismatch in signed manifest"
        ),
    )

    # 7. Assignment identity
    assign_ok = (
        str(m.get("assignment_id", "")) == expected.expected_assignment_id
        and str(m.get("package_id", "")) == expected.expected_package_id
    )
    add_check(
        "assignment_identity",
        assign_ok,
        (
            "Assignment ID and package ID match trusted expectation"
            if assign_ok
            else "Assignment ID or package ID mismatch in signed manifest"
        ),
    )

    # 8. Paper and batch references
    paper_batch_ok = (
        str(m.get("paper_id", "")) == expected.expected_paper_id
        and str(m.get("paper_batch_id", "")) == expected.expected_batch_id
        and (
            expected.expected_source_paper_content_hash is None
            or str(m.get("source_paper_content_hash", ""))
            == expected.expected_source_paper_content_hash
        )
        and (
            expected.expected_source_manifest_hash is None
            or str(m.get("source_manifest_hash", "")) == expected.expected_source_manifest_hash
        )
    )
    add_check(
        "paper_and_batch_references",
        paper_batch_ok,
        (
            "Paper, batch, and Phase 3A snapshot hashes match trusted references"
            if paper_batch_ok
            else "Paper, batch, or source snapshot hash mismatch"
        ),
    )

    # 9. Package version
    version_ok = (
        m.get("package_version") == expected.expected_version
        and str(m.get("format_version", "")) == expected.expected_format_version
        and parsed.format_version == expected.expected_format_version
    )
    add_check(
        "package_version",
        version_ok,
        (
            f"Package v{expected.expected_version} (format {expected.expected_format_version}) verified"
            if version_ok
            else f"Version mismatch: manifest v{m.get('package_version')}, expected v{expected.expected_version}"
        ),
    )

    # 10. Encryption metadata & AAD-field consistency
    wkb_sha = hashlib.sha256(parsed.wrapped_key_block_bytes).hexdigest()
    aad_ctx = wkb.get("aad_context")
    expected_aad_ctx = {
        "assignment_id": expected.expected_assignment_id,
        "centre_id": expected.expected_centre_id,
        "format_version": expected.expected_format_version,
        "package_id": expected.expected_package_id,
        "package_version": int(expected.expected_version),
        "paper_batch_id": expected.expected_batch_id,
        "paper_id": expected.expected_paper_id,
        "session_id": expected.expected_session_id,
    }
    wkb_valid_fields = False
    try:
        eph_ok = len(base64.b64decode(str(wkb.get("ephemeral_pub_b64", "")), validate=True)) == 32
        wnonce_ok = len(base64.b64decode(str(wkb.get("wrap_nonce_b64", "")), validate=True)) == 12
        wdek_ok = len(base64.b64decode(str(wkb.get("wrapped_dek_b64", "")), validate=True)) >= 48
        wkb_valid_fields = eph_ok and wnonce_ok and wdek_ok
    except Exception:
        wkb_valid_fields = False

    enc_aad_ok = (
        str(m.get("encryption_algorithm", "")) == "AES-256-GCM"
        and str(m.get("key_wrap_algorithm", "")) == "X25519-HKDF-SHA256-AES256GCM"
        and str(wkb.get("algorithm", "")) == "X25519-HKDF-SHA256-AES256GCM"
        and wkb_valid_fields
        and wkb_sha == str(m.get("wrapped_key_ref", ""))
        and str(wkb.get("recipient_key_ref", "")) == str(m.get("recipient_key_ref", ""))
        and (
            expected.expected_recipient_key_ref is None
            or str(wkb.get("recipient_key_ref", "")) == expected.expected_recipient_key_ref
        )
        and isinstance(aad_ctx, dict)
        and aad_ctx == expected_aad_ctx
    )
    add_check(
        "encryption_metadata_and_aad",
        enc_aad_ok,
        (
            "Wrapped-key block, recipient reference, and all 8 AAD-bound fields verified"
            if enc_aad_ok
            else "Encryption metadata, wrapped_key_ref, or AAD-bound context fields failed consistency check"
        ),
    )

    # 11. Revocation & supersession status
    if online_status is None:
        add_check(
            "revocation_and_supersession",
            None,
            "Offline verification mode: revocation/supersession status not checked online",
        )
    else:
        st_val = str(online_status.get("status", "UNKNOWN"))
        is_cur = bool(online_status.get("is_current", False))
        rev_reason = online_status.get("revoke_reason")
        ok_online = is_cur and st_val not in {"REVOKED", "SUPERSEDED", "FAILED"}
        detail = (
            f"Package is current ({st_val})"
            if ok_online
            else f"Package is {st_val} (is_current={is_cur})"
            + (f": {rev_reason}" if rev_reason else "")
        )
        add_check("revocation_and_supersession", ok_online, detail)

    failures = [f"{c.name}: {c.detail}" for c in checks if c.status == "FAIL"]
    return OfflineVerificationResult(
        overall_status="PASS" if not failures else "FAIL",
        checks=checks,
        failure_reason="; ".join(failures) if failures else None,
        verified_at=ts,
    )
