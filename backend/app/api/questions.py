"""Setter question bank routes (exposing opaque public_id only, never DB IDs)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.serializers import handle_service_error, to_setter_question_out
from app.core.db import get_db
from app.core.permissions import SessionContext, get_session_context, require_setter
from app.models import User
from app.schemas.question import (
    PaginatedSetterQuestionsOut,
    QuestionCreate,
    QuestionUpdate,
    SetterQuestionOut,
)
from app.schemas.recovery import SetterReplacementRequestOut
from app.services import question_service, recovery_service
from app.services.exceptions import ServiceError

router = APIRouter(prefix="/api/questions", tags=["questions"])


@router.post("", response_model=SetterQuestionOut, status_code=status.HTTP_201_CREATED)
def submit_question(
    payload: QuestionCreate,
    current_user: User = Depends(require_setter),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> SetterQuestionOut:
    if x_admin_edit_token is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Setter endpoints never accept an admin edit token",
        )
    try:
        question = question_service.create_question(
            db,
            current_user,
            payload,
            session_id=ctx.session_id,
            source_ip=ctx.source_ip,
            device_fingerprint=ctx.device_fingerprint,
        )
        return to_setter_question_out(question)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/mine", response_model=PaginatedSetterQuestionsOut)
def list_my_questions(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(require_setter),
    db: Session = Depends(get_db),
) -> PaginatedSetterQuestionsOut:
    result = question_service.list_setter_questions(
        db,
        setter_id=current_user.id,
        page=page,
        page_size=page_size,
    )
    return PaginatedSetterQuestionsOut(
        items=[to_setter_question_out(q) for q in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )


@router.get("/replacement-requests", response_model=list[SetterReplacementRequestOut])
def list_my_replacement_requests(
    current_user: User = Depends(require_setter),
    db: Session = Depends(get_db),
) -> list[SetterReplacementRequestOut]:
    try:
        reqs = recovery_service.list_setter_replacement_requests(db, setter=current_user)
        return [
            SetterReplacementRequestOut(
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
            for req in reqs
        ]
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/replacements", response_model=SetterQuestionOut, status_code=status.HTTP_201_CREATED)
def submit_replacement_question(
    payload: QuestionCreate,
    current_user: User = Depends(require_setter),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> SetterQuestionOut:
    if x_admin_edit_token is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Setter endpoints never accept an admin edit token",
        )
    if not payload.replaces_question_public_id and not payload.recovery_case_public_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Replacement submission requires recovery_case_public_id or replaces_question_public_id",
        )
    try:
        question = question_service.create_question(
            db,
            current_user,
            payload,
            session_id=ctx.session_id,
            source_ip=ctx.source_ip,
            device_fingerprint=ctx.device_fingerprint,
        )
        return to_setter_question_out(question)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/{public_id}", response_model=SetterQuestionOut)
def get_question(
    public_id: str,
    current_user: User = Depends(require_setter),
    db: Session = Depends(get_db),
) -> SetterQuestionOut:
    try:
        question = question_service.get_question_by_public_id_for_user(
            db, public_id, current_user
        )
        return to_setter_question_out(question)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.put("/{public_id}", response_model=SetterQuestionOut)
def update_question(
    public_id: str,
    payload: QuestionUpdate,
    current_user: User = Depends(require_setter),
    ctx: SessionContext = Depends(get_session_context),
    x_admin_edit_token: str | None = Header(default=None, alias="X-Admin-Edit-Token"),
    db: Session = Depends(get_db),
) -> SetterQuestionOut:
    if x_admin_edit_token is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Setter endpoints never accept an admin edit token",
        )
    try:
        question = question_service.update_setter_question_by_public_id(
            db,
            public_id=public_id,
            setter=current_user,
            payload=payload,
            session_id=ctx.session_id,
            source_ip=ctx.source_ip,
            device_fingerprint=ctx.device_fingerprint,
        )
        return to_setter_question_out(question)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/{public_id}/check-availability")
def check_question_availability(
    public_id: str,
    payload: dict[str, str] | None = None,
    current_user: User = Depends(require_setter),
    db: Session = Depends(get_db),
):
    from app.services import quarantine_service

    paper_public_id = payload.get("paper_public_id") if isinstance(payload, dict) else None
    try:
        return quarantine_service.check_setter_question_availability(
            db,
            question_public_id=public_id,
            setter=current_user,
            paper_public_id=paper_public_id,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
