"""Question bank lifecycle, validation, and duplicate detection service."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.models import Question, QuestionStatus, Topic, User, UserRole
from app.models.entities import utc_now
from app.schemas.question import QuestionCreate, QuestionUpdate
from app.services.exceptions import (
    DuplicateQuestionError,
    FieldValidationError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
)


def normalize_text_for_hash(value: str) -> str:
    """Lowercase, strip punctuation, and collapse whitespace."""
    lowered = value.lower()
    stripped = re.sub(r"[^\w\s]|_", "", lowered)
    return " ".join(stripped.split())


def compute_question_normalized_hash(
    *,
    text: str,
    option_a: str,
    option_b: str,
    option_c: str,
    option_d: str,
) -> str:
    """Compute SHA-256 hash of normalized question text plus sorted normalized options."""
    norm_text = normalize_text_for_hash(text)
    norm_options = sorted(
        normalize_text_for_hash(opt)
        for opt in (option_a, option_b, option_c, option_d)
    )
    canonical = json.dumps(
        {"text": norm_text, "options": norm_options},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PaginatedQuestionsResult:
    items: list[Question]
    total: int
    page: int
    page_size: int
    total_pages: int


def _question_query_with_relations():
    return (
        select(Question)
        .options(
            joinedload(Question.setter),
            joinedload(Question.topic),
            joinedload(Question.reviewer),
        )
        .execution_options(populate_existing=True)
    )


def _ensure_topic_exists(db: Session, topic_id: int) -> Topic:
    topic = db.get(Topic, topic_id)
    if topic is None:
        raise FieldValidationError("topic_id", f"Topic with id {topic_id} does not exist")
    return topic


def create_question(db: Session, setter: User, payload: QuestionCreate) -> Question:
    """Create a new PENDING question authored by the given setter."""
    if setter.role != UserRole.SETTER:
        raise ForbiddenError("Only setters can submit questions")

    _ensure_topic_exists(db, payload.topic_id)
    norm_hash = compute_question_normalized_hash(
        text=payload.text,
        option_a=payload.option_a,
        option_b=payload.option_b,
        option_c=payload.option_c,
        option_d=payload.option_d,
    )

    existing = db.scalar(select(Question.id).where(Question.normalized_hash == norm_hash))
    if existing is not None:
        raise DuplicateQuestionError("A duplicate question already exists in the question bank")

    now = utc_now()
    question = Question(
        setter_id=setter.id,
        topic_id=payload.topic_id,
        difficulty=payload.difficulty,
        text=payload.text,
        option_a=payload.option_a,
        option_b=payload.option_b,
        option_c=payload.option_c,
        option_d=payload.option_d,
        correct_option=payload.correct_option,
        status=QuestionStatus.PENDING,
        normalized_hash=norm_hash,
        reviewed_by=None,
        reviewed_at=None,
        rejection_reason=None,
        created_at=now,
        updated_at=now,
    )
    db.add(question)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateQuestionError(
            "A duplicate question already exists in the question bank"
        ) from exc

    return db.scalar(_question_query_with_relations().where(Question.id == question.id))  # type: ignore[return-value]


def get_question_for_user(db: Session, question_id: int, user: User) -> Question:
    """Retrieve question details; setters can only view their own questions."""
    question = db.scalar(_question_query_with_relations().where(Question.id == question_id))
    if question is None:
        raise NotFoundError(f"Question {question_id} not found")
    if user.role == UserRole.SETTER and question.setter_id != user.id:
        raise ForbiddenError("You are not authorized to view another setter's question")
    return question


def list_setter_questions(
    db: Session,
    *,
    setter_id: int,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedQuestionsResult:
    """List questions authored by a single setter."""
    base_filter = Question.setter_id == setter_id
    total = int(db.scalar(select(func.count()).select_from(Question).where(base_filter)) or 0)
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    offset = (page - 1) * page_size
    stmt = (
        _question_query_with_relations()
        .where(base_filter)
        .order_by(Question.created_at.desc(), Question.id.desc())
        .offset(offset)
        .limit(page_size)
    )
    items = list(db.scalars(stmt).unique().all())
    return PaginatedQuestionsResult(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def update_setter_question(
    db: Session,
    *,
    question_id: int,
    setter: User,
    payload: QuestionUpdate,
) -> Question:
    """Allow a setter to edit their own PENDING or REJECTED question, returning it to PENDING."""
    question = db.scalar(_question_query_with_relations().where(Question.id == question_id))
    if question is None:
        raise NotFoundError(f"Question {question_id} not found")
    if question.setter_id != setter.id:
        raise ForbiddenError("You are not authorized to modify another setter's question")
    if question.status == QuestionStatus.APPROVED:
        raise InvalidStateError("Approved questions are immutable and cannot be edited")

    _ensure_topic_exists(db, payload.topic_id)
    norm_hash = compute_question_normalized_hash(
        text=payload.text,
        option_a=payload.option_a,
        option_b=payload.option_b,
        option_c=payload.option_c,
        option_d=payload.option_d,
    )

    duplicate_id = db.scalar(
        select(Question.id).where(
            Question.normalized_hash == norm_hash,
            Question.id != question_id,
        )
    )
    if duplicate_id is not None:
        raise DuplicateQuestionError("A duplicate question already exists in the question bank")

    question.topic_id = payload.topic_id
    question.difficulty = payload.difficulty
    question.text = payload.text
    question.option_a = payload.option_a
    question.option_b = payload.option_b
    question.option_c = payload.option_c
    question.option_d = payload.option_d
    question.correct_option = payload.correct_option
    question.normalized_hash = norm_hash
    question.status = QuestionStatus.PENDING
    question.reviewed_by = None
    question.reviewed_at = None
    question.rejection_reason = None
    question.updated_at = utc_now()

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateQuestionError(
            "A duplicate question already exists in the question bank"
        ) from exc

    return db.scalar(_question_query_with_relations().where(Question.id == question_id))  # type: ignore[return-value]


def list_admin_questions(
    db: Session,
    *,
    topic_id: int | None = None,
    setter_id: int | None = None,
    status: QuestionStatus | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedQuestionsResult:
    """List all questions with optional filters and pagination (admin only)."""
    conditions = []
    if topic_id is not None:
        conditions.append(Question.topic_id == topic_id)
    if setter_id is not None:
        conditions.append(Question.setter_id == setter_id)
    if status is not None:
        conditions.append(Question.status == status)

    count_stmt = select(func.count()).select_from(Question)
    if conditions:
        count_stmt = count_stmt.where(*conditions)
    total = int(db.scalar(count_stmt) or 0)
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1

    stmt = _question_query_with_relations()
    if conditions:
        stmt = stmt.where(*conditions)
    stmt = (
        stmt.order_by(Question.created_at.desc(), Question.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    items = list(db.scalars(stmt).unique().all())
    return PaginatedQuestionsResult(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def approve_question(db: Session, *, question_id: int, admin: User) -> Question:
    """Approve a PENDING question, recording reviewer and timestamp."""
    if admin.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can approve questions")

    question = db.scalar(_question_query_with_relations().where(Question.id == question_id))
    if question is None:
        raise NotFoundError(f"Question {question_id} not found")
    if question.setter_id == admin.id:
        raise ForbiddenError("Administrators cannot approve questions they authored")
    if question.status == QuestionStatus.APPROVED:
        raise InvalidStateError("Approved questions are immutable")
    if question.status != QuestionStatus.PENDING:
        raise InvalidStateError("Only PENDING questions can be approved")

    question.status = QuestionStatus.APPROVED
    question.reviewed_by = admin.id
    question.reviewed_at = utc_now()
    question.rejection_reason = None
    question.updated_at = utc_now()
    db.commit()
    return db.scalar(_question_query_with_relations().where(Question.id == question_id))  # type: ignore[return-value]


def reject_question(
    db: Session,
    *,
    question_id: int,
    admin: User,
    reason: str,
) -> Question:
    """Reject a PENDING question with a mandatory reason."""
    if admin.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can reject questions")

    cleaned_reason = reason.strip()
    if len(cleaned_reason) < 3:
        raise FieldValidationError(
            "reason",
            "Rejection reason must be at least 3 non-whitespace characters",
        )

    question = db.scalar(_question_query_with_relations().where(Question.id == question_id))
    if question is None:
        raise NotFoundError(f"Question {question_id} not found")
    if question.setter_id == admin.id:
        raise ForbiddenError("Administrators cannot review questions they authored")
    if question.status == QuestionStatus.APPROVED:
        raise InvalidStateError("Approved questions are immutable")
    if question.status != QuestionStatus.PENDING:
        raise InvalidStateError("Only PENDING questions can be rejected")

    question.status = QuestionStatus.REJECTED
    question.reviewed_by = admin.id
    question.reviewed_at = utc_now()
    question.rejection_reason = cleaned_reason
    question.updated_at = utc_now()
    db.commit()
    return db.scalar(_question_query_with_relations().where(Question.id == question_id))  # type: ignore[return-value]
