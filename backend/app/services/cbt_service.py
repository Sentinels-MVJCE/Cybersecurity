"""Phase 3D Offline CBT Service: Candidate Auth, Variants, Delivery, Autosave, Submission & Monitoring."""

from __future__ import annotations

import hashlib
import hmac
import json
import random
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.auth import hash_password, verify_password
from app.core.config import get_settings
from app.models import (
    AssignmentRelease,
    CandidateAnswer,
    CandidateAnswerRequest,
    CandidateAttemptCounter,
    CandidateSession,
    CandidateStatus,
    CandidateSubmission,
    CandidateVariant,
    CentreExamAssignment,
    ExamCandidate,
    ExamSessionStatus,
    ReleaseStatus,
    User,
)
from app.models.entities import new_uuid, utc_now
from app.schemas.cbt import CandidateProvisionItem
from app.security import auth_code
from app.security.audit import record_audit_event
from app.services.backup_sync_service import create_encrypted_backup
from app.services.exceptions import (
    DuplicateResourceError,
    FieldValidationError,
    ForbiddenError,
    InvalidStateError,
    LockedError,
    NotFoundError,
    RateLimitError,
)
from app.services.fingerprint_service import format_utc_timestamp
from app.services.package_container import canonical_json_bytes
from app.services.release_memory import ReleasedPaperHandle, released_paper_store
from app.services.release_service import _ensure_utc

INVESTIGATIVE_CAVEAT = (
    "Variant-to-candidate matches are investigative leak-attribution indicators only; "
    "a match alone does not constitute definitive proof of the human leaker."
)


