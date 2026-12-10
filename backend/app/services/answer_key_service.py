"""Phase 3D separately encrypted Answer Key lifecycle and post-exam 3-of-5 custodian scoring."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    AnswerKeyCustodianApproval,
    AnswerKeyPackage,
    AnswerKeyReleaseStatus,
    CandidateAnswer,
    CandidateSubmission,
    CentreExamAssignment,
    ExamCandidate,
    ExamPackage,
    KeyCustodian,
    MasterKeyConfig,
    SigningKey,
    User,
)
from app.models.entities import new_uuid, utc_now
from app.security import envelope, shamir, signing
from app.security.audit import record_audit_event
from app.services.exceptions import FieldValidationError, ForbiddenError, InvalidStateError, NotFoundError
from app.services.fingerprint_service import canonical_json
from app.services.package_container import canonical_json_bytes
from app.services.readiness_service import _trusted_keys_map
from app.services.release_memory import _wipe_bytearray, share_vault
from app.services.release_service import _ensure_utc
from app.core.config import get_settings, get_signing_settings

ANSWER_KEY_HKDF_INFO = b"sentinel-answer-key-v1"


def _ak_vault_key(ak_public_id: str) -> str:
    return f"ak:{ak_public_id}"


def _load_answer_key_full(db: Session, ak_id: int) -> AnswerKeyPackage:
    return db.scalar(
        select(AnswerKeyPackage)
        .options(
            joinedload(AnswerKeyPackage.assignment),
            joinedload(AnswerKeyPackage.centre),
            joinedload(AnswerKeyPackage.exam_session),
            joinedload(AnswerKeyPackage.paper),
            joinedload(AnswerKeyPackage.package),
            joinedload(AnswerKeyPackage.approvals).joinedload(
                AnswerKeyCustodianApproval.user
            ),
        )
        .where(AnswerKeyPackage.id == ak_id)
        .execution_options(populate_existing=True)
    )  # type: ignore[return-value]


def get_answer_key_for_assignment(
    db: Session, *, assignment_public_id: str
) -> AnswerKeyPackage:
    assignment = db.scalar(
        select(CentreExamAssignment).where(
            CentreExamAssignment.public_id == assignment_public_id
        )
    )
    if assignment is None:
        raise NotFoundError("Centre exam assignment not found")
    ak_id = db.scalar(
        select(AnswerKeyPackage.id).where(AnswerKeyPackage.assignment_id == assignment.id)
    )
    if ak_id is None:
        raise NotFoundError("No sealed answer key provisioned for this assignment")
    return _load_answer_key_full(db, ak_id)


def provision_sealed_answer_key(
    db: Session,
    *,
    assignment_public_id: str,
    actor: User,
) -> tuple[AnswerKeyPackage, bool]:
    """Encrypt paper answer key strictly separate from SEP3B paper package and ReleasedPaperHandle."""
    assignment = db.scalar(
        select(CentreExamAssignment)
        .options(
            joinedload(CentreExamAssignment.centre),
            joinedload(CentreExamAssignment.exam_session),
            joinedload(CentreExamAssignment.paper),
            joinedload(CentreExamAssignment.batch),
        )
        .where(CentreExamAssignment.public_id == assignment_public_id)
    )
    if assignment is None:
        raise NotFoundError("Centre exam assignment not found")

    existing_id = db.scalar(
        select(AnswerKeyPackage.id).where(AnswerKeyPackage.assignment_id == assignment.id)
    )
    if existing_id is not None:
        return _load_answer_key_full(db, existing_id), True

    pkg = db.scalar(
        select(ExamPackage).where(
            ExamPackage.assignment_id == assignment.id,
            ExamPackage.is_current.is_(True),
        )
    )
    if pkg is None:
        raise InvalidStateError("Generate current encrypted SEP3B package before provisioning answer key")

    master_cfg = db.scalar(select(MasterKeyConfig).limit(1))
    if master_cfg is None:
        raise InvalidStateError("Master key configuration missing")

    raw_questions = json.loads(assignment.paper.paper_content_json or "[]")
    if not raw_questions:
        raise InvalidStateError("Paper content JSON missing; cannot provision answer key")

    answers_map = {
        str(q["question_ref"]): str(q["correct_option"]).upper()
        for q in raw_questions
    }
    key_payload = {
        "assignment_public_id": assignment.public_id,
        "paper_public_id": assignment.paper.public_id,
        "package_public_id": pkg.public_id,
        "package_version": pkg.version,
        "answers": answers_map,
    }
    key_bytes = canonical_json_bytes(key_payload)
    key_sha = hashlib.sha256(key_bytes).hexdigest()

    aad_bytes = canonical_json_bytes(
        {
            "assignment_id": assignment.public_id,
            "centre_id": assignment.centre.public_id,
            "package_id": pkg.public_id,
            "package_version": pkg.version,
            "paper_id": assignment.paper.public_id,
            "purpose": "answer_key",
            "session_id": assignment.exam_session.public_id,
        }
    )
    sealed = envelope.seal_blob_to_master_pub(
        master_public_key_b64=master_cfg.public_key_b64,
        plaintext_bytes=key_bytes,
        aad_bytes=aad_bytes,
        hkdf_info=ANSWER_KEY_HKDF_INFO,
    )

    sig_cfg = get_signing_settings()
    pub_b64 = signing.derive_public_key_b64(sig_cfg.private_key_b64)
    if db.scalar(select(SigningKey).where(SigningKey.key_id == sig_cfg.key_id)) is None:
        db.add(
            SigningKey(
                key_id=sig_cfg.key_id,
                algorithm=signing.SIGNING_ALGORITHM,
                public_key_b64=pub_b64,
                public_key_sha256=signing.compute_public_key_fingerprint(pub_b64),
                is_active=True,
                created_at=utc_now(),
            )
        )
        db.flush()

    ak_manifest_bytes = canonical_json_bytes(
        {
            "assignment_public_id": assignment.public_id,
            "key_sha256": key_sha,
            "package_public_id": pkg.public_id,
            "package_version": pkg.version,
            "paper_public_id": assignment.paper.public_id,
            "purpose": "answer_key",
            "recipient_key_ref": sealed.recipient_key_ref,
        }
    )
    sig_b64 = base64.b64encode(
        signing.sign_manifest_bytes(ak_manifest_bytes, private_key_b64=sig_cfg.private_key_b64)
    ).decode("ascii")

    ak = AnswerKeyPackage(
        public_id=new_uuid(),
        assignment_id=assignment.id,
        centre_id=assignment.centre.id,
        exam_session_id=assignment.exam_session.id,
        paper_id=assignment.paper.id,
        package_id=pkg.id,
        package_version=pkg.version,
        ephemeral_pub_b64=sealed.ephemeral_pub_b64 or "",
        wrapped_dek_b64=sealed.wrapped_dek_b64,
        wrap_nonce_b64=sealed.wrap_nonce_b64,
        ciphertext_b64=sealed.ciphertext_b64,
        payload_nonce_b64=sealed.payload_nonce_b64,
        key_sha256=key_sha,
        recipient_key_ref=sealed.recipient_key_ref,
        signature_b64=sig_b64,
        signing_key_id=sig_cfg.key_id,
        status=AnswerKeyReleaseStatus.SEALED,
        required_threshold=master_cfg.threshold,
        created_by=actor.id,
        created_at=utc_now(),
    )
    db.add(ak)
    db.flush()

    record_audit_event(
        db,
        event_type="ANSWER_KEY_PROVISIONED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="ANSWER_KEY",
        target_ref=ak.public_id,
        details={
            "assignment_public_id": assignment.public_id,
            "package_version": pkg.version,
            "key_sha256": key_sha,
        },
    )
    db.commit()
    return _load_answer_key_full(db, ak.id), False


def submit_answer_key_custodian_share(
    db: Session,
    *,
    assignment_public_id: str,
    custodian_user: User,
    custodian: KeyCustodian,
    share_token: str,
) -> AnswerKeyPackage:
    """Collect fresh 3-of-5 Shamir approvals in memory STRICTLY AFTER exam window ends."""
    settings = get_settings()
    ak = get_answer_key_for_assignment(db, assignment_public_id=assignment_public_id)

    now = utc_now()
    end_utc = _ensure_utc(ak.exam_session.end_utc)
    assert end_utc is not None
    if now <= end_utc:
        record_audit_event(
            db,
            event_type="ANSWER_KEY_AUTH_DENIED",
            actor_user_id=custodian_user.id,
            actor_username=custodian_user.username,
            target_type="ANSWER_KEY",
            target_ref=ak.public_id,
            details={"reason": "EXAM_WINDOW_NOT_ENDED"},
            commit=True,
        )
        raise InvalidStateError(
            "Answer key authorization is blocked until after the scheduled examination window ends"
        )

    if ak.status in {AnswerKeyReleaseStatus.DECRYPTED, AnswerKeyReleaseStatus.REVOKED}:
        raise InvalidStateError(f"Answer key is already {ak.status.value}")
    if ak.status == AnswerKeyReleaseStatus.AUTHORIZED:
        raise InvalidStateError("Custodian threshold has already been reached for the answer key")

    existing_cust = db.scalar(
        select(AnswerKeyCustodianApproval.id).where(
            AnswerKeyCustodianApproval.answer_key_id == ak.id,
            AnswerKeyCustodianApproval.custodian_id == custodian.id,
        )
    )
    if existing_cust is not None:
        raise InvalidStateError("Custodian already approved post-exam answer key release")

    try:
        parsed_share = shamir.parse_share(share_token)
    except shamir.InvalidShareError as exc:
        raise FieldValidationError("share", str(exc)) from exc

    if parsed_share.index != custodian.share_index or not hmac.compare_digest(
        shamir.hash_share_token(share_token), custodian.share_hash
    ):
        raise ForbiddenError("Submitted share does not match authenticated custodian slot")

    vkey = _ak_vault_key(ak.public_id)
    if ak.status == AnswerKeyReleaseStatus.SEALED or not share_vault.is_active_and_unexpired(vkey):
        share_vault.create_or_reset(
            release_public_id=vkey,
            assignment_public_id=ak.assignment.public_id,
            ttl_seconds=settings.release_share_session_ttl_seconds,
        )
        ak.status = AnswerKeyReleaseStatus.PENDING

    mem_count = share_vault.add_share(
        release_public_id=vkey,
        assignment_public_id=ak.assignment.public_id,
        custodian_user_id=custodian_user.id,
        share_index=custodian.share_index,
        share_token=parsed_share.encode(),
        ttl_seconds=settings.release_share_session_ttl_seconds,
    )

    db.add(
        AnswerKeyCustodianApproval(
            answer_key_id=ak.id,
            custodian_id=custodian.id,
            user_id=custodian_user.id,
            share_index=custodian.share_index,
            approved_at=now,
        )
    )
    if mem_count >= ak.required_threshold:
        ak.status = AnswerKeyReleaseStatus.AUTHORIZED
        ak.authorized_at = now

    record_audit_event(
        db,
        event_type="ANSWER_KEY_CUSTODIAN_APPROVED",
        actor_user_id=custodian_user.id,
        actor_username=custodian_user.username,
        target_type="ANSWER_KEY",
        target_ref=ak.public_id,
        details={
            "assignment_public_id": ak.assignment.public_id,
            "custodian_slot": custodian.share_index,
            "approvals_collected": mem_count,
            "required_threshold": ak.required_threshold,
        },
    )
    db.commit()
    return _load_answer_key_full(db, ak.id)


def unlock_and_score_answer_key(
    db: Session,
    *,
    assignment_public_id: str,
    actor: User,
) -> AnswerKeyPackage:
    """Reconstruct master key from post-exam custodian shares, decrypt answer key in memory, score, and wipe."""
    ak = get_answer_key_for_assignment(db, assignment_public_id=assignment_public_id)
    now = utc_now()
    end_utc = _ensure_utc(ak.exam_session.end_utc)
    assert end_utc is not None

    if now <= end_utc:
        raise InvalidStateError("Answer key cannot be decrypted before exam window ends")
    if ak.status == AnswerKeyReleaseStatus.DECRYPTED:
        return ak
    if ak.status != AnswerKeyReleaseStatus.AUTHORIZED:
        raise InvalidStateError(
            f"Answer key requires {ak.required_threshold} post-exam custodian approvals (current status: {ak.status.value})"
        )

    # Verify signature first
    ak_manifest_bytes = canonical_json_bytes(
        {
            "assignment_public_id": ak.assignment.public_id,
            "key_sha256": ak.key_sha256,
            "package_public_id": ak.package.public_id,
            "package_version": ak.package_version,
            "paper_public_id": ak.paper.public_id,
            "purpose": "answer_key",
            "recipient_key_ref": ak.recipient_key_ref,
        }
    )
    pub_b64 = _trusted_keys_map(db).get(ak.signing_key_id)
    sig_bytes = base64.b64decode(ak.signature_b64.encode("ascii"), validate=True)
    if not pub_b64 or not signing.verify_manifest_signature(
        ak_manifest_bytes, sig_bytes, public_key_b64=pub_b64
    ):
        raise InvalidStateError("Sealed answer key signature verification failed")

    vkey = _ak_vault_key(ak.public_id)
    share_tuples = share_vault.read_shares_copy(vkey)
    master_cfg = db.scalar(select(MasterKeyConfig).limit(1))
    if master_cfg is None:
        raise InvalidStateError("Master key configuration missing")

    priv_buf: bytearray | None = None
    key_buf: bytearray | None = None
    try:
        priv_buf = bytearray(
            shamir.reconstruct_secret(
                [shamir.parse_share(tok) for _, tok in share_tuples],
                threshold=ak.required_threshold,
                secret_length=32,
            )
        )
        if not envelope.verify_master_private_and_public_key(
            priv_buf,
            expected_public_key_b64=master_cfg.public_key_b64,
            expected_check_hmac=master_cfg.priv_key_check_hmac,
        ):
            raise InvalidStateError("Answer key master key reconstruction verification failed")

        aad_bytes = canonical_json_bytes(
            {
                "assignment_id": ak.assignment.public_id,
                "centre_id": ak.centre.public_id,
                "package_id": ak.package.public_id,
                "package_version": ak.package_version,
                "paper_id": ak.paper.public_id,
                "purpose": "answer_key",
                "session_id": ak.exam_session.public_id,
            }
        )
        key_buf = envelope.unwrap_blob_with_master_priv(
            master_private_bytes=priv_buf,
            ephemeral_pub_b64=ak.ephemeral_pub_b64,
            wrapped_dek_b64=ak.wrapped_dek_b64,
            wrap_nonce_b64=ak.wrap_nonce_b64,
            payload_nonce_b64=ak.payload_nonce_b64,
            ciphertext_b64=ak.ciphertext_b64,
            aad_bytes=aad_bytes,
            hkdf_info=ANSWER_KEY_HKDF_INFO,
        )
        if hashlib.sha256(bytes(key_buf)).hexdigest() != ak.key_sha256:
            raise InvalidStateError("Decrypted answer key hash mismatch")

        key_doc = json.loads(bytes(key_buf).decode("utf-8"))
        correct_map: dict[str, str] = {
            str(k): str(v) for k, v in key_doc["answers"].items()
        }
        del key_doc

        candidates = list(
            db.scalars(
                select(ExamCandidate)
                .options(joinedload(ExamCandidate.submission))
                .where(ExamCandidate.assignment_id == ak.assignment_id)
                .order_by(ExamCandidate.roll_number.asc())
            ).all()
        )
        scores: list[dict[str, object]] = []
        for c in candidates:
            ans_rows = list(
                db.scalars(
                    select(CandidateAnswer).where(CandidateAnswer.candidate_id == c.id)
                ).all()
            )
            correct_count = sum(
                1
                for a in ans_rows
                if correct_map.get(a.question_ref) == a.selected_original_option
            )
            scores.append(
                {
                    "candidate_public_id": c.public_id,
                    "roll_number": c.roll_number,
                    "submitted": c.submission is not None,
                    "total_answered": len(ans_rows),
                    "correct_count": correct_count,
                    "total_questions": len(correct_map),
                }
            )
        del correct_map

        ak.status = AnswerKeyReleaseStatus.DECRYPTED
        ak.decrypted_at = now
        ak.score_summary_json = canonical_json(scores)

        record_audit_event(
            db,
            event_type="ANSWER_KEY_DECRYPTED_AND_SCORED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="ANSWER_KEY",
            target_ref=ak.public_id,
            details={
                "assignment_public_id": ak.assignment.public_id,
                "candidates_scored": len(scores),
            },
        )
        db.commit()
    finally:
        _wipe_bytearray(priv_buf)
        _wipe_bytearray(key_buf)
        share_vault.wipe_session(vkey)

    return _load_answer_key_full(db, ak.id)
