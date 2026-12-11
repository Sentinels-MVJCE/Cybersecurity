"""Question bank lifecycle, topic creation/management, validation, and duplicate detection."""

from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.models import (
    CreatedVia,
    ExamRecoveryCase,
    Question,
    QuestionEditAction,
    QuestionEditHistory,
    QuestionSecurityStatus,
    QuestionStatus,
    QuestionVersionFingerprint,
    RecoveryStatus,
    Topic,
    User,
    UserRole,
)
from app.models.entities import new_uuid, utc_now
from app.schemas.question import QuestionCreate, QuestionUpdate
from app.security.audit import record_audit_event
from app.services.exceptions import (
    DuplicateQuestionError,
    DuplicateResourceError,
    FieldValidationError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
)


def normalize_topic_name(value: str) -> tuple[str, str]:
    """Return (collapsed_display_name, casefolded_normalized_name)."""
    cleaned = " ".join(value.strip().split())
    return cleaned, cleaned.casefold()


def normalize_text_for_hash(value: str) -> str:
    """Lowercase, strip punctuation, and collapse whitespace."""
    lowered = value.lower()
    stripped = re.sub(r"[^\w\s]|_", "", lowered)
    return " ".join(stripped.split())


def normalize_nfkc_exact(value: str) -> str:
    """Normalize text for exact match: Unicode NFKC, lowercase, collapse whitespace, trim."""
    nfkc = unicodedata.normalize("NFKC", value).lower()
    return " ".join(nfkc.split())


def compute_exact_text_sha256(text: str) -> str:
    """Compute SHA-256 of NFKC-normalized question text."""
    return hashlib.sha256(normalize_nfkc_exact(text).encode("utf-8")).hexdigest()


