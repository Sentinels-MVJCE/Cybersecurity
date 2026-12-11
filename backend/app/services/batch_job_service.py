"""Batch config management, single-writer job worker, atomic persistence, encryption, and audit hooks."""

from __future__ import annotations

import json
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.db import get_session_factory
from app.models import (
    GenerationConfig,
    Job,
    JobStatus,
    MasterKeyConfig,
    Paper,
    PaperBatch,
    PaperQuestion,
    Question,
    QuestionStatus,
    Topic,
    User,
)
from app.models.entities import new_uuid, utc_now
from app.schemas.batch import GenerationConfigCreateRequest
from app.security import envelope
from app.security.audit import record_audit_event
from app.services.batch_generation_service import (
    ALGORITHM_VERSION,
    BatchCancelledError,
    BatchConfigSpec,
    BatchValidationError,
    EligibleQuestion,
    InfeasibleBatchError,
    deterministic_paper_public_id,
    generate_batch_papers,
)
from app.services.exceptions import (
    FieldValidationError,
    InvalidGenerationConfigError,
    InvalidStateError,
    NotFoundError,
)
from app.services.fingerprint_service import (
    PaperQuestionContentInput,
    SnapshotQuestionInput,
    build_split_paper_fingerprints,
    build_unique_paper_key,
    canonical_json,
    compute_batch_idempotency_key,
    compute_question_bank_snapshot_hash,
)

# Single background worker guarantees at most one generation writer executes at a time.
_worker_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="batch-gen-worker")
_worker_lock = threading.Lock()


def recover_interrupted_jobs(db: Session) -> int:
    """Mark any jobs left RUNNING or QUEUED after an unclean server restart as FAILED."""
    stuck_jobs = list(
        db.scalars(
            select(Job).where(Job.status.in_([JobStatus.RUNNING, JobStatus.QUEUED]))
        ).all()
    )
    if not stuck_jobs:
        return 0

    now = utc_now()
    for job in stuck_jobs:
        prev_status = job.status.value
        job.status = JobStatus.FAILED
        job.completed_at = now
        job.stage_message = "Interrupted by server restart"
        job.error_detail = (
            f"Server restarted while job was {prev_status}; rolled back cleanly with no partial batch."
        )
        record_audit_event(
            db,
            event_type="BATCH_GENERATION_FAILED",
            actor_user_id=job.created_by,
            actor_username="system",
            target_type="JOB",
            target_ref=job.public_id,
            details={"reason": job.error_detail, "recovered_on_startup": True},
        )
    db.commit()
    return len(stuck_jobs)


def _config_to_spec(cfg: GenerationConfig) -> BatchConfigSpec:
    raw_quotas = json.loads(cfg.topic_quotas_json)
    topic_quotas = {int(k): int(v) for k, v in raw_quotas.items()}
    diff_map = {str(k): float(v) for k, v in json.loads(cfg.difficulty_map_json).items()}
    return BatchConfigSpec(
        public_id=cfg.public_id,
        version=cfg.version,
        num_papers=cfg.num_papers,
        questions_per_paper=cfg.questions_per_paper,
        topic_quotas=topic_quotas,
        max_per_setter=cfg.max_per_setter,
        difficulty_map=diff_map,
        fairness_target_spread=cfg.fairness_target_spread,
        max_question_usage=cfg.max_question_usage,
        usage_cap_buffer=cfg.usage_cap_buffer,
        max_pairwise_overlap=cfg.max_pairwise_overlap,
        overlap_is_hard=cfg.overlap_is_hard,
        suspected_policy=get_settings().suspected_policy,
    )


def _canonical_config_json(spec: BatchConfigSpec) -> str:
    return canonical_json(
        {
            "difficulty_map": dict(sorted(spec.difficulty_map.items())),
            "fairness_target_spread": round(spec.fairness_target_spread, 6),
            "max_pairwise_overlap": spec.max_pairwise_overlap,
            "max_per_setter": spec.max_per_setter,
            "max_question_usage": spec.max_question_usage,
            "num_papers": spec.num_papers,
            "overlap_is_hard": spec.overlap_is_hard,
            "questions_per_paper": spec.questions_per_paper,
            "topic_quotas": {str(k): v for k, v in sorted(spec.topic_quotas.items())},
            "usage_cap_buffer": spec.usage_cap_buffer,
        }
    )


