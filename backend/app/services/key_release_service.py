"""Service coordinating exam centres, AES-256-GCM sealing, and Shamir 3-of-5 release."""

from __future__ import annotations

import base64
import hmac
import json
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.models import (
    DistributionStatus,
    ExamCentre,
    KeyCustodian,
    KeyReleaseContribution,
    KeyReleaseSession,
    KeySessionStatus,
    MasterKeyConfig,
    Paper,
    PaperDistribution,
    PaperQuestion,
    User,
    UserRole,
)
from app.models.entities import new_uuid, utc_now
from app.security import envelope, shamir
from app.security.audit import record_audit_event
from app.services.exceptions import (
    DuplicateResourceError,
    FieldValidationError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
)


@dataclass(frozen=True)
class ReconstructReleaseResult:
    session_uid: str
    distribution_uid: str
    status: DistributionStatus
    paper_id: int
    centre_code: str
    watermark_sha256: str
    verified_manifest_sha256: str
    question_count: int


def initialize_master_key_ceremony(
    db: Session,
    *,
    custodian_admins: Sequence[User],
    actor: User | None = None,
) -> dict[str, str]:
    """Initialize 3-of-5 Shamir master key ceremony for 5 independent Admin custodians.

    Returns a one-time {username: share_token} map. Plaintext shares and the
    master private key are NEVER stored in the database.
    """
    existing = db.scalar(select(MasterKeyConfig.id).limit(1))
    if existing is not None:
        raise InvalidStateError("Master key ceremony is already initialized")

    unique_admins: list[User] = []
    seen_ids: set[int] = set()
    for user in custodian_admins:
        if user.role != UserRole.ADMIN or not user.is_active:
            raise FieldValidationError(
                "custodians", "All key custodians must be active ADMIN accounts"
            )
        if user.id not in seen_ids:
            seen_ids.add(user.id)
            unique_admins.append(user)

    if len(unique_admins) != 5:
        raise FieldValidationError(
            "custodians", "Exactly 5 distinct active Admin custodians are required"
        )

    priv_bytes, pub_bytes, check_hmac = envelope.generate_master_keypair()
    shares = shamir.split_secret(priv_bytes, threshold=3, total_shares=5)
    # Clear local secret reference after splitting
    del priv_bytes

    config = MasterKeyConfig(
        public_key_b64=base64.b64encode(pub_bytes).decode("ascii"),
        priv_key_check_hmac=check_hmac,
        threshold=3,
        total_shares=5,
        created_at=utc_now(),
    )
    db.add(config)

    issued_tokens: dict[str, str] = {}
    now = utc_now()
    for admin_user, share in zip(unique_admins, shares):
        token = share.encode()
        custodian = KeyCustodian(
            user_id=admin_user.id,
            share_index=share.index,
            share_hash=shamir.hash_share_token(token),
            is_active=True,
            created_at=now,
        )
        db.add(custodian)
        issued_tokens[admin_user.username] = token

    record_audit_event(
        db,
        event_type="MASTER_KEY_CEREMONY_INITIALIZED",
        actor_user_id=actor.id if actor else None,
        actor_username=actor.username if actor else "seed",
        target_type="MASTER_KEY",
        target_ref="shamir-3-of-5",
        details={"custodians": list(issued_tokens.keys()), "threshold": 3, "total_shares": 5},
    )
    db.commit()
    return issued_tokens


def get_custodian_roster(db: Session) -> tuple[MasterKeyConfig | None, list[KeyCustodian]]:
    config = db.scalar(select(MasterKeyConfig).limit(1))
    custodians = list(
        db.scalars(
            select(KeyCustodian)
            .options(joinedload(KeyCustodian.user))
            .order_by(KeyCustodian.id.asc())
        )
        .unique()
        .all()
    )
    return config, custodians


def list_exam_centres(db: Session) -> list[ExamCentre]:
    return list(db.scalars(select(ExamCentre).order_by(ExamCentre.code.asc())).all())


