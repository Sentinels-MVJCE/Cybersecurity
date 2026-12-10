"""Phase 3D encrypted local answer backups and Ed25519-signed post-exam sync bundles."""

from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings, get_signing_settings
from app.models import (
    CandidateAnswer,
    CandidateSubmission,
    CandidateVariant,
    CentreExamAssignment,
    EncryptedAnswerBackup,
    ExamCandidate,
    MasterKeyConfig,
    SigningKey,
    SyncBundleRecord,
    User,
)
from app.models.entities import new_uuid, utc_now
from app.security import auth_code, envelope, signing
from app.security.audit import record_audit_event
from app.services.exceptions import InvalidStateError, NotFoundError
from app.services.fingerprint_service import canonical_json, format_utc_timestamp
from app.services.package_container import canonical_json_bytes
from app.services.readiness_service import _trusted_keys_map
from app.services.release_memory import _wipe_bytearray
from app.services.storage_service import get_backup_store, get_sync_store

BACKUP_HKDF_INFO = b"sentinel-backup-wrap-v1"
SYNC_HKDF_INFO = b"sentinel-sync-transport-wrap-v1"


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

    counts = {
        "candidates": len(candidates),
        "variants": variant_count,
        "answers": answer_count,
        "submissions": submission_count,
    }
    payload = {
        "assignment_public_id": assignment.public_id,
        "centre_public_id": assignment.centre.public_id,
        "centre_code": assignment.centre.centre_code,
        "session_public_id": assignment.exam_session.public_id,
        "paper_public_id": assignment.paper.public_id,
        "record_counts": counts,
        "records": records,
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

    manifest_obj = {
        "assignment_public_id": assignment.public_id,
        "bundle_uuid": bundle_uuid,
        "centre_code": assignment.centre.centre_code,
        "centre_public_id": assignment.centre.public_id,
        "ciphertext_sha256": ciphertext_sha,
        "exported_at": format_utc_timestamp(now),
        "format_version": "SEP3D-SYNC-1.0",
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
    import base64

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


def import_sync_bundle(
    db: Session,
    *,
    assignment_public_id: str,
    storage_path: str,
    actor: User,
) -> tuple[SyncBundleRecord, bool]:
    """Verify Ed25519 signature, decrypt, validate per-record hashes & counts, and idempotently import sync bundle."""
    import base64

    settings = get_settings()
    assignment = _load_assignment_for_sync(db, assignment_public_id)
    sync_store = get_sync_store(settings)
    if not sync_store.exists(storage_path):
        raise NotFoundError("Sync bundle file does not exist in sync store")

    raw_bytes = sync_store.read_all(storage_path)
    bundle_sha = hashlib.sha256(raw_bytes).hexdigest()
    try:
        bundle_doc = json.loads(raw_bytes.decode("utf-8"))
        manifest_obj = bundle_doc["manifest"]
        sig_b64 = str(bundle_doc["signature_b64"])
        ciphertext_b64 = str(bundle_doc["ciphertext_b64"])
        bundle_uuid = str(manifest_obj["bundle_uuid"])
        key_id = str(manifest_obj["signing_key_id"])
    except Exception as exc:
        record_audit_event(
            db,
            event_type="SYNC_BUNDLE_REJECTED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="ASSIGNMENT",
            target_ref=assignment.public_id,
            details={"reason": "MALFORMED_SYNC_BUNDLE"},
            commit=True,
        )
        raise InvalidStateError("Sync bundle JSON structure is malformed") from exc

    if (
        str(manifest_obj.get("assignment_public_id")) != assignment.public_id
        or str(manifest_obj.get("centre_public_id")) != assignment.centre.public_id
    ):
        record_audit_event(
            db,
            event_type="SYNC_BUNDLE_REJECTED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            details={"reason": "ASSIGNMENT_OR_CENTRE_MISMATCH"},
            commit=True,
        )
        raise InvalidStateError("Sync bundle does not match target assignment or centre")

    trusted_keys = _trusted_keys_map(db)
    pub_b64 = trusted_keys.get(key_id)
    try:
        sig_bytes = base64.b64decode(sig_b64.encode("ascii"), validate=True)
    except Exception:
        sig_bytes = b""

    if not pub_b64 or not signing.verify_manifest_signature(
        canonical_json_bytes(manifest_obj), sig_bytes, public_key_b64=pub_b64
    ):
        record_audit_event(
            db,
            event_type="SYNC_BUNDLE_REJECTED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            details={"reason": "INVALID_ED25519_SIGNATURE", "signing_key_id": key_id},
            commit=True,
        )
        raise InvalidStateError("Sync bundle failed Ed25519 signature verification")

    # Verify ciphertext digest before decryption
    actual_ct_sha = hashlib.sha256(ciphertext_b64.encode("ascii")).hexdigest()
    if actual_ct_sha != str(manifest_obj.get("ciphertext_sha256", "")):
        record_audit_event(
            db,
            event_type="SYNC_BUNDLE_REJECTED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            details={"reason": "CIPHERTEXT_SHA256_MISMATCH"},
            commit=True,
        )
        raise InvalidStateError("Sync bundle ciphertext SHA-256 mismatch")

    # Idempotency check BEFORE modifying candidate records
    existing_import = db.scalar(
        select(SyncBundleRecord).where(
            SyncBundleRecord.bundle_uuid == bundle_uuid,
            SyncBundleRecord.direction == "IMPORT",
        )
    )
    if existing_import is not None:
        if existing_import.bundle_sha256 != bundle_sha:
            record_audit_event(
                db,
                event_type="SYNC_BUNDLE_REJECTED",
                actor_user_id=actor.id,
                actor_username=actor.username,
                target_type="SYNC_BUNDLE",
                target_ref=bundle_uuid,
                details={"reason": "BUNDLE_UUID_HASH_CONFLICT"},
                commit=True,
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
        record_audit_event(
            db,
            event_type="SYNC_BUNDLE_REJECTED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            details={"reason": "DECRYPTION_OR_AAD_FAILED"},
            commit=True,
        )
        raise InvalidStateError("Sync bundle decryption failed") from exc
    finally:
        _wipe_bytearray(plaintext_buf)

    records = payload.get("records", [])
    expected_hashes = manifest_obj.get("record_hashes", [])
    expected_counts = manifest_obj.get("record_counts", {})
    if len(records) != len(expected_hashes) or payload.get("record_counts") != expected_counts:
        record_audit_event(
            db,
            event_type="SYNC_BUNDLE_REJECTED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="SYNC_BUNDLE",
            target_ref=bundle_uuid,
            details={"reason": "RECORD_COUNT_MISMATCH"},
            commit=True,
        )
        raise InvalidStateError("Sync bundle record count mismatch")

    total_answers = 0
    total_submissions = 0
    for rec_item, exp_hash in zip(records, expected_hashes):
        rec_copy = dict(rec_item)
        actual_rec_hash = rec_copy.pop("record_sha256", None)
        computed_hash = hashlib.sha256(canonical_json_bytes(rec_copy)).hexdigest()
        if actual_rec_hash != exp_hash or computed_hash != exp_hash:
            record_audit_event(
                db,
                event_type="SYNC_BUNDLE_REJECTED",
                actor_user_id=actor.id,
                actor_username=actor.username,
                target_type="SYNC_BUNDLE",
                target_ref=bundle_uuid,
                details={"reason": "PER_RECORD_HASH_MISMATCH"},
                commit=True,
            )
            raise InvalidStateError("Sync bundle per-record SHA-256 verification failed")
        total_answers += len(rec_item.get("answers", []))
        if rec_item.get("submission") is not None:
            total_submissions += 1

    if total_answers != expected_counts.get("answers") or total_submissions != expected_counts.get("submissions"):
        raise InvalidStateError("Sync bundle aggregate counts mismatch")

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
        storage_path=storage_path,
        status="IMPORTED",
        actor_username=actor.username,
        created_at=utc_now(),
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

    record_audit_event(
        db,
        event_type="SYNC_BUNDLE_IMPORTED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="SYNC_BUNDLE",
        target_ref=bundle_uuid,
        details={
            "assignment_public_id": assignment.public_id,
            "centre_code": assignment.centre.centre_code,
            "bundle_sha256": bundle_sha,
            "record_counts": expected_counts,
        },
    )
    db.commit()
    return _load_sync_record(db, imp.id), False