def create_generation_config(
    db: Session,
    *,
    payload: GenerationConfigCreateRequest,
    actor: User,
) -> GenerationConfig:
    """Validate and save a new versioned GenerationConfig record."""
    topic_ids = list(payload.topic_quotas.keys())
    existing_topics = {
        t.id: t
        for t in db.scalars(select(Topic).where(Topic.id.in_(topic_ids))).all()
    }
    for tid in topic_ids:
        t = existing_topics.get(tid)
        if t is None:
            raise FieldValidationError("topic_quotas", f"Topic {tid} does not exist")
        if not t.is_active and payload.topic_quotas[tid] > 0:
            raise FieldValidationError(
                "topic_quotas", f"Topic '{t.name}' is inactive"
            )

    max_ver = db.scalar(
        select(func.max(GenerationConfig.version)).where(
            GenerationConfig.name == payload.name
        )
    )
    next_version = int(max_ver or 0) + 1

    # Deactivate earlier versions of same named config
    prior = list(
        db.scalars(
            select(GenerationConfig).where(
                GenerationConfig.name == payload.name,
                GenerationConfig.is_active.is_(True),
            )
        ).all()
    )
    for old_cfg in prior:
        old_cfg.is_active = False

    cfg = GenerationConfig(
        public_id=new_uuid(),
        name=payload.name,
        version=next_version,
        is_active=True,
        num_papers=payload.num_papers,
        questions_per_paper=payload.questions_per_paper,
        topic_quotas_json=canonical_json(
            {str(k): int(v) for k, v in sorted(payload.topic_quotas.items())}
        ),
        max_per_setter=payload.max_per_setter,
        difficulty_map_json=canonical_json(
            {str(k): float(v) for k, v in sorted(payload.difficulty_map.items())}
        ),
        fairness_target_spread=float(payload.fairness_target_spread),
        max_question_usage=payload.max_question_usage,
        usage_cap_buffer=payload.usage_cap_buffer,
        max_pairwise_overlap=payload.max_pairwise_overlap,
        overlap_is_hard=payload.overlap_is_hard,
        created_by=actor.id,
        created_at=utc_now(),
    )
    db.add(cfg)
    db.flush()

    record_audit_event(
        db,
        event_type="GENERATION_CONFIG_CHANGED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="GENERATION_CONFIG",
        target_ref=cfg.public_id,
        details={
            "name": cfg.name,
            "version": cfg.version,
            "num_papers": cfg.num_papers,
            "questions_per_paper": cfg.questions_per_paper,
            "max_per_setter": cfg.max_per_setter,
        },
    )
    db.commit()
    return db.scalar(
        select(GenerationConfig)
        .options(joinedload(GenerationConfig.creator))
        .where(GenerationConfig.id == cfg.id)
    )  # type: ignore[return-value]


def list_generation_configs(db: Session) -> list[GenerationConfig]:
    return list(
        db.scalars(
            select(GenerationConfig)
            .options(joinedload(GenerationConfig.creator))
            .order_by(GenerationConfig.created_at.desc(), GenerationConfig.id.desc())
        )
        .unique()
        .all()
    )


def get_generation_config_by_public_id(db: Session, public_id: str) -> GenerationConfig:
    cfg = db.scalar(
        select(GenerationConfig)
        .options(joinedload(GenerationConfig.creator))
        .where(GenerationConfig.public_id == public_id)
    )
    if cfg is None:
        raise NotFoundError("Generation configuration not found")
    return cfg


