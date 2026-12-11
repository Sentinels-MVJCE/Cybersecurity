"""Pure examination paper generation service (framework-independent)."""

from __future__ import annotations

import random
import secrets
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.models import Paper, PaperBatch, PaperQuestion, Question, QuestionStatus, Topic, User
from app.models.entities import utc_now
from app.security.audit import record_audit_event
from app.services.exceptions import (
    InsufficientQuestionPoolError,
    InvalidGenerationConfigError,
    NotFoundError,
)
from app.services.fingerprint_service import (
    FingerprintVerificationResult,
    PaperQuestionContentInput,
    build_unique_paper_key,
    create_paper_fingerprint,
    verify_paper_integrity,
)


@dataclass(frozen=True)
class PaperGenerationConfig:
    """Extensible configuration for exam paper generation (Phase 1 -> Phase 3+)."""

    total_questions: int = 10
    per_topic_quota: int = 5
    required_status: QuestionStatus = QuestionStatus.APPROVED
    max_per_setter: int | None = None
    topic_ids: tuple[int, ...] | None = None


def generate_paper(
    db: Session,
    *,
    created_by_user_id: int,
    config: PaperGenerationConfig | None = None,
    seed: int | None = None,
) -> Paper:
    """Select eligible APPROVED questions reproducibly, persist paper, and compute fingerprint."""
    cfg = config or PaperGenerationConfig()
    if cfg.total_questions <= 0 or cfg.per_topic_quota <= 0:
        raise InvalidGenerationConfigError("Question quotas must be positive integers")

    if cfg.topic_ids is not None:
        topics = list(
            db.scalars(
                select(Topic)
                .where(Topic.id.in_(cfg.topic_ids))
                .order_by(Topic.id.asc())
            ).all()
        )
        if len(topics) != len(set(cfg.topic_ids)):
            raise InvalidGenerationConfigError("One or more configured topic IDs do not exist")
    else:
        topics = list(
            db.scalars(
                select(Topic)
                .where(Topic.is_active.is_(True))
                .order_by(Topic.id.asc())
            ).all()
        )

    if not topics:
        raise InsufficientQuestionPoolError("No active topics exist in the question bank")

    if len(topics) * cfg.per_topic_quota < cfg.total_questions:
        raise InsufficientQuestionPoolError(
            f"Not enough topics ({len(topics)}) with quota {cfg.per_topic_quota} "
            f"to reach {cfg.total_questions} questions"
        )

    # If more than 2 topics exist (because setters can create new topics!), pick eligible topics
    # that actually have >= per_topic_quota APPROVED questions, or require exact count if total fits.
    effective_seed = seed if seed is not None else secrets.randbelow(2_147_483_647)
    rng = random.Random(effective_seed)

    topics_needed = cfg.total_questions // cfg.per_topic_quota
    if cfg.total_questions % cfg.per_topic_quota != 0:
        raise InvalidGenerationConfigError(
            "total_questions must be divisible by per_topic_quota"
        )

    eligible_by_topic: list[tuple[Topic, list[tuple[int, int]]]] = []
    insufficient_details: list[str] = []
    from app.services import quarantine_service

    for topic in topics:
        eligible_qs = quarantine_service.get_eligible_questions_for_generation(
            db,
            required_status=cfg.required_status,
            topic_ids=[topic.id],
        )
        rows = sorted(((q.id, q.setter_id) for q in eligible_qs), key=lambda pair: pair[0])
        if len(rows) >= cfg.per_topic_quota:
            eligible_by_topic.append((topic, rows))
        else:
            insufficient_details.append(
                quarantine_service.build_topic_difficulty_shortfall_detail(
                    db,
                    topic_id=topic.id,
                    topic_name=topic.name,
                    required_quota=cfg.per_topic_quota,
                    available_count=len(rows),
                )
            )

    if len(eligible_by_topic) < topics_needed:
        raise InsufficientQuestionPoolError(
            f"Insufficient {cfg.required_status.value} questions: need {topics_needed} topics "
            f"with at least {cfg.per_topic_quota} approved questions each. "
            f"Shortfalls: {', '.join(insufficient_details)}"
        )

    chosen_topics = (
        eligible_by_topic
        if len(eligible_by_topic) == topics_needed
        else rng.sample(eligible_by_topic, topics_needed)
    )

    selected_ids: list[int] = []
    setter_counts: dict[int, int] = {}

    for topic, rows in chosen_topics:
        if cfg.max_per_setter is None:
            eligible_ids = [qid for qid, _sid in rows]
            chosen = rng.sample(eligible_ids, cfg.per_topic_quota)
            selected_ids.extend(chosen)
        else:
            candidates = list(rows)
            rng.shuffle(candidates)
            chosen_for_topic: list[int] = []
            for qid, sid in candidates:
                if setter_counts.get(sid, 0) < cfg.max_per_setter:
                    chosen_for_topic.append(qid)
                    setter_counts[sid] = setter_counts.get(sid, 0) + 1
                    if len(chosen_for_topic) == cfg.per_topic_quota:
                        break
            if len(chosen_for_topic) < cfg.per_topic_quota:
                raise InsufficientQuestionPoolError(
                    f"Insufficient {cfg.required_status.value} questions for topic "
                    f"'{topic.name}' satisfying max_per_setter={cfg.max_per_setter}"
                )
            selected_ids.extend(chosen_for_topic)

    rng.shuffle(selected_ids)
    generated_at = utc_now()

    creator = db.get(User, created_by_user_id)
    quarantine_service.assert_questions_eligible_before_persist(
        db,
        question_ids=selected_ids,
        required_status=cfg.required_status,
        actor=creator,
    )

    paper = Paper(
        created_by=created_by_user_id,
        created_at=generated_at,
        random_seed=effective_seed,
        manifest_json="",
        fingerprint_sha256="",
    )
    db.add(paper)
    db.flush()

    for pos, qid in enumerate(selected_ids, start=1):
        db.add(PaperQuestion(paper_id=paper.id, question_id=qid, position=pos))

    fp = create_paper_fingerprint(
        paper_id=paper.id,
        generated_at=generated_at,
        question_ids=selected_ids,
    )
    paper.manifest_json = fp.manifest_json
    paper.fingerprint_sha256 = fp.fingerprint_sha256
    paper.unique_paper_key = build_unique_paper_key(
        paper_public_id=paper.public_id,
        fingerprint_sha256=fp.fingerprint_sha256,
    )

    creator = db.get(User, created_by_user_id)
    record_audit_event(
        db,
        event_type="PAPER_GENERATED",
        actor_user_id=created_by_user_id,
        actor_username=creator.username if creator else "system",
        target_type="PAPER",
        target_ref=str(paper.id),
        details={"seed": effective_seed, "question_count": len(selected_ids)},
    )

    db.commit()
    from app.services import violation_detector_service

    violation_detector_service.detect_violations_for_paper_safe(
        paper.id, "PAPER_GENERATION"
    )
    return get_paper_detail(db, paper.id)


