"""Serialization helpers and domain-exception-to-HTTP mapping for routes."""

from __future__ import annotations

import json
import math

from fastapi import HTTPException, status

from app.models import (
    CentreExamAssignment,
    ExamCentre,
    ExamSession,
    GenerationConfig,
    Job,
    KeyReleaseSession,
    Paper,
    PaperBatch,
    PaperDistribution,
    Question,
    User,
)
from app.schemas.assignments import (
    AssignmentCentreRefOut,
    AssignmentDetailOut,
    AssignmentStatusHistoryOut,
    AssignmentSummaryOut,
    EligibleBatchOut,
    EligibleBatchPaperOut,
    ExamSessionSummaryOut,
    ExamSessionWithAssignmentsOut,
)
from app.schemas.centres import ExamCentreDetailOut, ExamCentreOut
from app.schemas.batch import (
    AbilityFairnessOut,
    BatchPaperQuestionOut,
    BatchPaperDetailOut,
    BatchPaperSummaryOut,
    GenerationConfigOut,
    JobStatusOut,
    OverlapStatsOut,
    PaperBatchSummaryOut,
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
    PaperAssignmentValidationError,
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


def to_eligible_batch_out(batch: PaperBatch) -> EligibleBatchOut:
    return EligibleBatchOut(
        public_id=batch.public_id,
        config_public_id=batch.config.public_id,
        config_name=batch.config.name,
        config_version=batch.config.version,
        seed=batch.seed,
        num_papers=batch.num_papers,
        questions_per_paper=batch.questions_per_paper,
        job_status=batch.job.status.value if batch.job else "UNKNOWN",
        creator_username=batch.creator.username,
        created_at=batch.created_at,
    )


def to_eligible_batch_paper_out(paper: Paper) -> EligibleBatchPaperOut:
    return EligibleBatchPaperOut(
        public_id=paper.public_id,
        paper_index=paper.paper_index,
        manifest_content_hash=paper.manifest_content_hash or paper.fingerprint_sha256,
        paper_content_hash=paper.paper_content_hash or paper.fingerprint_sha256,
        is_encrypted=paper.is_encrypted,
        created_at=paper.created_at,
    )


def to_exam_session_summary_out(
    session_obj: ExamSession, assignment_count: int | None = None
) -> ExamSessionSummaryOut:
    count = (
        assignment_count
        if assignment_count is not None
        else len(session_obj.assignments)
    )
    return ExamSessionSummaryOut(
        public_id=session_obj.public_id,
        title=session_obj.title,
        exam_date=session_obj.exam_date,
        start_utc=session_obj.start_utc,
        end_utc=session_obj.end_utc,
        timezone=session_obj.timezone,
        duration_minutes=session_obj.duration_minutes,
        assignment_count=count,
        created_by_username=session_obj.creator.username,
        created_at=session_obj.created_at,
        updated_at=session_obj.updated_at,
    )


def to_assignment_summary_out(
    assignment: CentreExamAssignment, assignment_count: int = 1
) -> AssignmentSummaryOut:
    centre = assignment.centre
    return AssignmentSummaryOut(
        public_id=assignment.public_id,
        status=assignment.status,
        exam_session=to_exam_session_summary_out(
            assignment.exam_session, assignment_count=assignment_count
        ),
        centre=AssignmentCentreRefOut(
            public_id=centre.public_id,
            centre_code=centre.centre_code,
            name=centre.name,
            city=centre.city,
            state=centre.state,
            country=centre.country,
            is_active=centre.is_active,
        ),
        batch_public_id=assignment.batch.public_id,
        paper_public_id=assignment.paper.public_id,
        paper_index=assignment.paper.paper_index,
        paper_content_hash_snapshot=assignment.paper_content_hash_snapshot,
        manifest_hash_snapshot=assignment.manifest_hash_snapshot,
        release_policy=(
            json.loads(assignment.release_policy_json)
            if assignment.release_policy_json
            else None
        ),
        created_by_username=assignment.creator.username,
        updated_by_username=(
            assignment.updater.username if assignment.updater else None
        ),
        revoked_by_username=(
            assignment.revoker.username if assignment.revoker else None
        ),
        revoked_at=assignment.revoked_at,
        revoke_reason=assignment.revoke_reason,
        created_at=assignment.created_at,
        updated_at=assignment.updated_at,
    )


def to_assignment_detail_out(
    assignment: CentreExamAssignment, assignment_count: int = 1
) -> AssignmentDetailOut:
    base = to_assignment_summary_out(assignment, assignment_count=assignment_count)
    ordered_history = sorted(assignment.history, key=lambda h: h.id)
    return AssignmentDetailOut(
        **base.model_dump(),
        history=[
            AssignmentStatusHistoryOut(
                from_status=h.from_status,
                to_status=h.to_status,
                actor_username=h.actor_username,
                reason=h.reason,
                changed_at=h.changed_at,
            )
            for h in ordered_history
        ],
    )


def to_exam_session_with_assignments_out(
    session_obj: ExamSession,
) -> ExamSessionWithAssignmentsOut:
    count = len(session_obj.assignments)
    return ExamSessionWithAssignmentsOut(
        session=to_exam_session_summary_out(session_obj, assignment_count=count),
        assignments=[
            to_assignment_detail_out(a, assignment_count=count)
            for a in session_obj.assignments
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


def to_exam_centre_out(
    centre: ExamCentre, active_assignment_count: int = 0
) -> ExamCentreOut:
    """Serialize an ExamCentre using opaque public_id (no internal DB IDs)."""
    return ExamCentreOut(
        public_id=centre.public_id,
        centre_code=centre.centre_code,
        name=centre.name,
        address=centre.address,
        city=centre.city,
        state=centre.state,
        country=centre.country,
        postal_code=centre.postal_code,
        contact_person=centre.contact_person,
        contact_email=centre.contact_email,
        contact_phone=centre.contact_phone,
        is_active=centre.is_active,
        active_assignment_count=active_assignment_count,
        created_at=centre.created_at,
        updated_at=centre.updated_at,
        created_by_username=centre.creator.username if centre.creator else None,
        updated_by_username=centre.updater.username if centre.updater else None,
    )


def to_exam_centre_detail_out(
    centre: ExamCentre, assignment_status_counts: dict[str, int]
) -> ExamCentreDetailOut:
    active_count = sum(
        assignment_status_counts.get(s, 0) for s in ("DRAFT", "SCHEDULED", "ACTIVE")
    )
    base = to_exam_centre_out(centre, active_assignment_count=active_count)
    return ExamCentreDetailOut(
        **base.model_dump(),
        assignment_status_counts=assignment_status_counts,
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
    if isinstance(exc, PaperAssignmentValidationError):
        return HTTPException(
            status_code=exc.status_code,
            detail=[
                {
                    "loc": ["body", "paper_public_ids", err["index"]],
                    "msg": f"{err['paper_public_id']}: {err['message']}",
                    "type": "value_error",
                    "paper_public_id": err["paper_public_id"],
                    "code": err["code"],
                }
                for err in exc.paper_errors
            ],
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


def to_generation_config_out(cfg: GenerationConfig) -> GenerationConfigOut:
    raw_q = json.loads(cfg.topic_quotas_json)
    raw_d = json.loads(cfg.difficulty_map_json)
    return GenerationConfigOut(
        public_id=cfg.public_id,
        name=cfg.name,
        version=cfg.version,
        is_active=cfg.is_active,
        num_papers=cfg.num_papers,
        questions_per_paper=cfg.questions_per_paper,
        topic_quotas={int(k): int(v) for k, v in raw_q.items()},
        max_per_setter=cfg.max_per_setter,
        difficulty_map={str(k): float(v) for k, v in raw_d.items()},
        fairness_target_spread=cfg.fairness_target_spread,
        max_question_usage=cfg.max_question_usage,
        usage_cap_buffer=cfg.usage_cap_buffer,
        max_pairwise_overlap=cfg.max_pairwise_overlap,
        overlap_is_hard=cfg.overlap_is_hard,
        creator_username=cfg.creator.username,
        created_at=cfg.created_at,
    )


def to_job_status_out(job: Job) -> JobStatusOut:
    return JobStatusOut(
        public_id=job.public_id,
        type=job.type,
        status=job.status,
        progress_done=job.progress_done,
        progress_total=job.progress_total,
        stage_message=job.stage_message,
        error_detail=job.error_detail,
        cancel_requested=job.cancel_requested,
        creator_username=job.creator.username,
        created_at=job.created_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
        batch_public_id=job.batch.public_id if job.batch else None,
    )


def to_batch_summary_out(
    batch: PaperBatch, *, reused_existing: bool = False
) -> PaperBatchSummaryOut:
    fairness = json.loads(batch.fairness_report_json)
    overlap = json.loads(batch.overlap_report_json)
    dist = json.loads(batch.distribution_summary_json)
    return PaperBatchSummaryOut(
        public_id=batch.public_id,
        config_public_id=batch.config.public_id,
        config_version=batch.config.version,
        snapshot_hash=batch.snapshot_hash,
        seed=batch.seed,
        algorithm_version=batch.algorithm_version,
        idempotency_key=batch.idempotency_key,
        num_papers=batch.num_papers,
        questions_per_paper=batch.questions_per_paper,
        overall_fairness_target_met=bool(fairness["overall_target_met"]),
        fairness_explanation=fairness.get("explanation"),
        fairness_by_ability=[AbilityFairnessOut(**a) for a in fairness["abilities"]],
        overlap_stats=OverlapStatsOut(
            usage_min=int(overlap["usage_min"]),
            usage_max=int(overlap["usage_max"]),
            effective_usage_cap_by_topic={
                int(k): int(v) for k, v in overlap["effective_usage_cap_by_topic"].items()
            },
            max_pairwise_overlap=int(overlap["max_pairwise_overlap"]),
            pairwise_limit=overlap.get("pairwise_limit"),
            overlap_is_hard=bool(overlap["overlap_is_hard"]),
            usage_cap_met=bool(overlap["usage_cap_met"]),
            pairwise_limit_met=bool(overlap["pairwise_limit_met"]),
            notes=overlap.get("notes"),
        ),
        topic_distribution=dist["topic_distribution"],
        setter_distribution=dist["setter_distribution"],
        difficulty_distribution=dist["difficulty_distribution"],
        duration_ms=batch.duration_ms,
        creator_username=batch.creator.username,
        created_at=batch.created_at,
        reused_existing=reused_existing,
    )


def compute_paper_expected_scores(
    paper: Paper, difficulty_map: dict[str, float]
) -> dict[str, float]:
    scores = {-1.0: 0.0, 0.0: 0.0, 1.0: 0.0}
    for pq in paper.paper_questions:
        q = pq.question
        b = (
            float(q.difficulty_value)
            if q.difficulty_value is not None
            else float(difficulty_map[q.difficulty.value])
        )
        for ability in (-1.0, 0.0, 1.0):
            scores[ability] += 1.0 / (1.0 + math.exp(-(ability - b)))
    return {
        "-1": round(scores[-1.0], 4),
        "0": round(scores[0.0], 4),
        "+1": round(scores[1.0], 4),
    }


def to_batch_paper_summary_out(
    paper: Paper, difficulty_map: dict[str, float]
) -> BatchPaperSummaryOut:
    return BatchPaperSummaryOut(
        public_id=paper.public_id,
        paper_index=paper.paper_index,
        manifest_content_hash=paper.manifest_content_hash or paper.fingerprint_sha256,
        paper_content_hash=paper.paper_content_hash,
        is_encrypted=paper.is_encrypted,
        expected_scores=compute_paper_expected_scores(paper, difficulty_map),
        created_at=paper.created_at,
    )


def to_batch_paper_detail_out(paper: Paper) -> BatchPaperDetailOut:
    diff_map = {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0}
    if paper.batch is not None:
        snap = json.loads(paper.batch.config_snapshot_json)
        diff_map = {str(k): float(v) for k, v in snap.get("difficulty_map", diff_map).items()}
    ordered_items = sorted(paper.paper_questions, key=lambda pq: pq.position)
    return BatchPaperDetailOut(
        public_id=paper.public_id,
        paper_index=paper.paper_index,
        batch_public_id=paper.batch.public_id if paper.batch else None,
        creator_username=paper.creator.username,
        created_at=paper.created_at,
        random_seed=paper.random_seed,
        manifest_content_json=paper.manifest_content_json or paper.manifest_json,
        manifest_content_hash=paper.manifest_content_hash or paper.fingerprint_sha256,
        manifest_metadata_json=paper.manifest_metadata_json,
        paper_content_json=paper.paper_content_json,
        paper_content_hash=paper.paper_content_hash,
        is_encrypted=paper.is_encrypted,
        expected_scores=compute_paper_expected_scores(paper, diff_map),
        questions=[
            BatchPaperQuestionOut(
                position=pq.position,
                question=to_question_out(pq.question),
            )
            for pq in ordered_items
        ],
    )


def to_eligible_batch_out(batch: PaperBatch) -> EligibleBatchOut:
    return EligibleBatchOut(
        public_id=batch.public_id,
        config_public_id=batch.config.public_id,
        config_name=batch.config.name,
        config_version=batch.config.version,
        seed=batch.seed,
        num_papers=batch.num_papers,
        questions_per_paper=batch.questions_per_paper,
        job_status=batch.job.status.value if batch.job else "UNKNOWN",
        creator_username=batch.creator.username,
        created_at=batch.created_at,
    )


def to_eligible_batch_paper_out(paper: Paper) -> EligibleBatchPaperOut:
    return EligibleBatchPaperOut(
        public_id=paper.public_id,
        paper_index=paper.paper_index,
        manifest_content_hash=paper.manifest_content_hash or paper.fingerprint_sha256,
        paper_content_hash=paper.paper_content_hash or paper.fingerprint_sha256,
        is_encrypted=paper.is_encrypted,
        created_at=paper.created_at,
    )


def to_exam_session_summary_out(
    session_obj: ExamSession, assignment_count: int | None = None
) -> ExamSessionSummaryOut:
    count = (
        assignment_count
        if assignment_count is not None
        else len(session_obj.assignments)
    )
    return ExamSessionSummaryOut(
        public_id=session_obj.public_id,
        title=session_obj.title,
        exam_date=session_obj.exam_date,
        start_utc=session_obj.start_utc,
        end_utc=session_obj.end_utc,
        timezone=session_obj.timezone,
        duration_minutes=session_obj.duration_minutes,
        assignment_count=count,
        created_by_username=session_obj.creator.username,
        created_at=session_obj.created_at,
        updated_at=session_obj.updated_at,
    )


def to_assignment_summary_out(
    assignment: CentreExamAssignment, assignment_count: int = 1
) -> AssignmentSummaryOut:
    centre = assignment.centre
    return AssignmentSummaryOut(
        public_id=assignment.public_id,
        status=assignment.status,
        exam_session=to_exam_session_summary_out(
            assignment.exam_session, assignment_count=assignment_count
        ),
        centre=AssignmentCentreRefOut(
            public_id=centre.public_id,
            centre_code=centre.centre_code,
            name=centre.name,
            city=centre.city,
            state=centre.state,
            country=centre.country,
            is_active=centre.is_active,
        ),
        batch_public_id=assignment.batch.public_id,
        paper_public_id=assignment.paper.public_id,
        paper_index=assignment.paper.paper_index,
        paper_content_hash_snapshot=assignment.paper_content_hash_snapshot,
        manifest_hash_snapshot=assignment.manifest_hash_snapshot,
        release_policy=(
            json.loads(assignment.release_policy_json)
            if assignment.release_policy_json
            else None
        ),
        created_by_username=assignment.creator.username,
        updated_by_username=(
            assignment.updater.username if assignment.updater else None
        ),
        revoked_by_username=(
            assignment.revoker.username if assignment.revoker else None
        ),
        revoked_at=assignment.revoked_at,
        revoke_reason=assignment.revoke_reason,
        created_at=assignment.created_at,
        updated_at=assignment.updated_at,
    )


def to_assignment_detail_out(
    assignment: CentreExamAssignment, assignment_count: int = 1
) -> AssignmentDetailOut:
    base = to_assignment_summary_out(assignment, assignment_count=assignment_count)
    ordered_history = sorted(assignment.history, key=lambda h: h.id)
    return AssignmentDetailOut(
        **base.model_dump(),
        history=[
            AssignmentStatusHistoryOut(
                from_status=h.from_status,
                to_status=h.to_status,
                actor_username=h.actor_username,
                reason=h.reason,
                changed_at=h.changed_at,
            )
            for h in ordered_history
        ],
    )


def to_exam_session_with_assignments_out(
    session_obj: ExamSession,
) -> ExamSessionWithAssignmentsOut:
    count = len(session_obj.assignments)
    return ExamSessionWithAssignmentsOut(
        session=to_exam_session_summary_out(session_obj, assignment_count=count),
        assignments=[
            to_assignment_detail_out(a, assignment_count=count)
            for a in session_obj.assignments
        ],
    )
