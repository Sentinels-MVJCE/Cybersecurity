"""Admin-only API routes for Compromised Question Quarantine, Affected Papers, and Replacements."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy.orm import Session

from app.api.serializers import handle_service_error
from app.core.db import get_db
from app.core.permissions import SessionContext, get_session_context, require_admin
from app.models import QuestionSecurityStatus, User
from app.schemas.quarantine import (
    CompromisedOverviewOut,
    CompromisedQuestionDetailOut,
    CompromisedQuestionSummaryOut,
    WrittenReasonRequest,
)
from app.services import quarantine_service
from app.services.exceptions import ServiceError

router = APIRouter(
    prefix="/api/admin/compromised-questions",
    tags=["admin-compromised-questions"],
    dependencies=[Depends(require_admin)],
)


@router.get("/overview", response_model=CompromisedOverviewOut)
def get_compromised_overview(
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CompromisedOverviewOut:
    try:
        return CompromisedOverviewOut(**quarantine_service.get_compromised_overview(db))
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("", response_model=list[CompromisedQuestionSummaryOut])
def list_compromised_questions(
    security_status: QuestionSecurityStatus | None = Query(default=None),
    topic_id: int | None = Query(default=None),
    setter: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    paper_public_id: str | None = Query(default=None),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[CompromisedQuestionSummaryOut]:
    try:
        rows = quarantine_service.list_compromised_questions(
            db,
            security_status=security_status,
            topic_id=topic_id,
            setter=setter,
            date_from=date_from,
            paper_public_id=paper_public_id,
        )
        return [CompromisedQuestionSummaryOut(**r) for r in rows]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/{question_public_id}", response_model=CompromisedQuestionDetailOut)
def get_compromised_question_detail(
    question_public_id: str,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CompromisedQuestionDetailOut:
    try:
        detail = quarantine_service.get_compromised_question_detail(
            db, question_public_id=question_public_id
        )
        return CompromisedQuestionDetailOut(**detail)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/{question_public_id}/clear-false-alarm",
    response_model=CompromisedQuestionDetailOut,
)
def clear_false_alarm_security_status(
    question_public_id: str,
    payload: WrittenReasonRequest,
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    ctx: SessionContext = Depends(get_session_context),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CompromisedQuestionDetailOut:
    try:
        quarantine_service.clear_false_alarm_question_security(
            db,
            question_public_id=question_public_id,
            reason=payload.reason,
            actor=current_admin,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        return CompromisedQuestionDetailOut(
            **quarantine_service.get_compromised_question_detail(
                db, question_public_id=question_public_id
            )
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/{question_public_id}/permanently-block",
    response_model=CompromisedQuestionDetailOut,
)
def permanently_block_question(
    question_public_id: str,
    payload: WrittenReasonRequest,
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    ctx: SessionContext = Depends(get_session_context),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> CompromisedQuestionDetailOut:
    try:
        quarantine_service.permanently_block_question(
            db,
            question_public_id=question_public_id,
            reason=payload.reason,
            actor=current_admin,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        return CompromisedQuestionDetailOut(
            **quarantine_service.get_compromised_question_detail(
                db, question_public_id=question_public_id
            )
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/replacements/{replacement_public_id}/clear-duplicate-flag")
def clear_duplicate_flag(
    replacement_public_id: str,
    payload: WrittenReasonRequest,
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    ctx: SessionContext = Depends(get_session_context),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        rep = quarantine_service.clear_replacement_duplicate_flag(
            db,
            replacement_public_id=replacement_public_id,
            reason=payload.reason,
            actor=current_admin,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        return {
            "replacement_public_id": rep.public_id,
            "duplicate_flag_status": rep.duplicate_flag_status,
            "clear_reason": rep.duplicate_flag_clear_reason,
        }
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/replacements/{replacement_public_id}/approve")
def approve_replacement(
    replacement_public_id: str,
    payload: WrittenReasonRequest,
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    ctx: SessionContext = Depends(get_session_context),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        return quarantine_service.approve_compromised_replacement(
            db,
            replacement_public_id=replacement_public_id,
            reason=payload.reason,
            actor=current_admin,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/replacements/{replacement_public_id}/reject")
def reject_replacement(
    replacement_public_id: str,
    payload: WrittenReasonRequest,
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    ctx: SessionContext = Depends(get_session_context),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict[str, object]:
    try:
        rep = quarantine_service.reject_compromised_replacement(
            db,
            replacement_public_id=replacement_public_id,
            reason=payload.reason,
            actor=current_admin,
            ctx=ctx,
            raw_edit_token=x_admin_edit_token,
        )
        return {
            "replacement_public_id": rep.public_id,
            "status": rep.status.value,
            "rejection_reason": rep.rejection_reason,
        }
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