def create_exam_centre(
    db: Session, *, code: str, name: str, location: str, actor: User
) -> ExamCentre:
    cleaned_code = code.strip().upper()
    existing = db.scalar(select(ExamCentre.id).where(ExamCentre.code == cleaned_code))
    if existing is not None:
        raise DuplicateResourceError(f"Exam centre code '{cleaned_code}' already exists")

    centre = ExamCentre(
        code=cleaned_code,
        name=name.strip(),
        location=location.strip(),
        is_active=True,
        created_at=utc_now(),
    )
    db.add(centre)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateResourceError("Exam centre code already exists") from exc

    record_audit_event(
        db,
        event_type="CENTRE_CREATED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="CENTRE",
        target_ref=centre.code,
        details={"name": centre.name, "location": centre.location},
    )
    db.commit()
    db.refresh(centre)
    return centre


def update_exam_centre(
    db: Session,
    *,
    code: str,
    actor: User,
    name: str | None = None,
    location: str | None = None,
    is_active: bool | None = None,
) -> ExamCentre:
    centre = db.scalar(select(ExamCentre).where(ExamCentre.code == code.strip().upper()))
    if centre is None:
        raise NotFoundError("Exam centre not found")
    if name is not None:
        centre.name = " ".join(name.strip().split())
    if location is not None:
        centre.location = " ".join(location.strip().split())
    if is_active is not None:
        centre.is_active = is_active

    record_audit_event(
        db,
        event_type="CENTRE_UPDATED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="CENTRE",
        target_ref=centre.code,
        details={"is_active": centre.is_active},
    )
    db.commit()
    db.refresh(centre)
    return centre


