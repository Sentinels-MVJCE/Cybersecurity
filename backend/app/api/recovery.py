"""Thin Admin API routes for Task 7: Replacement Question and Examination Recovery Workflow."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Header, Query, status
from sqlalchemy.orm import Session

from app.api.serializers import handle_service_error
from app.core.db import get_db
from app.core.permissions import SessionContext, get_session_context, require_admin
from app.models import RecoveryStatus, User
from app.schemas.recovery import (
    RecoveryApproveRejectBody,
    RecoveryCaseDetailOut,
    RecoveryCaseSummaryOut,
    RecoveryOverviewOut,
    RecoveryPackagePrepareBody,
    RecoveryRegenerateBody,
    RecoveryRequestReplacementBody,
    SetterReplacementRequestOut,
)
from app.services import recovery_service
from app.services.exceptions import ServiceError

router = APIRouter(prefix="/api/admin/recovery-cases", tags=["recovery"])


def _req_to_out(req) -> SetterReplacementRequestOut:
    return SetterReplacementRequestOut(
        public_id=req.public_id,
        recovery_case_public_id=req.recovery_case.public_id,
        recovery_case_reference=req.recovery_case.case_reference,
        compromised_question_public_id=req.compromised_question.public_id,
        topic_id=req.compromised_question.topic_id,
        topic_name=req.compromised_question.topic.name,
        required_difficulty=req.compromised_question.difficulty.value,
        note=req.note,
        status=req.status,
        created_at=req.created_at,
        fulfilled_at=req.fulfilled_at,
    )


@router.get("/overview", response_model=RecoveryOverviewOut)
def get_recovery_overview(
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> RecoveryOverviewOut:
    return RecoveryOverviewOut(**recovery_service.get_recovery_overview(db))


@router.get("", response_model=list[RecoveryCaseSummaryOut])
def list_recovery_cases(
    status_filter: RecoveryStatus | None = Query(default=None, alias="status"),
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[RecoveryCaseSummaryOut]:
    rows = recovery_service.list_recovery_cases(db, status_filter=status_filter)
    return [RecoveryCaseSummaryOut(**r) for r in rows]


@router.get("/{case_public_id}", response_model=RecoveryCaseDetailOut)
def get_recovery_case_detail(
    case_public_id: str,
    _: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> RecoveryCaseDetailOut:
    try:
        detail = recovery_service.get_recovery_case_detail(
            db, case_public_id=case_public_id
        )
        detail["setter_requests"] = [_req_to_out(r) for r in detail["setter_requests"]]  # type: ignore[arg-type]
        return RecoveryCaseDetailOut(**detail)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/{case_public_id}/request-replacement",
    response_model=SetterReplacementRequestOut,
    status_code=status.HTTP_201_CREATED,
)
def request_replacement(
    case_public_id: str,
    payload: RecoveryRequestReplacementBody,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> SetterReplacementRequestOut:
    try:
        req = recovery_service.admin_request_replacement(
            db,
            case_public_id=case_public_id,
            actor=current_user,
            setter_username=payload.setter_username,
            note=payload.note,
        )
        return _req_to_out(req)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{case_public_id}/approve-replacement", response_model=RecoveryCaseDetailOut)
def approve_replacement(
    case_public_id: str,
    payload: RecoveryApproveRejectBody,
    current_user: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> RecoveryCaseDetailOut:
    try:
        recovery_service.approve_recovery_replacement(
            db,
            case_public_id=case_public_id,
            replacement_public_id=payload.replacement_public_id,
            reason=payload.reason,
            actor=current_user,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        detail = recovery_service.get_recovery_case_detail(
            db, case_public_id=case_public_id
        )
        detail["setter_requests"] = [_req_to_out(r) for r in detail["setter_requests"]]  # type: ignore[arg-type]
        return RecoveryCaseDetailOut(**detail)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{case_public_id}/reject-replacement", response_model=RecoveryCaseDetailOut)
def reject_replacement(
    case_public_id: str,
    payload: RecoveryApproveRejectBody,
    current_user: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> RecoveryCaseDetailOut:
    try:
        recovery_service.reject_recovery_replacement(
            db,
            case_public_id=case_public_id,
            replacement_public_id=payload.replacement_public_id,
            reason=payload.reason,
            actor=current_user,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        detail = recovery_service.get_recovery_case_detail(
            db, case_public_id=case_public_id
        )
        detail["setter_requests"] = [_req_to_out(r) for r in detail["setter_requests"]]  # type: ignore[arg-type]
        return RecoveryCaseDetailOut(**detail)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{case_public_id}/regenerate", response_model=RecoveryCaseDetailOut)
def regenerate_recovery_paper(
    case_public_id: str,
    payload: RecoveryRegenerateBody | None = Body(default=None),
    current_user: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> RecoveryCaseDetailOut:
    try:
        recovery_service.regenerate_and_validate_paper(
            db,
            case_public_id=case_public_id,
            actor=current_user,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
            regeneration_mode=payload.regeneration_mode if payload is not None else "MINIMAL_CHANGE",
        )
        detail = recovery_service.get_recovery_case_detail(
            db, case_public_id=case_public_id
        )
        detail["setter_requests"] = [_req_to_out(r) for r in detail["setter_requests"]]  # type: ignore[arg-type]
        return RecoveryCaseDetailOut(**detail)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{case_public_id}/package-and-prepare", response_model=RecoveryCaseDetailOut)
def package_and_prepare(
    case_public_id: str,
    payload: RecoveryPackagePrepareBody,
    current_user: User = Depends(require_admin),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> RecoveryCaseDetailOut:
    try:
        recovery_service.package_and_prepare_release(
            db,
            case_public_id=case_public_id,
            active_exam_policy=payload.active_exam_policy,
            reason=payload.reason,
            actor=current_user,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        detail = recovery_service.get_recovery_case_detail(
            db, case_public_id=case_public_id
        )
        detail["setter_requests"] = [_req_to_out(r) for r in detail["setter_requests"]]  # type: ignore[arg-type]
        return RecoveryCaseDetailOut(**detail)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