def list_papers(db: Session) -> list[Paper]:
    """List all generated papers newest-first."""
    stmt = (
        select(Paper)
        .options(
            joinedload(Paper.creator),
            joinedload(Paper.supersedes_paper),
            joinedload(Paper.paper_questions)
            .joinedload(PaperQuestion.question)
            .joinedload(Question.setter),
        )
        .order_by(Paper.created_at.desc(), Paper.id.desc())
    )
    return list(db.scalars(stmt).unique().all())


def get_paper_detail(db: Session, paper_id: int) -> Paper:
    """Fetch a paper with its ordered questions and relations."""
    stmt = (
        select(Paper)
        .options(
            joinedload(Paper.creator),
            joinedload(Paper.supersedes_paper),
            joinedload(Paper.paper_questions)
            .joinedload(PaperQuestion.question)
            .joinedload(Question.topic),
            joinedload(Paper.paper_questions)
            .joinedload(PaperQuestion.question)
            .joinedload(Question.setter),
            joinedload(Paper.paper_questions)
            .joinedload(PaperQuestion.question)
            .joinedload(Question.reviewer),
        )
        .where(Paper.id == paper_id)
    )
    paper = db.scalar(stmt)
    if paper is None:
        raise NotFoundError(f"Paper {paper_id} not found")
    return paper