def _load_eligible_snapshot(
    db: Session,
    config_spec: BatchConfigSpec,
    *,
    ignore_cache: bool = True,
) -> tuple[list[EligibleQuestion], dict[int, str], str]:
    from app.services import quarantine_service

    topics = list(db.scalars(select(Topic).order_by(Topic.id.asc())).all())
    topic_names = {t.id: t.name for t in topics}

    rows = quarantine_service.get_eligible_questions_for_generation(
        db, ignore_cache=ignore_cache
    )

    eligible: list[EligibleQuestion] = []
    snapshot_inputs: list[SnapshotQuestionInput] = []
    for q in rows:
        diff_str = q.difficulty.value
        b_val = (
            float(q.difficulty_value)
            if q.difficulty_value is not None
            else float(config_spec.difficulty_map[diff_str])
        )
        eligible.append(
            EligibleQuestion(
                id=q.id,
                public_id=q.public_id,
                topic_id=q.topic_id,
                topic_name=q.topic.name,
                setter_id=q.setter_id,
                setter_username=q.setter.username,
                difficulty=diff_str,
                difficulty_value=b_val,
                status=q.status.value,
                text=q.text,
                option_a=q.option_a,
                option_b=q.option_b,
                option_c=q.option_c,
                option_d=q.option_d,
                correct_option=q.correct_option,
                security_status=q.security_status.value,
                has_confirmed_leak=False,
            )
        )
        snapshot_inputs.append(
            SnapshotQuestionInput(
                id=q.id,
                public_id=q.public_id,
                topic_id=q.topic_id,
                topic_name=q.topic.name,
                setter_username=q.setter.username,
                difficulty=diff_str,
                difficulty_value=b_val,
                text=q.text,
                option_a=q.option_a,
                option_b=q.option_b,
                option_c=q.option_c,
                option_d=q.option_d,
                correct_option=q.correct_option,
            )
        )

    snapshot_hash = compute_question_bank_snapshot_hash(snapshot_inputs)
    return eligible, topic_names, snapshot_hash


