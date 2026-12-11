"""Pure digital fingerprinting service for single and batch examination papers."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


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
    manifest_content_hash: str | None = None
    computed_manifest_content_hash: str | None = None
    paper_content_hash: str | None = None
    computed_paper_content_hash: str | None = None


@dataclass(frozen=True)
class SnapshotQuestionInput:
    id: int
    public_id: str
    topic_id: int
    topic_name: str
    setter_username: str
    difficulty: str
    difficulty_value: float
    text: str
    option_a: str
    option_b: str
    option_c: str
    option_d: str
    correct_option: str


@dataclass(frozen=True)
class PaperQuestionContentInput:
    position: int
    public_id: str
    topic_id: int
    topic_name: str
    setter_username: str
    difficulty: str
    difficulty_value: float
    text: str
    option_a: str
    option_b: str
    option_c: str
    option_d: str
    correct_option: str


@dataclass(frozen=True)
class SplitPaperFingerprints:
    manifest_content_json: str
    manifest_content_hash: str
    manifest_metadata_json: str
    paper_content_json: str
    paper_content_hash: str


def canonical_json(payload: Any) -> str:
    """Serialize any JSON-compatible object deterministically."""
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def compute_sha256_hex(canonical_text: str) -> str:
    """Compute lowercase SHA-256 hex digest of UTF-8 text."""
    return hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()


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
    """Build Phase 1 canonical JSON manifest for a single generated paper."""
    payload = {
        "paper_id": int(paper_id),
        "generated_at_utc": format_utc_timestamp(generated_at),
        "question_ids": [int(qid) for qid in question_ids],
    }
    return canonical_json(payload)


def compute_manifest_sha256(manifest_json: str) -> str:
    """Compute lowercase SHA-256 hex digest of a canonical manifest string."""
    return compute_sha256_hex(manifest_json)


def create_paper_fingerprint(
    *,
    paper_id: int,
    generated_at: datetime,
    question_ids: Sequence[int],
) -> FingerprintResult:
    """Generate Phase 1 canonical manifest JSON and its SHA-256 hex digest."""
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


def compute_question_bank_snapshot_hash(
    questions: Sequence[SnapshotQuestionInput],
) -> str:
    """Compute SHA-256 over the sorted eligible question bank snapshot."""
    sorted_items = sorted(questions, key=lambda q: (q.public_id, q.id))
    payload = [
        {
            "id": q.id,
            "public_id": q.public_id,
            "topic_id": q.topic_id,
            "topic_name": q.topic_name,
            "setter_ref": q.setter_username,
            "difficulty": q.difficulty,
            "difficulty_value": round(float(q.difficulty_value), 6),
            "text": q.text,
            "option_a": q.option_a,
            "option_b": q.option_b,
            "option_c": q.option_c,
            "option_d": q.option_d,
            "correct_option": q.correct_option,
        }
        for q in sorted_items
    ]
    return compute_sha256_hex(canonical_json(payload))


def compute_batch_idempotency_key(
    *,
    snapshot_hash: str,
    canonical_config_json: str,
    seed: int,
    algorithm_version: str,
) -> str:
    """Compute deterministic idempotency key for a batch generation request."""
    payload = {
        "snapshot_hash": snapshot_hash,
        "config": canonical_config_json,
        "seed": int(seed),
        "algorithm_version": algorithm_version,
    }
    return compute_sha256_hex(canonical_json(payload))


def build_split_paper_fingerprints(
    *,
    paper_public_id: str,
    paper_index: int,
    ordered_questions: Sequence[PaperQuestionContentInput],
    config_public_id: str,
    seed: int,
    snapshot_hash: str,
    algorithm_version: str,
    generated_at: datetime,
    job_public_id: str,
    creator_username: str,
    duration_ms: int,
) -> SplitPaperFingerprints:
    """Build deterministic content manifest, non-hashed metadata block, and full paper content hash."""
    ordered = sorted(ordered_questions, key=lambda q: q.position)
    topic_dist: dict[str, int] = {}
    setter_dist: dict[str, int] = {}
    difficulty_dist: dict[str, int] = {}
    for q in ordered:
        topic_dist[q.topic_name] = topic_dist.get(q.topic_name, 0) + 1
        setter_dist[q.setter_username] = setter_dist.get(q.setter_username, 0) + 1
        difficulty_dist[q.difficulty] = difficulty_dist.get(q.difficulty, 0) + 1

    content_block = {
        "algorithm_version": algorithm_version,
        "config_public_id": config_public_id,
        "difficulty_distribution": dict(sorted(difficulty_dist.items())),
        "paper_index": int(paper_index),
        "paper_public_id": paper_public_id,
        "question_refs": [q.public_id for q in ordered],
        # Reserved empty fields for Phases 6-7 (not implemented in Phase 2)
        "reserved": {
            "answer_key_release": None,
            "candidate_shuffling": None,
            "centre_unlocking": None,
            "leak_investigation": None,
        },
        "seed": int(seed),
        "setter_distribution": dict(sorted(setter_dist.items())),
        "snapshot_hash": snapshot_hash,
        "topic_distribution": dict(sorted(topic_dist.items())),
    }
    manifest_content_json = canonical_json(content_block)
    manifest_content_hash = compute_sha256_hex(manifest_content_json)

    metadata_block = {
        "creator": creator_username,
        "duration_ms": int(duration_ms),
        "generated_at_utc": format_utc_timestamp(generated_at),
        "job_public_id": job_public_id,
    }
    manifest_metadata_json = canonical_json(metadata_block)

    full_content_payload = [
        {
            "position": int(q.position),
            "question_ref": q.public_id,
            "topic_id": int(q.topic_id),
            "topic_name": q.topic_name,
            "setter_ref": q.setter_username,
            "difficulty": q.difficulty,
            "difficulty_value": round(float(q.difficulty_value), 6),
            "text": q.text,
            "option_a": q.option_a,
            "option_b": q.option_b,
            "option_c": q.option_c,
            "option_d": q.option_d,
            "correct_option": q.correct_option,
        }
        for q in ordered
    ]
    paper_content_json = canonical_json(full_content_payload)
    paper_content_hash = compute_sha256_hex(paper_content_json)

    return SplitPaperFingerprints(
        manifest_content_json=manifest_content_json,
        manifest_content_hash=manifest_content_hash,
        manifest_metadata_json=manifest_metadata_json,
        paper_content_json=paper_content_json,
        paper_content_hash=paper_content_hash,
    )


def verify_paper_integrity(
    *,
    paper_id: int,
    created_at: datetime,
    stored_manifest_json: str,
    stored_fingerprint: str,
    ordered_question_ids: Sequence[int],
    # Optional Phase 2 fields for dual-hash verification
    manifest_content_json: str | None = None,
    manifest_content_hash: str | None = None,
    paper_content_json: str | None = None,
    paper_content_hash: str | None = None,
    live_ordered_questions: Sequence[PaperQuestionContentInput] | None = None,
    batch_context: Mapping[str, Any] | None = None,
) -> FingerprintVerificationResult:
    """Recompute SHA-256 from stored manifests and live DB rows to detect tampering."""
    if manifest_content_hash is not None and manifest_content_json is not None and live_ordered_questions is not None and batch_context is not None:
        recomputed_split = build_split_paper_fingerprints(
            paper_public_id=str(batch_context["paper_public_id"]),
            paper_index=int(batch_context["paper_index"]),
            ordered_questions=live_ordered_questions,
            config_public_id=str(batch_context["config_public_id"]),
            seed=int(batch_context["seed"]),
            snapshot_hash=str(batch_context["snapshot_hash"]),
            algorithm_version=str(batch_context["algorithm_version"]),
            generated_at=created_at,
            job_public_id=str(batch_context["job_public_id"]),
            creator_username=str(batch_context["creator_username"]),
            duration_ms=int(batch_context["duration_ms"]),
        )
        computed_from_manifest = compute_sha256_hex(manifest_content_json)
        manifest_matches = (
            manifest_content_json == recomputed_split.manifest_content_json
            and stored_manifest_json == manifest_content_json
        )
        paper_content_matches = (
            paper_content_json == recomputed_split.paper_content_json
            and paper_content_hash == recomputed_split.paper_content_hash
        )
        reasons: list[str] = []
        if computed_from_manifest != manifest_content_hash or stored_fingerprint != manifest_content_hash:
            reasons.append("Stored manifest_content_hash does not match manifest_content_json")
        if not manifest_matches:
            reasons.append("Stored manifest_content_json does not match live question references or distributions")
        if not paper_content_matches:
            reasons.append("Paper full content hash does not match live question text, options, answers, or order")

        return FingerprintVerificationResult(
            paper_id=paper_id,
            valid=len(reasons) == 0,
            stored_fingerprint=stored_fingerprint,
            computed_fingerprint_from_manifest=computed_from_manifest,
            computed_fingerprint_from_rows=recomputed_split.manifest_content_hash,
            manifest_matches_rows=manifest_matches and paper_content_matches,
            reason="; ".join(reasons) if reasons else None,
            manifest_content_hash=manifest_content_hash,
            computed_manifest_content_hash=recomputed_split.manifest_content_hash,
            paper_content_hash=paper_content_hash,
            computed_paper_content_hash=recomputed_split.paper_content_hash,
        )

    computed_from_manifest = compute_manifest_sha256(stored_manifest_json)
    rebuilt_manifest = build_canonical_manifest(
        paper_id=paper_id,
        generated_at=created_at,
        question_ids=ordered_question_ids,
    )
    computed_from_rows = compute_manifest_sha256(rebuilt_manifest)
    manifest_matches_rows = stored_manifest_json == rebuilt_manifest

    reasons = []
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


def build_unique_paper_key(
    *,
    paper_public_id: str,
    fingerprint_sha256: str | None = None,
    paper_content_hash: str | None = None,
) -> str:
    """Derive a deterministic non-secret unique key for a paper version.

    Format: PAPER-<8 hex of public_id>-<12 hex of content/fingerprint hash>.
    Never incorporates DEKs, master keys, Shamir shares, or answer keys.
    """
    prefix_raw = "".join(ch for ch in (paper_public_id or "") if ch.isalnum()).upper()
    if len(prefix_raw) < 8:
        prefix_raw = (prefix_raw + compute_sha256_hex(paper_public_id or "paper").upper())
    prefix = prefix_raw[:8]

    digest = (paper_content_hash or fingerprint_sha256 or "").strip().upper()
    if len(digest) < 12 or any(ch not in "0123456789ABCDEF" for ch in digest[:12]):
        digest = compute_sha256_hex(f"{paper_public_id}:{digest}").upper()
    return f"PAPER-{prefix}-{digest[:12]}"
