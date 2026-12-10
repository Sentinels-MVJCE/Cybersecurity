"""Serialization helpers and domain-exception-to-HTTP mapping for routes."""

from __future__ import annotations

from fastapi import HTTPException, status

from app.models import Paper, Question
from app.schemas.paper import PaperDetailOut, PaperQuestionItemOut, PaperSummaryOut
from app.schemas.question import QuestionOut
from app.services.exceptions import (
    DuplicateQuestionError,
    FieldValidationError,
    ForbiddenError,
    InsufficientQuestionPoolError,
    InvalidGenerationConfigError,
    InvalidStateError,
    NotFoundError,
    ServiceError,
)


def to_question_out(question: Question) -> QuestionOut:
    return QuestionOut(
        id=question.id,
        setter_id=question.setter_id,
        setter_username=question.setter.username,
        topic_id=question.topic_id,
        topic_name=question.topic.name,
        difficulty=question.difficulty,
        text=question.text,
        option_a=question.option_a,
        option_b=question.option_b,
        option_c=question.option_c,
        option_d=question.option_d,
        correct_option=question.correct_option,
        status=question.status,
        normalized_hash=question.normalized_hash,
        reviewed_by=question.reviewed_by,
        reviewer_username=question.reviewer.username if question.reviewer else None,
        reviewed_at=question.reviewed_at,
        rejection_reason=question.rejection_reason,
        created_at=question.created_at,
        updated_at=question.updated_at,
    )


def to_paper_summary_out(paper: Paper) -> PaperSummaryOut:
    return PaperSummaryOut(
        id=paper.id,
        created_by=paper.created_by,
        creator_username=paper.creator.username,
        created_at=paper.created_at,
        random_seed=paper.random_seed,
        fingerprint_sha256=paper.fingerprint_sha256,
        question_count=len(paper.paper_questions),
    )


def to_paper_detail_out(paper: Paper) -> PaperDetailOut:
    ordered_items = sorted(paper.paper_questions, key=lambda pq: pq.position)
    return PaperDetailOut(
        id=paper.id,
        created_by=paper.created_by,
        creator_username=paper.creator.username,
        created_at=paper.created_at,
        random_seed=paper.random_seed,
        manifest_json=paper.manifest_json,
        fingerprint_sha256=paper.fingerprint_sha256,
        questions=[
            PaperQuestionItemOut(
                position=pq.position,
                question=to_question_out(pq.question),
            )
            for pq in ordered_items
        ],
    )


def handle_service_error(exc: ServiceError) -> HTTPException:
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ForbiddenError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, (DuplicateQuestionError, InvalidStateError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, InsufficientQuestionPoolError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, InvalidGenerationConfigError):
        return HTTPException(
            status_code=422, detail=str(exc)
        )
    if isinstance(exc, FieldValidationError):
        return HTTPException(
            status_code=422,
            detail=[
                {
                    "loc": ["body", exc.field],
                    "msg": exc.message,
                    "type": "value_error",
                }
            ],
        )
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
    )
