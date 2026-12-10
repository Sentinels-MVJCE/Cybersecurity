"""Unified Administrator/Trustee routes: user/topic management, question review, papers, centres, Shamir 3-of-5 release, and audit logs."""

from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.serializers import (
    handle_service_error,
    to_batch_paper_detail_out,
    to_batch_summary_out,
    to_distribution_out,
    to_generation_config_out,
    to_job_status_out,
    to_key_session_out,
    to_paper_detail_out,
    to_paper_summary_out,
    to_question_out,
)
from app.core.db import get_db
from app.core.permissions import require_admin, require_key_custodian
from app.models import KeyCustodian, KeySessionStatus, Question, QuestionStatus, User
from app.schemas.batch import (
    BatchGenerateRequest,
    BatchPaperDetailOut,
    BatchPaperSummaryOut,
    ExtendedPaperVerifyOut,
    GenerationConfigCreateRequest,
    GenerationConfigOut,
    JobStatusOut,
    PaperBatchDetailOut,
    PaperBatchSummaryOut,
    QuestionDifficultyOverrideRequest,
)
from app.schemas.paper import (
    PaperDetailOut,
    PaperGenerateRequest,
    PaperSummaryOut,
    PaperVerifyOut,
)
from app.schemas.question import (
    PaginatedQuestionsOut,
    QuestionOut,
    RejectQuestionRequest,
    SetterCreateRequest,
    SetterStatusUpdateRequest,
    SetterSummaryOut,
    TopicAdminOut,
    TopicCreateRequest,
    TopicUpdateRequest,
)
from app.schemas.security import (
    AuditLogOut,
    ExamCentreCreateRequest,
    ExamCentreOut,
    ExamCentreUpdateRequest,
    KeyCustodianRosterOut,
    KeyCustodianSummaryOut,
    KeyReleaseSessionCreateRequest,
    KeyReleaseSessionOut,
    KeyShareContributeRequest,
    PaginatedAuditLogsOut,
    PaperDistributionCreateRequest,
    PaperDistributionOut,
    ReconstructReleaseOut,
)
from app.security import audit
from app.services import (
    batch_job_service,
    key_release_service,
    paper_generation_service,
    question_service,
    user_service,
)
from app.services.exceptions import NotFoundError, ServiceError

