"""Administrator routes for Phase 3A-1 Exam Sessions and Centre Exam Assignments."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.serializers import (
    handle_service_error,
    to_assignment_detail_out,
    to_assignment_summary_out,
    to_eligible_batch_out,
    to_eligible_batch_paper_out,
    to_exam_session_summary_out,
    to_exam_session_with_assignments_out,
)
from app.core.db import get_db
from app.core.permissions import require_admin
from app.models import AssignmentStatus, User
from app.schemas.assignments import (
    AddSessionAssignmentsRequest,
    AssignmentCancelRequest,
    AssignmentDetailOut,
    AssignmentRevokeRequest,
    AssignmentTransitionRequest,
    AssignmentUpdateRequest,
    EligibleBatchOut,
    EligibleBatchPaperOut,
    ExamSessionCreateRequest,
    ExamSessionUpdateRequest,
    ExamSessionWithAssignmentsOut,
    PaginatedAssignmentsOut,
    PaginatedExamSessionsOut,
)
from app.services import assignment_service
from app.services.exceptions import ServiceError

router = APIRouter(
    prefix="/api/admin",
    tags=["admin-assignments"],
    dependencies=[Depends(require_admin)],
)


@router.get("/assignments/eligible-batches", response_model=list[EligibleBatchOut])
def list_eligible_batches(db: Session = Depends(get_db)) -> list[EligibleBatchOut]:
    batches = assignment_service.list_eligible_batches(db)
    return [to_eligible_batch_out(b) for b in batches]


@router.get(
    "/assignments/eligible-batches/{batch_public_id}/papers",
    response_model=list[EligibleBatchPaperOut],
)
def list_eligible_batch_papers(
    batch_public_id: str,
    db: Session = Depends(get_db),
) -> list[EligibleBatchPaperOut]:
    try:
        papers = assignment_service.list_eligible_batch_papers(db, batch_public_id)
        return [to_eligible_batch_paper_out(p) for p in papers]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/exam-sessions", response_model=PaginatedExamSessionsOut)
def list_exam_sessions(
    search: str | None = Query(default=None, max_length=200),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> PaginatedExamSessionsOut:
    res = assignment_service.list_exam_sessions(
        db,
        search=search,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )
    return PaginatedExamSessionsOut(
        items=[to_exam_session_summary_out(s, cnt) for s, cnt in res.items],
        total=res.total,
        page=res.page,
        page_size=res.page_size,
        total_pages=res.total_pages,
    )


@router.post(
    "/exam-sessions",
    response_model=ExamSessionWithAssignmentsOut,
    status_code=status.HTTP_201_CREATED,
)
def create_exam_session_with_assignments(
    payload: ExamSessionCreateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExamSessionWithAssignmentsOut:
    try:
        session_obj = assignment_service.create_session_with_assignments(
            db, payload=payload, actor=current_admin
        )
        return to_exam_session_with_assignments_out(session_obj)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get(
    "/exam-sessions/{session_public_id}",
    response_model=ExamSessionWithAssignmentsOut,
)
def get_exam_session(
    session_public_id: str,
    db: Session = Depends(get_db),
) -> ExamSessionWithAssignmentsOut:
    try:
        session_obj = assignment_service.get_exam_session_detail(db, session_public_id)
        return to_exam_session_with_assignments_out(session_obj)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.patch(
    "/exam-sessions/{session_public_id}",
    response_model=ExamSessionWithAssignmentsOut,
)
def update_exam_session(
    session_public_id: str,
    payload: ExamSessionUpdateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExamSessionWithAssignmentsOut:
    try:
        session_obj = assignment_service.update_exam_session(
            db,
            session_public_id=session_public_id,
            payload=payload,
            actor=current_admin,
        )
        return to_exam_session_with_assignments_out(session_obj)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/exam-sessions/{session_public_id}/assignments",
    response_model=ExamSessionWithAssignmentsOut,
    status_code=status.HTTP_201_CREATED,
)
def add_assignments_to_exam_session(
    session_public_id: str,
    payload: AddSessionAssignmentsRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExamSessionWithAssignmentsOut:
    try:
        session_obj = assignment_service.add_assignments_to_session(
            db,
            session_public_id=session_public_id,
            payload=payload,
            actor=current_admin,
        )
        return to_exam_session_with_assignments_out(session_obj)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/assignments", response_model=PaginatedAssignmentsOut)
def list_assignments(
    search: str | None = Query(default=None, max_length=200),
    status_filter: AssignmentStatus | None = Query(default=None, alias="status"),
    centre_public_id: str | None = Query(default=None, max_length=64),
    batch_public_id: str | None = Query(default=None, max_length=64),
    session_public_id: str | None = Query(default=None, max_length=64),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> PaginatedAssignmentsOut:
    res = assignment_service.list_assignments(
        db,
        search=search,
        status=status_filter,
        centre_public_id=centre_public_id,
        batch_public_id=batch_public_id,
        session_public_id=session_public_id,
        date_from=date_from,
        date_to=date_to,
        page=page,
        page_size=page_size,
    )
    return PaginatedAssignmentsOut(
        items=[to_assignment_summary_out(a) for a in res.items],
        total=res.total,
        page=res.page,
        page_size=res.page_size,
        total_pages=res.total_pages,
    )


@router.get("/assignments/{assignment_public_id}", response_model=AssignmentDetailOut)
def get_assignment_detail(
    assignment_public_id: str,
    db: Session = Depends(get_db),
) -> AssignmentDetailOut:
    try:
        assignment = assignment_service.get_assignment_detail(db, assignment_public_id)
        return to_assignment_detail_out(assignment)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.patch("/assignments/{assignment_public_id}", response_model=AssignmentDetailOut)
def update_assignment(
    assignment_public_id: str,
    payload: AssignmentUpdateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AssignmentDetailOut:
    try:
        assignment = assignment_service.update_assignment(
            db,
            assignment_public_id=assignment_public_id,
            payload=payload,
            actor=current_admin,
        )
        return to_assignment_detail_out(assignment)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/assignments/{assignment_public_id}/transition",
    response_model=AssignmentDetailOut,
)
def transition_assignment(
    assignment_public_id: str,
    payload: AssignmentTransitionRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AssignmentDetailOut:
    try:
        assignment = assignment_service.transition_assignment_status(
            db,
            assignment_public_id=assignment_public_id,
            target_status=payload.target_status,
            reason=payload.reason,
            actor=current_admin,
        )
        return to_assignment_detail_out(assignment)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/assignments/{assignment_public_id}/cancel",
    response_model=AssignmentDetailOut,
)
def cancel_assignment(
    assignment_public_id: str,
    payload: AssignmentCancelRequest = Body(default_factory=AssignmentCancelRequest),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AssignmentDetailOut:
    try:
        assignment = assignment_service.transition_assignment_status(
            db,
            assignment_public_id=assignment_public_id,
            target_status=AssignmentStatus.CANCELLED,
            reason=payload.reason,
            actor=current_admin,
        )
        return to_assignment_detail_out(assignment)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/assignments/{assignment_public_id}/revoke",
    response_model=AssignmentDetailOut,
)
def revoke_assignment(
    assignment_public_id: str,
    payload: AssignmentRevokeRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AssignmentDetailOut:
    try:
        assignment = assignment_service.transition_assignment_status(
            db,
            assignment_public_id=assignment_public_id,
            target_status=AssignmentStatus.REVOKED,
            reason=payload.reason,
            actor=current_admin,
        )
        return to_assignment_detail_out(assignment)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