def execute_batch_job_in_session(
    db: Session,
    *,
    job: Job,
    config: GenerationConfig,
    seed: int,
    actor: User,
) -> PaperBatch:
    """Execute generation, independent validation, encryption, and single-transaction persistence."""
    config_spec = _config_to_spec(config)
    eligible, topic_names, snapshot_hash = _load_eligible_snapshot(db, config_spec)
    canonical_cfg = _canonical_config_json(config_spec)
    idempotency_key = compute_batch_idempotency_key(
        snapshot_hash=snapshot_hash,
        canonical_config_json=canonical_cfg,
        seed=seed,
        algorithm_version=ALGORITHM_VERSION,
    )

    existing_batch = db.scalar(
        select(PaperBatch).where(PaperBatch.idempotency_key == idempotency_key)
    )
    if existing_batch is not None:
        return existing_batch

    # Release read transaction before long-running compute & progress commits
    db.commit()

    def progress_cb(done: int, total: int, msg: str) -> None:
        j = db.get(Job, job.id)
        if j is not None and j.status == JobStatus.RUNNING:
            j.progress_done = done
            j.progress_total = total
            j.stage_message = msg
            db.commit()

    def cancel_check() -> bool:
        return bool(
            db.scalar(select(Job.cancel_requested).where(Job.id == job.id))
        )

    output = generate_batch_papers(
        eligible_questions=eligible,
        config=config_spec,
        topic_names=topic_names,
        seed=seed,
        progress_cb=progress_cb,
        cancel_check=cancel_check,
    )

    # Prepare all manifests, SHA-256 fingerprints, and optional AES-256-GCM payloads in memory
    from app.services.batch_generation_service import is_eligible_question_record

    sorted_eligible = sorted(
        (
            q
            for q in eligible
            if is_eligible_question_record(q, suspected_policy=config_spec.suspected_policy)
            and q.topic_id in config_spec.topic_quotas
        ),
        key=lambda q: (q.public_id, q.id),
    )
    master_cfg = db.scalar(select(MasterKeyConfig).limit(1))
    now = utc_now()

    fairness_payload = {
        "overall_target_met": output.overall_fairness_target_met,
        "explanation": output.fairness_explanation,
        "abilities": [asdict(item) for item in output.fairness_by_ability],
    }
    overlap_payload = asdict(output.overlap_stats)
    dist_payload = {
        "topic_distribution": output.topic_distribution,
        "setter_distribution": output.setter_distribution,
        "difficulty_distribution": output.difficulty_distribution,
    }

    batch = PaperBatch(
        public_id=new_uuid(),
        job_id=job.id,
        config_id=config.id,
        config_snapshot_json=canonical_cfg,
        snapshot_hash=snapshot_hash,
        seed=seed,
        algorithm_version=ALGORITHM_VERSION,
        idempotency_key=idempotency_key,
        num_papers=config_spec.num_papers,
        questions_per_paper=config_spec.questions_per_paper,
        fairness_report_json=canonical_json(fairness_payload),
        overlap_report_json=canonical_json(overlap_payload),
        distribution_summary_json=canonical_json(dist_payload),
        duration_ms=output.duration_ms,
        created_by=actor.id,
        created_at=now,
    )

    prepared_papers: list[tuple[Paper, list[int]]] = []
    for p_idx_zero, q_indices in enumerate(output.paper_question_indices):
        paper_index = p_idx_zero + 1
        paper_public_id = deterministic_paper_public_id(idempotency_key, paper_index)
        ordered_inputs = [
            PaperQuestionContentInput(
                position=pos,
                public_id=sorted_eligible[q_idx].public_id,
                topic_id=sorted_eligible[q_idx].topic_id,
                topic_name=sorted_eligible[q_idx].topic_name,
                setter_username=sorted_eligible[q_idx].setter_username,
                difficulty=sorted_eligible[q_idx].difficulty,
                difficulty_value=sorted_eligible[q_idx].difficulty_value,
                text=sorted_eligible[q_idx].text,
                option_a=sorted_eligible[q_idx].option_a,
                option_b=sorted_eligible[q_idx].option_b,
                option_c=sorted_eligible[q_idx].option_c,
                option_d=sorted_eligible[q_idx].option_d,
                correct_option=sorted_eligible[q_idx].correct_option,
            )
            for pos, q_idx in enumerate(q_indices, start=1)
        ]

        fp = build_split_paper_fingerprints(
            paper_public_id=paper_public_id,
            paper_index=paper_index,
            ordered_questions=ordered_inputs,
            config_public_id=config.public_id,
            seed=seed,
            snapshot_hash=snapshot_hash,
            algorithm_version=ALGORITHM_VERSION,
            generated_at=now,
            job_public_id=job.public_id,
            creator_username=actor.username,
            duration_ms=output.duration_ms,
        )

        is_encrypted = False
        enc_eph = enc_wdek = enc_wnonce = enc_ct = enc_pnonce = None
        if master_cfg is not None:
            sealed = envelope.seal_paper_package(
                master_public_key_b64=master_cfg.public_key_b64,
                paper_payload_json=fp.paper_content_json,
                centre_code=f"BATCH-{paper_public_id[:8]}",
                paper_id=paper_index,
            )
            is_encrypted = True
            enc_eph = sealed.ephemeral_pub_b64
            enc_wdek = sealed.wrapped_dek_b64
            enc_wnonce = sealed.wrap_nonce_b64
            enc_ct = sealed.ciphertext_b64
            enc_pnonce = sealed.payload_nonce_b64

        paper_row = Paper(
            public_id=paper_public_id,
            unique_paper_key=build_unique_paper_key(
                paper_public_id=paper_public_id,
                fingerprint_sha256=fp.manifest_content_hash,
                paper_content_hash=fp.paper_content_hash,
            ),
            paper_index=paper_index,
            created_by=actor.id,
            created_at=now,
            random_seed=seed,
            manifest_json=fp.manifest_content_json,
            fingerprint_sha256=fp.manifest_content_hash,
            manifest_content_json=fp.manifest_content_json,
            manifest_content_hash=fp.manifest_content_hash,
            manifest_metadata_json=fp.manifest_metadata_json,
            paper_content_json=fp.paper_content_json,
            paper_content_hash=fp.paper_content_hash,
            is_encrypted=is_encrypted,
            encrypted_ephemeral_pub_b64=enc_eph,
            encrypted_wrapped_dek_b64=enc_wdek,
            encrypted_wrap_nonce_b64=enc_wnonce,
            encrypted_payload_b64=enc_ct,
            encrypted_payload_nonce_b64=enc_pnonce,
        )
        prepared_papers.append((paper_row, [sorted_eligible[idx].id for idx in q_indices]))

    # Pre-persist check ignores any cache and re-verifies every selected question directly against DB
    from app.services import quarantine_service

    all_selected_qids = [
        qid for _paper_row, qids in prepared_papers for qid in qids
    ]
    quarantine_service.assert_questions_eligible_before_persist(
        db, question_ids=all_selected_qids, actor=actor
    )

    # Persist the entire validated batch in ONE single transaction
    db.add(batch)
    db.flush()

    for paper_row, _qids in prepared_papers:
        paper_row.batch_id = batch.id
        db.add(paper_row)
    db.flush()

    pq_mappings: list[dict[str, int]] = []
    for paper_row, qids in prepared_papers:
        for pos, qid in enumerate(qids, start=1):
            pq_mappings.append(
                {"paper_id": paper_row.id, "question_id": qid, "position": pos}
            )
    if pq_mappings:
        db.execute(insert(PaperQuestion), pq_mappings)

    job.status = JobStatus.SUCCESS
    job.progress_done = config_spec.num_papers
    job.progress_total = config_spec.num_papers
    job.stage_message = "Completed and validated all papers"
    job.completed_at = utc_now()

    record_audit_event(
        db,
        event_type="BATCH_GENERATION_COMPLETED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="PAPER_BATCH",
        target_ref=batch.public_id,
        details={
            "job_public_id": job.public_id,
            "num_papers": batch.num_papers,
            "seed": batch.seed,
            "fairness_target_met": output.overall_fairness_target_met,
            "duration_ms": output.duration_ms,
        },
    )

    db.commit()
    from app.services import violation_detector_service

    for p_row, _qids in prepared_papers:
        violation_detector_service.detect_violations_for_paper_safe(
            p_row.id, "PAPER_GENERATION"
        )
    return batch


