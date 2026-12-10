"""Domain service for Phase 3A-1 Examination Centre management."""

from __future__ import annotations

import math
from dataclasses import dataclass

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.models import (
    AssignmentStatus,
    AssignmentStatusHistory,
    CentreExamAssignment,
    ExamCentre,
    User,
)
from app.models.entities import new_uuid, utc_now
from app.schemas.centres import (
    ExamCentreCreateRequest,
    ExamCentreUpdateRequest,
    normalize_centre_code,
)
from app.security.audit import record_audit_event
from app.services.exceptions import DuplicateResourceError, InvalidStateError, NotFoundError
from app.services.package_service import invalidate_readiness_checks

NON_TERMINAL_ASSIGNMENT_STATUSES = (
    AssignmentStatus.DRAFT,
    AssignmentStatus.SCHEDULED,
    AssignmentStatus.ACTIVE,
)

# Only non-sensitive location/identity metadata may appear with old/new values in audit logs.
NON_SENSITIVE_CENTRE_FIELDS = (
    "name",
    "address",
    "city",
    "state",
    "country",
    "postal_code",
)
PII_CENTRE_FIELDS = ("contact_person", "contact_email", "contact_phone")

SORTABLE_CENTRE_COLUMNS = {
    "centre_code": ExamCentre.centre_code,
    "name": ExamCentre.name,
    "city": ExamCentre.city,
    "state": ExamCentre.state,
    "country": ExamCentre.country,
    "is_active": ExamCentre.is_active,
    "created_at": ExamCentre.created_at,
    "updated_at": ExamCentre.updated_at,
}


@dataclass(frozen=True)
class PaginatedCentres:
    items: list[tuple[ExamCentre, int]]
    total: int
    page: int
    page_size: int
    total_pages: int


def _reload_centre(db: Session, centre_id: int) -> ExamCentre:
    return db.scalar(
        select(ExamCentre)
        .options(joinedload(ExamCentre.creator), joinedload(ExamCentre.updater))
        .where(ExamCentre.id == centre_id)
    )  # type: ignore[return-value]


def _get_centre_assignment_status_counts(
    db: Session, centre_id: int
) -> dict[str, int]:
    counts = {s.value: 0 for s in AssignmentStatus}
    rows = db.execute(
        select(CentreExamAssignment.status, func.count(CentreExamAssignment.id))
        .where(CentreExamAssignment.centre_id == centre_id)
        .group_by(CentreExamAssignment.status)
    ).all()
    for st, cnt in rows:
        key = st.value if isinstance(st, AssignmentStatus) else str(st)
        counts[key] = int(cnt)
    return counts


def create_centre(
    db: Session,
    *,
    payload: ExamCentreCreateRequest,
    actor: User,
) -> tuple[ExamCentre, dict[str, int]]:
    """Create a new examination centre with immutable normalized centre_code."""
    normalized_code = normalize_centre_code(payload.centre_code)
    existing = db.scalar(
        select(ExamCentre.id).where(ExamCentre.centre_code == normalized_code)
    )
    if existing is not None:
        raise DuplicateResourceError(
            f"Exam centre code '{normalized_code}' already exists"
        )

    now = utc_now()
    centre = ExamCentre(
        public_id=new_uuid(),
        centre_code=normalized_code,
        name=payload.name,
        address=payload.address,
        city=payload.city,
        state=payload.state,
        country=payload.country,
        postal_code=payload.postal_code,
        contact_person=payload.contact_person,
        contact_email=payload.contact_email,
        contact_phone=payload.contact_phone,
        is_active=True,
        created_at=now,
        updated_at=now,
        created_by=actor.id,
        updated_by=actor.id,
    )
    db.add(centre)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateResourceError(
            f"Exam centre code '{normalized_code}' already exists"
        ) from exc

    # Never log PII (contact_email, contact_phone, contact_person) in audit entries.
    record_audit_event(
        db,
        event_type="CENTRE_CREATED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="CENTRE",
        target_ref=centre.public_id,
        details={
            "centre_code": centre.centre_code,
            "name": centre.name,
            "city": centre.city,
            "state": centre.state,
            "country": centre.country,
        },
    )
    db.commit()
    reloaded = _reload_centre(db, centre.id)
    return reloaded, {s.value: 0 for s in AssignmentStatus}


