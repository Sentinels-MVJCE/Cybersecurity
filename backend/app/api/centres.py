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
    CentreDeviceCreateRequest,
    CentreDeviceEnrolledOut,
    CentreDeviceOut,
    CentreDeviceRevokeRequest,
    ExamCentreCreateRequest,
    ExamCentreDeactivateRequest,
    ExamCentreDetailOut,
    ExamCentreUpdateRequest,
    PaginatedExamCentresOut,
)
from app.services import centre_service, device_service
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


@router.get("/{centre_public_id}/devices", response_model=list[CentreDeviceOut])
def list_centre_devices(
    centre_public_id: str,
    db: Session = Depends(get_db),
) -> list[CentreDeviceOut]:
    try:
        rows = device_service.list_centre_devices(db, centre_public_id=centre_public_id)
        return [
            CentreDeviceOut(
                public_id=d.public_id,
                device_label=d.device_label,
                token_prefix=d.token_prefix,
                is_active=d.is_active,
                revoked_at=d.revoked_at,
                revoke_reason=d.revoke_reason,
                last_seen_at=d.last_seen_at,
                created_at=d.created_at,
            )
            for d in rows
        ]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/{centre_public_id}/devices",
    response_model=CentreDeviceEnrolledOut,
    status_code=status.HTTP_201_CREATED,
)
def enrol_centre_device(
    centre_public_id: str,
    payload: CentreDeviceCreateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CentreDeviceEnrolledOut:
    try:
        device, raw_token = device_service.enrol_centre_device(
            db,
            centre_public_id=centre_public_id,
            device_label=payload.device_label,
            actor=current_admin,
        )
        return CentreDeviceEnrolledOut(
            public_id=device.public_id,
            device_label=device.device_label,
            token_prefix=device.token_prefix,
            is_active=device.is_active,
            revoked_at=device.revoked_at,
            revoke_reason=device.revoke_reason,
            last_seen_at=device.last_seen_at,
            created_at=device.created_at,
            enrolment_token=raw_token,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/{centre_public_id}/devices/{device_public_id}/revoke",
    response_model=CentreDeviceOut,
)
def revoke_centre_device(
    centre_public_id: str,
    device_public_id: str,
    payload: CentreDeviceRevokeRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CentreDeviceOut:
    try:
        device = device_service.revoke_centre_device(
            db,
            centre_public_id=centre_public_id,
            device_public_id=device_public_id,
            reason=payload.reason,
            actor=current_admin,
        )
        return CentreDeviceOut(
            public_id=device.public_id,
            device_label=device.device_label,
            token_prefix=device.token_prefix,
            is_active=device.is_active,
            revoked_at=device.revoked_at,
            revoke_reason=device.revoke_reason,
            last_seen_at=device.last_seen_at,
            created_at=device.created_at,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
