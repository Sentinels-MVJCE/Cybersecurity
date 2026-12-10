"""Administrator routes for Phase 3A-1 Examination Centre management."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.serializers import (
    handle_service_error,
    to_exam_centre_detail_out,
    to_exam_centre_out,
)
from app.core.db import get_db
from app.core.permissions import require_admin
from app.models import User
from app.schemas.centres import (
    ExamCentreCreateRequest,
    ExamCentreDeactivateRequest,
    ExamCentreDetailOut,
    ExamCentreUpdateRequest,
    PaginatedExamCentresOut,
)
from app.services import centre_service
from app.services.exceptions import ServiceError

router = APIRouter(
    prefix="/api/admin/centres",
    tags=["admin-centres"],
    dependencies=[Depends(require_admin)],
)


@router.get("", response_model=PaginatedExamCentresOut)
def list_centres(
    search: str | None = Query(default=None, max_length=120),
    is_active: bool | None = Query(default=None),
    state: str | None = Query(default=None, max_length=100),
    country: str | None = Query(default=None, max_length=100),
    sort_by: str = Query(default="centre_code"),
    sort_dir: str = Query(default="asc", pattern="^(asc|desc)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> PaginatedExamCentresOut:
    res = centre_service.list_centres(
        db,
        search=search,
        is_active=is_active,
        state=state,
        country=country,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
        page_size=page_size,
    )
    return PaginatedExamCentresOut(
        items=[to_exam_centre_out(c, active_count) for c, active_count in res.items],
        total=res.total,
        page=res.page,
        page_size=res.page_size,
        total_pages=res.total_pages,
    )


@router.post("", response_model=ExamCentreDetailOut, status_code=status.HTTP_201_CREATED)
def create_centre(
    payload: ExamCentreCreateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExamCentreDetailOut:
    try:
        centre, counts = centre_service.create_centre(
            db, payload=payload, actor=current_admin
        )
        return to_exam_centre_detail_out(centre, counts)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/{centre_public_id}", response_model=ExamCentreDetailOut)
def get_centre(
    centre_public_id: str,
    db: Session = Depends(get_db),
) -> ExamCentreDetailOut:
    try:
        centre, counts = centre_service.get_centre_detail(db, centre_public_id)
        return to_exam_centre_detail_out(centre, counts)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.patch("/{centre_public_id}", response_model=ExamCentreDetailOut)
def update_centre(
    centre_public_id: str,
    payload: ExamCentreUpdateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExamCentreDetailOut:
    try:
        centre, counts = centre_service.update_centre(
            db,
            centre_public_id=centre_public_id,
            payload=payload,
            actor=current_admin,
        )
        return to_exam_centre_detail_out(centre, counts)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{centre_public_id}/activate", response_model=ExamCentreDetailOut)
def activate_centre(
    centre_public_id: str,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExamCentreDetailOut:
    try:
        centre, counts = centre_service.activate_centre(
            db, centre_public_id=centre_public_id, actor=current_admin
        )
        return to_exam_centre_detail_out(centre, counts)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{centre_public_id}/deactivate", response_model=ExamCentreDetailOut)
def deactivate_centre(
    centre_public_id: str,
    payload: ExamCentreDeactivateRequest = Body(default_factory=ExamCentreDeactivateRequest),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExamCentreDetailOut:
    try:
        centre, counts, _revoked = centre_service.deactivate_centre(
            db,
            centre_public_id=centre_public_id,
            confirm_revoke=payload.confirm_revoke,
            reason=payload.reason,
            actor=current_admin,
        )
        return to_exam_centre_detail_out(centre, counts)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
