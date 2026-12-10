"""Domain service for Phase 3A-1 Exam Sessions, Assignments, and Status State Machine."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.models import (
    AssignmentStatus,
    AssignmentStatusHistory,
    CentreExamAssignment,
    ExamCentre,
    ExamSession,
    JobStatus,
    Paper,
    PaperBatch,
    User,
)
from app.models.entities import new_uuid, utc_now
from app.schemas.assignments import (
    AddSessionAssignmentsRequest,
    AssignmentUpdateRequest,
    ExamSessionCreateRequest,
    ExamSessionUpdateRequest,
    ReleasePolicySchema,
    validate_schedule_consistency,
)
from app.security.audit import record_audit_event
from app.services.exceptions import (
    DuplicateResourceError,
    FieldValidationError,
    InvalidStateError,
    NotFoundError,
    PaperAssignmentValidationError,
)
from app.services.fingerprint_service import canonical_json
from app.services.package_service import invalidate_readiness_checks

NON_TERMINAL_STATUSES = {
    AssignmentStatus.DRAFT,
    AssignmentStatus.SCHEDULED,
    AssignmentStatus.ACTIVE,
}

EDITABLE_STATUSES = {
    AssignmentStatus.DRAFT,
    AssignmentStatus.SCHEDULED,
}

ALLOWED_TRANSITIONS: dict[AssignmentStatus, set[AssignmentStatus]] = {
    AssignmentStatus.DRAFT: {
        AssignmentStatus.SCHEDULED,
        AssignmentStatus.CANCELLED,
        AssignmentStatus.REVOKED,
    },
    AssignmentStatus.SCHEDULED: {
        AssignmentStatus.ACTIVE,
        AssignmentStatus.CANCELLED,
        AssignmentStatus.REVOKED,
    },
    AssignmentStatus.ACTIVE: {
        AssignmentStatus.COMPLETED,
        AssignmentStatus.REVOKED,
    },
    AssignmentStatus.COMPLETED: set(),
    AssignmentStatus.CANCELLED: set(),
    AssignmentStatus.REVOKED: set(),
}


@dataclass(frozen=True)
class PaginatedAssignments:
    items: list[CentreExamAssignment]
    total: int
    page: int
    page_size: int
    total_pages: int


@dataclass(frozen=True)
class PaginatedExamSessions:
    items: list[tuple[ExamSession, int]]
    total: int
    page: int
    page_size: int
    total_pages: int


def _serialize_release_policy(policy: ReleasePolicySchema | None) -> str | None:
    if policy is None:
        return None
    return canonical_json(policy.model_dump(mode="json"))


def _load_assignment(db: Session, assignment_public_id: str) -> CentreExamAssignment:
    assignment = db.scalar(
        select(CentreExamAssignment)
        .options(
            joinedload(CentreExamAssignment.exam_session).joinedload(ExamSession.creator),
            joinedload(CentreExamAssignment.centre),
            joinedload(CentreExamAssignment.batch),
            joinedload(CentreExamAssignment.paper),
            joinedload(CentreExamAssignment.creator),
            joinedload(CentreExamAssignment.updater),
            joinedload(CentreExamAssignment.revoker),
            joinedload(CentreExamAssignment.history),
        )
        .where(CentreExamAssignment.public_id == assignment_public_id)
    )
    if assignment is None:
        raise NotFoundError("Centre exam assignment not found")
    return assignment


def _load_session(db: Session, session_public_id: str) -> ExamSession:
    session_obj = db.scalar(
        select(ExamSession)
        .options(
            joinedload(ExamSession.creator),
            joinedload(ExamSession.updater),
            joinedload(ExamSession.assignments).joinedload(CentreExamAssignment.centre),
            joinedload(ExamSession.assignments).joinedload(CentreExamAssignment.batch),
            joinedload(ExamSession.assignments).joinedload(CentreExamAssignment.paper),
            joinedload(ExamSession.assignments).joinedload(CentreExamAssignment.creator),
            joinedload(ExamSession.assignments).joinedload(CentreExamAssignment.updater),
            joinedload(ExamSession.assignments).joinedload(CentreExamAssignment.revoker),
            joinedload(ExamSession.assignments).joinedload(CentreExamAssignment.history),
        )
        .where(ExamSession.public_id == session_public_id)
    )
    if session_obj is None:
        raise NotFoundError("Exam session not found")
    return session_obj


def list_eligible_batches(db: Session) -> list[PaperBatch]:
    """Return Phase 2 batches whose generation job completed with SUCCESS."""
    batches = list(
        db.scalars(
            select(PaperBatch)
            .options(
                joinedload(PaperBatch.job),
                joinedload(PaperBatch.config),
                joinedload(PaperBatch.creator),
            )
            .order_by(PaperBatch.created_at.desc(), PaperBatch.id.desc())
        )
        .unique()
        .all()
    )
    return [
        b for b in batches if b.job is not None and b.job.status == JobStatus.SUCCESS
    ]


def list_eligible_batch_papers(db: Session, batch_public_id: str) -> list[Paper]:
    """Return papers belonging to a verified SUCCESS Phase 2 batch."""
    batch = db.scalar(
        select(PaperBatch)
        .options(joinedload(PaperBatch.job))
        .where(PaperBatch.public_id == batch_public_id)
    )
    if batch is None:
        raise NotFoundError("Paper batch not found")
    if batch.job is None or batch.job.status != JobStatus.SUCCESS:
        raise InvalidStateError(
            "Batch is not eligible for assignment because its job is not in SUCCESS state"
        )
    return list(
        db.scalars(
            select(Paper)
            .where(Paper.batch_id == batch.id)
            .order_by(Paper.paper_index.asc(), Paper.id.asc())
        ).all()
    )


def _validate_batch_and_centre(
    db: Session,
    *,
    batch_public_id: str,
    centre_public_id: str,
) -> tuple[PaperBatch, ExamCentre]:
    batch = db.scalar(
        select(PaperBatch)
        .options(joinedload(PaperBatch.job))
        .where(PaperBatch.public_id == batch_public_id)
    )
    if batch is None:
        raise NotFoundError("Paper batch not found")
    if batch.job is None or batch.job.status != JobStatus.SUCCESS:
        raise InvalidStateError(
            "Selected batch is not in SUCCESS state and cannot be assigned"
        )

    centre = db.scalar(
        select(ExamCentre).where(ExamCentre.public_id == centre_public_id)
    )
    if centre is None:
        raise NotFoundError("Exam centre not found")
    if not centre.is_active:
        raise InvalidStateError(
            f"Exam centre '{centre.centre_code}' is inactive and cannot receive new assignments"
        )
    return batch, centre


def _validate_papers_for_assignment(
    db: Session,
    *,
    paper_public_ids: list[str],
    batch: PaperBatch,
    centre: ExamCentre,
    existing_session_id: int | None,
) -> list[Paper]:
    papers_by_pid: dict[str, Paper] = {}
    if paper_public_ids:
        loaded = list(
            db.scalars(
                select(Paper).where(Paper.public_id.in_(set(paper_public_ids)))
            ).all()
        )
        papers_by_pid = {p.public_id: p for p in loaded}

    existing_active_paper_ids: set[int] = set()
    if existing_session_id is not None and papers_by_pid:
        paper_db_ids = [p.id for p in papers_by_pid.values()]
        existing_rows = list(
            db.scalars(
                select(CentreExamAssignment.paper_id).where(
                    CentreExamAssignment.exam_session_id == existing_session_id,
                    CentreExamAssignment.centre_id == centre.id,
                    CentreExamAssignment.paper_id.in_(paper_db_ids),
                    CentreExamAssignment.status.in_(tuple(NON_TERMINAL_STATUSES)),
                )
            ).all()
        )
        existing_active_paper_ids = set(int(pid) for pid in existing_rows)

    seen_in_request: set[str] = set()
    paper_errors: list[dict[str, object]] = []
    validated_papers: list[Paper] = []

    for idx, pid in enumerate(paper_public_ids):
        if pid in seen_in_request:
            paper_errors.append(
                {
                    "index": idx,
                    "paper_public_id": pid,
                    "code": "DUPLICATE_IN_REQUEST",
                    "message": "Duplicate paper selected in the same request",
                }
            )
            continue
        seen_in_request.add(pid)

        paper = papers_by_pid.get(pid)
        if paper is None:
            paper_errors.append(
                {
                    "index": idx,
                    "paper_public_id": pid,
                    "code": "NOT_FOUND",
                    "message": "Paper not found",
                }
            )
            continue

        if paper.batch_id != batch.id:
            paper_errors.append(
                {
                    "index": idx,
                    "paper_public_id": pid,
                    "code": "WRONG_BATCH",
                    "message": f"Paper does not belong to batch '{batch.public_id}'",
                }
            )
            continue

        if not paper.paper_content_hash or not (
            paper.manifest_content_hash or paper.fingerprint_sha256
        ):
            paper_errors.append(
                {
                    "index": idx,
                    "paper_public_id": pid,
                    "code": "MISSING_HASH",
                    "message": "Paper lacks required integrity hashes",
                }
            )
            continue

        if paper.id in existing_active_paper_ids:
            paper_errors.append(
                {
                    "index": idx,
                    "paper_public_id": pid,
                    "code": "DUPLICATE_ASSIGNMENT",
                    "message": (
                        f"A non-terminal assignment already exists for centre "
                        f"'{centre.centre_code}' in this session"
                    ),
                }
            )
            continue

        validated_papers.append(paper)

    if paper_errors:
        codes = {str(e["code"]) for e in paper_errors}
        if codes == {"NOT_FOUND"}:
            status_code = 404
        elif codes == {"DUPLICATE_ASSIGNMENT"}:
            status_code = 409
        else:
            status_code = 422
        raise PaperAssignmentValidationError(
            "One or more selected papers failed assignment validation",
            paper_errors=paper_errors,
            status_code=status_code,
        )

    return validated_papers


def _create_assignments_batch(
    db: Session,
    *,
    exam_session: ExamSession,
    batch: PaperBatch,
    centre: ExamCentre,
    papers: list[Paper],
    release_policy: ReleasePolicySchema | None,
    actor: User,
    now: datetime,
) -> list[CentreExamAssignment]:
    policy_json = _serialize_release_policy(release_policy)
    created: list[CentreExamAssignment] = []

    for paper in papers:
        manifest_hash = paper.manifest_content_hash or paper.fingerprint_sha256
        paper_hash = paper.paper_content_hash or paper.fingerprint_sha256
        assignment = CentreExamAssignment(
            public_id=new_uuid(),
            exam_session_id=exam_session.id,
            batch_id=batch.id,
            paper_id=paper.id,
            centre_id=centre.id,
            status=AssignmentStatus.DRAFT,
            release_policy_json=policy_json,
            paper_content_hash_snapshot=paper_hash,
            manifest_hash_snapshot=manifest_hash,
            created_by=actor.id,
            updated_by=actor.id,
            created_at=now,
            updated_at=now,
        )
        db.add(assignment)
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise DuplicateResourceError(
                "Duplicate non-terminal assignment for (session, paper, centre)"
            ) from exc

        db.add(
            AssignmentStatusHistory(
                assignment_id=assignment.id,
                from_status=None,
                to_status=AssignmentStatus.DRAFT,
                actor_id=actor.id,
                actor_username=actor.username,
                reason="Initial assignment created",
                changed_at=now,
            )
        )
        record_audit_event(
            db,
            event_type="ASSIGNMENT_CREATED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="ASSIGNMENT",
            target_ref=assignment.public_id,
            details={
                "session_public_id": exam_session.public_id,
                "batch_public_id": batch.public_id,
                "paper_public_id": paper.public_id,
                "centre_code": centre.centre_code,
                "status": AssignmentStatus.DRAFT.value,
                "manifest_hash_snapshot": manifest_hash,
                "paper_content_hash_snapshot": paper_hash,
            },
        )
        created.append(assignment)
    return created


def create_session_with_assignments(
    db: Session,
    *,
    payload: ExamSessionCreateRequest,
    actor: User,
    now_override: datetime | None = None,
) -> ExamSession:
    """Atomically create an ExamSession and 1..N CentreExamAssignments for one active centre."""
    now = now_override or utc_now()
    if payload.start_utc <= now:
        raise FieldValidationError(
            "start_utc", "Exam start time must be in the future at creation"
        )

    batch, centre = _validate_batch_and_centre(
        db,
        batch_public_id=payload.batch_public_id,
        centre_public_id=payload.centre_public_id,
    )
    papers = _validate_papers_for_assignment(
        db,
        paper_public_ids=payload.paper_public_ids,
        batch=batch,
        centre=centre,
        existing_session_id=None,
    )

    exam_session = ExamSession(
        public_id=new_uuid(),
        title=payload.title,
        exam_date=payload.exam_date,
        start_utc=payload.start_utc,
        end_utc=payload.end_utc,
        timezone=payload.timezone,
        duration_minutes=payload.duration_minutes,
        created_by=actor.id,
        updated_by=actor.id,
        created_at=now,
        updated_at=now,
    )
    db.add(exam_session)
    db.flush()

    record_audit_event(
        db,
        event_type="EXAM_SESSION_CREATED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="EXAM_SESSION",
        target_ref=exam_session.public_id,
        details={
            "title": exam_session.title,
            "exam_date": exam_session.exam_date.isoformat(),
            "timezone": exam_session.timezone,
            "duration_minutes": exam_session.duration_minutes,
            "assignment_count": len(papers),
            "centre_code": centre.centre_code,
        },
    )

    _create_assignments_batch(
        db,
        exam_session=exam_session,
        batch=batch,
        centre=centre,
        papers=papers,
        release_policy=payload.release_policy,
        actor=actor,
        now=now,
    )
    db.commit()
    return _load_session(db, exam_session.public_id)


def add_assignments_to_session(
    db: Session,
    *,
    session_public_id: str,
    payload: AddSessionAssignmentsRequest,
    actor: User,
) -> ExamSession:
    """Atomically add 1..N paper assignments to an existing ExamSession."""
    exam_session = db.scalar(
        select(ExamSession).where(ExamSession.public_id == session_public_id)
    )
    if exam_session is None:
        raise NotFoundError("Exam session not found")

    batch, centre = _validate_batch_and_centre(
        db,
        batch_public_id=payload.batch_public_id,
        centre_public_id=payload.centre_public_id,
    )
    papers = _validate_papers_for_assignment(
        db,
        paper_public_ids=payload.paper_public_ids,
        batch=batch,
        centre=centre,
        existing_session_id=exam_session.id,
    )

    now = utc_now()
    _create_assignments_batch(
        db,
        exam_session=exam_session,
        batch=batch,
        centre=centre,
        papers=papers,
        release_policy=payload.release_policy,
        actor=actor,
        now=now,
    )
    db.commit()
    return _load_session(db, exam_session.public_id)


def _apply_session_update(
    db: Session,
    *,
    exam_session: ExamSession,
    payload: ExamSessionUpdateRequest,
    actor: User,
    now: datetime,
) -> list[str]:
    """Validate and apply updates to an ExamSession, blocking edits if any assignment is locked."""
    locked_exists = db.scalar(
        select(CentreExamAssignment.id)
        .where(
            CentreExamAssignment.exam_session_id == exam_session.id,
            CentreExamAssignment.status.in_(
                [AssignmentStatus.ACTIVE, AssignmentStatus.COMPLETED]
            ),
        )
        .limit(1)
    )
    if locked_exists is not None:
        raise InvalidStateError(
            "Cannot modify exam session schedule while any assignment is ACTIVE or COMPLETED"
        )

    new_title = payload.title if payload.title is not None else exam_session.title
    new_date = payload.exam_date if payload.exam_date is not None else exam_session.exam_date
    new_start = payload.start_utc if payload.start_utc is not None else exam_session.start_utc
    new_end = payload.end_utc if payload.end_utc is not None else exam_session.end_utc
    new_tz = payload.timezone if payload.timezone is not None else exam_session.timezone
    new_dur = (
        payload.duration_minutes
        if payload.duration_minutes is not None
        else exam_session.duration_minutes
    )

    try:
        validate_schedule_consistency(
            exam_date=new_date,
            start_utc=new_start,
            end_utc=new_end,
            timezone_name=new_tz,
            duration_minutes=new_dur,
        )
    except ValueError as exc:
        raise FieldValidationError("schedule", str(exc)) from exc

    schedule_changed = any(
        [
            new_date != exam_session.exam_date,
            new_start != exam_session.start_utc,
            new_end != exam_session.end_utc,
            new_tz != exam_session.timezone,
            new_dur != exam_session.duration_minutes,
        ]
    )
    if schedule_changed and new_start <= now:
        raise FieldValidationError(
            "start_utc", "Updated exam start time must be in the future"
        )

    changed_fields: list[str] = []
    changes: dict[str, dict[str, object]] = {}

    comparisons = [
        ("title", exam_session.title, new_title),
        ("exam_date", exam_session.exam_date.isoformat(), new_date.isoformat()),
        ("start_utc", exam_session.start_utc.isoformat(), new_start.isoformat()),
        ("end_utc", exam_session.end_utc.isoformat(), new_end.isoformat()),
        ("timezone", exam_session.timezone, new_tz),
        ("duration_minutes", exam_session.duration_minutes, new_dur),
    ]
    for fname, old_v, new_v in comparisons:
        if old_v != new_v:
            changed_fields.append(fname)
            changes[fname] = {"old": old_v, "new": new_v}

    if changed_fields:
        exam_session.title = new_title
        exam_session.exam_date = new_date
        exam_session.start_utc = new_start
        exam_session.end_utc = new_end
        exam_session.timezone = new_tz
        exam_session.duration_minutes = new_dur
        exam_session.updated_by = actor.id
        exam_session.updated_at = now
        record_audit_event(
            db,
            event_type="EXAM_SESSION_UPDATED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="EXAM_SESSION",
            target_ref=exam_session.public_id,
            details={"changed_fields": changed_fields, "changes": changes},
        )
    return changed_fields


def update_exam_session(
    db: Session,
    *,
    session_public_id: str,
    payload: ExamSessionUpdateRequest,
    actor: User,
    now_override: datetime | None = None,
) -> ExamSession:
    exam_session = db.scalar(
        select(ExamSession).where(ExamSession.public_id == session_public_id)
    )
    if exam_session is None:
        raise NotFoundError("Exam session not found")

    changed = _apply_session_update(
        db,
        exam_session=exam_session,
        payload=payload,
        actor=actor,
        now=now_override or utc_now(),
    )
    if changed:
        db.commit()
    return _load_session(db, exam_session.public_id)


def update_assignment(
    db: Session,
    *,
    assignment_public_id: str,
    payload: AssignmentUpdateRequest,
    actor: User,
    now_override: datetime | None = None,
) -> CentreExamAssignment:
    """Update an assignment (only permitted in DRAFT or SCHEDULED states)."""
    assignment = db.scalar(
        select(CentreExamAssignment)
        .options(
            joinedload(CentreExamAssignment.centre),
            joinedload(CentreExamAssignment.exam_session),
        )
        .where(CentreExamAssignment.public_id == assignment_public_id)
    )
    if assignment is None:
        raise NotFoundError("Centre exam assignment not found")

    if assignment.status not in EDITABLE_STATUSES:
        raise InvalidStateError(
            f"Assignment in '{assignment.status.value}' status is immutable and cannot be edited"
        )

    now = now_override or utc_now()
    changed_fields: list[str] = []
    changes: dict[str, dict[str, object]] = {}

    if payload.centre_public_id is not None:
        new_centre = db.scalar(
            select(ExamCentre).where(ExamCentre.public_id == payload.centre_public_id)
        )
        if new_centre is None:
            raise NotFoundError("Exam centre not found")
        if not new_centre.is_active:
            raise InvalidStateError(
                f"Exam centre '{new_centre.centre_code}' is inactive and cannot be assigned"
            )
        if new_centre.id != assignment.centre_id:
            dup = db.scalar(
                select(CentreExamAssignment.id).where(
                    CentreExamAssignment.exam_session_id == assignment.exam_session_id,
                    CentreExamAssignment.paper_id == assignment.paper_id,
                    CentreExamAssignment.centre_id == new_centre.id,
                    CentreExamAssignment.id != assignment.id,
                    CentreExamAssignment.status.in_(tuple(NON_TERMINAL_STATUSES)),
                )
            )
            if dup is not None:
                raise DuplicateResourceError(
                    f"Centre '{new_centre.centre_code}' already has a non-terminal assignment for this paper and session"
                )
            old_code = assignment.centre.centre_code
            assignment.centre_id = new_centre.id
            changed_fields.append("centre_code")
            changes["centre_code"] = {"old": old_code, "new": new_centre.centre_code}

    if payload.clear_release_policy:
        if assignment.release_policy_json is not None:
            old_policy = json.loads(assignment.release_policy_json)
            assignment.release_policy_json = None
            changed_fields.append("release_policy")
            changes["release_policy"] = {"old": old_policy, "new": None}
    elif payload.release_policy is not None:
        new_policy_json = _serialize_release_policy(payload.release_policy)
        if new_policy_json != assignment.release_policy_json:
            old_policy = (
                json.loads(assignment.release_policy_json)
                if assignment.release_policy_json
                else None
            )
            assignment.release_policy_json = new_policy_json
            changed_fields.append("release_policy")
            changes["release_policy"] = {
                "old": old_policy,
                "new": json.loads(new_policy_json) if new_policy_json else None,
            }

    session_changed: list[str] = []
    if payload.session is not None:
        session_changed = _apply_session_update(
            db,
            exam_session=assignment.exam_session,
            payload=payload.session,
            actor=actor,
            now=now,
        )

    if changed_fields or session_changed:
        assignment.updated_by = actor.id
        assignment.updated_at = now
        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            raise DuplicateResourceError(
                "Duplicate non-terminal assignment for (session, paper, centre)"
            ) from exc

        record_audit_event(
            db,
            event_type="ASSIGNMENT_UPDATED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="ASSIGNMENT",
            target_ref=assignment.public_id,
            details={
                "changed_fields": changed_fields,
                "changes": changes,
                "session_changed_fields": session_changed,
            },
        )
        db.commit()

    return _load_assignment(db, assignment.public_id)


def transition_assignment_status(
    db: Session,
    *,
    assignment_public_id: str,
    target_status: AssignmentStatus,
    reason: str | None,
    actor: User,
) -> CentreExamAssignment:
    """Enforce the manual Phase 3A-1 assignment status state machine and append history."""
    assignment = db.scalar(
        select(CentreExamAssignment)
        .options(joinedload(CentreExamAssignment.centre))
        .where(CentreExamAssignment.public_id == assignment_public_id)
    )
    if assignment is None:
        raise NotFoundError("Centre exam assignment not found")

    allowed = ALLOWED_TRANSITIONS.get(assignment.status, set())
    if target_status not in allowed:
        raise InvalidStateError(
            f"Invalid transition from '{assignment.status.value}' to '{target_status.value}'"
        )

    if target_status == AssignmentStatus.REVOKED:
        if not reason or len(reason.strip()) < 3:
            raise FieldValidationError(
                "reason", "Revocation requires a reason of at least 3 characters"
            )

    if target_status in {AssignmentStatus.SCHEDULED, AssignmentStatus.ACTIVE}:
        if not assignment.centre.is_active:
            raise InvalidStateError(
                f"Cannot transition to '{target_status.value}' while centre "
                f"'{assignment.centre.centre_code}' is inactive"
            )

    now = utc_now()
    prev_status = assignment.status
    assignment.status = target_status
    assignment.updated_by = actor.id
    assignment.updated_at = now

    if target_status == AssignmentStatus.REVOKED:
        assignment.revoked_by = actor.id
        assignment.revoked_at = now
        assignment.revoke_reason = reason
    if target_status in {AssignmentStatus.REVOKED, AssignmentStatus.CANCELLED}:
        invalidate_readiness_checks(
            db,
            assignment_id=assignment.id,
            reason=f"Assignment transitioned to {target_status.value}",
        )
        from app.services.release_service import abort_releases_for_revocation

        abort_releases_for_revocation(
            db,
            assignment_id=assignment.id,
            actor=actor,
            reason=f"Assignment transitioned to {target_status.value}",
        )

    db.add(
        AssignmentStatusHistory(
            assignment_id=assignment.id,
            from_status=prev_status,
            to_status=target_status,
            actor_id=actor.id,
            actor_username=actor.username,
            reason=reason,
            changed_at=now,
        )
    )

    if target_status == AssignmentStatus.REVOKED:
        event_type = "ASSIGNMENT_REVOKED"
    elif target_status == AssignmentStatus.CANCELLED:
        event_type = "ASSIGNMENT_CANCELLED"
    else:
        event_type = "ASSIGNMENT_STATUS_CHANGED"

    details: dict[str, object] = {
        "from_status": prev_status.value,
        "to_status": target_status.value,
        "centre_code": assignment.centre.centre_code,
    }
    if reason is not None:
        details["reason"] = reason

    record_audit_event(
        db,
        event_type=event_type,
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="ASSIGNMENT",
        target_ref=assignment.public_id,
        details=details,
    )
    db.commit()
    return _load_assignment(db, assignment.public_id)


def list_assignments(
    db: Session,
    *,
    search: str | None = None,
    status: AssignmentStatus | None = None,
    centre_public_id: str | None = None,
    batch_public_id: str | None = None,
    session_public_id: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedAssignments:
    """List assignments with search, filters, and pagination."""
    stmt = (
        select(CentreExamAssignment)
        .join(CentreExamAssignment.exam_session)
        .join(CentreExamAssignment.centre)
        .join(CentreExamAssignment.batch)
        .join(CentreExamAssignment.paper)
    )
    count_stmt = (
        select(func.count(CentreExamAssignment.id))
        .select_from(CentreExamAssignment)
        .join(CentreExamAssignment.exam_session)
        .join(CentreExamAssignment.centre)
        .join(CentreExamAssignment.batch)
        .join(CentreExamAssignment.paper)
    )

    filters = []
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        filters.append(
            or_(
                ExamSession.title.ilike(pattern),
                ExamCentre.centre_code.ilike(pattern),
                ExamCentre.name.ilike(pattern),
                Paper.public_id.ilike(pattern),
            )
        )
    if status is not None:
        filters.append(CentreExamAssignment.status == status)
    if centre_public_id:
        filters.append(ExamCentre.public_id == centre_public_id)
    if batch_public_id:
        filters.append(PaperBatch.public_id == batch_public_id)
    if session_public_id:
        filters.append(ExamSession.public_id == session_public_id)
    if date_from is not None:
        filters.append(ExamSession.exam_date >= date_from)
    if date_to is not None:
        filters.append(ExamSession.exam_date <= date_to)

    if filters:
        stmt = stmt.where(*filters)
        count_stmt = count_stmt.where(*filters)

    total = int(db.scalar(count_stmt) or 0)
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1

    items = list(
        db.scalars(
            stmt.options(
                joinedload(CentreExamAssignment.exam_session).joinedload(ExamSession.creator),
                joinedload(CentreExamAssignment.centre),
                joinedload(CentreExamAssignment.batch),
                joinedload(CentreExamAssignment.paper),
                joinedload(CentreExamAssignment.creator),
                joinedload(CentreExamAssignment.updater),
                joinedload(CentreExamAssignment.revoker),
            )
            .order_by(CentreExamAssignment.created_at.desc(), CentreExamAssignment.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .unique()
        .all()
    )
    return PaginatedAssignments(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_assignment_detail(db: Session, assignment_public_id: str) -> CentreExamAssignment:
    return _load_assignment(db, assignment_public_id)


def list_exam_sessions(
    db: Session,
    *,
    search: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedExamSessions:
    stmt = select(ExamSession)
    count_stmt = select(func.count(ExamSession.id))
    filters = []
    if search and search.strip():
        filters.append(ExamSession.title.ilike(f"%{search.strip()}%"))
    if date_from is not None:
        filters.append(ExamSession.exam_date >= date_from)
    if date_to is not None:
        filters.append(ExamSession.exam_date <= date_to)

    if filters:
        stmt = stmt.where(*filters)
        count_stmt = count_stmt.where(*filters)

    total = int(db.scalar(count_stmt) or 0)
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1

    sessions = list(
        db.scalars(
            stmt.options(joinedload(ExamSession.creator))
            .order_by(ExamSession.start_utc.desc(), ExamSession.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .unique()
        .all()
    )
    sids = [s.id for s in sessions]
    counts: dict[int, int] = {}
    if sids:
        rows = db.execute(
            select(
                CentreExamAssignment.exam_session_id,
                func.count(CentreExamAssignment.id),
            )
            .where(CentreExamAssignment.exam_session_id.in_(sids))
            .group_by(CentreExamAssignment.exam_session_id)
        ).all()
        counts = {int(sid): int(cnt) for sid, cnt in rows}

    return PaginatedExamSessions(
        items=[(s, counts.get(s.id, 0)) for s in sessions],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_exam_session_detail(db: Session, session_public_id: str) -> ExamSession:
    return _load_session(db, session_public_id)