def compute_exact_full_sha256(
    *, text: str, option_a: str, option_b: str, option_c: str, option_d: str
) -> str:
    """Compute SHA-256 of NFKC-normalized question text plus sorted NFKC-normalized options."""
    canonical = json.dumps(
        {
            "text": normalize_nfkc_exact(text),
            "options": sorted(
                normalize_nfkc_exact(o) for o in (option_a, option_b, option_c, option_d)
            ),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record_question_version_fingerprint(
    db: Session,
    *,
    question: Question,
    edit_history_id: int | None = None,
) -> QuestionVersionFingerprint:
    """Store an NFKC SHA-256 fingerprint for a newly saved question version."""
    max_ver = int(
        db.scalar(
            select(func.max(QuestionVersionFingerprint.version_number)).where(
                QuestionVersionFingerprint.question_id == question.id
            )
        )
        or 0
    )
    fp = QuestionVersionFingerprint(
        public_id=new_uuid(),
        question_id=question.id,
        version_number=max_ver + 1,
        normalized_text_sha256=compute_exact_text_sha256(question.text),
        normalized_full_sha256=compute_exact_full_sha256(
            text=question.text,
            option_a=question.option_a,
            option_b=question.option_b,
            option_c=question.option_c,
            option_d=question.option_d,
        ),
        edit_history_id=edit_history_id,
        created_at=utc_now(),
    )
    db.add(fp)
    db.flush()
    return fp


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


@dataclass(frozen=True)
class TopicAdminSummary:
    id: int
    name: str
    is_active: bool
    question_count: int
    created_by_username: str | None
    created_at: object


def list_active_topics(db: Session) -> list[Topic]:
    """List active topics ordered alphabetically for question authoring."""
    return list(
        db.scalars(
            select(Topic)
            .where(Topic.is_active.is_(True))
            .order_by(Topic.name.asc())
        ).all()
    )


def list_all_topics_for_admin(db: Session) -> list[TopicAdminSummary]:
    """List all topics (active and inactive) with question counts."""
    counts_rows = db.execute(
        select(Question.topic_id, func.count(Question.id)).group_by(Question.topic_id)
    ).all()
    count_map = {int(tid): int(cnt) for tid, cnt in counts_rows}
    topics = list(
        db.scalars(
            select(Topic)
            .options(joinedload(Topic.creator))
            .order_by(Topic.name.asc())
        )
        .unique()
        .all()
    )
    return [
        TopicAdminSummary(
            id=t.id,
            name=t.name,
            is_active=t.is_active,
            question_count=count_map.get(t.id, 0),
            created_by_username=t.creator.username if t.creator else None,
            created_at=t.created_at,
        )
        for t in topics
    ]


def create_topic(db: Session, *, name: str, actor: User) -> Topic:
    """Create a new case-insensitively unique examination topic."""
    cleaned, normalized = normalize_topic_name(name)
    if len(cleaned) < 2 or len(cleaned) > 100:
        raise FieldValidationError(
            "name", "Topic name must be between 2 and 100 characters"
        )

    existing = db.scalar(select(Topic).where(Topic.normalized_name == normalized))
    if existing is not None:
        raise DuplicateResourceError(f"Topic '{existing.name}' already exists")

    topic = Topic(
        name=cleaned,
        normalized_name=normalized,
        is_active=True,
        created_by=actor.id,
        created_at=utc_now(),
    )
    db.add(topic)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateResourceError("Topic already exists") from exc

    record_audit_event(
        db,
        event_type="TOPIC_CREATED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="TOPIC",
        target_ref=topic.name,
        details={"role": actor.role.value},
    )
    db.commit()
    db.refresh(topic)
    return topic


def update_topic(
    db: Session,
    *,
    topic_id: int,
    actor: User,
    name: str | None = None,
    is_active: bool | None = None,
) -> Topic:
    """Admin-only update of topic name or active status while preserving existing question links."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can modify topics")

    topic = db.get(Topic, topic_id)
    if topic is None:
        raise NotFoundError("Topic not found")

    if name is not None:
        cleaned, normalized = normalize_topic_name(name)
        if len(cleaned) < 2 or len(cleaned) > 100:
            raise FieldValidationError(
                "name", "Topic name must be between 2 and 100 characters"
            )
        conflict = db.scalar(
            select(Topic.id).where(
                Topic.normalized_name == normalized,
                Topic.id != topic_id,
            )
        )
        if conflict is not None:
            raise DuplicateResourceError("Another topic with this name already exists")
        topic.name = cleaned
        topic.normalized_name = normalized

    if is_active is not None:
        topic.is_active = is_active

    record_audit_event(
        db,
        event_type="TOPIC_UPDATED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="TOPIC",
        target_ref=topic.name,
        details={"is_active": topic.is_active},
    )
    db.commit()
    db.refresh(topic)
    return topic


def _question_query_with_relations():
    return (
        select(Question)
        .options(
            joinedload(Question.setter),
            joinedload(Question.author),
            joinedload(Question.topic),
            joinedload(Question.reviewer),
            joinedload(Question.replaces_question),
            joinedload(Question.recovery_case),
        )
        .execution_options(populate_existing=True)
    )


def _ensure_active_topic(db: Session, topic_id: int) -> Topic:
    topic = db.get(Topic, topic_id)
    if topic is None:
        raise FieldValidationError("topic_id", "Selected topic does not exist")
    if not topic.is_active:
        raise FieldValidationError("topic_id", "Selected topic is inactive")
    return topic


def create_question(
    db: Session,
    setter: User,
    payload: QuestionCreate,
    *,
    session_id: str | None = None,
    source_ip: str | None = None,
    device_fingerprint: str | None = None,
) -> Question:
    """Create a new PENDING question associated strictly with the authenticated setter."""
    if setter.role != UserRole.SETTER:
        raise ForbiddenError("Only setters can submit questions")

    topic = _ensure_active_topic(db, payload.topic_id)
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

    from app.services import quarantine_service, recovery_service

    replaces_q_id: int | None = None
    target_q: Question | None = None
    is_locked_setter = (
        db.scalar(
            select(Question.id)
            .where(
                Question.setter_id == setter.id,
                Question.status.in_((QuestionStatus.LEAKED, QuestionStatus.LOCKED)),
                Question.security_status == QuestionSecurityStatus.SUSPECTED,
            )
            .limit(1)
        )
        is not None
    )

    if (
        is_locked_setter
        and payload.replaces_question_public_id is None
        and payload.replaces_question_id is None
        and payload.recovery_case_public_id is None
    ):
        raise ForbiddenError(
            "Locked setters may only submit replacements for questions locked in an open recovery case"
        )

    if payload.replaces_question_public_id is not None or payload.replaces_question_id is not None:
        if payload.replaces_question_public_id is not None:
            target_q = db.scalar(
                select(Question)
                .options(joinedload(Question.topic))
                .where(Question.public_id == payload.replaces_question_public_id.strip())
            )
        elif payload.replaces_question_id is not None:
            if setter.role != UserRole.ADMIN:
                raise FieldValidationError(
                    "replaces_question_id",
                    "Use replaces_question_public_id to reference a leaked question",
                )
            target_q = db.scalar(
                select(Question)
                .options(joinedload(Question.topic))
                .where(Question.id == payload.replaces_question_id)
            )
        if target_q is None:
            raise FieldValidationError(
                "replaces_question_public_id",
                "Referenced leaked question does not exist",
            )
        if (
            target_q.status not in {QuestionStatus.LEAKED, QuestionStatus.LOCKED}
            and getattr(target_q, "security_status", None)
            not in {
                QuestionSecurityStatus.SUSPECTED,
                QuestionSecurityStatus.QUARANTINED,
                QuestionSecurityStatus.PERMANENTLY_BLOCKED,
            }
        ):
            raise FieldValidationError(
                "replaces_question_public_id",
                "Replacement questions may only target a LEAKED/LOCKED or SUSPECTED/QUARANTINED/PERMANENTLY_BLOCKED question",
            )
        replaces_q_id = target_q.id
        replaces_q_pub = target_q.public_id
    else:
        replaces_q_pub = None

    linked_recovery_case = recovery_service.resolve_recovery_case_for_submission(
        db,
        payload=payload,
        replaces_question=target_q,
    )
    if target_q is not None and linked_recovery_case is None:
        linked_recovery_case = db.scalar(
            select(ExamRecoveryCase)
            .options(joinedload(ExamRecoveryCase.compromised_question).joinedload(Question.topic))
            .where(
                ExamRecoveryCase.compromised_question_id == target_q.id,
                ExamRecoveryCase.recovery_status != RecoveryStatus.RECOVERED,
            )
            .order_by(ExamRecoveryCase.id.desc())
            .limit(1)
        )
    if linked_recovery_case is not None and replaces_q_id is None:
        target_q = linked_recovery_case.compromised_question
        replaces_q_id = target_q.id
        replaces_q_pub = target_q.public_id

    if is_locked_setter and target_q is not None and linked_recovery_case is None:
        raise ForbiddenError(
            "Locked setters may only submit replacements for questions locked in an open recovery case"
        )

    if target_q is not None:
        existing_active_rep = db.scalar(
            select(Question.public_id).where(
                Question.replaces_question_id == target_q.id,
                Question.status.in_((QuestionStatus.PENDING, QuestionStatus.APPROVED)),
            )
        )
        if existing_active_rep is not None:
            raise DuplicateResourceError(
                f"Only one active replacement is allowed per locked question "
                f"({target_q.public_id} already has {existing_active_rep})"
            )
        if payload.topic_id != target_q.topic_id:
            raise FieldValidationError(
                "topic_id",
                f"Replacement question topic must match original question topic ({target_q.topic.name})",
            )
        if payload.difficulty != target_q.difficulty:
            raise FieldValidationError(
                "difficulty",
                f"Replacement question difficulty must match original question difficulty ({target_q.difficulty.value})",
            )

    dup_flag_status, dup_flag_details = quarantine_service.screen_question_against_blocked(
        db,
        text=payload.text,
        option_a=payload.option_a,
        option_b=payload.option_b,
        option_c=payload.option_c,
        option_d=payload.option_d,
        actor=setter,
    )

    now = utc_now()
    bounded_session_id = session_id[:64] if session_id else None
    bounded_ip = source_ip[:64] if source_ip else None
    bounded_fp = device_fingerprint[:255] if device_fingerprint else None
    question = Question(
        public_id=new_uuid(),
        setter_id=setter.id,
        topic_id=topic.id,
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
        replaces_question_id=replaces_q_id,
        duplicate_flag_status=dup_flag_status,
        duplicate_flag_details_json=dup_flag_details,
        author_user_id=setter.id,
        acting_session_id=bounded_session_id,
        source_ip=bounded_ip,
        device_fingerprint=bounded_fp,
        created_via=CreatedVia.SETTER,
        created_at=now,
        updated_at=now,
    )
    db.add(question)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateQuestionError(
            "A duplicate question already exists in the question bank"
        ) from exc

    hist_row = QuestionEditHistory(
        public_id=new_uuid(),
        question_id=question.id,
        paper_id=None,
        action=QuestionEditAction.INSERT,
        author_user_id=setter.id,
        acting_session_id=bounded_session_id,
        source_ip=bounded_ip,
        device_fingerprint=bounded_fp,
        created_via=CreatedVia.SETTER,
        created_at=now,
    )
    db.add(hist_row)
    db.flush()
    if linked_recovery_case is not None:
        recovery_service.bind_submitted_replacement_to_case(
            db,
            case=linked_recovery_case,
            replacement_question=question,
            actor=setter,
        )
    record_question_version_fingerprint(db, question=question, edit_history_id=hist_row.id)
    record_audit_event(
        db,
        event_type="QUESTION_REPLACEMENT_CREATED" if replaces_q_id else "QUESTION_SUBMITTED",
        actor_user_id=setter.id,
        actor_username=setter.username,
        target_type="QUESTION",
        target_ref=question.public_id,
        details={
            "topic": topic.name,
            "difficulty": payload.difficulty.value,
            "replaces_question_public_id": replaces_q_pub,
            "duplicate_flag_status": dup_flag_status,
            "author_user_id": setter.id,
            "acting_session_id": session_id,
            "source_ip": source_ip,
            "device_fingerprint": device_fingerprint,
            "created_via": CreatedVia.SETTER.value,
        },
    )
    quarantine_service.invalidate_question_pool_cache()
    db.commit()
    from app.services import violation_detector_service

    violation_detector_service.detect_violations_for_papers_containing_question_safe(
        question.id, "QUESTION_INSERT"
    )

    return db.scalar(_question_query_with_relations().where(Question.id == question.id))  # type: ignore[return-value]


def get_question_for_user(db: Session, question_id: int, user: User) -> Question:
    """Retrieve question details by numeric ID (Admin only)."""
    if user.role != UserRole.ADMIN:
        raise ForbiddenError("Insufficient permissions")
    question = db.scalar(_question_query_with_relations().where(Question.id == question_id))
    if question is None:
        raise NotFoundError("Question not found")
    return question


def get_question_by_public_id_for_user(
    db: Session, public_id: str, user: User
) -> Question:
    """Retrieve question details by opaque public_id; setters can only view their own."""
    question = db.scalar(
        _question_query_with_relations().where(Question.public_id == public_id)
    )
    if question is None:
        raise NotFoundError("Question not found")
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


def update_setter_question_by_public_id(
    db: Session,
    *,
    public_id: str,
    setter: User,
    payload: QuestionUpdate,
    session_id: str | None = None,
    source_ip: str | None = None,
    device_fingerprint: str | None = None,
) -> Question:
    """Allow a setter to edit their own PENDING or REJECTED question, returning it to PENDING."""
    question = db.scalar(
        _question_query_with_relations().where(Question.public_id == public_id)
    )
    if question is None:
        raise NotFoundError("Question not found")
    if question.setter_id != setter.id:
        raise ForbiddenError("You are not authorized to modify another setter's question")
    if getattr(question, "security_status", QuestionSecurityStatus.ACTIVE) != QuestionSecurityStatus.ACTIVE:
        from app.services import quarantine_service

        record_audit_event(
            db,
            event_type="COMPROMISED_QUESTION_GENERATION_REJECTED",
            actor_user_id=setter.id,
            actor_username=setter.username,
            target_type="QUESTION",
            target_ref=question.public_id,
            details={
                "previous_status": question.security_status.value,
                "new_status": question.security_status.value,
                "reason": "setter_edit_restricted_question",
            },
        )
        db.commit()
        raise ForbiddenError(quarantine_service.SETTER_RESTRICTED_MESSAGE)
    if question.status in {QuestionStatus.APPROVED, QuestionStatus.LOCKED, QuestionStatus.LEAKED}:
        raise InvalidStateError(
            f"{question.status.value} questions are immutable and cannot be edited"
        )

    if payload.topic_id != question.topic_id:
        _ensure_active_topic(db, payload.topic_id)
    else:
        topic = db.get(Topic, payload.topic_id)
        if topic is None:
            raise FieldValidationError("topic_id", "Selected topic does not exist")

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
            Question.id != question.id,
        )
    )
    if duplicate_id is not None:
        raise DuplicateQuestionError("A duplicate question already exists in the question bank")

    from app.services import quarantine_service

    dup_flag_status, dup_flag_details = quarantine_service.screen_question_against_blocked(
        db,
        text=payload.text,
        option_a=payload.option_a,
        option_b=payload.option_b,
        option_c=payload.option_c,
        option_d=payload.option_d,
        actor=setter,
        ignore_question_id=question.id,
    )
    question.duplicate_flag_status = dup_flag_status
    question.duplicate_flag_details_json = dup_flag_details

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
    question.author_user_id = setter.id
    question.acting_session_id = session_id
    question.source_ip = source_ip
    question.device_fingerprint = device_fingerprint
    question.updated_at = utc_now()

    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateQuestionError(
            "A duplicate question already exists in the question bank"
        ) from exc

    hist_row = QuestionEditHistory(
        public_id=new_uuid(),
        question_id=question.id,
        paper_id=None,
        action=QuestionEditAction.EDIT,
        author_user_id=setter.id,
        acting_session_id=session_id,
        source_ip=source_ip,
        device_fingerprint=device_fingerprint,
        created_via=CreatedVia.SETTER,
        created_at=utc_now(),
    )
    db.add(hist_row)
    db.flush()
    record_question_version_fingerprint(db, question=question, edit_history_id=hist_row.id)
    record_audit_event(
        db,
        event_type="QUESTION_UPDATED",
        actor_user_id=setter.id,
        actor_username=setter.username,
        target_type="QUESTION",
        target_ref=question.public_id,
        details={
            "status": QuestionStatus.PENDING.value,
            "author_user_id": setter.id,
            "acting_session_id": session_id,
            "source_ip": source_ip,
            "device_fingerprint": device_fingerprint,
            "created_via": CreatedVia.SETTER.value,
        },
    )
    db.commit()
    from app.services import violation_detector_service

    violation_detector_service.detect_violations_for_papers_containing_question_safe(
        question.id, "QUESTION_EDIT"
    )

    return db.scalar(_question_query_with_relations().where(Question.id == question.id))  # type: ignore[return-value]


def list_admin_questions(
    db: Session,
    *,
    topic_id: int | None = None,
    setter_username: str | None = None,
    status: QuestionStatus | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedQuestionsResult:
    """List all questions with optional filters and pagination (admin only)."""
    conditions = []
    if topic_id is not None:
        conditions.append(Question.topic_id == topic_id)
    if setter_username is not None and setter_username.strip():
        setter_id = db.scalar(
            select(User.id).where(User.username == setter_username.strip())
        )
        if setter_id is None:
            return PaginatedQuestionsResult(
                items=[], total=0, page=page, page_size=page_size, total_pages=1
            )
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
        raise NotFoundError("Question not found")
    if question.setter_id == admin.id:
        raise ForbiddenError("Administrators cannot approve questions they authored")
    if getattr(question, "security_status", QuestionSecurityStatus.ACTIVE) != QuestionSecurityStatus.ACTIVE:
        raise InvalidStateError(
            f"Questions with security_status={question.security_status.value} cannot be approved via ordinary endpoints"
        )
    if getattr(question, "duplicate_flag_status", "NONE") == "FLAGGED":
        raise InvalidStateError(
            "Approval blocked while an unreviewed derivative/duplicate flag exists on this question"
        )
    if question.status == QuestionStatus.APPROVED:
        raise InvalidStateError("Approved questions are immutable")
    if question.status != QuestionStatus.PENDING:
        raise InvalidStateError("Only PENDING questions can be approved")

    question.status = QuestionStatus.APPROVED
    question.reviewed_by = admin.id
    question.reviewed_at = utc_now()
    question.rejection_reason = None
    question.updated_at = utc_now()

    record_audit_event(
        db,
        event_type="QUESTION_APPROVED",
        actor_user_id=admin.id,
        actor_username=admin.username,
        target_type="QUESTION",
        target_ref=str(question.id),
        details={"setter": question.setter.username},
    )
    from app.services import quarantine_service

    quarantine_service.invalidate_question_pool_cache()
    db.commit()
    from app.services import violation_detector_service

    violation_detector_service.detect_violations_for_papers_containing_question_safe(
        question.id, "REPLACEMENT_APPROVAL"
    )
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
        raise NotFoundError("Question not found")
    if question.setter_id == admin.id:
        raise ForbiddenError("Administrators cannot review questions they authored")
    if getattr(question, "security_status", QuestionSecurityStatus.ACTIVE) != QuestionSecurityStatus.ACTIVE:
        raise InvalidStateError(
            f"Questions with security_status={question.security_status.value} cannot be modified via ordinary endpoints"
        )
    if question.status == QuestionStatus.APPROVED:
        raise InvalidStateError("Approved questions are immutable")
    if question.status != QuestionStatus.PENDING:
        raise InvalidStateError("Only PENDING questions can be rejected")

    question.status = QuestionStatus.REJECTED
    question.reviewed_by = admin.id
    question.reviewed_at = utc_now()
    question.rejection_reason = cleaned_reason
    question.updated_at = utc_now()

    record_audit_event(
        db,
        event_type="QUESTION_REJECTED",
        actor_user_id=admin.id,
        actor_username=admin.username,
        target_type="QUESTION",
        target_ref=str(question.id),
        details={"setter": question.setter.username, "reason": cleaned_reason},
    )
    db.commit()
    return db.scalar(_question_query_with_relations().where(Question.id == question_id))  # type: ignore[return-value]