router = APIRouter(
    prefix="/api/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)


# --- Setter Management ---


@router.get("/setters", response_model=list[SetterSummaryOut])
def list_setters(db: Session = Depends(get_db)) -> list[SetterSummaryOut]:
    setters = user_service.list_setters(db)
    return [SetterSummaryOut.model_validate(s) for s in setters]


@router.post("/setters", response_model=SetterSummaryOut, status_code=status.HTTP_201_CREATED)
def create_setter(
    payload: SetterCreateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> SetterSummaryOut:
    try:
        user = user_service.create_setter(
            db,
            username=payload.username,
            password=payload.password,
            actor=current_admin,
        )
        return SetterSummaryOut.model_validate(user)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.patch("/setters/{username}/status", response_model=SetterSummaryOut)
def update_setter_status(
    username: str,
    payload: SetterStatusUpdateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> SetterSummaryOut:
    try:
        user = user_service.set_setter_active(
            db,
            username=username,
            is_active=payload.is_active,
            actor=current_admin,
        )
        return SetterSummaryOut.model_validate(user)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


# --- Topic Management ---


@router.get("/topics", response_model=list[TopicAdminOut])
def list_all_topics(db: Session = Depends(get_db)) -> list[TopicAdminOut]:
    summaries = question_service.list_all_topics_for_admin(db)
    return [
        TopicAdminOut(
            id=s.id,
            name=s.name,
            is_active=s.is_active,
            question_count=s.question_count,
            created_by_username=s.created_by_username,
            created_at=s.created_at,
        )
        for s in summaries
    ]


@router.post("/topics", response_model=TopicAdminOut, status_code=status.HTTP_201_CREATED)
def admin_create_topic(
    payload: TopicCreateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> TopicAdminOut:
    try:
        topic = question_service.create_topic(db, name=payload.name, actor=current_admin)
        return TopicAdminOut(
            id=topic.id,
            name=topic.name,
            is_active=topic.is_active,
            question_count=0,
            created_by_username=current_admin.username,
            created_at=topic.created_at,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.patch("/topics/{topic_id}", response_model=TopicAdminOut)
def admin_update_topic(
    topic_id: int,
    payload: TopicUpdateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> TopicAdminOut:
    try:
        topic = question_service.update_topic(
            db,
            topic_id=topic_id,
            actor=current_admin,
            name=payload.name,
            is_active=payload.is_active,
        )
        summaries = {
            s.id: s for s in question_service.list_all_topics_for_admin(db)
        }
        summary = summaries[topic.id]
        return TopicAdminOut(
            id=summary.id,
            name=summary.name,
            is_active=summary.is_active,
            question_count=summary.question_count,
            created_by_username=summary.created_by_username,
            created_at=summary.created_at,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


# --- Question Bank Review ---


@router.get("/questions", response_model=PaginatedQuestionsOut)
def list_all_questions(
    topic_id: int | None = Query(default=None, ge=1),
    setter_username: str | None = Query(default=None),
    status_filter: QuestionStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> PaginatedQuestionsOut:
    result = question_service.list_admin_questions(
        db,
        topic_id=topic_id,
        setter_username=setter_username,
        status=status_filter,
        page=page,
        page_size=page_size,
    )
    return PaginatedQuestionsOut(
        items=[to_question_out(q) for q in result.items],
        total=result.total,
        page=result.page,
        page_size=result.page_size,
        total_pages=result.total_pages,
    )


@router.get("/questions/{question_id}", response_model=QuestionOut)
def get_question_detail(
    question_id: int,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> QuestionOut:
    try:
        question = question_service.get_question_for_user(db, question_id, current_admin)
        return to_question_out(question)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/questions/{question_id}/approve", response_model=QuestionOut)
def approve_question(
    question_id: int,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> QuestionOut:
    try:
        question = question_service.approve_question(
            db,
            question_id=question_id,
            admin=current_admin,
        )
        return to_question_out(question)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/questions/{question_id}/reject", response_model=QuestionOut)
def reject_question(
    question_id: int,
    payload: RejectQuestionRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> QuestionOut:
    try:
        question = question_service.reject_question(
            db,
            question_id=question_id,
            admin=current_admin,
            reason=payload.reason,
        )
        return to_question_out(question)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


# --- Paper Generation & Fingerprinting ---


@router.post(
    "/papers/generate",
    response_model=PaperDetailOut,
    status_code=status.HTTP_201_CREATED,
)
def generate_paper(
    payload: PaperGenerateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PaperDetailOut:
    try:
        paper = paper_generation_service.generate_paper(
            db,
            created_by_user_id=current_admin.id,
            seed=payload.seed,
        )
        return to_paper_detail_out(paper)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/papers", response_model=list[PaperSummaryOut])
def list_papers(db: Session = Depends(get_db)) -> list[PaperSummaryOut]:
    papers = paper_generation_service.list_papers(db)
    return [to_paper_summary_out(p) for p in papers]


@router.get("/papers/{paper_id}", response_model=PaperDetailOut)
def get_paper_detail(
    paper_id: int,
    db: Session = Depends(get_db),
) -> PaperDetailOut:
    try:
        paper = paper_generation_service.get_paper_detail(db, paper_id)
        return to_paper_detail_out(paper)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/papers/{paper_id}/verify", response_model=PaperVerifyOut)
def verify_paper_fingerprint(
    paper_id: int,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PaperVerifyOut:
    try:
        result = paper_generation_service.verify_paper(db, paper_id)
        audit.record_audit_event(
            db,
            event_type="PAPER_VERIFICATION_RUN",
            actor_user_id=current_admin.id,
            actor_username=current_admin.username,
            target_type="PAPER",
            target_ref=str(paper_id),
            details={"valid": result.valid, "reason": result.reason},
            commit=True,
        )
        return PaperVerifyOut(
            paper_id=result.paper_id,
            valid=result.valid,
            stored_fingerprint=result.stored_fingerprint,
            computed_fingerprint_from_manifest=result.computed_fingerprint_from_manifest,
            computed_fingerprint_from_rows=result.computed_fingerprint_from_rows,
            manifest_matches_rows=result.manifest_matches_rows,
            reason=result.reason,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


# --- Phase 2: Versioned Generation Configs, Jobs & Batch Paper Engine ---


@router.get("/generation-configs", response_model=list[GenerationConfigOut])
def list_generation_configs(db: Session = Depends(get_db)) -> list[GenerationConfigOut]:
    configs = batch_job_service.list_generation_configs(db)
    return [to_generation_config_out(c) for c in configs]


@router.post(
    "/generation-configs",
    response_model=GenerationConfigOut,
    status_code=status.HTTP_201_CREATED,
)
def create_generation_config(
    payload: GenerationConfigCreateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> GenerationConfigOut:
    try:
        cfg = batch_job_service.create_generation_config(
            db, payload=payload, actor=current_admin
        )
        return to_generation_config_out(cfg)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.patch("/questions/{question_id}/difficulty-value", response_model=QuestionOut)
def update_question_difficulty_override(
    question_id: int,
    payload: QuestionDifficultyOverrideRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> QuestionOut:
    question = db.get(Question, question_id)
    if question is None:
        raise handle_service_error(NotFoundError("Question not found"))
    question.difficulty_value = payload.difficulty_value
    audit.record_audit_event(
        db,
        event_type="QUESTION_DIFFICULTY_CALIBRATED",
        actor_user_id=current_admin.id,
        actor_username=current_admin.username,
        target_type="QUESTION",
        target_ref=question.public_id,
        details={"difficulty_value": payload.difficulty_value},
    )
    db.commit()
    reloaded = question_service.get_question_for_user(db, question_id, current_admin)
    return to_question_out(reloaded)


@router.post("/batches/generate")
def start_batch_generation(
    payload: BatchGenerateRequest,
    response: Response,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> dict:
    try:
        job, batch, reused = batch_job_service.enqueue_batch_generation(
            db,
            config_public_id=payload.config_public_id,
            seed=payload.seed,
            actor=current_admin,
        )
        if reused and batch is not None:
            response.status_code = status.HTTP_200_OK
            return {
                "status": "EXISTING_BATCH",
                "reused_existing": True,
                "job": None,
                "batch": to_batch_summary_out(batch, reused_existing=True).model_dump(mode="json"),
            }
        response.status_code = status.HTTP_202_ACCEPTED
        return {
            "status": "QUEUED",
            "reused_existing": False,
            "job": to_job_status_out(job).model_dump(mode="json") if job else None,
            "batch": None,
        }
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/jobs", response_model=list[JobStatusOut])
def list_generation_jobs(db: Session = Depends(get_db)) -> list[JobStatusOut]:
    jobs = batch_job_service.list_jobs(db)
    return [to_job_status_out(j) for j in jobs]


@router.get("/jobs/{job_public_id}", response_model=JobStatusOut)
def get_generation_job_status(
    job_public_id: str, db: Session = Depends(get_db)
) -> JobStatusOut:
    try:
        job = batch_job_service.get_job_by_public_id(db, job_public_id)
        return to_job_status_out(job)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/jobs/{job_public_id}/cancel", response_model=JobStatusOut)
def cancel_generation_job(
    job_public_id: str,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> JobStatusOut:
    try:
        job = batch_job_service.cancel_job(
            db, job_public_id=job_public_id, actor=current_admin
        )
        return to_job_status_out(job)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/batches", response_model=list[PaperBatchSummaryOut])
def list_paper_batches(db: Session = Depends(get_db)) -> list[PaperBatchSummaryOut]:
    batches = batch_job_service.list_batches(db)
    return [to_batch_summary_out(b) for b in batches]


@router.get("/batches/{batch_public_id}", response_model=PaperBatchDetailOut)
def get_paper_batch_detail(
    batch_public_id: str,
    db: Session = Depends(get_db),
) -> PaperBatchDetailOut:
    try:
        batch = batch_job_service.get_batch_by_public_id(db, batch_public_id)
        snap = json.loads(batch.config_snapshot_json)
        diff_map = {
            str(k): float(v)
            for k, v in snap.get("difficulty_map", {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0}).items()
        }
        papers_with_scores = batch_job_service.list_batch_papers_with_scores(
            db, batch_id=batch.id, difficulty_map=diff_map
        )
        return PaperBatchDetailOut(
            summary=to_batch_summary_out(batch),
            papers=[
                BatchPaperSummaryOut(
                    public_id=p.public_id,
                    paper_index=p.paper_index,
                    manifest_content_hash=p.manifest_content_hash or p.fingerprint_sha256,
                    paper_content_hash=p.paper_content_hash,
                    is_encrypted=p.is_encrypted,
                    expected_scores=scores,
                    created_at=p.created_at,
                )
                for p, scores in papers_with_scores
            ],
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/batch-papers/{paper_public_id}", response_model=BatchPaperDetailOut)
def inspect_batch_paper(
    paper_public_id: str,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> BatchPaperDetailOut:
    try:
        paper = batch_job_service.get_batch_paper_by_public_id(
            db, paper_public_id=paper_public_id, actor=current_admin, record_inspection=True
        )
        return to_batch_paper_detail_out(paper)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post("/batch-papers/{paper_public_id}/verify", response_model=ExtendedPaperVerifyOut)
def verify_batch_paper_integrity(
    paper_public_id: str,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExtendedPaperVerifyOut:
    try:
        paper = batch_job_service.get_batch_paper_by_public_id(
            db, paper_public_id=paper_public_id, actor=current_admin, record_inspection=False
        )
        result = paper_generation_service.verify_paper(db, paper.id)
        audit.record_audit_event(
            db,
            event_type="PAPER_VERIFICATION_RUN",
            actor_user_id=current_admin.id,
            actor_username=current_admin.username,
            target_type="PAPER",
            target_ref=paper.public_id,
            details={"valid": result.valid, "reason": result.reason},
            commit=True,
        )
        return ExtendedPaperVerifyOut(
            paper_public_id=paper.public_id,
            valid=result.valid,
            stored_fingerprint=result.stored_fingerprint,
            computed_fingerprint_from_manifest=result.computed_fingerprint_from_manifest,
            computed_fingerprint_from_rows=result.computed_fingerprint_from_rows,
            manifest_matches_rows=result.manifest_matches_rows,
            manifest_content_hash=result.manifest_content_hash,
            computed_manifest_content_hash=result.computed_manifest_content_hash,
            paper_content_hash=result.paper_content_hash,
            computed_paper_content_hash=result.computed_paper_content_hash,
            reason=result.reason,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


# --- Examination Centres & Envelope-Encrypted Distribution ---


@router.get("/centres", response_model=list[ExamCentreOut])
def list_centres(db: Session = Depends(get_db)) -> list[ExamCentreOut]:
    centres = key_release_service.list_exam_centres(db)
    return [
        ExamCentreOut(
            code=c.code,
            name=c.name,
            location=c.location,
            is_active=c.is_active,
            created_at=c.created_at,
        )
        for c in centres
    ]


@router.post("/centres", response_model=ExamCentreOut, status_code=status.HTTP_201_CREATED)
def create_centre(
    payload: ExamCentreCreateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExamCentreOut:
    try:
        c = key_release_service.create_exam_centre(
            db,
            code=payload.code,
            name=payload.name,
            location=payload.location,
            actor=current_admin,
        )
        return ExamCentreOut(
            code=c.code,
            name=c.name,
            location=c.location,
            is_active=c.is_active,
            created_at=c.created_at,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.patch("/centres/{code}", response_model=ExamCentreOut)
def update_centre(
    code: str,
    payload: ExamCentreUpdateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> ExamCentreOut:
    try:
        c = key_release_service.update_exam_centre(
            db,
            code=code,
            actor=current_admin,
            name=payload.name,
            location=payload.location,
            is_active=payload.is_active,
        )
        return ExamCentreOut(
            code=c.code,
            name=c.name,
            location=c.location,
            is_active=c.is_active,
            created_at=c.created_at,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.get("/distributions", response_model=list[PaperDistributionOut])
def list_distributions(db: Session = Depends(get_db)) -> list[PaperDistributionOut]:
    dists = key_release_service.list_distributions(db)
    sessions = key_release_service.list_key_release_sessions(db)
    _cfg, custodians = key_release_service.get_custodian_roster(db)
    total_custodians = len([c for c in custodians if c.is_active]) or 5

    active_by_dist = {}
    for s in sessions:
        if s.status in {KeySessionStatus.OPEN, KeySessionStatus.AUTHORIZED}:
            active_by_dist.setdefault(s.distribution_id, s)

    return [
        to_distribution_out(
            d,
            active_session=active_by_dist.get(d.id),
            total_custodians=total_custodians,
        )
        for d in dists
    ]


@router.post(
    "/distributions",
    response_model=PaperDistributionOut,
    status_code=status.HTTP_201_CREATED,
)
def seal_distribution(
    payload: PaperDistributionCreateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> PaperDistributionOut:
    try:
        dist = key_release_service.seal_paper_for_centre(
            db,
            paper_id=payload.paper_id,
            centre_code=payload.centre_code,
            actor=current_admin,
        )
        return to_distribution_out(dist)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


# --- Sensitive Key Authorization & 3-of-5 Shamir Release ---


@router.get("/key-release/roster", response_model=KeyCustodianRosterOut)
def get_key_custodian_roster(db: Session = Depends(get_db)) -> KeyCustodianRosterOut:
    cfg, custodians = key_release_service.get_custodian_roster(db)
    return KeyCustodianRosterOut(
        initialized=cfg is not None,
        threshold=cfg.threshold if cfg else 3,
        total_shares=cfg.total_shares if cfg else 5,
        custodians=[
            KeyCustodianSummaryOut(username=c.user.username, is_active=c.is_active)
            for c in custodians
        ],
    )


@router.get("/key-release/sessions", response_model=list[KeyReleaseSessionOut])
def list_key_sessions(
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[KeyReleaseSessionOut]:
    sessions = key_release_service.list_key_release_sessions(db)
    _cfg, custodians = key_release_service.get_custodian_roster(db)
    active_custodians = [c for c in custodians if c.is_active]
    is_custodian = any(c.user_id == current_admin.id for c in active_custodians)
    return [
        to_key_session_out(
            s,
            current_user=current_admin,
            total_custodians=len(active_custodians) or 5,
            current_user_is_custodian=is_custodian,
        )
        for s in sessions
    ]


@router.post(
    "/key-release/sessions",
    response_model=KeyReleaseSessionOut,
    status_code=status.HTTP_201_CREATED,
)
def open_key_session(
    payload: KeyReleaseSessionCreateRequest,
    custodian_ctx: tuple[User, KeyCustodian] = Depends(require_key_custodian),
    db: Session = Depends(get_db),
) -> KeyReleaseSessionOut:
    custodian_user, _custodian = custodian_ctx
    try:
        session_obj = key_release_service.open_key_release_session(
            db,
            distribution_uid=payload.distribution_uid,
            custodian_user=custodian_user,
        )
        _cfg, custodians = key_release_service.get_custodian_roster(db)
        total_custodians = len([c for c in custodians if c.is_active]) or 5
        return to_key_session_out(
            session_obj,
            current_user=custodian_user,
            total_custodians=total_custodians,
            current_user_is_custodian=True,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/key-release/sessions/{session_uid}/contribute",
    response_model=KeyReleaseSessionOut,
)
def contribute_share(
    session_uid: str,
    payload: KeyShareContributeRequest,
    custodian_ctx: tuple[User, KeyCustodian] = Depends(require_key_custodian),
    db: Session = Depends(get_db),
) -> KeyReleaseSessionOut:
    custodian_user, custodian = custodian_ctx
    try:
        session_obj = key_release_service.contribute_key_share(
            db,
            session_uid=session_uid,
            custodian_user=custodian_user,
            custodian=custodian,
            share_token=payload.share,
        )
        _cfg, custodians = key_release_service.get_custodian_roster(db)
        total_custodians = len([c for c in custodians if c.is_active]) or 5
        return to_key_session_out(
            session_obj,
            current_user=custodian_user,
            total_custodians=total_custodians,
            current_user_is_custodian=True,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


@router.post(
    "/key-release/sessions/{session_uid}/reconstruct-release",
    response_model=ReconstructReleaseOut,
)
def reconstruct_and_release_paper(
    session_uid: str,
    custodian_ctx: tuple[User, KeyCustodian] = Depends(require_key_custodian),
    db: Session = Depends(get_db),
) -> ReconstructReleaseOut:
    custodian_user, _custodian = custodian_ctx
    try:
        res = key_release_service.reconstruct_and_release(
            db,
            session_uid=session_uid,
            custodian_user=custodian_user,
        )
        return ReconstructReleaseOut(
            session_uid=res.session_uid,
            distribution_uid=res.distribution_uid,
            status=res.status,
            paper_id=res.paper_id,
            centre_code=res.centre_code,
            watermark_sha256=res.watermark_sha256,
            verified_manifest_sha256=res.verified_manifest_sha256,
            question_count=res.question_count,
        )
    except ServiceError as exc:
        raise handle_service_error(exc) from exc


# --- Tamper-Evident Security Audit Logs ---


@router.get("/audit-logs", response_model=PaginatedAuditLogsOut)
def get_audit_logs(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
) -> PaginatedAuditLogsOut:
    res = audit.list_audit_logs(db, page=page, page_size=page_size)
    return PaginatedAuditLogsOut(
        items=[
            AuditLogOut(
                event_type=entry.event_type,
                actor_username=entry.actor_username,
                target_type=entry.target_type,
                target_ref=entry.target_ref,
                details_json=entry.details_json,
                prev_hash=entry.prev_hash,
                event_hash=entry.event_hash,
                created_at=entry.created_at,
            )
            for entry in res.items
        ],
        total=res.total,
        page=res.page,
        page_size=res.page_size,
        total_pages=res.total_pages,
        chain_valid=res.chain_valid,
    )
