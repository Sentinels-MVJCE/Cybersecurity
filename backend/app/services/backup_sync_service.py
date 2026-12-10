"""Phase 3D encrypted local answer backups and Ed25519-signed post-exam sync bundles."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings, get_signing_settings
from app.models import (
    AuditLog,
    CandidateAnswer,
    CandidateStatus,
    CandidateSubmission,
    CandidateVariant,
    CentreExamAssignment,
    EncryptedAnswerBackup,
    ExamCandidate,
    ExamPackage,
    ImportedAuditLog,
    MasterKeyConfig,
    PaperQuestion,
    Question,
    SigningKey,
    SyncBundleRecord,
    SyncConflictRecord,
    User,
)
from app.models.entities import new_uuid, utc_now
from app.security import auth_code, envelope, signing
from app.security.audit import GENESIS_HASH, compute_audit_event_hash, record_audit_event
from app.services.exceptions import InvalidStateError, NotFoundError
from app.services.fingerprint_service import canonical_json, format_utc_timestamp
from app.services.package_container import canonical_json_bytes
from app.services.readiness_service import _trusted_keys_map
from app.services.release_memory import _wipe_bytearray
from app.services.storage_service import get_backup_store, get_sync_store

BACKUP_HKDF_INFO = b"sentinel-backup-wrap-v1"
SYNC_HKDF_INFO = b"sentinel-sync-transport-wrap-v1"


def _parse_utc(ts_str: str) -> datetime:
    """Parse an ISO-8601 UTC string into a timezone-aware UTC datetime."""
    normalized = ts_str[:-1] + "+00:00" if ts_str.endswith("Z") else ts_str
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _current_package_for_assignment(
    db: Session, assignment_id: int
) -> ExamPackage | None:
    return db.scalar(
        select(ExamPackage)
        .where(
            ExamPackage.assignment_id == assignment_id,
            ExamPackage.is_current.is_(True),
        )
        .limit(1)
    ) or db.scalar(
        select(ExamPackage)
        .where(ExamPackage.assignment_id == assignment_id)
        .order_by(ExamPackage.version.desc())
        .limit(1)
    )


def _load_assignment_for_sync(
    db: Session, assignment_public_id: str
) -> CentreExamAssignment:
    assignment = db.scalar(
        select(CentreExamAssignment)
        .options(
            joinedload(CentreExamAssignment.centre),
            joinedload(CentreExamAssignment.exam_session),
            joinedload(CentreExamAssignment.paper),
        )
        .where(CentreExamAssignment.public_id == assignment_public_id)
    )
    if assignment is None:
        raise NotFoundError("Centre exam assignment not found")
    return assignment


def _build_assignment_answer_snapshot(
    db: Session, assignment: CentreExamAssignment
) -> tuple[dict[str, object], dict[str, int]]:
    candidates = list(
        db.scalars(
            select(ExamCandidate)
            .where(ExamCandidate.assignment_id == assignment.id)
            .order_by(ExamCandidate.roll_number.asc())
        ).all()
    )
    cand_ids = [c.id for c in candidates]
    variants_by_cand: dict[int, CandidateVariant] = {}
    answers_by_cand: dict[int, list[CandidateAnswer]] = {}
    subs_by_cand: dict[int, CandidateSubmission] = {}

    if cand_ids:
        for v in db.scalars(
            select(CandidateVariant).where(CandidateVariant.candidate_id.in_(cand_ids))
        ).all():
            variants_by_cand[v.candidate_id] = v
        for a in db.scalars(
            select(CandidateAnswer)
            .where(CandidateAnswer.candidate_id.in_(cand_ids))
            .order_by(CandidateAnswer.question_ref.asc())
        ).all():
            answers_by_cand.setdefault(a.candidate_id, []).append(a)
        for s in db.scalars(
            select(CandidateSubmission).where(CandidateSubmission.candidate_id.in_(cand_ids))
        ).all():
            subs_by_cand[s.candidate_id] = s

    records: list[dict[str, object]] = []
    variant_count = 0
    answer_count = 0
    submission_count = 0

    for c in candidates:
        var = variants_by_cand.get(c.id)
        ans_list = answers_by_cand.get(c.id, [])
        sub = subs_by_cand.get(c.id)
        if var is not None:
            variant_count += 1
        answer_count += len(ans_list)
        if sub is not None:
            submission_count += 1

        # Deliberately exclude passcodes, session tokens, seeds, and plaintext paper content
        rec = {
            "candidate_public_id": c.public_id,
            "roll_number": c.roll_number,
            "full_name": c.full_name,
            "seat_label": c.seat_label,
            "status": c.status.value,
            "started_at": format_utc_timestamp(c.started_at) if c.started_at else None,
            "deadline_at": format_utc_timestamp(c.deadline_at) if c.deadline_at else None,
            "submitted_at": format_utc_timestamp(c.submitted_at) if c.submitted_at else None,
            "last_seen_at": format_utc_timestamp(c.last_seen_at) if c.last_seen_at else None,
            "save_count": c.save_count,
            "anomaly_count": c.anomaly_count,
            "variant_fingerprint_sha256": var.variant_fingerprint_sha256 if var else None,
            "question_order": json.loads(var.question_order_json) if var else None,
            "option_orders": json.loads(var.option_orders_json) if var else None,
            "answers": [
                {
                    "question_ref": a.question_ref,
                    "selected_original_option": a.selected_original_option,
                    "revision": a.revision,
                    "last_client_request_id": a.last_client_request_id,
                    "saved_at": format_utc_timestamp(a.saved_at),
                }
                for a in ans_list
            ],
            "submission": (
                {
                    "public_id": sub.public_id,
                    "total_answered": sub.total_answered,
                    "submission_digest_sha256": sub.submission_digest_sha256,
                    "receipt_code": sub.receipt_code,
                    "client_request_id": sub.client_request_id,
                    "submitted_at": format_utc_timestamp(sub.submitted_at),
                }
                if sub
                else None
            ),
        }
        rec["record_sha256"] = hashlib.sha256(canonical_json_bytes(rec)).hexdigest()
        records.append(rec)

    audit_rows = list(
        db.scalars(select(AuditLog).order_by(AuditLog.id.asc())).all()
    )
    audit_records = [
        {
            "source_sequence": row.id,
            "event_type": row.event_type,
            "actor_user_id": row.actor_user_id,
            "actor_username": row.actor_username,
            "target_type": row.target_type,
            "target_ref": row.target_ref,
            "details_json": row.details_json,
            "prev_hash": row.prev_hash,
            "event_hash": row.event_hash,
            "created_at_utc": format_utc_timestamp(row.created_at),
        }
        for row in audit_rows
    ]
    pkg = _current_package_for_assignment(db, assignment.id)

    counts = {
        "candidates": len(candidates),
        "variants": variant_count,
        "answers": answer_count,
        "submissions": submission_count,
        "audit_events": len(audit_records),
    }
    payload = {
        "assignment_public_id": assignment.public_id,
        "centre_public_id": assignment.centre.public_id,
        "centre_code": assignment.centre.centre_code,
        "session_public_id": assignment.exam_session.public_id,
        "paper_public_id": assignment.paper.public_id,
        "package_public_id": pkg.public_id if pkg else None,
        "package_version": pkg.version if pkg else None,
        "record_counts": counts,
        "records": records,
        "audit_records": audit_records,
    }
    return payload, counts


def create_encrypted_backup(
    db: Session,
    *,
    assignment_id: int,
    trigger_reason: str,
    created_by_label: str = "system",
    commit: bool = False,
) -> EncryptedAnswerBackup:
    """Encrypt assignment candidate states/answers with a fresh DEK wrapped via X25519 to MasterKeyConfig pubkey."""
    settings = get_settings()
    assignment = db.scalar(
        select(CentreExamAssignment)
        .options(
            joinedload(CentreExamAssignment.centre),
            joinedload(CentreExamAssignment.exam_session),
            joinedload(CentreExamAssignment.paper),
        )
        .where(CentreExamAssignment.id == assignment_id)
    )
    if assignment is None:
        raise NotFoundError("Assignment not found for backup")

    master_cfg = db.scalar(select(MasterKeyConfig).limit(1))
    if master_cfg is None:
        raise InvalidStateError("Master key public configuration missing for encrypted backup")

    snapshot_payload, counts = _build_assignment_answer_snapshot(db, assignment)
    now = utc_now()
    backup_pub_id = new_uuid()
    snapshot_payload["backup_public_id"] = backup_pub_id
    snapshot_payload["created_at"] = format_utc_timestamp(now)

    aad_bytes = canonical_json_bytes(
        {
            "assignment_id": assignment.public_id,
            "backup_id": backup_pub_id,
            "centre_id": assignment.centre.public_id,
            "purpose": "local_answer_backup",
        }
    )
    sealed = envelope.seal_blob_to_master_pub(
        master_public_key_b64=master_cfg.public_key_b64,
        plaintext_bytes=canonical_json_bytes(snapshot_payload),
        aad_bytes=aad_bytes,
        hkdf_info=BACKUP_HKDF_INFO,
    )
    wrapped_block = {
        "purpose": "local_answer_backup",
        "backup_public_id": backup_pub_id,
        "assignment_public_id": assignment.public_id,
        "centre_public_id": assignment.centre.public_id,
        "ephemeral_pub_b64": sealed.ephemeral_pub_b64,
        "wrapped_dek_b64": sealed.wrapped_dek_b64,
        "wrap_nonce_b64": sealed.wrap_nonce_b64,
        "payload_nonce_b64": sealed.payload_nonce_b64,
        "recipient_key_ref": sealed.recipient_key_ref,
        "ciphertext_b64": sealed.ciphertext_b64,
    }
    blob_bytes = canonical_json_bytes(wrapped_block)
    ct_sha = hashlib.sha256(sealed.ciphertext_b64.encode("ascii")).hexdigest()
    wrapped_ref = hashlib.sha256(sealed.wrapped_dek_b64.encode("ascii")).hexdigest()

    rel_path = (
        f"{assignment.centre.centre_code}/{assignment.public_id}/"
        f"backup_{now.strftime('%Y%m%dT%H%M%SZ')}_{backup_pub_id[:8]}.enc.json"
    )
    store = get_backup_store(settings)
    store.write_atomic(
        relative_path=rel_path,
        data=blob_bytes,
        chunk_size=settings.package_chunk_size_bytes,
    )

    rec = EncryptedAnswerBackup(
        public_id=backup_pub_id,
        assignment_id=assignment.id,
        centre_id=assignment.centre.id,
        trigger_reason=trigger_reason,
        candidate_count=counts["candidates"],
        storage_path=rel_path,
        ciphertext_sha256=ct_sha,
        wrapped_key_ref=wrapped_ref,
        created_by_label=created_by_label,
        created_at=now,
    )
    db.add(rec)
    db.flush()

    record_audit_event(
        db,
        event_type="ANSWER_BACKUP_CREATED",
        actor_user_id=None,
        actor_username=created_by_label,
        target_type="BACKUP",
        target_ref=backup_pub_id,
        details={
            "assignment_public_id": assignment.public_id,
            "centre_code": assignment.centre.centre_code,
            "trigger_reason": trigger_reason,
            "candidate_count": counts["candidates"],
            "ciphertext_sha256": ct_sha,
        },
    )
    if commit:
        db.commit()
    return rec


def list_backups_for_assignment(
    db: Session, *, assignment_public_id: str
) -> list[EncryptedAnswerBackup]:
    assignment = _load_assignment_for_sync(db, assignment_public_id)
    return list(
        db.scalars(
            select(EncryptedAnswerBackup)
            .options(joinedload(EncryptedAnswerBackup.centre))
            .where(EncryptedAnswerBackup.assignment_id == assignment.id)
            .order_by(EncryptedAnswerBackup.created_at.desc(), EncryptedAnswerBackup.id.desc())
        ).all()
    )


def _ensure_sync_signing_key(db: Session) -> tuple[str, str]:
    sig_cfg = get_signing_settings()
    pub_b64 = signing.derive_public_key_b64(sig_cfg.private_key_b64)
    pub_sha = signing.compute_public_key_fingerprint(pub_b64)
    existing = db.scalar(select(SigningKey).where(SigningKey.key_id == sig_cfg.key_id))
    if existing is None:
        db.add(
            SigningKey(
                key_id=sig_cfg.key_id,
                algorithm=signing.SIGNING_ALGORITHM,
                public_key_b64=pub_b64,
                public_key_sha256=pub_sha,
                is_active=True,
                created_at=utc_now(),
            )
        )
        db.flush()
    return sig_cfg.key_id, sig_cfg.private_key_b64


def export_sync_bundle(
    db: Session,
    *,
    assignment_public_id: str,
    actor: User,
) -> SyncBundleRecord:
    """Export an Ed25519-signed, AES-256-GCM encrypted post-exam synchronization bundle."""
    settings = get_settings()
    assignment = _load_assignment_for_sync(db, assignment_public_id)
    key_id, priv_b64 = _ensure_sync_signing_key(db)
    snapshot_payload, counts = _build_assignment_answer_snapshot(db, assignment)

    now = utc_now()
    bundle_uuid = new_uuid()
    snapshot_payload["bundle_uuid"] = bundle_uuid
    snapshot_payload["exported_at"] = format_utc_timestamp(now)

    aad_obj = {
        "assignment_public_id": assignment.public_id,
        "bundle_uuid": bundle_uuid,
        "centre_public_id": assignment.centre.public_id,
        "purpose": "post_exam_sync",
    }
    aad_bytes = canonical_json_bytes(aad_obj)
    base_secret = auth_code.resolve_auth_hmac_key(
        configured_key=settings.centre_auth_hmac_key,
        jwt_secret_key=settings.jwt_secret_key,
    )
    sealed = envelope.seal_blob_with_hkdf_key(
        base_secret=base_secret,
        plaintext_bytes=canonical_json_bytes(snapshot_payload),
        aad_bytes=aad_bytes,
        hkdf_info=SYNC_HKDF_INFO,
        recipient_key_ref="central-sync-hkdf-v1",
    )
    ciphertext_sha = hashlib.sha256(sealed.ciphertext_b64.encode("ascii")).hexdigest()
    record_hashes = [str(r["record_sha256"]) for r in snapshot_payload["records"]]  # type: ignore[index]
    audit_records_sha = hashlib.sha256(
        canonical_json_bytes(snapshot_payload["audit_records"])
    ).hexdigest()

    manifest_obj = {
        "assignment_public_id": assignment.public_id,
        "audit_records_sha256": audit_records_sha,
        "bundle_uuid": bundle_uuid,
        "centre_code": assignment.centre.centre_code,
        "centre_public_id": assignment.centre.public_id,
        "ciphertext_sha256": ciphertext_sha,
        "exported_at": format_utc_timestamp(now),
        "format_version": "SEP3D-SYNC-1.0",
        "package_public_id": snapshot_payload["package_public_id"],
        "package_version": snapshot_payload["package_version"],
        "paper_public_id": assignment.paper.public_id,
        "payload_nonce_b64": sealed.payload_nonce_b64,
        "recipient_key_ref": sealed.recipient_key_ref,
        "record_counts": counts,
        "record_hashes": record_hashes,
        "session_public_id": assignment.exam_session.public_id,
        "signing_algorithm": signing.SIGNING_ALGORITHM,
        "signing_key_id": key_id,
        "wrap_nonce_b64": sealed.wrap_nonce_b64,
        "wrapped_dek_b64": sealed.wrapped_dek_b64,
    }
    manifest_bytes = canonical_json_bytes(manifest_obj)
    sig_bytes = signing.sign_manifest_bytes(manifest_bytes, private_key_b64=priv_b64)
    sig_b64 = base64.b64encode(sig_bytes).decode("ascii")
    bundle_doc = {
        "manifest": manifest_obj,
        "signature_b64": sig_b64,
        "ciphertext_b64": sealed.ciphertext_b64,
    }
    bundle_bytes = canonical_json_bytes(bundle_doc)
    bundle_sha = hashlib.sha256(bundle_bytes).hexdigest()

    rel_path = (
        f"{assignment.centre.centre_code}/{assignment.public_id}/"
        f"sync_{now.strftime('%Y%m%dT%H%M%SZ')}_{bundle_uuid[:8]}.sync.json"
    )
    sync_store = get_sync_store(settings)
    sync_store.write_atomic(
        relative_path=rel_path,
        data=bundle_bytes,
        chunk_size=settings.package_chunk_size_bytes,
    )

    rec = SyncBundleRecord(
        public_id=new_uuid(),
        bundle_uuid=bundle_uuid,
        assignment_id=assignment.id,
        centre_id=assignment.centre.id,
        direction="EXPORT",
        bundle_sha256=bundle_sha,
        signature_b64=sig_b64,
        signing_key_id=key_id,
        record_counts_json=canonical_json(counts),
        storage_path=rel_path,
        status="EXPORTED",
        actor_username=actor.username,
        source_created_at=now,
        conflicts_count=0,
        imported_audit_count=0,
        created_at=now,
    )
    db.add(rec)
    db.flush()

    record_audit_event(
        db,
        event_type="SYNC_BUNDLE_EXPORTED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="SYNC_BUNDLE",
        target_ref=bundle_uuid,
        details={
            "assignment_public_id": assignment.public_id,
            "centre_code": assignment.centre.centre_code,
            "bundle_sha256": bundle_sha,
            "record_counts": counts,
        },
    )
    db.commit()
    return _load_sync_record(db, rec.id)


def _load_sync_record(db: Session, rec_id: int) -> SyncBundleRecord:
    return db.scalar(
        select(SyncBundleRecord)
        .options(
            joinedload(SyncBundleRecord.assignment),
            joinedload(SyncBundleRecord.centre),
        )
        .where(SyncBundleRecord.id == rec_id)
    )  # type: ignore[return-value]


def list_sync_bundles(
    db: Session, *, assignment_public_id: str
) -> list[SyncBundleRecord]:
    assignment = _load_assignment_for_sync(db, assignment_public_id)
    return list(
        db.scalars(
            select(SyncBundleRecord)
            .options(
                joinedload(SyncBundleRecord.assignment),
                joinedload(SyncBundleRecord.centre),
            )
            .where(SyncBundleRecord.assignment_id == assignment.id)
            .order_by(SyncBundleRecord.created_at.desc(), SyncBundleRecord.id.desc())
        ).all()
    )


def read_sync_bundle_bytes(
    db: Session,
    *,
    assignment_public_id: str,
    bundle_public_id: str,
) -> tuple[SyncBundleRecord, bytes]:
    """Read raw serialized sync bundle bytes from the configured sync store."""
    assignment = _load_assignment_for_sync(db, assignment_public_id)
    rec = db.scalar(
        select(SyncBundleRecord)
        .options(
            joinedload(SyncBundleRecord.assignment),
            joinedload(SyncBundleRecord.centre),
        )
        .where(
            SyncBundleRecord.assignment_id == assignment.id,
            SyncBundleRecord.public_id == bundle_public_id,
        )
    )
    if rec is None or not rec.storage_path:
        raise NotFoundError("Sync bundle file not found")
    sync_store = get_sync_store(get_settings())
    if not sync_store.exists(rec.storage_path):
        raise NotFoundError("Sync bundle file missing from store")
    return rec, sync_store.read_all(rec.storage_path)


def _record_sync_rejection(
    db: Session,
    *,
    actor: User,
    target_type: str,
    target_ref: str,
    reason: str,
    extra_details: dict[str, object] | None = None,
) -> None:
    details: dict[str, object] = {"reason": reason}
    if extra_details:
        details.update(extra_details)
    record_audit_event(
        db,
        event_type="SYNC_REJECTED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type=target_type,
        target_ref=target_ref,
        details=details,
        commit=True,
    )


def _verify_offline_audit_chain(audit_records: list[dict[str, object]]) -> str | None:
    """Verify hash continuity and per-event SHA-256 hashes of exported offline audit entries."""
    prev_event_hash: str | None = None
    prev_seq: int | None = None
    for idx, entry in enumerate(audit_records):
        try:
            seq = int(entry["source_sequence"])  # type: ignore[arg-type]
            prev_hash = str(entry["prev_hash"])
            event_hash = str(entry["event_hash"])
            event_type = str(entry["event_type"])
            actor_user_id_raw = entry.get("actor_user_id")
            actor_user_id = int(actor_user_id_raw) if actor_user_id_raw is not None else None
            actor_username = str(entry["actor_username"])
            target_type = str(entry["target_type"])
            target_ref = str(entry["target_ref"])
            details_json = str(entry["details_json"])
            created_at = _parse_utc(str(entry["created_at_utc"]))
        except Exception:
            return "OFFLINE_AUDIT_MALFORMED_ENTRY"

        if seq < 1:
            return "OFFLINE_AUDIT_INVALID_SEQUENCE"
        if prev_seq is not None and seq <= prev_seq:
            return "OFFLINE_AUDIT_NON_MONOTONIC_SEQUENCE"
        if idx == 0:
            if seq == 1 and prev_hash != GENESIS_HASH:
                return "OFFLINE_AUDIT_GENESIS_MISMATCH"
        elif prev_hash != prev_event_hash:
            return "OFFLINE_AUDIT_CHAIN_BROKEN"

        expected_hash = compute_audit_event_hash(
            prev_hash=prev_hash,
            event_type=event_type,
            actor_user_id=actor_user_id,
            actor_username=actor_username,
            target_type=target_type,
            target_ref=target_ref,
            details_json=details_json,
            created_at=created_at,
        )
        if expected_hash != event_hash:
            return "OFFLINE_AUDIT_HASH_MISMATCH"
        prev_event_hash = event_hash
        prev_seq = seq
    return None


def _reconcile_candidate_record(
    db: Session,
    *,
    cand: ExamCandidate,
    rec_item: dict[str, object],
    assignment: CentreExamAssignment,
    target_pkg: ExamPackage | None,
    bundle_uuid: str,
    now: datetime,
) -> int:
    """Restore/reconcile one candidate's variant, answers, submission, and state cleanly."""
    conflicts_added = 0

    def _add_conflict(
        conflict_type: str,
        question_ref: str | None,
        existing_obj: dict[str, object],
        incoming_obj: dict[str, object],
    ) -> None:
        nonlocal conflicts_added
        db.add(
            SyncConflictRecord(
                public_id=new_uuid(),
                bundle_uuid=bundle_uuid,
                assignment_id=assignment.id,
                candidate_id=cand.id,
                conflict_type=conflict_type,
                question_ref=question_ref,
                existing_version_json=canonical_json(existing_obj),
                incoming_version_json=canonical_json(incoming_obj),
                resolution_status="PENDING_REVIEW",
                created_at=now,
            )
        )
        conflicts_added += 1

    # 1. Reconcile CandidateVariant (never overwrite divergent existing variant)
    incoming_q_order = rec_item.get("question_order")
    incoming_opt_orders = rec_item.get("option_orders")
    incoming_var_fp = rec_item.get("variant_fingerprint_sha256")
    if incoming_q_order is not None and incoming_opt_orders is not None:
        existing_var = db.scalar(
            select(CandidateVariant).where(CandidateVariant.candidate_id == cand.id)
        )
        if existing_var is None:
            if target_pkg is None:
                raise InvalidStateError(
                    "Central database has no exam package record to bind imported variant"
                )
            db.add(
                CandidateVariant(
                    public_id=new_uuid(),
                    candidate_id=cand.id,
                    assignment_id=assignment.id,
                    package_id=target_pkg.id,
                    seed_hex="IMPORTED_REDACTED",
                    question_order_json=canonical_json(incoming_q_order),
                    option_orders_json=canonical_json(incoming_opt_orders),
                    variant_fingerprint_sha256=str(incoming_var_fp),
                    created_at=now,
                    imported_from_bundle_uuid=bundle_uuid,
                    imported_at=now,
                )
            )
        elif existing_var.variant_fingerprint_sha256 != str(incoming_var_fp):
            _add_conflict(
                "VARIANT_MISMATCH",
                None,
                {
                    "variant_fingerprint_sha256": existing_var.variant_fingerprint_sha256,
                },
                {
                    "variant_fingerprint_sha256": incoming_var_fp,
                },
            )

    # 2. Check existing finalized submission BEFORE reconciling answers
    existing_sub = db.scalar(
        select(CandidateSubmission).where(CandidateSubmission.candidate_id == cand.id)
    )
    is_finalized = existing_sub is not None

    existing_answers = {
        a.question_ref: a
        for a in db.scalars(
            select(CandidateAnswer).where(CandidateAnswer.candidate_id == cand.id)
        ).all()
    }

    for ans_raw in rec_item.get("answers", []):  # type: ignore[union-attr]
        q_ref = str(ans_raw["question_ref"])
        inc_opt = str(ans_raw["selected_original_option"])
        inc_rev = int(ans_raw["revision"])
        inc_req_id = str(ans_raw["last_client_request_id"])
        inc_saved_at = _parse_utc(str(ans_raw["saved_at"]))
        existing_ans = existing_answers.get(q_ref)

        incoming_snap = {
            "question_ref": q_ref,
            "selected_original_option": inc_opt,
            "revision": inc_rev,
            "last_client_request_id": inc_req_id,
            "saved_at": str(ans_raw["saved_at"]),
        }

        if is_finalized:
            if (
                existing_ans is None
                or existing_ans.selected_original_option != inc_opt
                or inc_rev > existing_ans.revision
            ):
                existing_snap = (
                    {
                        "question_ref": existing_ans.question_ref,
                        "selected_original_option": existing_ans.selected_original_option,
                        "revision": existing_ans.revision,
                        "last_client_request_id": existing_ans.last_client_request_id,
                        "saved_at": format_utc_timestamp(existing_ans.saved_at),
                        "submission_finalized": True,
                    }
                    if existing_ans is not None
                    else {"missing": True, "submission_finalized": True}
                )
                _add_conflict(
                    "SUBMISSION_ALREADY_FINALIZED",
                    q_ref,
                    existing_snap,
                    incoming_snap,
                )
            continue

        if existing_ans is None:
            new_ans = CandidateAnswer(
                candidate_id=cand.id,
                assignment_id=assignment.id,
                question_ref=q_ref,
                selected_original_option=inc_opt,
                revision=inc_rev,
                last_client_request_id=inc_req_id,
                saved_at=inc_saved_at,
                updated_at=now,
                imported_from_bundle_uuid=bundle_uuid,
                imported_at=now,
            )
            db.add(new_ans)
            existing_answers[q_ref] = new_ans
            continue

        # Exact identical answer/revision already restored -> no-op
        if (
            inc_rev == existing_ans.revision
            and inc_opt == existing_ans.selected_original_option
        ):
            continue

        # Higher revision with non-older timestamp -> deterministic winner
        if inc_rev > existing_ans.revision and inc_saved_at >= existing_ans.saved_at:
            existing_ans.selected_original_option = inc_opt
            existing_ans.revision = inc_rev
            existing_ans.last_client_request_id = inc_req_id
            existing_ans.saved_at = inc_saved_at
            existing_ans.updated_at = now
            existing_ans.imported_from_bundle_uuid = bundle_uuid
            existing_ans.imported_at = now
            continue

        # Lower revision with non-newer timestamp -> stale record never overwrites newer
        if inc_rev < existing_ans.revision and inc_saved_at <= existing_ans.saved_at:
            continue

        # Ambiguous / unresolvable conflict (revision vs timestamp inversion or split-brain equal revision)
        existing_snap = {
            "question_ref": existing_ans.question_ref,
            "selected_original_option": existing_ans.selected_original_option,
            "revision": existing_ans.revision,
            "last_client_request_id": existing_ans.last_client_request_id,
            "saved_at": format_utc_timestamp(existing_ans.saved_at),
        }
        _add_conflict(
            "UNRESOLVABLE_ANSWER_CONFLICT",
            q_ref,
            existing_snap,
            incoming_snap,
        )

    # 3. Reconcile CandidateSubmission (finalized submission is immutable)
    inc_sub = rec_item.get("submission")
    if isinstance(inc_sub, dict):
        if existing_sub is None:
            sub_at = _parse_utc(str(inc_sub["submitted_at"]))
            db.add(
                CandidateSubmission(
                    public_id=str(inc_sub["public_id"]),
                    candidate_id=cand.id,
                    assignment_id=assignment.id,
                    total_answered=int(inc_sub["total_answered"]),
                    submission_digest_sha256=str(inc_sub["submission_digest_sha256"]),
                    receipt_code=str(inc_sub["receipt_code"]),
                    client_request_id=str(inc_sub["client_request_id"]),
                    submitted_at=sub_at,
                    imported_from_bundle_uuid=bundle_uuid,
                    imported_at=now,
                )
            )
        elif (
            existing_sub.submission_digest_sha256 != str(inc_sub["submission_digest_sha256"])
            or existing_sub.receipt_code != str(inc_sub["receipt_code"])
        ):
            _add_conflict(
                "SUBMISSION_ALREADY_FINALIZED",
                None,
                {
                    "public_id": existing_sub.public_id,
                    "submission_digest_sha256": existing_sub.submission_digest_sha256,
                    "receipt_code": existing_sub.receipt_code,
                    "total_answered": existing_sub.total_answered,
                    "submitted_at": format_utc_timestamp(existing_sub.submitted_at),
                },
                inc_sub,
            )

    # 4. Reconcile ExamCandidate progress/status (never downgrade SUBMITTED)
    inc_status = CandidateStatus(str(rec_item["status"]))
    if existing_sub is None:
        if inc_status == CandidateStatus.SUBMITTED:
            cand.status = CandidateStatus.SUBMITTED
        elif cand.status == CandidateStatus.NOT_STARTED and inc_status != CandidateStatus.NOT_STARTED:
            cand.status = inc_status

        if rec_item.get("started_at") and cand.started_at is None:
            cand.started_at = _parse_utc(str(rec_item["started_at"]))
        if rec_item.get("deadline_at") and cand.deadline_at is None:
            cand.deadline_at = _parse_utc(str(rec_item["deadline_at"]))
        if rec_item.get("submitted_at") and cand.submitted_at is None:
            cand.submitted_at = _parse_utc(str(rec_item["submitted_at"]))

        cand.save_count = max(cand.save_count, int(rec_item.get("save_count", 0) or 0))
        cand.anomaly_count = max(
            cand.anomaly_count, int(rec_item.get("anomaly_count", 0) or 0)
        )
        if rec_item.get("last_seen_at"):
            inc_seen = _parse_utc(str(rec_item["last_seen_at"]))
            if cand.last_seen_at is None or inc_seen > cand.last_seen_at:
                cand.last_seen_at = inc_seen

    return conflicts_added