def list_centres(
    db: Session,
    *,
    search: str | None = None,
    is_active: bool | None = None,
    state: str | None = None,
    country: str | None = None,
    sort_by: str = "centre_code",
    sort_dir: str = "asc",
    page: int = 1,
    page_size: int = 20,
) -> PaginatedCentres:
    """List examination centres with search, filters, sorting, and pagination."""
    filters = []
    if search and search.strip():
        pattern = f"%{search.strip()}%"
        filters.append(
            or_(
                ExamCentre.name.ilike(pattern),
                ExamCentre.centre_code.ilike(pattern),
                ExamCentre.city.ilike(pattern),
            )
        )
    if is_active is not None:
        filters.append(ExamCentre.is_active.is_(is_active))
    if state and state.strip():
        filters.append(func.lower(ExamCentre.state) == state.strip().lower())
    if country and country.strip():
        filters.append(func.lower(ExamCentre.country) == country.strip().lower())

    count_stmt = select(func.count(ExamCentre.id))
    if filters:
        count_stmt = count_stmt.where(*filters)
    total = int(db.scalar(count_stmt) or 0)
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1

    sort_col = SORTABLE_CENTRE_COLUMNS.get(sort_by, ExamCentre.centre_code)
    order_expr = sort_col.desc() if sort_dir.lower() == "desc" else sort_col.asc()

    stmt = (
        select(ExamCentre)
        .options(joinedload(ExamCentre.creator), joinedload(ExamCentre.updater))
        .order_by(order_expr, ExamCentre.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    if filters:
        stmt = stmt.where(*filters)

    centres = list(db.scalars(stmt).unique().all())
    centre_ids = [c.id for c in centres]
    active_counts: dict[int, int] = {}
    if centre_ids:
        rows = db.execute(
            select(
                CentreExamAssignment.centre_id,
                func.count(CentreExamAssignment.id),
            )
            .where(
                CentreExamAssignment.centre_id.in_(centre_ids),
                CentreExamAssignment.status.in_(NON_TERMINAL_ASSIGNMENT_STATUSES),
            )
            .group_by(CentreExamAssignment.centre_id)
        ).all()
        active_counts = {int(cid): int(cnt) for cid, cnt in rows}

    return PaginatedCentres(
        items=[(c, active_counts.get(c.id, 0)) for c in centres],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_centre_detail(
    db: Session, centre_public_id: str
) -> tuple[ExamCentre, dict[str, int]]:
    centre = db.scalar(
        select(ExamCentre)
        .options(joinedload(ExamCentre.creator), joinedload(ExamCentre.updater))
        .where(ExamCentre.public_id == centre_public_id)
    )
    if centre is None:
        raise NotFoundError("Exam centre not found")
    counts = _get_centre_assignment_status_counts(db, centre.id)
    return centre, counts


def update_centre(
    db: Session,
    *,
    centre_public_id: str,
    payload: ExamCentreUpdateRequest,
    actor: User,
) -> tuple[ExamCentre, dict[str, int]]:
    """Update editable centre metadata while preserving immutable centre_code."""
    centre = db.scalar(
        select(ExamCentre).where(ExamCentre.public_id == centre_public_id)
    )
    if centre is None:
        raise NotFoundError("Exam centre not found")

    changed_fields: list[str] = []
    non_sensitive_changes: dict[str, dict[str, str]] = {}

    for field in NON_SENSITIVE_CENTRE_FIELDS:
        new_val = getattr(payload, field)
        if new_val is not None:
            old_val = getattr(centre, field)
            if new_val != old_val:
                setattr(centre, field, new_val)
                changed_fields.append(field)
                non_sensitive_changes[field] = {"old": str(old_val), "new": str(new_val)}

    for field in PII_CENTRE_FIELDS:
        new_val = getattr(payload, field)
        if new_val is not None:
            old_val = getattr(centre, field)
            if new_val != old_val:
                setattr(centre, field, new_val)
                # Record field name only — never log PII values in audit entries.
                changed_fields.append(field)

    if changed_fields:
        centre.updated_by = actor.id
        centre.updated_at = utc_now()
        record_audit_event(
            db,
            event_type="CENTRE_UPDATED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="CENTRE",
            target_ref=centre.public_id,
            details={
                "centre_code": centre.centre_code,
                "changed_fields": sorted(changed_fields),
                "changes": non_sensitive_changes,
            },
        )
        db.commit()

    reloaded = _reload_centre(db, centre.id)
    return reloaded, _get_centre_assignment_status_counts(db, centre.id)


def activate_centre(
    db: Session,
    *,
    centre_public_id: str,
    actor: User,
) -> tuple[ExamCentre, dict[str, int]]:
    """Reactivate an inactive exam centre."""
    centre = db.scalar(
        select(ExamCentre).where(ExamCentre.public_id == centre_public_id)
    )
    if centre is None:
        raise NotFoundError("Exam centre not found")
    if centre.is_active:
        raise InvalidStateError(f"Exam centre '{centre.centre_code}' is already active")

    now = utc_now()
    centre.is_active = True
    centre.updated_by = actor.id
    centre.updated_at = now
    record_audit_event(
        db,
        event_type="CENTRE_ACTIVATED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="CENTRE",
        target_ref=centre.public_id,
        details={"centre_code": centre.centre_code, "is_active": True},
    )
    db.commit()
    reloaded = _reload_centre(db, centre.id)
    return reloaded, _get_centre_assignment_status_counts(db, centre.id)


def deactivate_centre(
    db: Session,
    *,
    centre_public_id: str,
    confirm_revoke: bool,
    reason: str | None,
    actor: User,
) -> tuple[ExamCentre, dict[str, int], int]:
    """Deactivate a centre, rejecting if non-terminal assignments exist unless confirm_revoke=True."""
    centre = db.scalar(
        select(ExamCentre).where(ExamCentre.public_id == centre_public_id)
    )
    if centre is None:
        raise NotFoundError("Exam centre not found")
    if not centre.is_active:
        raise InvalidStateError(
            f"Exam centre '{centre.centre_code}' is already inactive"
        )

    live_assignments = list(
        db.scalars(
            select(CentreExamAssignment)
            .where(
                CentreExamAssignment.centre_id == centre.id,
                CentreExamAssignment.status.in_(NON_TERMINAL_ASSIGNMENT_STATUSES),
            )
            .order_by(CentreExamAssignment.id.asc())
        ).all()
    )

    if live_assignments and not confirm_revoke:
        by_status: dict[str, int] = {}
        for assignment in live_assignments:
            key = assignment.status.value
            by_status[key] = by_status.get(key, 0) + 1
        breakdown = ", ".join(f"{k}: {v}" for k, v in sorted(by_status.items()))
        raise InvalidStateError(
            f"Cannot deactivate centre '{centre.centre_code}': "
            f"{len(live_assignments)} non-terminal assignment(s) exist ({breakdown}). "
            "Pass confirm_revoke=true to revoke them atomically."
        )

    now = utc_now()
    revoked_count = 0
    if live_assignments:
        revoke_reason = reason or (
            f"Revoked automatically upon deactivation of centre {centre.centre_code}"
        )
        for assignment in live_assignments:
            prev_status = assignment.status
            assignment.status = AssignmentStatus.REVOKED
            assignment.revoked_by = actor.id
            assignment.revoked_at = now
            assignment.revoke_reason = revoke_reason
            assignment.updated_by = actor.id
            assignment.updated_at = now

            db.add(
                AssignmentStatusHistory(
                    assignment_id=assignment.id,
                    from_status=prev_status,
                    to_status=AssignmentStatus.REVOKED,
                    actor_id=actor.id,
                    actor_username=actor.username,
                    reason=revoke_reason,
                    changed_at=now,
                )
            )
            invalidate_readiness_checks(
                db,
                assignment_id=assignment.id,
                reason=f"Assignment revoked during deactivation of centre {centre.centre_code}",
            )
            from app.services.release_service import abort_releases_for_revocation

            abort_releases_for_revocation(
                db,
                assignment_id=assignment.id,
                actor=actor,
                reason=f"Assignment revoked during deactivation of centre {centre.centre_code}",
            )
            record_audit_event(
                db,
                event_type="ASSIGNMENT_REVOKED",
                actor_user_id=actor.id,
                actor_username=actor.username,
                target_type="ASSIGNMENT",
                target_ref=assignment.public_id,
                details={
                    "from_status": prev_status.value,
                    "to_status": AssignmentStatus.REVOKED.value,
                    "reason": revoke_reason,
                    "centre_code": centre.centre_code,
                    "due_to_centre_deactivation": True,
                },
            )
            revoked_count += 1

    centre.is_active = False
    centre.updated_by = actor.id
    centre.updated_at = now
    record_audit_event(
        db,
        event_type="CENTRE_DEACTIVATED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="CENTRE",
        target_ref=centre.public_id,
        details={
            "centre_code": centre.centre_code,
            "is_active": False,
            "confirm_revoke": confirm_revoke,
            "revoked_assignment_count": revoked_count,
        },
    )
    db.commit()
    reloaded = _reload_centre(db, centre.id)
    return reloaded, _get_centre_assignment_status_counts(db, centre.id), revoked_count