def seal_paper_for_centre(
    db: Session,
    *,
    paper_id: int,
    centre_code: str,
    actor: User,
) -> PaperDistribution:
    """Encrypt an examination paper package for a specific centre using AES-256-GCM."""
    master_cfg = db.scalar(select(MasterKeyConfig).limit(1))
    if master_cfg is None:
        raise InvalidStateError("Master key ceremony has not been initialized")

    paper = db.scalar(
        select(Paper)
        .options(
            joinedload(Paper.paper_questions).joinedload(PaperQuestion.question)
        )
        .where(Paper.id == paper_id)
    )
    if paper is None:
        raise NotFoundError("Paper not found")

    centre = db.scalar(
        select(ExamCentre).where(ExamCentre.code == centre_code.strip().upper())
    )
    if centre is None:
        raise NotFoundError("Exam centre not found")
    if not centre.is_active:
        raise InvalidStateError("Exam centre is inactive")

    ordered_questions = sorted(paper.paper_questions, key=lambda pq: pq.position)
    payload_json = json.dumps(
        {
            "paper_id": paper.id,
            "centre_code": centre.code,
            "manifest_json": paper.manifest_json,
            "fingerprint_sha256": paper.fingerprint_sha256,
            "question_ids": [pq.question_id for pq in ordered_questions],
            "questions": [
                {
                    "position": pq.position,
                    "text": pq.question.text,
                    "option_a": pq.question.option_a,
                    "option_b": pq.question.option_b,
                    "option_c": pq.question.option_c,
                    "option_d": pq.question.option_d,
                }
                for pq in ordered_questions
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )

    sealed = envelope.seal_paper_package(
        master_public_key_b64=master_cfg.public_key_b64,
        paper_payload_json=payload_json,
        centre_code=centre.code,
        paper_id=paper.id,
    )

    dist = PaperDistribution(
        distribution_uid=new_uuid(),
        paper_id=paper.id,
        centre_id=centre.id,
        status=DistributionStatus.SEALED,
        ephemeral_pub_b64=sealed.ephemeral_pub_b64,
        wrapped_dek_b64=sealed.wrapped_dek_b64,
        wrap_nonce_b64=sealed.wrap_nonce_b64,
        ciphertext_b64=sealed.ciphertext_b64,
        payload_nonce_b64=sealed.payload_nonce_b64,
        watermark_sha256=sealed.watermark_sha256,
        created_by=actor.id,
        released_by=None,
        created_at=utc_now(),
        released_at=None,
    )
    db.add(dist)
    db.flush()

    record_audit_event(
        db,
        event_type="PAPER_SEALED_FOR_CENTRE",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="DISTRIBUTION",
        target_ref=dist.distribution_uid,
        details={"paper_id": paper.id, "centre_code": centre.code, "watermark": dist.watermark_sha256},
    )
    db.commit()
    return get_distribution_by_uid(db, dist.distribution_uid)


def list_distributions(db: Session) -> list[PaperDistribution]:
    return list(
        db.scalars(
            select(PaperDistribution)
            .options(
                joinedload(PaperDistribution.centre),
                joinedload(PaperDistribution.creator),
                joinedload(PaperDistribution.releaser),
            )
            .order_by(PaperDistribution.created_at.desc(), PaperDistribution.id.desc())
        )
        .unique()
        .all()
    )


def get_distribution_by_uid(db: Session, distribution_uid: str) -> PaperDistribution:
    dist = db.scalar(
        select(PaperDistribution)
        .options(
            joinedload(PaperDistribution.centre),
            joinedload(PaperDistribution.creator),
            joinedload(PaperDistribution.releaser),
        )
        .where(PaperDistribution.distribution_uid == distribution_uid)
    )
    if dist is None:
        raise NotFoundError("Paper distribution not found")
    return dist


def list_key_release_sessions(db: Session) -> list[KeyReleaseSession]:
    return list(
        db.scalars(
            select(KeyReleaseSession)
            .options(
                joinedload(KeyReleaseSession.distribution).joinedload(
                    PaperDistribution.centre
                ),
                joinedload(KeyReleaseSession.initiator),
                joinedload(KeyReleaseSession.contributions)
                .joinedload(KeyReleaseContribution.custodian)
                .joinedload(KeyCustodian.user),
            )
            .order_by(KeyReleaseSession.created_at.desc(), KeyReleaseSession.id.desc())
            .execution_options(populate_existing=True)
        )
        .unique()
        .all()
    )


def get_key_release_session(db: Session, session_uid: str) -> KeyReleaseSession:
    session_obj = db.scalar(
        select(KeyReleaseSession)
        .options(
            joinedload(KeyReleaseSession.distribution).joinedload(
                PaperDistribution.centre
            ),
            joinedload(KeyReleaseSession.initiator),
            joinedload(KeyReleaseSession.contributions)
            .joinedload(KeyReleaseContribution.custodian)
            .joinedload(KeyCustodian.user),
        )
        .where(KeyReleaseSession.session_uid == session_uid)
        .execution_options(populate_existing=True)
    )
    if session_obj is None:
        raise NotFoundError("Key release session not found")
    return session_obj


def open_key_release_session(
    db: Session,
    *,
    distribution_uid: str,
    custodian_user: User,
) -> KeyReleaseSession:
    """Open a 3-of-5 Shamir key authorization session for a sealed distribution."""
    dist = get_distribution_by_uid(db, distribution_uid)
    if dist.status != DistributionStatus.SEALED:
        raise InvalidStateError("Key release can only be initiated for SEALED distributions")

    existing_open = db.scalar(
        select(KeyReleaseSession).where(
            KeyReleaseSession.distribution_id == dist.id,
            KeyReleaseSession.status.in_([KeySessionStatus.OPEN, KeySessionStatus.AUTHORIZED]),
        )
    )
    if existing_open is not None:
        return get_key_release_session(db, existing_open.session_uid)

    master_cfg = db.scalar(select(MasterKeyConfig).limit(1))
    threshold = master_cfg.threshold if master_cfg else 3

    session_obj = KeyReleaseSession(
        session_uid=new_uuid(),
        distribution_id=dist.id,
        initiated_by=custodian_user.id,
        status=KeySessionStatus.OPEN,
        required_threshold=threshold,
        created_at=utc_now(),
    )
    db.add(session_obj)
    db.flush()

    record_audit_event(
        db,
        event_type="KEY_RELEASE_SESSION_OPENED",
        actor_user_id=custodian_user.id,
        actor_username=custodian_user.username,
        target_type="KEY_SESSION",
        target_ref=session_obj.session_uid,
        details={"distribution_uid": dist.distribution_uid, "centre_code": dist.centre.code},
    )
    db.commit()
    return get_key_release_session(db, session_obj.session_uid)


def contribute_key_share(
    db: Session,
    *,
    session_uid: str,
    custodian_user: User,
    custodian: KeyCustodian,
    share_token: str,
) -> KeyReleaseSession:
    """Verify and record the authenticated custodian's own Shamir share."""
    session_obj = get_key_release_session(db, session_uid)
    if session_obj.status == KeySessionStatus.RELEASED:
        raise InvalidStateError("Key release session is already completed")
    if session_obj.status == KeySessionStatus.EXPIRED:
        raise InvalidStateError("Key release session has expired")

    try:
        parsed_share = shamir.parse_share(share_token)
    except shamir.InvalidShareError as exc:
        record_audit_event(
            db,
            event_type="KEY_SHARE_REJECTED",
            actor_user_id=custodian_user.id,
            actor_username=custodian_user.username,
            target_type="KEY_SESSION",
            target_ref=session_uid,
            details={"reason": "Malformed share format"},
            commit=True,
        )
        raise FieldValidationError("share", str(exc)) from exc

    # Strict binding: the share index AND SHA-256 commitment MUST match the authenticated custodian.
    submitted_hash = shamir.hash_share_token(share_token)
    if parsed_share.index != custodian.share_index or not hmac.compare_digest(
        submitted_hash, custodian.share_hash
    ):
        record_audit_event(
            db,
            event_type="KEY_SHARE_REJECTED",
            actor_user_id=custodian_user.id,
            actor_username=custodian_user.username,
            target_type="KEY_SESSION",
            target_ref=session_uid,
            details={"reason": "Share does not match authenticated custodian"},
            commit=True,
        )
        raise ForbiddenError(
            "Submitted key share does not match your authorized custodian identity"
        )

    already_contributed = db.scalar(
        select(KeyReleaseContribution.id).where(
            KeyReleaseContribution.session_id == session_obj.id,
            KeyReleaseContribution.custodian_id == custodian.id,
        )
    )
    if already_contributed is not None:
        raise InvalidStateError("You have already submitted your key share for this session")

    contribution = KeyReleaseContribution(
        session_id=session_obj.id,
        custodian_id=custodian.id,
        share_payload=parsed_share.encode(),
        contributed_at=utc_now(),
    )
    db.add(contribution)
    db.flush()

    total_collected = len(session_obj.contributions) + 1
    if total_collected >= session_obj.required_threshold:
        session_obj.status = KeySessionStatus.AUTHORIZED
        session_obj.authorized_at = utc_now()

    record_audit_event(
        db,
        event_type="KEY_SHARE_ACCEPTED",
        actor_user_id=custodian_user.id,
        actor_username=custodian_user.username,
        target_type="KEY_SESSION",
        target_ref=session_uid,
        details={
            "shares_collected": total_collected,
            "threshold": session_obj.required_threshold,
            "threshold_reached": total_collected >= session_obj.required_threshold,
        },
    )
    db.commit()
    return get_key_release_session(db, session_uid)


def reconstruct_and_release(
    db: Session,
    *,
    session_uid: str,
    custodian_user: User,
) -> ReconstructReleaseResult:
    """Reconstruct master private key from >= 3 Shamir shares and release AES-GCM package."""
    session_obj = get_key_release_session(db, session_uid)
    if session_obj.status == KeySessionStatus.RELEASED:
        raise InvalidStateError("Paper distribution has already been released")

    master_cfg = db.scalar(select(MasterKeyConfig).limit(1))
    if master_cfg is None:
        raise InvalidStateError("Master key configuration is missing")

    parsed_shares = []
    for contrib in session_obj.contributions:
        if contrib.share_payload:
            parsed_shares.append(shamir.parse_share(contrib.share_payload))

    if len(parsed_shares) < session_obj.required_threshold:
        record_audit_event(
            db,
            event_type="KEY_RECONSTRUCTION_DENIED",
            actor_user_id=custodian_user.id,
            actor_username=custodian_user.username,
            target_type="KEY_SESSION",
            target_ref=session_uid,
            details={
                "shares_collected": len(parsed_shares),
                "required_threshold": session_obj.required_threshold,
            },
            commit=True,
        )
        raise InvalidStateError(
            f"Threshold not met: {len(parsed_shares)} of {session_obj.required_threshold} "
            "independent shares collected"
        )

    reconstructed_priv = shamir.reconstruct_secret(
        parsed_shares,
        threshold=session_obj.required_threshold,
        secret_length=32,
    )
    if not envelope.verify_master_private_key(
        reconstructed_priv, master_cfg.priv_key_check_hmac
    ):
        record_audit_event(
            db,
            event_type="KEY_RECONSTRUCTION_FAILED",
            actor_user_id=custodian_user.id,
            actor_username=custodian_user.username,
            target_type="KEY_SESSION",
            target_ref=session_uid,
            details={"reason": "Master key verification HMAC mismatch"},
            commit=True,
        )
        raise InvalidStateError("Reconstructed key failed cryptographic verification")

    dist = session_obj.distribution
    sealed = envelope.SealedPackage(
        ephemeral_pub_b64=dist.ephemeral_pub_b64,
        wrapped_dek_b64=dist.wrapped_dek_b64,
        wrap_nonce_b64=dist.wrap_nonce_b64,
        ciphertext_b64=dist.ciphertext_b64,
        payload_nonce_b64=dist.payload_nonce_b64,
        watermark_sha256=dist.watermark_sha256,
    )
    plaintext_json = envelope.unseal_paper_package(
        master_private_bytes=reconstructed_priv,
        sealed=sealed,
        centre_code=dist.centre.code,
        paper_id=dist.paper_id,
    )
    del reconstructed_priv

    unpacked = json.loads(plaintext_json)
    now = utc_now()
    dist.status = DistributionStatus.RELEASED
    dist.released_by = custodian_user.id
    dist.released_at = now
    session_obj.status = KeySessionStatus.RELEASED
    session_obj.released_at = now

    # Scrub ephemeral share payloads once reconstruction completes
    for contrib in session_obj.contributions:
        contrib.share_payload = None

    record_audit_event(
        db,
        event_type="MASTER_KEY_RECONSTRUCTED",
        actor_user_id=custodian_user.id,
        actor_username=custodian_user.username,
        target_type="KEY_SESSION",
        target_ref=session_uid,
        details={"shares_used": len(parsed_shares)},
    )
    record_audit_event(
        db,
        event_type="PAPER_RELEASED",
        actor_user_id=custodian_user.id,
        actor_username=custodian_user.username,
        target_type="DISTRIBUTION",
        target_ref=dist.distribution_uid,
        details={
            "paper_id": dist.paper_id,
            "centre_code": dist.centre.code,
            "watermark_sha256": dist.watermark_sha256,
        },
    )
    db.commit()

    return ReconstructReleaseResult(
        session_uid=session_obj.session_uid,
        distribution_uid=dist.distribution_uid,
        status=dist.status,
        paper_id=dist.paper_id,
        centre_code=dist.centre.code,
        watermark_sha256=dist.watermark_sha256,
        verified_manifest_sha256=str(unpacked["fingerprint_sha256"]),
        question_count=len(unpacked["question_ids"]),
    )