def import_sync_bundle(
    db: Session,
    *,
    assignment_public_id: str,
    storage_path: str | None = None,
    bundle_bytes: bytes | None = None,
    actor: User,
) -> tuple[SyncBundleRecord, bool]:
    """Verify Ed25519 signature, decrypt, verify offline audit chain, and atomically import sync bundle."""
    settings = get_settings()
    assignment = _load_assignment_for_sync(db, assignment_public_id)
    sync_store = get_sync_store(settings)

    if bundle_bytes is not None:
        raw_bytes = bundle_bytes
    elif storage_path is not None:
        if not sync_store.exists(storage_path):
            raise NotFoundError("Sync bundle file does not exist in sync store")
        raw_bytes = sync_store.read_all(storage_path)
    else:
        raise InvalidStateError("Either storage_path or bundle_bytes must be supplied")

    bundle_sha = hashlib.sha256(raw_bytes).hexdigest()
    try:
        bundle_doc = json.loads(raw_bytes.decode("utf-8"))
        manifest_obj = bundle_doc["manifest"]
        sig_b64 = str(bundle_doc["signature_b64"])
        ciphertext_b64 = str(bundle_doc["ciphertext_b64"])
        bundle_uuid = str(manifest_obj["bundle_uuid"])
        key_id = str(manifest_obj["signing_key_id"])
    except Exception as exc:
        _record_sync_rejection(
            db,
            actor=actor,
            target_type="ASSIGNMENT",
            target_ref=assignment.public_id,
            reason="MALFORMED_SYNC_BUNDLE",
        )
        raise InvalidStateError("Sync bundle JSON structure is malformed") from exc

    # Identity verification BEFORE signature/decrypt
    if (
        str(manifest_obj.get("assignment_public_id")) != assignment.public_id
        or str(manifest_obj.get("centre_public_id")) != assignment.centre.public_id
        or str(manifest_obj.get("centre_code")) != assignment.centre.centre_code
        or str(manifest_obj.get("session_public_id")) != assignment.exam_session.public_id
        or (
            manifest_obj.get("paper_public_id") is not None
            and str(manifest_obj.get("paper_public_id")) != assignment.paper.public_id
        )
    ):
        _record_sync_rejection(
            db,
            actor=actor,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            reason="IDENTITY_BINDING_MISMATCH",
        )
        raise InvalidStateError("Sync bundle does not match target assignment, centre, session, or paper")

    # Package reference validation if included in manifest
    target_pkg: ExamPackage | None = _current_package_for_assignment(db, assignment.id)
    if manifest_obj.get("package_public_id") is not None:
        matched_pkg = db.scalar(
            select(ExamPackage).where(
                ExamPackage.assignment_id == assignment.id,
                ExamPackage.public_id == str(manifest_obj["package_public_id"]),
            )
        )
        if matched_pkg is None or matched_pkg.version != manifest_obj.get("package_version"):
            _record_sync_rejection(
                db,
                actor=actor,
                target_type="SYNC_BUNDLE",
                target_ref=bundle_uuid,
                reason="PACKAGE_IDENTITY_MISMATCH",
            )
            raise InvalidStateError("Sync bundle package reference does not match assignment package")
        target_pkg = matched_pkg

    trusted_keys = _trusted_keys_map(db)
    pub_b64 = trusted_keys.get(key_id)
    try:
        sig_bytes = base64.b64decode(sig_b64.encode("ascii"), validate=True)
    except Exception:
        sig_bytes = b""

    if not pub_b64 or not signing.verify_manifest_signature(
        canonical_json_bytes(manifest_obj), sig_bytes, public_key_b64=pub_b64
    ):
        _record_sync_rejection(
            db,
            actor=actor,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            reason="INVALID_ED25519_SIGNATURE",
            extra_details={"signing_key_id": key_id},
        )
        raise InvalidStateError("Sync bundle failed Ed25519 signature verification")

    # Verify ciphertext digest before decryption
    actual_ct_sha = hashlib.sha256(ciphertext_b64.encode("ascii")).hexdigest()
    if actual_ct_sha != str(manifest_obj.get("ciphertext_sha256", "")):
        _record_sync_rejection(
            db,
            actor=actor,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            reason="CIPHERTEXT_SHA256_MISMATCH",
        )
        raise InvalidStateError("Sync bundle ciphertext SHA-256 mismatch")

    # Bundle ID ledger idempotency check BEFORE decrypting/modifying records
    existing_import = db.scalar(
        select(SyncBundleRecord).where(
            SyncBundleRecord.bundle_uuid == bundle_uuid,
            SyncBundleRecord.direction == "IMPORT",
        )
    )
    if existing_import is not None:
        if existing_import.bundle_sha256 != bundle_sha:
            _record_sync_rejection(
                db,
                actor=actor,
                target_type="SYNC_BUNDLE",
                target_ref=bundle_uuid,
                reason="BUNDLE_UUID_HASH_CONFLICT",
            )
            raise InvalidStateError(
                "Sync bundle UUID replayed with different bundle digest"
            )
        return _load_sync_record(db, existing_import.id), True

    aad_bytes = canonical_json_bytes(
        {
            "assignment_public_id": assignment.public_id,
            "bundle_uuid": bundle_uuid,
            "centre_public_id": assignment.centre.public_id,
            "purpose": "post_exam_sync",
        }
    )
    base_secret = auth_code.resolve_auth_hmac_key(
        configured_key=settings.centre_auth_hmac_key,
        jwt_secret_key=settings.jwt_secret_key,
    )
    plaintext_buf: bytearray | None = None
    try:
        plaintext_buf = envelope.unwrap_blob_with_hkdf_key(
            base_secret=base_secret,
            wrapped_dek_b64=str(manifest_obj["wrapped_dek_b64"]),
            wrap_nonce_b64=str(manifest_obj["wrap_nonce_b64"]),
            payload_nonce_b64=str(manifest_obj["payload_nonce_b64"]),
            ciphertext_b64=ciphertext_b64,
            aad_bytes=aad_bytes,
            hkdf_info=SYNC_HKDF_INFO,
        )
        payload = json.loads(bytes(plaintext_buf).decode("utf-8"))
    except Exception as exc:
        _record_sync_rejection(
            db,
            actor=actor,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            reason="DECRYPTION_OR_AAD_FAILED",
        )
        raise InvalidStateError("Sync bundle decryption failed") from exc
    finally:
        _wipe_bytearray(plaintext_buf)

    # Validate decrypted payload identity matches outer manifest
    if (
        str(payload.get("bundle_uuid")) != bundle_uuid
        or str(payload.get("assignment_public_id")) != assignment.public_id
        or str(payload.get("centre_public_id")) != assignment.centre.public_id
        or str(payload.get("session_public_id")) != assignment.exam_session.public_id
        or str(payload.get("paper_public_id")) != assignment.paper.public_id
    ):
        _record_sync_rejection(
            db,
            actor=actor,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            reason="PAYLOAD_IDENTITY_MISMATCH",
        )
        raise InvalidStateError("Sync bundle decrypted payload identity mismatch")

    records = payload.get("records", [])
    audit_records = payload.get("audit_records", [])
    expected_hashes = manifest_obj.get("record_hashes", [])
    expected_counts = manifest_obj.get("record_counts", {})
    if len(records) != len(expected_hashes) or payload.get("record_counts") != expected_counts:
        _record_sync_rejection(
            db,
            actor=actor,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            reason="RECORD_COUNT_MISMATCH",
        )
        raise InvalidStateError("Sync bundle record count mismatch")

    if manifest_obj.get("audit_records_sha256") is not None:
        actual_audit_sha = hashlib.sha256(canonical_json_bytes(audit_records)).hexdigest()
        if actual_audit_sha != str(manifest_obj.get("audit_records_sha256")):
            _record_sync_rejection(
                db,
                actor=actor,
                target_type="SYNC_BUNDLE",
                target_ref=bundle_uuid,
                reason="AUDIT_RECORDS_SHA256_MISMATCH",
            )
            raise InvalidStateError("Sync bundle audit records digest mismatch")

    audit_err = _verify_offline_audit_chain(audit_records)
    if audit_err is not None:
        _record_sync_rejection(
            db,
            actor=actor,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            reason=audit_err,
        )
        raise InvalidStateError(f"Offline audit chain verification failed: {audit_err}")

    valid_q_refs = set(
        db.scalars(
            select(Question.public_id)
            .join(PaperQuestion, PaperQuestion.question_id == Question.id)
            .where(PaperQuestion.paper_id == assignment.paper_id)
        ).all()
    )
    candidates_by_pub = {
        c.public_id: c
        for c in db.scalars(
            select(ExamCandidate).where(ExamCandidate.assignment_id == assignment.id)
        ).all()
    }
    candidates_by_roll = {c.roll_number: c for c in candidates_by_pub.values()}

    total_answers = 0
    total_submissions = 0
    total_variants = 0
    matched_candidates: list[tuple[ExamCandidate, dict[str, object]]] = []

    for rec_item, exp_hash in zip(records, expected_hashes):
        rec_copy = dict(rec_item)
        actual_rec_hash = rec_copy.pop("record_sha256", None)
        computed_hash = hashlib.sha256(canonical_json_bytes(rec_copy)).hexdigest()
        if actual_rec_hash != exp_hash or computed_hash != exp_hash:
            _record_sync_rejection(
                db,
                actor=actor,
                target_type="SYNC_BUNDLE",
                target_ref=bundle_uuid,
                reason="PER_RECORD_HASH_MISMATCH",
            )
            raise InvalidStateError("Sync bundle per-record SHA-256 verification failed")

        cand_pub = str(rec_item.get("candidate_public_id", ""))
        roll_no = str(rec_item.get("roll_number", "")).upper()
        cand = candidates_by_pub.get(cand_pub) or candidates_by_roll.get(roll_no)
        if cand is None or cand.roll_number != roll_no:
            _record_sync_rejection(
                db,
                actor=actor,
                target_type="SYNC_BUNDLE",
                target_ref=bundle_uuid,
                reason="UNKNOWN_OR_MISMATCHED_CANDIDATE",
                extra_details={"roll_number": roll_no},
            )
            raise InvalidStateError(
                f"Sync bundle references unauthorized or unknown candidate {roll_no}"
            )

        q_order = rec_item.get("question_order")
        if q_order is not None:
            total_variants += 1
            if not isinstance(q_order, list) or any(str(q) not in valid_q_refs for q in q_order):
                _record_sync_rejection(
                    db,
                    actor=actor,
                    target_type="SYNC_BUNDLE",
                    target_ref=bundle_uuid,
                    reason="INVALID_QUESTION_REF_IN_VARIANT",
                )
                raise InvalidStateError("Sync bundle variant contains invalid question reference")

        for ans_raw in rec_item.get("answers", []):
            if str(ans_raw.get("question_ref", "")) not in valid_q_refs:
                _record_sync_rejection(
                    db,
                    actor=actor,
                    target_type="SYNC_BUNDLE",
                    target_ref=bundle_uuid,
                    reason="INVALID_QUESTION_REF_IN_ANSWER",
                )
                raise InvalidStateError("Sync bundle answer contains invalid question reference")

        total_answers += len(rec_item.get("answers", []))
        if rec_item.get("submission") is not None:
            total_submissions += 1
        matched_candidates.append((cand, rec_item))

    if (
        len(records) != expected_counts.get("candidates")
        or total_variants != expected_counts.get("variants")
        or total_answers != expected_counts.get("answers")
        or total_submissions != expected_counts.get("submissions")
        or (
            "audit_events" in expected_counts
            and len(audit_records) != expected_counts.get("audit_events")
        )
    ):
        _record_sync_rejection(
            db,
            actor=actor,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            reason="AGGREGATE_COUNTS_MISMATCH",
        )
        raise InvalidStateError("Sync bundle aggregate counts mismatch")

    # ALL validations passed -> persist whole import in ONE transaction
    now = utc_now()
    stored_path = storage_path
    if stored_path is None:
        stored_path = (
            f"{assignment.centre.centre_code}/{assignment.public_id}/"
            f"import_{now.strftime('%Y%m%dT%H%M%SZ')}_{bundle_uuid[:8]}.sync.json"
        )
        sync_store.write_atomic(
            relative_path=stored_path,
            data=raw_bytes,
            chunk_size=settings.package_chunk_size_bytes,
        )

    total_conflicts = 0
    for cand, rec_item in matched_candidates:
        total_conflicts += _reconcile_candidate_record(
            db,
            cand=cand,
            rec_item=rec_item,
            assignment=assignment,
            target_pkg=target_pkg,
            bundle_uuid=bundle_uuid,
            now=now,
        )

    for a_entry in audit_records:
        db.add(
            ImportedAuditLog(
                public_id=new_uuid(),
                bundle_uuid=bundle_uuid,
                assignment_id=assignment.id,
                centre_id=assignment.centre.id,
                source_sequence=int(a_entry["source_sequence"]),
                event_type=str(a_entry["event_type"]),
                actor_username=str(a_entry["actor_username"]),
                target_type=str(a_entry["target_type"]),
                target_ref=str(a_entry["target_ref"]),
                details_json=str(a_entry["details_json"]),
                prev_hash=str(a_entry["prev_hash"]),
                event_hash=str(a_entry["event_hash"]),
                source_created_at=_parse_utc(str(a_entry["created_at_utc"])),
                imported_at=now,
            )
        )

    source_created_at = (
        _parse_utc(str(manifest_obj["exported_at"]))
        if manifest_obj.get("exported_at")
        else None
    )
    imp = SyncBundleRecord(
        public_id=new_uuid(),
        bundle_uuid=bundle_uuid,
        assignment_id=assignment.id,
        centre_id=assignment.centre.id,
        direction="IMPORT",
        bundle_sha256=bundle_sha,
        signature_b64=sig_b64,
        signing_key_id=key_id,
        record_counts_json=canonical_json(expected_counts),
        storage_path=stored_path,
        status="IMPORTED" if total_conflicts == 0 else "IMPORTED_WITH_CONFLICTS",
        actor_username=actor.username,
        source_created_at=source_created_at,
        conflicts_count=total_conflicts,
        imported_audit_count=len(audit_records),
        created_at=now,
    )
    db.add(imp)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(SyncBundleRecord).where(
                SyncBundleRecord.bundle_uuid == bundle_uuid,
                SyncBundleRecord.direction == "IMPORT",
            )
        )
        assert existing is not None
        return _load_sync_record(db, existing.id), True

    if total_conflicts > 0:
        record_audit_event(
            db,
            event_type="SYNC_CONFLICT",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            details={
                "assignment_public_id": assignment.public_id,
                "centre_code": assignment.centre.centre_code,
                "conflicts_count": total_conflicts,
            },
        )

    record_audit_event(
        db,
        event_type="SYNC_IMPORTED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="SYNC_BUNDLE",
        target_ref=bundle_uuid,
        details={
            "assignment_public_id": assignment.public_id,
            "centre_code": assignment.centre.centre_code,
            "bundle_sha256": bundle_sha,
            "record_counts": expected_counts,
            "conflicts_count": total_conflicts,
            "imported_audit_count": len(audit_records),
        },
    )
    db.commit()
    return _load_sync_record(db, imp.id), False


def list_sync_conflicts(
    db: Session, *, assignment_public_id: str
) -> list[SyncConflictRecord]:
    assignment = _load_assignment_for_sync(db, assignment_public_id)
    return list(
        db.scalars(
            select(SyncConflictRecord)
            .options(
                joinedload(SyncConflictRecord.assignment),
                joinedload(SyncConflictRecord.candidate),
            )
            .where(SyncConflictRecord.assignment_id == assignment.id)
            .order_by(SyncConflictRecord.created_at.desc(), SyncConflictRecord.id.desc())
        ).all()
    )


def list_imported_audit_logs(
    db: Session, *, assignment_public_id: str
) -> list[ImportedAuditLog]:
    assignment = _load_assignment_for_sync(db, assignment_public_id)
    return list(
        db.scalars(
            select(ImportedAuditLog)
            .options(
                joinedload(ImportedAuditLog.assignment),
                joinedload(ImportedAuditLog.centre),
            )
            .where(ImportedAuditLog.assignment_id == assignment.id)
            .order_by(ImportedAuditLog.source_sequence.asc(), ImportedAuditLog.id.asc())
        ).all()
    )
