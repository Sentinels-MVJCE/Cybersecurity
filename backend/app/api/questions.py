"""Setter question bank routes (exposing opaque public_id only, never DB IDs)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.serializers import handle_service_error, to_setter_question_out
from app.core.db import get_db
from app.core.permissions import require_setter
from app.models import User
from app.schemas.question import (
    PaginatedSetterQuestionsOut,
    QuestionCreate,
    QuestionUpdate,
    SetterQuestionOut,
)
from app.services import question_service
from app.services.exceptions import ServiceError

router = APIRouter(prefix="/api/questions", tags=["questions"])


@router.post("", response_model=SetterQuestionOut, status_code=status.HTTP_201_CREATED)
def submit_question(
    payload: QuestionCreate,
    current_user: User = Depends(require_setter),
    db: Session = Depends(get_db),
) -> SetterQuestionOut:
    try:
        question = question_service.create_question(db, current_user, payload)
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
    db: Session = Depends(get_db),
) -> SetterQuestionOut:
    try:
        question = question_service.update_setter_question_by_public_id(
            db,
            public_id=public_id,
            setter=current_user,
            payload=payload,
        )
        return to_setter_question_out(question)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