def _worker_run_job(job_id: int, config_id: int, seed: int, actor_id: int) -> None:
    session_factory = get_session_factory()
    with session_factory() as db:
        job = db.get(Job, job_id)
        config = db.get(GenerationConfig, config_id)
        actor = db.get(User, actor_id)
        if job is None or config is None or actor is None:
            return

        if job.cancel_requested:
            job.status = JobStatus.CANCELLED
            job.completed_at = utc_now()
            job.stage_message = "Cancelled before start"
            record_audit_event(
                db,
                event_type="BATCH_GENERATION_CANCELLED",
                actor_user_id=actor.id,
                actor_username=actor.username,
                target_type="JOB",
                target_ref=job.public_id,
                details={},
            )
            db.commit()
            return

        job.status = JobStatus.RUNNING
        job.started_at = utc_now()
        job.stage_message = "Running pre-flight feasibility checks"
        record_audit_event(
            db,
            event_type="BATCH_GENERATION_STARTED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="JOB",
            target_ref=job.public_id,
            details={"config_public_id": config.public_id, "seed": seed},
        )
        db.commit()

        try:
            execute_batch_job_in_session(
                db,
                job=job,
                config=config,
                seed=seed,
                actor=actor,
            )
        except BatchCancelledError:
            db.rollback()
            j = db.get(Job, job_id)
            if j is not None:
                j.status = JobStatus.CANCELLED
                j.completed_at = utc_now()
                j.stage_message = "Cancelled by administrator"
                record_audit_event(
                    db,
                    event_type="BATCH_GENERATION_CANCELLED",
                    actor_user_id=actor.id,
                    actor_username=actor.username,
                    target_type="JOB",
                    target_ref=j.public_id,
                    details={},
                )
                db.commit()
        except (
            InfeasibleBatchError,
            BatchValidationError,
            InvalidGenerationConfigError,
            Exception,
        ) as exc:
            db.rollback()
            j = db.get(Job, job_id)
            if j is not None:
                j.status = JobStatus.FAILED
                j.completed_at = utc_now()
                j.stage_message = "Failed"
                j.error_detail = str(exc)
                record_audit_event(
                    db,
                    event_type="BATCH_GENERATION_FAILED",
                    actor_user_id=actor.id,
                    actor_username=actor.username,
                    target_type="JOB",
                    target_ref=j.public_id,
                    details={"reason": str(exc)},
                )
                db.commit()


