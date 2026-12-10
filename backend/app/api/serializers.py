"""Serialization helpers and domain-exception-to-HTTP mapping for routes."""

from __future__ import annotations

from fastapi import HTTPException, status

from app.models import (
    KeyReleaseSession,
    Paper,
    PaperDistribution,
    Question,
    User,
)
from app.schemas.paper import PaperDetailOut, PaperQuestionItemOut, PaperSummaryOut
from app.schemas.question import QuestionOut, SetterQuestionOut
from app.schemas.security import KeyReleaseSessionOut, PaperDistributionOut
from app.services.exceptions import (
    DuplicateQuestionError,
    DuplicateResourceError,
    FieldValidationError,
    ForbiddenError,
    InsufficientQuestionPoolError,
    InvalidGenerationConfigError,
    InvalidStateError,
    NotFoundError,
    ServiceError,
)


def to_setter_question_out(question: Question) -> SetterQuestionOut:
    """Serialize a question for Setters without exposing internal Question/Setter IDs."""
    return SetterQuestionOut(
        public_id=question.public_id,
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
        rejection_reason=question.rejection_reason,
        created_at=question.created_at,
        updated_at=question.updated_at,
    )


def to_question_out(question: Question) -> QuestionOut:
    """Serialize a question for Admins without exposing internal user DB IDs."""
    return QuestionOut(
        id=question.id,
        public_id=question.public_id,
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
        reviewer_username=question.reviewer.username if question.reviewer else None,
        reviewed_at=question.reviewed_at,
        rejection_reason=question.rejection_reason,
        created_at=question.created_at,
        updated_at=question.updated_at,
    )


def to_paper_summary_out(paper: Paper) -> PaperSummaryOut:
    return PaperSummaryOut(
        id=paper.id,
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


def to_distribution_out(
    dist: PaperDistribution,
    active_session: KeyReleaseSession | None = None,
    total_custodians: int = 5,
) -> PaperDistributionOut:
    return PaperDistributionOut(
        distribution_uid=dist.distribution_uid,
        paper_id=dist.paper_id,
        centre_code=dist.centre.code,
        centre_name=dist.centre.name,
        status=dist.status,
        watermark_sha256=dist.watermark_sha256,
        created_by_username=dist.creator.username,
        released_by_username=dist.releaser.username if dist.releaser else None,
        created_at=dist.created_at,
        released_at=dist.released_at,
        active_session_uid=active_session.session_uid if active_session else None,
        shares_collected=len(active_session.contributions) if active_session else 0,
        required_threshold=active_session.required_threshold if active_session else 3,
        total_custodians=total_custodians,
    )


def to_key_session_out(
    session_obj: KeyReleaseSession,
    *,
    current_user: User,
    total_custodians: int,
    current_user_is_custodian: bool,
) -> KeyReleaseSessionOut:
    contributed_usernames = sorted(
        c.custodian.user.username for c in session_obj.contributions
    )
    return KeyReleaseSessionOut(
        session_uid=session_obj.session_uid,
        distribution_uid=session_obj.distribution.distribution_uid,
        paper_id=session_obj.distribution.paper_id,
        centre_code=session_obj.distribution.centre.code,
        status=session_obj.status,
        required_threshold=session_obj.required_threshold,
        total_custodians=total_custodians,
        shares_collected=len(contributed_usernames),
        threshold_reached=len(contributed_usernames) >= session_obj.required_threshold,
        contributed_by=contributed_usernames,
        current_user_is_custodian=current_user_is_custodian,
        current_user_has_contributed=current_user.username in contributed_usernames,
        initiated_by_username=session_obj.initiator.username,
        created_at=session_obj.created_at,
        authorized_at=session_obj.authorized_at,
        released_at=session_obj.released_at,
    )


def handle_service_error(exc: ServiceError) -> HTTPException:
    if isinstance(exc, NotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    if isinstance(exc, ForbiddenError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, (DuplicateQuestionError, DuplicateResourceError, InvalidStateError)):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    if isinstance(exc, InsufficientQuestionPoolError):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, InvalidGenerationConfigError):
        return HTTPException(status_code=422, detail=str(exc))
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