def verify_paper(db: Session, paper_id: int) -> FingerprintVerificationResult:
    """Verify a paper's stored SHA-256 fingerprint(s) against stored manifest and live DB rows."""
    paper = db.scalar(
        select(Paper)
        .options(
            joinedload(Paper.paper_questions)
            .joinedload(PaperQuestion.question)
            .joinedload(Question.topic),
            joinedload(Paper.paper_questions)
            .joinedload(PaperQuestion.question)
            .joinedload(Question.setter),
            joinedload(Paper.batch).joinedload(PaperBatch.config),
            joinedload(Paper.batch).joinedload(PaperBatch.job),
            joinedload(Paper.batch).joinedload(PaperBatch.creator),
        )
        .where(Paper.id == paper_id)
    )
    if paper is None:
        raise NotFoundError(f"Paper {paper_id} not found")

    ordered_rows = sorted(paper.paper_questions, key=lambda pq: pq.position)
    ordered_question_ids = [pq.question_id for pq in ordered_rows]

    if paper.batch_id is not None and paper.batch is not None:
        import json

        cfg_snap = json.loads(paper.batch.config_snapshot_json)
        diff_map = cfg_snap.get("difficulty_map", {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0})
        live_questions = [
            PaperQuestionContentInput(
                position=pq.position,
                public_id=pq.question.public_id,
                topic_id=pq.question.topic_id,
                topic_name=pq.question.topic.name,
                setter_username=pq.question.setter.username,
                difficulty=pq.question.difficulty.value,
                difficulty_value=(
                    pq.question.difficulty_value
                    if pq.question.difficulty_value is not None
                    else float(diff_map[pq.question.difficulty.value])
                ),
                text=pq.question.text,
                option_a=pq.question.option_a,
                option_b=pq.question.option_b,
                option_c=pq.question.option_c,
                option_d=pq.question.option_d,
                correct_option=pq.question.correct_option,
            )
            for pq in ordered_rows
        ]
        batch_ctx = {
            "paper_public_id": paper.public_id,
            "paper_index": paper.paper_index or 1,
            "config_public_id": paper.batch.config.public_id,
            "seed": paper.batch.seed,
            "snapshot_hash": paper.batch.snapshot_hash,
            "algorithm_version": paper.batch.algorithm_version,
            "job_public_id": paper.batch.job.public_id if paper.batch.job else "direct",
            "creator_username": paper.batch.creator.username,
            "duration_ms": paper.batch.duration_ms,
        }
        return verify_paper_integrity(
            paper_id=paper.id,
            created_at=paper.created_at,
            stored_manifest_json=paper.manifest_json,
            stored_fingerprint=paper.fingerprint_sha256,
            ordered_question_ids=ordered_question_ids,
            manifest_content_json=paper.manifest_content_json,
            manifest_content_hash=paper.manifest_content_hash,
            paper_content_json=paper.paper_content_json,
            paper_content_hash=paper.paper_content_hash,
            live_ordered_questions=live_questions,
            batch_context=batch_ctx,
        )

    return verify_paper_integrity(
        paper_id=paper.id,
        created_at=paper.created_at,
        stored_manifest_json=paper.manifest_json,
        stored_fingerprint=paper.fingerprint_sha256,
        ordered_question_ids=ordered_question_ids,
    )