def enqueue_batch_generation(
    db: Session,
    *,
    config_public_id: str,
    seed: int | None,
    actor: User,
    run_sync: bool = False,
) -> tuple[Job | None, PaperBatch | None, bool]:
    """Request a batch generation job (or return existing identical batch immediately).

    Returns (job, existing_or_completed_batch, reused_existing).
    """
    config = get_generation_config_by_public_id(db, config_public_id)
    effective_seed = seed if seed is not None else secrets.randbelow(2_147_483_647)

    config_spec = _config_to_spec(config)
    _eligible, _tnames, snapshot_hash = _load_eligible_snapshot(db, config_spec)
    canonical_cfg = _canonical_config_json(config_spec)
    idempotency_key = compute_batch_idempotency_key(
        snapshot_hash=snapshot_hash,
        canonical_config_json=canonical_cfg,
        seed=effective_seed,
        algorithm_version=ALGORITHM_VERSION,
    )

    existing_batch = db.scalar(
        select(PaperBatch)
        .options(
            joinedload(PaperBatch.config),
            joinedload(PaperBatch.creator),
        )
        .where(PaperBatch.idempotency_key == idempotency_key)
    )
    if existing_batch is not None:
        return None, existing_batch, True

    with _worker_lock:
        active_job = db.scalar(
            select(Job).where(Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]))
        )
        if active_job is not None:
            raise InvalidStateError(
                "A batch paper generation job is already queued or running"
            )

        job = Job(
            public_id=new_uuid(),
            type="BATCH_PAPER_GENERATION",
            status=JobStatus.QUEUED,
            progress_done=0,
            progress_total=config.num_papers,
            stage_message="Queued for generation",
            created_by=actor.id,
            created_at=utc_now(),
        )
        db.add(job)
        db.flush()

        record_audit_event(
            db,
            event_type="BATCH_GENERATION_REQUESTED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="JOB",
            target_ref=job.public_id,
            details={"config_public_id": config.public_id, "seed": effective_seed},
        )
        db.commit()

    if run_sync:
        job_id = job.id
        config_id = config.id
        actor_id = actor.id
        job_pub = job.public_id
        db.commit()
        _worker_run_job(job_id, config_id, effective_seed, actor_id)
        db.expire_all()
        updated_job = get_job_by_public_id(db, job_pub)
        return updated_job, updated_job.batch, False

    _worker_executor.submit(_worker_run_job, job.id, config.id, effective_seed, actor.id)
    return get_job_by_public_id(db, job.public_id), None, False


def get_job_by_public_id(db: Session, job_public_id: str) -> Job:
    job = db.scalar(
        select(Job)
        .options(joinedload(Job.creator), joinedload(Job.batch))
        .where(Job.public_id == job_public_id)
        .execution_options(populate_existing=True)
    )
    if job is None:
        raise NotFoundError("Job not found")
    return job


def list_jobs(db: Session) -> list[Job]:
    return list(
        db.scalars(
            select(Job)
            .options(joinedload(Job.creator), joinedload(Job.batch))
            .order_by(Job.created_at.desc(), Job.id.desc())
            .execution_options(populate_existing=True)
        )
        .unique()
        .all()
    )


def cancel_job(db: Session, *, job_public_id: str, actor: User) -> Job:
    job = get_job_by_public_id(db, job_public_id)
    if job.status in {JobStatus.SUCCESS, JobStatus.FAILED, JobStatus.CANCELLED}:
        raise InvalidStateError(f"Cannot cancel job in state {job.status.value}")

    job.cancel_requested = True
    if job.status == JobStatus.QUEUED:
        job.status = JobStatus.CANCELLED
        job.completed_at = utc_now()
        job.stage_message = "Cancelled while queued"
        record_audit_event(
            db,
            event_type="BATCH_GENERATION_CANCELLED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="JOB",
            target_ref=job.public_id,
            details={},
        )
    db.commit()
    return get_job_by_public_id(db, job_public_id)


