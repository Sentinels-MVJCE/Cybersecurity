"""Pure digital fingerprinting service for examination papers (FastAPI-independent)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class FingerprintResult:
    manifest_json: str
    fingerprint_sha256: str


@dataclass(frozen=True)
class FingerprintVerificationResult:
    paper_id: int
    valid: bool
    stored_fingerprint: str
    computed_fingerprint_from_manifest: str
    computed_fingerprint_from_rows: str
    manifest_matches_rows: bool
    reason: str | None = None


def format_utc_timestamp(dt: datetime) -> str:
    """Format a datetime as UTC ISO-8601 with 'Z' and seconds precision."""
    if dt.tzinfo is None:
        utc_dt = dt.replace(tzinfo=timezone.utc)
    else:
        utc_dt = dt.astimezone(timezone.utc)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def build_canonical_manifest(
    *,
    paper_id: int,
    generated_at: datetime,
    question_ids: Sequence[int],
) -> str:
    """Build deterministic canonical JSON manifest for a generated paper."""
    payload = {
        "paper_id": int(paper_id),
        "generated_at_utc": format_utc_timestamp(generated_at),
        "question_ids": [int(qid) for qid in question_ids],
    }
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def compute_manifest_sha256(manifest_json: str) -> str:
    """Compute lowercase SHA-256 hex digest of a canonical manifest string."""
    return hashlib.sha256(manifest_json.encode("utf-8")).hexdigest()


def create_paper_fingerprint(
    *,
    paper_id: int,
    generated_at: datetime,
    question_ids: Sequence[int],
) -> FingerprintResult:
    """Generate canonical manifest JSON and its SHA-256 hex digest."""
    manifest_json = build_canonical_manifest(
        paper_id=paper_id,
        generated_at=generated_at,
        question_ids=question_ids,
    )
    fingerprint_sha256 = compute_manifest_sha256(manifest_json)
    return FingerprintResult(
        manifest_json=manifest_json,
        fingerprint_sha256=fingerprint_sha256,
    )


def verify_paper_integrity(
    *,
    paper_id: int,
    created_at: datetime,
    stored_manifest_json: str,
    stored_fingerprint: str,
    ordered_question_ids: Sequence[int],
) -> FingerprintVerificationResult:
    """Recompute SHA-256 from stored manifest and paper_questions rows to detect tampering."""
    computed_from_manifest = compute_manifest_sha256(stored_manifest_json)
    rebuilt_manifest = build_canonical_manifest(
        paper_id=paper_id,
        generated_at=created_at,
        question_ids=ordered_question_ids,
    )
    computed_from_rows = compute_manifest_sha256(rebuilt_manifest)
    manifest_matches_rows = stored_manifest_json == rebuilt_manifest

    reasons: list[str] = []
    if computed_from_manifest != stored_fingerprint:
        reasons.append("Stored manifest hash does not match stored fingerprint")
    if not manifest_matches_rows:
        reasons.append("Stored manifest does not match paper_questions rows or paper metadata")
    if computed_from_rows != stored_fingerprint:
        reasons.append("Hash recomputed from DB rows does not match stored fingerprint")

    valid = len(reasons) == 0
    return FingerprintVerificationResult(
        paper_id=paper_id,
        valid=valid,
        stored_fingerprint=stored_fingerprint,
        computed_fingerprint_from_manifest=computed_from_manifest,
        computed_fingerprint_from_rows=computed_from_rows,
        manifest_matches_rows=manifest_matches_rows,
        reason="; ".join(reasons) if reasons else None,
    )