def compute_client_fingerprint_hash(user_agent: str, extra_hint: str = "") -> str:
    raw = f"{user_agent.strip()}|{extra_hint.strip()}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def compute_session_token_hmac(raw_token: str) -> str:
    settings = get_settings()
    hmac_key = auth_code.resolve_auth_hmac_key(
        configured_key=settings.centre_auth_hmac_key,
        jwt_secret_key=settings.jwt_secret_key,
    )
    return hmac.new(
        hmac_key, b"SEP3D-CAND-SESS:" + raw_token.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def _load_assignment_for_cbt(
    db: Session,
    *,
    assignment_public_id: str,
    centre_public_id: str | None = None,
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
    if centre_public_id is not None and assignment.centre.public_id != centre_public_id:
        raise NotFoundError("Assignment does not belong to the specified centre")
    return assignment


def _get_live_released_handle(
    db: Session, assignment: CentreExamAssignment
) -> tuple[ReleasedPaperHandle, dict[str, object]]:
    """Require an active Phase 3C DECRYPTED in-memory paper handle for candidate delivery."""
    rel = db.scalar(
        select(AssignmentRelease).where(
            AssignmentRelease.assignment_id == assignment.id
        )
    )
    if rel is None or rel.status != ReleaseStatus.DECRYPTED:
        raise InvalidStateError(
            "Examination paper has not been unlocked in centre server memory (Phase 3C release required)"
        )
    handle = released_paper_store.get_handle(rel.public_id)
    if handle is None or not handle.is_usable():
        raise InvalidStateError(
            "In-memory examination paper handle expired or unavailable; trigger Phase 3C release again"
        )
    return handle, handle.read_payload_dict()


# --- Admin Roster, Monitoring & Protected Variant Inspection ---


def provision_candidates(
    db: Session,
    *,
    assignment_public_id: str,
    centre_public_id: str,
    items: list[CandidateProvisionItem],
    actor: User,
) -> list[ExamCandidate]:
    assignment = _load_assignment_for_cbt(
        db,
        assignment_public_id=assignment_public_id,
        centre_public_id=centre_public_id,
    )
    now = utc_now()
    created: list[ExamCandidate] = []
    seen_rolls: set[str] = set()
    for item in items:
        roll = item.roll_number.strip().upper()
        if roll in seen_rolls:
            raise DuplicateResourceError(f"Duplicate roll number '{roll}' in roster request")
        seen_rolls.add(roll)
        existing = db.scalar(
            select(ExamCandidate.id).where(
                ExamCandidate.assignment_id == assignment.id,
                ExamCandidate.roll_number == roll,
            )
        )
        if existing is not None:
            raise DuplicateResourceError(
                f"Candidate roll number '{roll}' is already provisioned for this assignment"
            )
        cand = ExamCandidate(
            public_id=new_uuid(),
            assignment_id=assignment.id,
            centre_id=assignment.centre_id,
            roll_number=roll,
            full_name=item.full_name,
            seat_label=item.seat_label.strip() if item.seat_label else None,
            credential_hash=hash_password(item.passcode),
            status=CandidateStatus.NOT_STARTED,
            created_by=actor.id,
            created_at=now,
            updated_at=now,
        )
        db.add(cand)
        created.append(cand)

    db.flush()
    record_audit_event(
        db,
        event_type="CANDIDATE_ROSTER_PROVISIONED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="ASSIGNMENT",
        target_ref=assignment.public_id,
        details={
            "centre_code": assignment.centre.centre_code,
            "count": len(created),
        },
    )
    db.commit()
    return created


def list_candidates_for_monitoring(
    db: Session, *, assignment_public_id: str
) -> list[tuple[ExamCandidate, int, bool]]:
    assignment = _load_assignment_for_cbt(db, assignment_public_id=assignment_public_id)
    cands = list(
        db.scalars(
            select(ExamCandidate)
            .options(joinedload(ExamCandidate.variant))
            .where(ExamCandidate.assignment_id == assignment.id)
            .order_by(ExamCandidate.roll_number.asc())
        ).all()
    )
    cand_ids = [c.id for c in cands]
    counts_by_id: dict[int, int] = {}
    if cand_ids:
        for cid, cnt in db.execute(
            select(CandidateAnswer.candidate_id, func.count(CandidateAnswer.id))
            .where(CandidateAnswer.candidate_id.in_(cand_ids))
            .group_by(CandidateAnswer.candidate_id)
        ).all():
            counts_by_id[int(cid)] = int(cnt)
    return [(c, counts_by_id.get(c.id, 0), c.variant is not None) for c in cands]


def extend_candidate_time(
    db: Session,
    *,
    candidate_public_id: str,
    extra_minutes: int,
    reason: str,
    actor: User,
) -> ExamCandidate:
    cand = db.scalar(
        select(ExamCandidate)
        .options(joinedload(ExamCandidate.assignment), joinedload(ExamCandidate.centre))
        .where(ExamCandidate.public_id == candidate_public_id)
    )
    if cand is None:
        raise NotFoundError("Candidate not found")
    if cand.status == CandidateStatus.SUBMITTED:
        raise InvalidStateError("Cannot extend time after candidate submission")

    cand.time_extension_minutes += extra_minutes
    cand.time_extension_reason = reason
    cand.extended_by = actor.id
    if cand.deadline_at is not None:
        cand.deadline_at = _ensure_utc(cand.deadline_at) + timedelta(minutes=extra_minutes)  # type: ignore[operator]
    cand.updated_at = utc_now()

    record_audit_event(
        db,
        event_type="CANDIDATE_TIME_EXTENDED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="CANDIDATE",
        target_ref=cand.public_id,
        details={
            "roll_number": cand.roll_number,
            "extra_minutes": extra_minutes,
            "reason": reason,
        },
    )
    db.commit()
    return cand


def mark_candidate_disconnected(
    db: Session, *, candidate_public_id: str, actor: User | None = None
) -> ExamCandidate:
    cand = db.scalar(
        select(ExamCandidate)
        .options(joinedload(ExamCandidate.assignment), joinedload(ExamCandidate.centre))
        .where(ExamCandidate.public_id == candidate_public_id)
    )
    if cand is None:
        raise NotFoundError("Candidate not found")
    if cand.status == CandidateStatus.IN_PROGRESS:
        cand.status = CandidateStatus.DISCONNECTED
        cand.updated_at = utc_now()
        record_audit_event(
            db,
            event_type="CANDIDATE_DISCONNECTED",
            actor_user_id=actor.id if actor else None,
            actor_username=actor.username if actor else cand.roll_number,
            target_type="CANDIDATE",
            target_ref=cand.public_id,
            details={"assignment_public_id": cand.assignment.public_id},
        )
        db.commit()
    return cand


def get_variant_mapping_for_audit(
    db: Session, *, candidate_public_id: str, actor: User
) -> tuple[ExamCandidate, CandidateVariant]:
    cand = db.scalar(
        select(ExamCandidate)
        .options(
            joinedload(ExamCandidate.assignment),
            joinedload(ExamCandidate.variant),
        )
        .where(ExamCandidate.public_id == candidate_public_id)
    )
    if cand is None:
        raise NotFoundError("Candidate not found")
    if cand.variant is None:
        raise InvalidStateError("Candidate has not been assigned an exam variant yet")

    record_audit_event(
        db,
        event_type="VARIANT_MAPPING_ACCESSED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="CANDIDATE_VARIANT",
        target_ref=cand.variant.public_id,
        details={
            "assignment_public_id": cand.assignment.public_id,
            "candidate_public_id": cand.public_id,
            "roll_number": cand.roll_number,
        },
    )
    db.commit()
    return cand, cand.variant


# --- Candidate Authentication & Brute-Force Protection ---


def _cand_attempt_scopes(
    *, assignment_public_id: str, roll_number: str, client_ip: str
) -> list[tuple[str, str]]:
    return [
        ("CANDIDATE", f"{assignment_public_id}:{roll_number}"),
        ("CLIENT_IP", client_ip or "unknown"),
    ]


def _check_candidate_rate_limit(
    db: Session,
    *,
    assignment_public_id: str,
    roll_number: str,
    client_ip: str,
    now: datetime,
) -> None:
    for scope_type, scope_key in _cand_attempt_scopes(
        assignment_public_id=assignment_public_id,
        roll_number=roll_number,
        client_ip=client_ip,
    ):
        counter = db.scalar(
            select(CandidateAttemptCounter).where(
                CandidateAttemptCounter.scope_type == scope_type,
                CandidateAttemptCounter.scope_key == scope_key,
            )
        )
        if counter is None:
            continue
        locked_until = _ensure_utc(counter.locked_until)
        backoff_until = _ensure_utc(counter.backoff_until)
        if locked_until and locked_until > now:
            wait = int((locked_until - now).total_seconds()) + 1
            raise RateLimitError(
                "Too many failed candidate login attempts; retry later",
                retry_after_seconds=wait,
            )
        if backoff_until and backoff_until > now:
            wait = int((backoff_until - now).total_seconds()) + 1
            raise RateLimitError(
                "Candidate login throttled; wait briefly before retry",
                retry_after_seconds=wait,
            )


def _record_candidate_login_failure(
    db: Session,
    *,
    assignment_public_id: str,
    roll_number: str,
    client_ip: str,
    reason: str,
    now: datetime,
) -> None:
    settings = get_settings()
    lockout_triggered = False
    for scope_type, scope_key in _cand_attempt_scopes(
        assignment_public_id=assignment_public_id,
        roll_number=roll_number,
        client_ip=client_ip,
    ):
        counter = db.scalar(
            select(CandidateAttemptCounter).where(
                CandidateAttemptCounter.scope_type == scope_type,
                CandidateAttemptCounter.scope_key == scope_key,
            )
        )
        if counter is None:
            counter = CandidateAttemptCounter(
                scope_type=scope_type,
                scope_key=scope_key,
                attempt_count=1,
                first_attempt_at=now,
                last_attempt_at=now,
            )
            db.add(counter)
        else:
            locked_until = _ensure_utc(counter.locked_until)
            if locked_until and locked_until <= now:
                counter.attempt_count = 1
                counter.first_attempt_at = now
                counter.locked_until = None
            else:
                counter.attempt_count += 1
            counter.last_attempt_at = now

        if settings.candidate_auth_backoff_base_seconds > 0:
            backoff_sec = settings.candidate_auth_backoff_base_seconds * (
                2 ** min(max(counter.attempt_count - 1, 0), 5)
            )
            counter.backoff_until = now + timedelta(seconds=backoff_sec)
        if counter.attempt_count >= settings.candidate_auth_max_attempts:
            counter.locked_until = now + timedelta(
                seconds=settings.candidate_auth_lockout_seconds
            )
            lockout_triggered = True

    record_audit_event(
        db,
        event_type="CANDIDATE_LOGIN_FAILED",
        actor_user_id=None,
        actor_username=roll_number,
        target_type="ASSIGNMENT",
        target_ref=assignment_public_id,
        details={"reason": reason, "client_ip": client_ip or "unknown"},
    )
    if lockout_triggered:
        record_audit_event(
            db,
            event_type="CANDIDATE_LOCKOUT_TRIGGERED",
            actor_user_id=None,
            actor_username=roll_number,
            target_type="ASSIGNMENT",
            target_ref=assignment_public_id,
            details={"lockout_seconds": settings.candidate_auth_lockout_seconds},
        )
    db.commit()


def _clear_candidate_counters(
    db: Session,
    *,
    assignment_public_id: str,
    roll_number: str,
    client_ip: str,
) -> None:
    for scope_type, scope_key in _cand_attempt_scopes(
        assignment_public_id=assignment_public_id,
        roll_number=roll_number,
        client_ip=client_ip,
    ):
        db.execute(
            delete(CandidateAttemptCounter).where(
                CandidateAttemptCounter.scope_type == scope_type,
                CandidateAttemptCounter.scope_key == scope_key,
            )
        )


def login_candidate(
    db: Session,
    *,
    assignment_public_id: str,
    centre_code: str,
    roll_number: str,
    passcode: str,
    client_ip: str,
    client_fingerprint_hash: str,
    device_id: int | None = None,
) -> tuple[ExamCandidate, str]:
    """Authenticate offline candidate, invalidate prior active sessions, initialize variant/timer if paper released."""
    settings = get_settings()
    now = utc_now()
    clean_roll = roll_number.strip().upper()
    clean_centre = centre_code.strip().upper()

    _check_candidate_rate_limit(
        db,
        assignment_public_id=assignment_public_id,
        roll_number=clean_roll,
        client_ip=client_ip,
        now=now,
    )

    assignment = db.scalar(
        select(CentreExamAssignment)
        .options(
            joinedload(CentreExamAssignment.centre),
            joinedload(CentreExamAssignment.exam_session),
            joinedload(CentreExamAssignment.paper),
        )
        .where(CentreExamAssignment.public_id == assignment_public_id)
    )
    if assignment is None or assignment.centre.centre_code != clean_centre:
        _record_candidate_login_failure(
            db,
            assignment_public_id=assignment_public_id,
            roll_number=clean_roll,
            client_ip=client_ip,
            reason="ASSIGNMENT_OR_CENTRE_NOT_FOUND",
            now=now,
        )
        raise ForbiddenError("Invalid candidate credentials or examination target")

    cand = db.scalar(
        select(ExamCandidate).where(
            ExamCandidate.assignment_id == assignment.id,
            ExamCandidate.roll_number == clean_roll,
        )
    )
    if cand is None or not verify_password(passcode, cand.credential_hash):
        _record_candidate_login_failure(
            db,
            assignment_public_id=assignment.public_id,
            roll_number=clean_roll,
            client_ip=client_ip,
            reason="INVALID_CREDENTIALS",
            now=now,
        )
        raise ForbiddenError("Invalid candidate credentials or examination target")

    # Require live Phase 3C DECRYPTED paper handle to start/resume exam
    _handle, payload_dict = _get_live_released_handle(db, assignment)

    # Clear brute-force failure counters
    _clear_candidate_counters(
        db,
        assignment_public_id=assignment.public_id,
        roll_number=clean_roll,
        client_ip=client_ip,
    )

    # Invalidate any previously active session for this candidate (single-session enforcement)
    old_sessions = list(
        db.scalars(
            select(CandidateSession).where(
                CandidateSession.candidate_id == cand.id,
                CandidateSession.is_active.is_(True),
            )
        ).all()
    )
    for old_s in old_sessions:
        old_s.is_active = False
        old_s.invalidated_at = now
        old_s.invalidated_reason = "Replaced by new candidate login"
        record_audit_event(
            db,
            event_type="CANDIDATE_SESSION_INVALIDATED",
            actor_user_id=None,
            actor_username=cand.roll_number,
            target_type="CANDIDATE",
            target_ref=cand.public_id,
            details={"reason": "NEW_LOGIN_REPLACED_SESSION"},
        )
    if old_sessions:
        db.flush()

    raw_token = secrets.token_urlsafe(32)
    token_hmac = compute_session_token_hmac(raw_token)
    expires_at = now + timedelta(seconds=settings.candidate_session_ttl_seconds)
    sess = CandidateSession(
        public_id=new_uuid(),
        candidate_id=cand.id,
        assignment_id=assignment.id,
        device_id=device_id,
        session_token_hmac=token_hmac,
        client_fingerprint_hash=client_fingerprint_hash,
        ip_address=client_ip or "unknown",
        is_active=True,
        expires_at=expires_at,
        created_at=now,
        last_seen_at=now,
    )
    db.add(sess)

    # Ensure persistent variant & server-authoritative deadline
    _ensure_candidate_variant_and_deadline(
        db,
        cand=cand,
        assignment=assignment,
        package_id=_get_current_package_id(db, assignment.id),
        payload_dict=payload_dict,
        now=now,
    )

    if cand.status in {CandidateStatus.NOT_STARTED, CandidateStatus.DISCONNECTED}:
        cand.status = CandidateStatus.IN_PROGRESS
    cand.last_seen_at = now
    cand.updated_at = now

    record_audit_event(
        db,
        event_type="CANDIDATE_LOGIN_SUCCESS",
        actor_user_id=None,
        actor_username=cand.roll_number,
        target_type="CANDIDATE",
        target_ref=cand.public_id,
        details={
            "assignment_public_id": assignment.public_id,
            "centre_code": assignment.centre.centre_code,
            "resumed": len(old_sessions) > 0,
        },
    )
    db.commit()
    return cand, raw_token


def _get_current_package_id(db: Session, assignment_id: int) -> int:
    rel = db.scalar(
        select(AssignmentRelease).where(AssignmentRelease.assignment_id == assignment_id)
    )
    if rel is None or rel.package_id is None:
        raise InvalidStateError("Assignment release package reference missing")
    return int(rel.package_id)


def _ensure_candidate_variant_and_deadline(
    db: Session,
    *,
    cand: ExamCandidate,
    assignment: CentreExamAssignment,
    package_id: int,
    payload_dict: dict[str, object],
    now: datetime,
) -> CandidateVariant:
    if cand.started_at is None:
        cand.started_at = now
        duration = assignment.exam_session.duration_minutes + cand.time_extension_minutes
        session_end = _ensure_utc(assignment.exam_session.end_utc)
        assert session_end is not None
        cand_end = now + timedelta(minutes=duration)
        # Enforce server-authoritative deadline capped by session end_utc (+ extensions)
        ext_end = session_end + timedelta(minutes=cand.time_extension_minutes)
        cand.deadline_at = min(cand_end, ext_end)

    existing_var = db.scalar(
        select(CandidateVariant).where(CandidateVariant.candidate_id == cand.id)
    )
    if existing_var is not None:
        return existing_var

    questions = list(payload_dict.get("questions", []))  # type: ignore[arg-type]
    if not questions:
        raise InvalidStateError("Released paper contains zero questions")

    seed_bytes = secrets.token_bytes(32)
    seed_hex = seed_bytes.hex()
    rng = random.Random(int.from_bytes(seed_bytes, "big"))

    q_refs = sorted(str(q["question_ref"]) for q in questions)
    rng.shuffle(q_refs)

    opt_orders: dict[str, list[str]] = {}
    for q_ref in q_refs:
        opts = ["A", "B", "C", "D"]
        rng.shuffle(opts)
        opt_orders[q_ref] = opts

    var_fp = hashlib.sha256(
        canonical_json_bytes(
            {
                "assignment_id": assignment.public_id,
                "candidate_id": cand.public_id,
                "option_orders": opt_orders,
                "question_order": q_refs,
            }
        )
    ).hexdigest()

    var = CandidateVariant(
        public_id=new_uuid(),
        candidate_id=cand.id,
        assignment_id=assignment.id,
        package_id=package_id,
        seed_hex=seed_hex,
        question_order_json=json.dumps(q_refs),
        option_orders_json=json.dumps(opt_orders, sort_keys=True),
        variant_fingerprint_sha256=var_fp,
        created_at=now,
    )
    db.add(var)
    db.flush()

    record_audit_event(
        db,
        event_type="CANDIDATE_VARIANT_ASSIGNED",
        actor_user_id=None,
        actor_username=cand.roll_number,
        target_type="CANDIDATE_VARIANT",
        target_ref=var.public_id,
        details={
            "assignment_public_id": assignment.public_id,
            "variant_fingerprint_sha256": var_fp,
            "question_count": len(q_refs),
        },
    )
    return var


# --- Candidate Exam State, One-Question Delivery, Autosave & Final Submit ---


def get_candidate_exam_state(
    db: Session, *, cand: ExamCandidate
) -> dict[str, object]:
    assignment = _load_assignment_for_cbt(
        db, assignment_public_id=cand.assignment.public_id
    )
    var = db.scalar(
        select(CandidateVariant).where(CandidateVariant.candidate_id == cand.id)
    )
    if var is None:
        raise InvalidStateError("Candidate variant has not been initialized")

    q_order: list[str] = json.loads(var.question_order_json)
    ref_to_idx = {ref: idx for idx, ref in enumerate(q_order)}

    answers = list(
        db.scalars(
            select(CandidateAnswer).where(CandidateAnswer.candidate_id == cand.id)
        ).all()
    )
    answered_indices = sorted(
        ref_to_idx[a.question_ref] for a in answers if a.question_ref in ref_to_idx
    )
    current_revisions = {a.question_ref: a.revision for a in answers}

    now = utc_now()
    deadline = _ensure_utc(cand.deadline_at)
    assert deadline is not None
    remaining = max(0, int((deadline - now).total_seconds()))

    cand.last_seen_at = now
    db.commit()

    sub = cand.submission
    return {
        "candidate_public_id": cand.public_id,
        "assignment_public_id": assignment.public_id,
        "centre_code": assignment.centre.centre_code,
        "centre_name": assignment.centre.name,
        "session_title": assignment.exam_session.title,
        "roll_number": cand.roll_number,
        "full_name": cand.full_name,
        "seat_label": cand.seat_label,
        "status": cand.status,
        "total_questions": len(q_order),
        "answered_indices": answered_indices,
        "current_revisions": current_revisions,
        "started_at": cand.started_at,
        "deadline_at": deadline,
        "server_utc": now,
        "remaining_seconds": remaining,
        "submitted_at": cand.submitted_at,
        "submission_receipt_code": sub.receipt_code if sub else None,
    }


def _ensure_not_leak_locked(assignment: CentreExamAssignment) -> None:
    if (
        assignment.exam_session.status == ExamSessionStatus.LEAK_LOCKED
        or assignment.paper.leak_status == "LEAK_LOCKED"
    ):
        raise LockedError(
            "Examination paper and session are locked due to a leak-response report pending admin review"
        )


def get_candidate_question(
    db: Session, *, cand: ExamCandidate, question_index: int
) -> dict[str, object]:
    """Deliver strictly ONE shuffled question from in-memory Phase 3C ReleasedPaperHandle."""
    assignment = _load_assignment_for_cbt(
        db, assignment_public_id=cand.assignment.public_id
    )
    _ensure_not_leak_locked(assignment)
    if cand.status == CandidateStatus.SUBMITTED:
        raise InvalidStateError("Examination already submitted; questions are locked")

    _handle, payload_dict = _get_live_released_handle(db, assignment)
    var = db.scalar(
        select(CandidateVariant).where(CandidateVariant.candidate_id == cand.id)
    )
    if var is None:
        raise InvalidStateError("Candidate variant missing")

    q_order: list[str] = json.loads(var.question_order_json)
    opt_orders: dict[str, list[str]] = json.loads(var.option_orders_json)
    if question_index < 0 or question_index >= len(q_order):
        raise FieldValidationError("question_index", "Question index out of bounds")

    target_ref = q_order[question_index]
    questions_by_ref = {
        str(q["question_ref"]): q for q in payload_dict.get("questions", [])  # type: ignore[arg-type]
    }
    raw_q = questions_by_ref.get(target_ref)
    if raw_q is None:
        raise NotFoundError("Question not present in released paper")

    shuffled_orig_keys = opt_orders[target_ref]  # e.g. ["C", "A", "D", "B"]
    labels = ["A", "B", "C", "D"]
    orig_field_map = {
        "A": str(raw_q["option_a"]),
        "B": str(raw_q["option_b"]),
        "C": str(raw_q["option_c"]),
        "D": str(raw_q["option_d"]),
    }
    options_out = [
        {
            "slot_index": idx,
            "label": labels[idx],
            "text": orig_field_map[orig_key],
        }
        for idx, orig_key in enumerate(shuffled_orig_keys)
    ]

    saved_ans = db.scalar(
        select(CandidateAnswer).where(
            CandidateAnswer.candidate_id == cand.id,
            CandidateAnswer.question_ref == target_ref,
        )
    )
    selected_slot: int | None = None
    rev = 0
    if saved_ans is not None:
        rev = saved_ans.revision
        if saved_ans.selected_original_option in shuffled_orig_keys:
            selected_slot = shuffled_orig_keys.index(saved_ans.selected_original_option)

    now = utc_now()
    deadline = _ensure_utc(cand.deadline_at)
    assert deadline is not None
    remaining = max(0, int((deadline - now).total_seconds()))

    cand.last_seen_at = now
    if cand.status == CandidateStatus.DISCONNECTED:
        cand.status = CandidateStatus.IN_PROGRESS
    record_audit_event(
        db,
        event_type="CANDIDATE_QUESTION_DELIVERED",
        actor_user_id=None,
        actor_username=cand.roll_number,
        target_type="CANDIDATE",
        target_ref=cand.public_id,
        details={
            "assignment_public_id": assignment.public_id,
            "question_index": question_index,
            "total_questions": len(q_order),
        },
    )
    db.commit()

    return {
        "question_index": question_index,
        "total_questions": len(q_order),
        "question_ref": target_ref,
        "topic_name": str(raw_q["topic_name"]),
        "text": str(raw_q["text"]),
        "options": options_out,
        "selected_slot_index": selected_slot,
        "revision": rev,
        "server_utc": now,
        "deadline_at": deadline,
        "remaining_seconds": remaining,
    }


def save_candidate_answer(
    db: Session,
    *,
    cand: ExamCandidate,
    question_index: int,
    question_ref: str,
    selected_slot_index: int,
    revision: int,
    client_request_id: str,
) -> dict[str, object]:
    """Transactional idempotent autosave translating shuffled slot -> original option ID."""
    settings = get_settings()
    now = utc_now()
    assignment = _load_assignment_for_cbt(
        db, assignment_public_id=cand.assignment.public_id
    )
    _ensure_not_leak_locked(assignment)

    if cand.status == CandidateStatus.SUBMITTED:
        record_audit_event(
            db,
            event_type="CANDIDATE_ANSWER_REJECTED",
            actor_user_id=None,
            actor_username=cand.roll_number,
            target_type="CANDIDATE",
            target_ref=cand.public_id,
            details={"reason": "ALREADY_SUBMITTED"},
            commit=True,
        )
        raise InvalidStateError("Examination is already submitted and locked")

    deadline = _ensure_utc(cand.deadline_at)
    assert deadline is not None
    drift = timedelta(seconds=max(0, settings.release_clock_drift_seconds))
    if now > deadline + drift:
        cand.anomaly_count += 1
        record_audit_event(
            db,
            event_type="CANDIDATE_ANSWER_REJECTED",
            actor_user_id=None,
            actor_username=cand.roll_number,
            target_type="CANDIDATE",
            target_ref=cand.public_id,
            details={"reason": "DEADLINE_EXPIRED"},
            commit=True,
        )
        raise InvalidStateError("Examination time has expired on the server")

    # Require live released paper handle (blocks writes if assignment revoked or server restarted without re-release)
    _get_live_released_handle(db, assignment)

    var = db.scalar(
        select(CandidateVariant).where(CandidateVariant.candidate_id == cand.id)
    )
    if var is None:
        raise InvalidStateError("Candidate variant not initialized")

    q_order: list[str] = json.loads(var.question_order_json)
    opt_orders: dict[str, list[str]] = json.loads(var.option_orders_json)
    if question_index < 0 or question_index >= len(q_order) or q_order[question_index] != question_ref:
        cand.anomaly_count += 1
        record_audit_event(
            db,
            event_type="CANDIDATE_ANSWER_REJECTED",
            actor_user_id=None,
            actor_username=cand.roll_number,
            target_type="CANDIDATE",
            target_ref=cand.public_id,
            details={"reason": "QUESTION_VARIANT_MISMATCH"},
            commit=True,
        )
        raise FieldValidationError("question_ref", "Question does not match assigned variant slot")

    # Idempotency check on client_request_id BEFORE revision comparison
    existing_req = db.scalar(
        select(CandidateAnswerRequest).where(
            CandidateAnswerRequest.candidate_id == cand.id,
            CandidateAnswerRequest.client_request_id == client_request_id,
        )
    )
    if existing_req is not None:
        saved_ans = db.scalar(
            select(CandidateAnswer).where(
                CandidateAnswer.candidate_id == cand.id,
                CandidateAnswer.question_ref == existing_req.question_ref,
            )
        )
        shuffled = opt_orders[existing_req.question_ref]
        slot = (
            shuffled.index(saved_ans.selected_original_option)
            if saved_ans is not None
            else selected_slot_index
        )
        return {
            "question_ref": existing_req.question_ref,
            "selected_slot_index": slot,
            "revision": saved_ans.revision if saved_ans else existing_req.revision,
            "client_request_id": client_request_id,
            "idempotent_replay": True,
            "saved_at": saved_ans.saved_at if saved_ans else existing_req.created_at,
            "server_utc": now,
            "remaining_seconds": max(0, int((deadline - now).total_seconds())),
        }

    existing_ans = db.scalar(
        select(CandidateAnswer).where(
            CandidateAnswer.candidate_id == cand.id,
            CandidateAnswer.question_ref == question_ref,
        )
    )
    if existing_ans is not None and revision <= existing_ans.revision:
        cand.anomaly_count += 1
        record_audit_event(
            db,
            event_type="CANDIDATE_ANSWER_REJECTED",
            actor_user_id=None,
            actor_username=cand.roll_number,
            target_type="CANDIDATE",
            target_ref=cand.public_id,
            details={
                "reason": "STALE_OR_OUT_OF_ORDER_REVISION",
                "supplied_revision": revision,
                "current_revision": existing_ans.revision,
            },
            commit=True,
        )
        raise InvalidStateError(
            f"Stale or out-of-order revision ({revision} <= {existing_ans.revision})"
        )

    shuffled_opts = opt_orders[question_ref]
    original_option = shuffled_opts[selected_slot_index]

    req_row = CandidateAnswerRequest(
        candidate_id=cand.id,
        client_request_id=client_request_id,
        question_ref=question_ref,
        revision=revision,
        created_at=now,
    )
    db.add(req_row)

    if existing_ans is None:
        ans_row = CandidateAnswer(
            public_id=new_uuid(),
            candidate_id=cand.id,
            assignment_id=assignment.id,
            question_ref=question_ref,
            selected_original_option=original_option,
            revision=revision,
            last_client_request_id=client_request_id,
            saved_at=now,
            updated_at=now,
        )
        db.add(ans_row)
    else:
        existing_ans.selected_original_option = original_option
        existing_ans.revision = revision
        existing_ans.last_client_request_id = client_request_id
        existing_ans.saved_at = now
        existing_ans.updated_at = now
        ans_row = existing_ans

    cand.save_count += 1
    cand.last_seen_at = now
    if cand.status == CandidateStatus.DISCONNECTED:
        cand.status = CandidateStatus.IN_PROGRESS
    cand.updated_at = now

    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        # Concurrent duplicate request ID recovery
        replay_req = db.scalar(
            select(CandidateAnswerRequest).where(
                CandidateAnswerRequest.candidate_id == cand.id,
                CandidateAnswerRequest.client_request_id == client_request_id,
            )
        )
        if replay_req is not None:
            replay_ans = db.scalar(
                select(CandidateAnswer).where(
                    CandidateAnswer.candidate_id == cand.id,
                    CandidateAnswer.question_ref == replay_req.question_ref,
                )
            )
            return {
                "question_ref": replay_req.question_ref,
                "selected_slot_index": selected_slot_index,
                "revision": replay_ans.revision if replay_ans else replay_req.revision,
                "client_request_id": client_request_id,
                "idempotent_replay": True,
                "saved_at": replay_ans.saved_at if replay_ans else replay_req.created_at,
                "server_utc": now,
                "remaining_seconds": max(0, int((deadline - now).total_seconds())),
            }
        raise

    if cand.save_count % settings.backup_save_interval == 0:
        create_encrypted_backup(
            db,
            assignment_id=assignment.id,
            trigger_reason="INTERVAL",
            created_by_label=cand.roll_number,
            commit=False,
        )

    db.commit()
    return {
        "question_ref": question_ref,
        "selected_slot_index": selected_slot_index,
        "revision": ans_row.revision,
        "client_request_id": client_request_id,
        "idempotent_replay": False,
        "saved_at": ans_row.saved_at,
        "server_utc": now,
        "remaining_seconds": max(0, int((deadline - now).total_seconds())),
    }


def submit_candidate_exam(
    db: Session,
    *,
    cand: ExamCandidate,
    client_request_id: str,
) -> dict[str, object]:
    """Irreversibly and idempotently finalize a candidate's examination."""
    settings = get_settings()
    now = utc_now()
    assignment = _load_assignment_for_cbt(
        db, assignment_public_id=cand.assignment.public_id
    )
    _ensure_not_leak_locked(assignment)
    var = db.scalar(
        select(CandidateVariant).where(CandidateVariant.candidate_id == cand.id)
    )
    total_q = len(json.loads(var.question_order_json)) if var else 0

    existing_sub = db.scalar(
        select(CandidateSubmission).where(CandidateSubmission.candidate_id == cand.id)
    )
    if existing_sub is not None:
        return {
            "candidate_public_id": cand.public_id,
            "assignment_public_id": assignment.public_id,
            "status": CandidateStatus.SUBMITTED,
            "total_answered": existing_sub.total_answered,
            "total_questions": total_q,
            "submission_digest_sha256": existing_sub.submission_digest_sha256,
            "receipt_code": existing_sub.receipt_code,
            "submitted_at": existing_sub.submitted_at,
            "idempotent_replay": True,
        }

    deadline = _ensure_utc(cand.deadline_at)
    assert deadline is not None
    drift = timedelta(seconds=max(0, settings.release_clock_drift_seconds))
    if now > deadline + drift:
        raise InvalidStateError("Examination submission deadline has passed")

    answers = list(
        db.scalars(
            select(CandidateAnswer)
            .where(CandidateAnswer.candidate_id == cand.id)
            .order_by(CandidateAnswer.question_ref.asc())
        ).all()
    )
    digest = hashlib.sha256(
        canonical_json_bytes(
            {
                "assignment_public_id": assignment.public_id,
                "candidate_public_id": cand.public_id,
                "answers": [
                    {
                        "q": a.question_ref,
                        "o": a.selected_original_option,
                        "r": a.revision,
                    }
                    for a in answers
                ],
                "submitted_at": format_utc_timestamp(now),
            }
        )
    ).hexdigest()
    receipt = f"SUB-{digest[:12].upper()}"

    sub = CandidateSubmission(
        public_id=new_uuid(),
        candidate_id=cand.id,
        assignment_id=assignment.id,
        total_answered=len(answers),
        submission_digest_sha256=digest,
        receipt_code=receipt,
        client_request_id=client_request_id,
        submitted_at=now,
    )
    db.add(sub)
    cand.status = CandidateStatus.SUBMITTED
    cand.submitted_at = now
    cand.last_seen_at = now
    cand.updated_at = now
    db.flush()

    record_audit_event(
        db,
        event_type="CANDIDATE_EXAM_SUBMITTED",
        actor_user_id=None,
        actor_username=cand.roll_number,
        target_type="CANDIDATE",
        target_ref=cand.public_id,
        details={
            "assignment_public_id": assignment.public_id,
            "total_answered": len(answers),
            "submission_digest_sha256": digest,
        },
    )
    create_encrypted_backup(
        db,
        assignment_id=assignment.id,
        trigger_reason="SUBMISSION",
        created_by_label=cand.roll_number,
        commit=False,
    )
    db.commit()

    return {
        "candidate_public_id": cand.public_id,
        "assignment_public_id": assignment.public_id,
        "status": CandidateStatus.SUBMITTED,
        "total_answered": len(answers),
        "total_questions": total_q,
        "submission_digest_sha256": digest,
        "receipt_code": receipt,
        "submitted_at": now,
        "idempotent_replay": False,
    }