def list_batches(db: Session) -> list[PaperBatch]:
    return list(
        db.scalars(
            select(PaperBatch)
            .options(joinedload(PaperBatch.config), joinedload(PaperBatch.creator))
            .order_by(PaperBatch.created_at.desc(), PaperBatch.id.desc())
        )
        .unique()
        .all()
    )


def get_batch_by_public_id(db: Session, batch_public_id: str) -> PaperBatch:
    batch = db.scalar(
        select(PaperBatch)
        .options(
            joinedload(PaperBatch.config),
            joinedload(PaperBatch.creator),
        )
        .where(PaperBatch.public_id == batch_public_id)
    )
    if batch is None:
        raise NotFoundError("Paper batch not found")
    return batch


def list_batch_papers_with_scores(
    db: Session, *, batch_id: int, difficulty_map: dict[str, float]
) -> list[tuple[Paper, dict[str, float]]]:
    """Load batch paper summaries and expected scores without repeating heavy text/ciphertext blobs."""
    import math

    papers = list(
        db.scalars(
            select(Paper)
            .options(joinedload(Paper.supersedes_paper))
            .where(Paper.batch_id == batch_id)
            .order_by(Paper.paper_index.asc(), Paper.id.asc())
        )
        .unique()
        .all()
    )
    score_map: dict[int, dict[float, float]] = {
        p.id: {-1.0: 0.0, 0.0: 0.0, 1.0: 0.0} for p in papers
    }
    rows = db.execute(
        select(
            PaperQuestion.paper_id,
            Question.difficulty,
            Question.difficulty_value,
        )
        .join(Question, Question.id == PaperQuestion.question_id)
        .join(Paper, Paper.id == PaperQuestion.paper_id)
        .where(Paper.batch_id == batch_id)
    ).all()
    for pid, diff, diff_val in rows:
        b = float(diff_val) if diff_val is not None else float(difficulty_map[diff.value])
        s_dict = score_map.get(pid)
        if s_dict is not None:
            for a in (-1.0, 0.0, 1.0):
                s_dict[a] += 1.0 / (1.0 + math.exp(-(a - b)))

    return [
        (
            p,
            {
                "-1": round(score_map[p.id][-1.0], 4),
                "0": round(score_map[p.id][0.0], 4),
                "+1": round(score_map[p.id][1.0], 4),
            },
        )
        for p in papers
    ]


def list_batch_papers_setter_counts(
    db: Session, *, batch_id: int
) -> dict[int, dict[str, int]]:
    """Return {paper_id: {setter_username: question_count}} in a single SQL query."""
    rows = db.execute(
        select(PaperQuestion.paper_id, User.username, func.count(Question.id))
        .join(Question, Question.id == PaperQuestion.question_id)
        .join(User, User.id == Question.setter_id)
        .join(Paper, Paper.id == PaperQuestion.paper_id)
        .where(Paper.batch_id == batch_id)
        .group_by(PaperQuestion.paper_id, User.username)
    ).all()
    out: dict[int, dict[str, int]] = {}
    for pid, uname, cnt in rows:
        out.setdefault(int(pid), {})[str(uname)] = int(cnt)
    return out


def get_batch_paper_by_public_id(
    db: Session, *, paper_public_id: str, actor: User, record_inspection: bool = True
) -> Paper:
    paper = db.scalar(
        select(Paper)
        .options(
            joinedload(Paper.creator),
            joinedload(Paper.supersedes_paper),
            joinedload(Paper.batch).joinedload(PaperBatch.config),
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
        .where(Paper.public_id == paper_public_id)
    )
    if paper is None:
        raise NotFoundError("Paper not found")
    if record_inspection:
        record_audit_event(
            db,
            event_type="PAPER_INSPECTED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="PAPER",
            target_ref=paper.public_id,
            details={"paper_index": paper.paper_index},
            commit=True,
        )
    return paper
