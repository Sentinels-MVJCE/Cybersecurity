"""Leak-response lock service: emergency lock, package/release revocation, memory wipe, and admin-approved unlock."""

from __future__ import annotations

import json
from datetime import timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.models import (
    AnswerKeyPackage,
    AnswerKeyReleaseStatus,
    AssignmentRelease,
    AuthCodeStatus,
    CandidateVariant,
    CentreAuthCode,
    CentreExamAssignment,
    ExamCandidate,
    ExamPackage,
    ExamSessionStatus,
    LeakInvestigationCase,
    LeakReport,
    LeakReportSource,
    LeakReportStatus,
    PackageStatus,
    Paper,
    PaperBatch,
    PaperQuestion,
    Question,
    QuestionSecurityStatus,
    QuestionStatus,
    ReleaseStatus,
    StepupScopeType,
    User,
    UserRole,
)
from app.models.entities import new_uuid, utc_now
from app.security.audit import record_audit_event
from app.services import answer_key_service, fingerprint_service, package_service, stepup_service
from app.services.exceptions import (
    FieldValidationError,
    ForbiddenError,
    InvalidStateError,
    NotFoundError,
    RateLimitError,
    ServiceError,
)
from app.services.readiness_service import invalidate_readiness_checks
from app.services.release_memory import released_paper_store, share_vault


def build_decoy_share_payload(question_public_id: str) -> dict[str, str]:
    """Build external share payload strictly excluding question text, options, and answers."""
    return {
        "title": "SentinelExam Reference Check",
        "text": f"Reference verification notice for item {question_public_id}.",
        "reference_id": question_public_id,
        "url": f"https://sentinelexam.local/ref/{question_public_id}",
    }


def _load_report(db: Session, report_id: int) -> LeakReport:
    return db.scalar(
        select(LeakReport)
        .options(
            joinedload(LeakReport.question),
            joinedload(LeakReport.paper),
            joinedload(LeakReport.exam_session),
            joinedload(LeakReport.replacement_question),
            joinedload(LeakReport.resolver),
        )
        .where(LeakReport.id == report_id)
    )  # type: ignore[return-value]


def _resolve_target_papers(
    db: Session,
    *,
    question: Question,
    paper_public_id: str | None,
) -> list[Paper]:
    if paper_public_id is not None:
        paper = db.scalar(
            select(Paper)
            .options(joinedload(Paper.batch).joinedload(PaperBatch.config))
            .where(Paper.public_id == paper_public_id)
        )
        if paper is None:
            raise NotFoundError("Target paper not found")
        in_paper = db.scalar(
            select(PaperQuestion.paper_id).where(
                PaperQuestion.paper_id == paper.id,
                PaperQuestion.question_id == question.id,
            )
        )
        if in_paper is None:
            raise FieldValidationError(
                "question_public_id",
                "Specified question does not belong to the specified paper",
            )
        return [paper]

    return list(
        db.scalars(
            select(Paper)
            .join(PaperQuestion, PaperQuestion.paper_id == Paper.id)
            .where(PaperQuestion.question_id == question.id)
            .order_by(Paper.id.asc())
        )
        .unique()
        .all()
    )


def report_leak_and_lock(
    db: Session,
    *,
    question_public_id: str,
    paper_public_id: str | None,
    source: LeakReportSource,
    client_request_id: str,
    reason: str | None,
    reporter_user: User | None = None,
    reporter_candidate: ExamCandidate | None = None,
) -> tuple[LeakReport, bool, dict[str, int]]:
    """Atomically execute leak-response lock, memory wipe, package revocation, and audit logging."""
    settings = get_settings()
    if reporter_user is None and reporter_candidate is None:
        raise ForbiddenError("Authenticated reporter required")

    question = db.scalar(
        select(Question).where(Question.public_id == question_public_id.strip())
    )
    if question is None:
        raise NotFoundError("Question not found")

    if reporter_candidate is not None:
        if not settings.candidate_share_enabled:
            raise ForbiddenError("Candidate share reporting is disabled by configuration")
        source = LeakReportSource.CANDIDATE_CLICK
        var = db.scalar(
            select(CandidateVariant).where(
                CandidateVariant.candidate_id == reporter_candidate.id
            )
        )
        if var is None:
            raise ForbiddenError("Candidate has no assigned variant")
        allowed_refs = set(json.loads(var.question_order_json))
        if question.public_id not in allowed_refs:
            raise ForbiddenError("Candidate is not authorized to report that question")
        assigned_paper = reporter_candidate.assignment.paper
        if paper_public_id is not None and paper_public_id != assigned_paper.public_id:
            raise ForbiddenError("Candidate is not authorized to report another paper")
        paper_public_id = assigned_paper.public_id
        reporter_key = f"cand:{reporter_candidate.id}"
        reporter_username = reporter_candidate.roll_number
        actor_uid: int | None = None
        clean_reason = reason or "Candidate-triggered share action (needs investigation)"
    else:
        assert reporter_user is not None
        if reporter_user.role == UserRole.SETTER:
            if source != LeakReportSource.SHARE_CLICK:
                raise ForbiddenError("Setters may only submit SHARE_CLICK reports")
            if question.setter_id != reporter_user.id:
                raise ForbiddenError("You are not authorized to report another setter's question")
            clean_reason = reason or "Setter share trigger locked question and affected paper"
        elif reporter_user.role == UserRole.ADMIN:
            if source == LeakReportSource.CANDIDATE_CLICK:
                raise ForbiddenError("Admins cannot forge CANDIDATE_CLICK source")
            if source == LeakReportSource.ADMIN_MANUAL:
                if not reason or len(reason.strip()) < 5:
                    raise FieldValidationError(
                        "reason",
                        "Manual admin lock requires a written reason of at least 5 characters",
                    )
                clean_reason = reason.strip()
            else:
                clean_reason = reason or "Admin share trigger locked question and affected paper"
        else:
            raise ForbiddenError("Insufficient permissions to report leak")

        reporter_key = f"user:{reporter_user.id}"
        reporter_username = reporter_user.username
        actor_uid = reporter_user.id

    target_papers = _resolve_target_papers(
        db, question=question, paper_public_id=paper_public_id
    )
    paper_ref_key = (
        target_papers[0].public_id
        if paper_public_id is not None and target_papers
        else (target_papers[0].public_id if len(target_papers) == 1 else "MULTI_OR_NONE")
    )

    # 1. Idempotency check BEFORE rate-limiting
    existing = db.scalar(
        select(LeakReport).where(
            LeakReport.reporter_key == reporter_key,
            LeakReport.question_id == question.id,
            LeakReport.paper_ref_key == paper_ref_key,
            LeakReport.client_request_id == client_request_id.strip(),
        )
    )
    if existing is not None:
        return (
            _load_report(db, existing.id),
            True,
            {
                "locked_papers_count": len(target_papers),
                "revoked_packages_count": 0,
                "invalidated_releases_count": 0,
            },
        )

    # 2. Rate limiting per authenticated reporter
    now = utc_now()
    window_start = now - timedelta(seconds=settings.leak_report_window_seconds)
    recent_count = int(
        db.scalar(
            select(func.count())
            .select_from(LeakReport)
            .where(
                LeakReport.reporter_key == reporter_key,
                LeakReport.created_at >= window_start,
            )
        )
        or 0
    )
    if recent_count >= settings.leak_report_max_per_window:
        raise RateLimitError(
            "Leak report rate limit exceeded; retry after cooldown",
            retry_after_seconds=settings.leak_report_window_seconds,
        )

    # 3. Execute lock + wipe + revoke + setter-scoped expansion + audit inside ONE transaction
    from app.services import quarantine_service

    target_setter_id = question.author_user_id or question.setter_id
    target_setter = db.get(User, target_setter_id)
    target_setter_username = target_setter.username if target_setter else "unknown"
    effective_scope, _, _ = stepup_service.get_effective_leak_setter_scope(db)

    question.status = QuestionStatus.LEAKED
    question.updated_at = now
    if getattr(question, "security_status", None) == QuestionSecurityStatus.ACTIVE:
        quarantine_service.transition_question_security_status(
            db,
            question=question,
            target_status=QuestionSecurityStatus.SUSPECTED,
            actor=reporter_user,
            reason=(
                f"Setter-scoped security precaution ({effective_scope}; needs investigation; "
                f"not proof of guilt) ({source.value}): {clean_reason}"
            ),
            paper_id=target_papers[0].id if target_papers else None,
            allow_system_suspected=True,
        )

    setter_locked_questions: dict[int, Question] = {question.id: question}
    papers_by_id: dict[int, Paper] = {p.id: p for p in target_papers}

    if effective_scope in {"SETTER_IN_AFFECTED_PAPERS", "SETTER_ALL_QUESTIONS"}:
        if effective_scope == "SETTER_IN_AFFECTED_PAPERS":
            if papers_by_id:
                scope_questions = list(
                    db.scalars(
                        select(Question)
                        .join(PaperQuestion, PaperQuestion.question_id == Question.id)
                        .where(
                            PaperQuestion.paper_id.in_(list(papers_by_id.keys())),
                            or_(
                                Question.setter_id == target_setter_id,
                                Question.author_user_id == target_setter_id,
                            ),
                        )
                        .order_by(Question.id.asc())
                    )
                    .unique()
                    .all()
                )
            else:
                scope_questions = []
        else:
            scope_questions = list(
                db.scalars(
                    select(Question)
                    .where(
                        or_(
                            Question.setter_id == target_setter_id,
                            Question.author_user_id == target_setter_id,
                        ),
                        Question.status != QuestionStatus.REJECTED,
                    )
                    .order_by(Question.id.asc())
                )
                .unique()
                .all()
            )

        for sq in scope_questions:
            setter_locked_questions[sq.id] = sq
            if sq.id != question.id and sq.status != QuestionStatus.LEAKED:
                sq.status = QuestionStatus.LOCKED
                sq.updated_at = now
            if getattr(sq, "security_status", None) == QuestionSecurityStatus.ACTIVE:
                quarantine_service.transition_question_security_status(
                    db,
                    question=sq,
                    target_status=QuestionSecurityStatus.SUSPECTED,
                    actor=reporter_user,
                    reason=(
                        f"Setter-scoped security precaution for {target_setter_username} "
                        f"({effective_scope}; needs investigation; not proof of guilt): {clean_reason}"
                    ),
                    paper_id=target_papers[0].id if target_papers else None,
                    allow_system_suspected=True,
                )

        # Expand locks ONLY to other non-superseded papers containing the locked setter questions
        extra_papers = list(
            db.scalars(
                select(Paper)
                .join(PaperQuestion, PaperQuestion.paper_id == Paper.id)
                .where(
                    PaperQuestion.question_id.in_(list(setter_locked_questions.keys())),
                    Paper.recovery_status != "SUPERSEDED",
                )
                .order_by(Paper.id.asc())
            )
            .unique()
            .all()
        )
        for ep in extra_papers:
            papers_by_id[ep.id] = ep

    ordered_target_papers = sorted(papers_by_id.values(), key=lambda p: p.id)

    locked_papers: list[str] = []
    locked_paper_ids: list[int] = []
    revoked_pkg_pubs: list[str] = []
    invalidated_releases = 0
    revoked_auth_codes = 0
    primary_session_id: int | None = None

    for paper in ordered_target_papers:
        paper.leak_status = "LEAK_LOCKED"
        paper.leak_locked_at = now
        paper.leak_lock_reason = clean_reason
        paper.is_paper_leaked = True
        paper.paper_leaked_at = paper.paper_leaked_at or now
        paper.paper_leaked_by_username = paper.paper_leaked_by_username or reporter_username
        paper.paper_leak_reason = paper.paper_leak_reason or clean_reason
        paper.leaked_question_public_id = paper.leaked_question_public_id or question.public_id
        paper.leaked_setter_username = paper.leaked_setter_username or target_setter_username
        paper.leak_source = paper.leak_source or source.value
        locked_papers.append(paper.public_id)
        locked_paper_ids.append(paper.id)

        # Lock ALL other questions in that paper (keep LEAKED question LEAKED)
        pq_questions = list(
            db.scalars(
                select(Question)
                .join(PaperQuestion, PaperQuestion.question_id == Question.id)
                .where(PaperQuestion.paper_id == paper.id)
            ).all()
        )
        locked_q_count = 0
        for pq_q in pq_questions:
            if pq_q.id != question.id and pq_q.status != QuestionStatus.LEAKED:
                pq_q.status = QuestionStatus.LOCKED
                pq_q.updated_at = now
                locked_q_count += 1

        assignments = list(
            db.scalars(
                select(CentreExamAssignment)
                .options(joinedload(CentreExamAssignment.exam_session))
                .where(CentreExamAssignment.paper_id == paper.id)
            )
            .unique()
            .all()
        )
        for assignment in assignments:
            if primary_session_id is None:
                primary_session_id = assignment.exam_session_id
            assignment.exam_session.status = ExamSessionStatus.LEAK_LOCKED
            assignment.exam_session.leak_locked_at = now
            assignment.exam_session.leak_lock_reason = clean_reason

            # Revoke unreleased/active centre packages via Phase 3A REVOKED semantics
            pkgs = list(
                db.scalars(
                    select(ExamPackage).where(
                        ExamPackage.assignment_id == assignment.id,
                        ExamPackage.status.notin_(
                            (PackageStatus.REVOKED, PackageStatus.SUPERSEDED)
                        ),
                    )
                ).all()
            )
            for pkg in pkgs:
                pkg.status = PackageStatus.REVOKED
                pkg.is_current = False
                pkg.revoke_reason = f"Leak-response lock: {clean_reason}"
                pkg.revoked_by = actor_uid
                pkg.revoked_at = now
                pkg.updated_at = now
                invalidate_readiness_checks(
                    db,
                    assignment_id=pkg.assignment_id,
                    package_id=pkg.id,
                    reason=f"Package revoked by leak-response lock ({paper.public_id})",
                )
                revoked_pkg_pubs.append(pkg.public_id)

            # Wipe in-memory handles + invalidate releases & active auth codes
            releases = list(
                db.scalars(
                    select(AssignmentRelease).where(
                        AssignmentRelease.assignment_id == assignment.id,
                        AssignmentRelease.status != ReleaseStatus.REVOKED,
                    )
                ).all()
            )
            for rel in releases:
                share_vault.wipe_session(rel.public_id)
                released_paper_store.wipe_release(rel.public_id)
                rel.status = ReleaseStatus.REVOKED
                rel.revoked_by = actor_uid
                rel.revoked_at = now
                rel.revoke_reason = f"Leak-response lock: {clean_reason}"
                rel.expires_at = None
                rel.updated_at = now
                invalidated_releases += 1

            active_codes = list(
                db.scalars(
                    select(CentreAuthCode).where(
                        CentreAuthCode.assignment_id == assignment.id,
                        CentreAuthCode.status == AuthCodeStatus.ACTIVE,
                    )
                ).all()
            )
            for code in active_codes:
                code.status = AuthCodeStatus.REVOKED
                code.revoked_by = actor_uid
                code.revoked_at = now
                code.revoke_reason = f"Leak-response lock: {clean_reason}"
                revoked_auth_codes += 1

        record_audit_event(
            db,
            event_type="PAPER_LOCKED",
            actor_user_id=actor_uid,
            actor_username=reporter_username,
            target_type="PAPER",
            target_ref=paper.public_id,
            details={
                "source": source.value,
                "question_public_id": question.public_id,
                "paper_public_id": paper.public_id,
                "unique_paper_key": paper.unique_paper_key,
                "paper_leaked": True,
                "locked_other_questions": locked_q_count,
                "reason": clean_reason,
                "investigation_flag": "NEEDS_INVESTIGATION",
            },
        )

    setter_q_refs = [
        setter_locked_questions[qid].public_id
        for qid in sorted(setter_locked_questions.keys())
    ]
    inv_flag = (
        "NEEDS_INVESTIGATION"
        if source == LeakReportSource.CANDIDATE_CLICK
        else "STANDARD"
    )
    report = LeakReport(
        public_id=new_uuid(),
        reporter_key=reporter_key,
        reporter_user_id=reporter_user.id if reporter_user else None,
        reporter_candidate_id=reporter_candidate.id if reporter_candidate else None,
        reporter_username=reporter_username,
        source=source,
        question_id=question.id,
        paper_id=ordered_target_papers[0].id if ordered_target_papers else None,
        paper_ref_key=paper_ref_key,
        session_id=primary_session_id,
        client_request_id=client_request_id.strip(),
        reason=clean_reason,
        investigation_flag=inv_flag,
        leak_setter_scope=effective_scope,
        affected_setter_username=target_setter_username,
        locked_setter_questions_count=len(setter_q_refs),
        locked_paper_public_ids_json=json.dumps(locked_papers),
        status=LeakReportStatus.ACTIVE_LOCK,
        created_at=now,
    )
    db.add(report)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        replay = db.scalar(
            select(LeakReport).where(
                LeakReport.reporter_key == reporter_key,
                LeakReport.question_id == question.id,
                LeakReport.paper_ref_key == paper_ref_key,
                LeakReport.client_request_id == client_request_id.strip(),
            )
        )
        assert replay is not None
        return (
            _load_report(db, replay.id),
            True,
            {
                "locked_papers_count": len(ordered_target_papers),
                "revoked_packages_count": 0,
                "invalidated_releases_count": 0,
            },
        )

    record_audit_event(
        db,
        event_type="SETTER_QUESTIONS_LOCKED",
        actor_user_id=actor_uid,
        actor_username=reporter_username,
        target_type="USER",
        target_ref=target_setter_username,
        details={
            "setter_id": target_setter_id,
            "setter_username": target_setter_username,
            "scope": effective_scope,
            "question_refs": setter_q_refs,
            "count": len(setter_q_refs),
            "paper_ids": locked_paper_ids,
            "paper_public_ids": locked_papers,
            "trigger_question_public_id": question.public_id,
            "investigation_flag": "NEEDS_INVESTIGATION",
        },
    )

    record_audit_event(
        db,
        event_type="LEAK_REPORTED",
        actor_user_id=actor_uid,
        actor_username=reporter_username,
        target_type="LEAK_REPORT",
        target_ref=report.public_id,
        details={
            "reporter": reporter_username,
            "source": source.value,
            "scope": effective_scope,
            "setter_username": target_setter_username,
            "investigation_flag": inv_flag,
            "setter_precaution_status": "NEEDS_INVESTIGATION",
            "question_public_id": question.public_id,
            "paper_public_ids": locked_papers,
        },
    )

    if revoked_pkg_pubs or invalidated_releases or revoked_auth_codes:
        record_audit_event(
            db,
            event_type="PACKAGES_REVOKED",
            actor_user_id=actor_uid,
            actor_username=reporter_username,
            target_type="LEAK_REPORT",
            target_ref=report.public_id,
            details={
                "source": source.value,
                "question_public_id": question.public_id,
                "paper_public_ids": locked_papers,
                "revoked_package_public_ids": revoked_pkg_pubs,
                "invalidated_releases_count": invalidated_releases,
                "revoked_auth_codes_count": revoked_auth_codes,
            },
        )

    db.commit()
    try:
        from app.services import investigation_service

        investigation_service.create_case_for_leak_report_safe(report.id)
    except Exception:
        # Post-lock investigation hook must never block or roll back the lock.
        pass
    return (
        _load_report(db, report.id),
        False,
        {
            "locked_papers_count": len(locked_papers),
            "revoked_packages_count": len(revoked_pkg_pubs),
            "invalidated_releases_count": invalidated_releases,
        },
    )


def list_leak_reports(
    db: Session,
    *,
    status_filter: LeakReportStatus | None = None,
    resolved_only: bool = False,
) -> list[LeakReport]:
    stmt = (
        select(LeakReport)
        .options(
            joinedload(LeakReport.question),
            joinedload(LeakReport.paper),
            joinedload(LeakReport.exam_session),
            joinedload(LeakReport.replacement_question),
            joinedload(LeakReport.resolver),
        )
        .order_by(LeakReport.created_at.desc(), LeakReport.id.desc())
    )
    if status_filter is not None:
        stmt = stmt.where(LeakReport.status == status_filter)
    elif resolved_only:
        stmt = stmt.where(LeakReport.status != LeakReportStatus.ACTIVE_LOCK)
    return list(db.scalars(stmt).all())


def _regenerate_paper_swapping_question(
    db: Session,
    *,
    old_paper: Paper,
    leaked_question_id: int,
    replacement: Question,
    actor: User,
) -> Paper:
    """Create a validated replacement Paper swapping leaked_question_id -> replacement.id."""
    pqs = list(
        db.scalars(
            select(PaperQuestion)
            .options(
                joinedload(PaperQuestion.question).joinedload(Question.topic),
                joinedload(PaperQuestion.question).joinedload(Question.setter),
            )
            .where(PaperQuestion.paper_id == old_paper.id)
            .order_by(PaperQuestion.position.asc())
        ).all()
    )
    ordered_questions: list[Question] = []
    for pq in pqs:
        q_item = replacement if pq.question_id == leaked_question_id else pq.question
        if q_item.status in {QuestionStatus.LEAKED, QuestionStatus.LOCKED}:
            raise InvalidStateError(
                f"Cannot regenerate paper while question {q_item.public_id} is {q_item.status.value}"
            )
        ordered_questions.append(q_item)

    now = utc_now()
    new_paper_pub = new_uuid()
    new_ver = int(getattr(old_paper, "version_number", 1) or 1) + 1
    new_paper = Paper(
        public_id=new_paper_pub,
        batch_id=old_paper.batch_id,
        paper_index=old_paper.paper_index,
        created_by=actor.id,
        created_at=now,
        random_seed=old_paper.random_seed,
        manifest_json="{}",
        fingerprint_sha256="0" * 64,
        leak_status="NONE",
        version_number=new_ver,
        supersedes_paper_id=old_paper.id,
        recovery_status="RECOVERED",
    )
    if old_paper.batch_id is not None:
        batch = db.scalar(
            select(PaperBatch)
            .options(joinedload(PaperBatch.config), joinedload(PaperBatch.job))
            .where(PaperBatch.id == old_paper.batch_id)
        )
        if batch is not None:
            max_idx = int(
                db.scalar(
                    select(func.max(Paper.paper_index)).where(Paper.batch_id == batch.id)
                )
                or 0
            )
            new_idx = max_idx + 1
            new_paper.paper_index = new_idx
            split_inputs = [
                fingerprint_service.PaperQuestionContentInput(
                    position=pos,
                    public_id=q.public_id,
                    topic_id=q.topic_id,
                    topic_name=q.topic.name,
                    setter_username=q.setter.username,
                    difficulty=q.difficulty.value,
                    difficulty_value=float(
                        q.difficulty_value if q.difficulty_value is not None else 0.0
                    ),
                    text=q.text,
                    option_a=q.option_a,
                    option_b=q.option_b,
                    option_c=q.option_c,
                    option_d=q.option_d,
                    correct_option=q.correct_option,
                )
                for pos, q in enumerate(ordered_questions, start=1)
            ]
            split_fp = fingerprint_service.build_split_paper_fingerprints(
                paper_public_id=new_paper_pub,
                paper_index=new_idx,
                ordered_questions=split_inputs,
                config_public_id=batch.config.public_id,
                seed=old_paper.random_seed,
                snapshot_hash=batch.snapshot_hash,
                algorithm_version=batch.algorithm_version,
                generated_at=now,
                job_public_id=batch.job.public_id,
                creator_username=actor.username,
                duration_ms=0,
            )
            new_paper.manifest_content_json = split_fp.manifest_content_json
            new_paper.manifest_content_hash = split_fp.manifest_content_hash
            new_paper.manifest_metadata_json = split_fp.manifest_metadata_json
            new_paper.paper_content_json = split_fp.paper_content_json
            new_paper.paper_content_hash = split_fp.paper_content_hash

    db.add(new_paper)
    db.flush()

    fp = fingerprint_service.create_paper_fingerprint(
        paper_id=new_paper.id,
        generated_at=now,
        question_ids=[q.id for q in ordered_questions],
    )
    new_paper.manifest_json = fp.manifest_json
    new_paper.fingerprint_sha256 = fp.fingerprint_sha256
    new_paper.unique_paper_key = fingerprint_service.build_unique_paper_key(
        paper_public_id=new_paper_pub,
        fingerprint_sha256=fp.fingerprint_sha256,
        paper_content_hash=new_paper.paper_content_hash,
    )

    for pos, q in enumerate(ordered_questions, start=1):
        db.add(PaperQuestion(paper_id=new_paper.id, question_id=q.id, position=pos))
    db.flush()
    return new_paper


def unlock_with_replacement(
    db: Session,
    *,
    report_public_id: str,
    replacement_question_public_id: str,
    reason: str,
    actor: User,
) -> dict[str, object]:
    """Approve replacement question, restore non-leaked questions, regenerate/repackage, keep leaked blocked."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can approve leak-lock unlock")

    report = db.scalar(
        select(LeakReport)
        .options(joinedload(LeakReport.question), joinedload(LeakReport.paper))
        .where(LeakReport.public_id == report_public_id)
    )
    if report is None:
        raise NotFoundError("Leak report not found")
    if report.status != LeakReportStatus.ACTIVE_LOCK:
        raise InvalidStateError("Leak report lock is already resolved")

    replacement = db.scalar(
        select(Question)
        .options(joinedload(Question.topic), joinedload(Question.setter))
        .where(Question.public_id == replacement_question_public_id.strip())
    )
    if replacement is None:
        raise NotFoundError("Replacement question not found")
    if replacement.id == report.question_id:
        raise FieldValidationError(
            "replacement_question_public_id",
            "Replacement question must be a distinct new record",
        )
    if replacement.replaces_question_id != report.question_id:
        raise FieldValidationError(
            "replacement_question_public_id",
            "Replacement question must set replaces_question_id referencing the leaked question",
        )
    if replacement.status != QuestionStatus.APPROVED:
        raise InvalidStateError(
            f"Replacement question must be APPROVED before unlock (current status: {replacement.status.value})"
        )

    from app.services import quarantine_service

    ok_elig, why_inelig = quarantine_service.is_question_eligible_for_generation(
        db, replacement
    )
    if not ok_elig:
        raise InvalidStateError(f"Replacement question is not eligible: {why_inelig}")

    if report.question.security_status in {
        QuestionSecurityStatus.ACTIVE,
        QuestionSecurityStatus.SUSPECTED,
        QuestionSecurityStatus.QUARANTINED,
    }:
        if report.question.security_status == QuestionSecurityStatus.ACTIVE:
            quarantine_service.transition_question_security_status(
                db,
                question=report.question,
                target_status=QuestionSecurityStatus.SUSPECTED,
                actor=actor,
                reason=f"Leak-lock replacement unlock ({replacement.public_id}): {reason.strip()}",
            )
        if report.question.security_status == QuestionSecurityStatus.SUSPECTED:
            quarantine_service.transition_question_security_status(
                db,
                question=report.question,
                target_status=QuestionSecurityStatus.QUARANTINED,
                actor=actor,
                reason=f"Leak-lock replacement unlock ({replacement.public_id}): {reason.strip()}",
            )
        if report.question.security_status == QuestionSecurityStatus.QUARANTINED:
            quarantine_service.transition_question_security_status(
                db,
                question=report.question,
                target_status=QuestionSecurityStatus.PERMANENTLY_BLOCKED,
                actor=actor,
                reason=f"Leak-lock replacement unlock ({replacement.public_id}): {reason.strip()}",
            )

    now = utc_now()

    # Resolve target locked papers for this report
    target_papers = (
        [report.paper]
        if report.paper is not None
        else _resolve_target_papers(db, question=report.question, paper_public_id=None)
    )

    # Restore non-leaked LOCKED questions in affected papers back to APPROVED (keep leaked permanently LEAKED!)
    for paper in target_papers:
        locked_others = list(
            db.scalars(
                select(Question)
                .join(PaperQuestion, PaperQuestion.question_id == Question.id)
                .where(
                    PaperQuestion.paper_id == paper.id,
                    Question.id != report.question_id,
                    Question.status == QuestionStatus.LOCKED,
                )
            ).all()
        )
        for q_other in locked_others:
            q_other.status = QuestionStatus.APPROVED
            q_other.updated_at = now

    regenerated_paper_pubs: list[str] = []
    affected_assignments_info: list[tuple[str, str, bool]] = []

    for old_paper in target_papers:
        new_paper = _regenerate_paper_swapping_question(
            db,
            old_paper=old_paper,
            leaked_question_id=report.question_id,
            replacement=replacement,
            actor=actor,
        )
        old_paper.leak_status = "REPLACED_UNLOCKED"
        old_paper.recovery_status = "SUPERSEDED"
        regenerated_paper_pubs.append(new_paper.public_id)

        assignments = list(
            db.scalars(
                select(CentreExamAssignment)
                .options(
                    joinedload(CentreExamAssignment.exam_session),
                    joinedload(CentreExamAssignment.centre),
                )
                .where(CentreExamAssignment.paper_id == old_paper.id)
            )
            .unique()
            .all()
        )
        for assignment in assignments:
            assignment.paper_id = new_paper.id
            assignment.paper_content_hash_snapshot = (
                new_paper.paper_content_hash or new_paper.fingerprint_sha256
            )
            assignment.manifest_hash_snapshot = (
                new_paper.manifest_content_hash or new_paper.fingerprint_sha256
            )
            assignment.exam_session.status = ExamSessionStatus.ACTIVE
            assignment.exam_session.leak_locked_at = None
            assignment.exam_session.leak_lock_reason = None

            # Update existing CandidateVariant references so resumed candidates receive the replacement question
            old_q_pub = report.question.public_id
            variants = list(
                db.scalars(
                    select(CandidateVariant)
                    .join(ExamCandidate, CandidateVariant.candidate_id == ExamCandidate.id)
                    .where(ExamCandidate.assignment_id == assignment.id)
                ).all()
            )
            for var in variants:
                q_order: list[str] = json.loads(var.question_order_json)
                if old_q_pub in q_order:
                    var.question_order_json = json.dumps(
                        [replacement.public_id if ref == old_q_pub else ref for ref in q_order]
                    )
                opt_orders: dict[str, list[str]] = json.loads(var.option_orders_json)
                if old_q_pub in opt_orders:
                    opt_orders[replacement.public_id] = opt_orders.pop(old_q_pub)
                    var.option_orders_json = json.dumps(opt_orders)

            had_ak = (
                db.scalar(
                    select(AnswerKeyPackage).where(
                        AnswerKeyPackage.assignment_id == assignment.id
                    )
                )
                is not None
            )
            if had_ak:
                db.query(AnswerKeyPackage).filter(
                    AnswerKeyPackage.assignment_id == assignment.id,
                    AnswerKeyPackage.status != AnswerKeyReleaseStatus.DECRYPTED,
                ).delete()
            affected_assignments_info.append(
                (assignment.public_id, assignment.centre.public_id, had_ak)
            )

    report.status = LeakReportStatus.RESOLVED_REPLACED
    report.replacement_question_id = replacement.id
    report.resolved_by = actor.id
    report.resolution_reason = reason.strip()
    report.resolved_at = now

    record_audit_event(
        db,
        event_type="LEAK_UNLOCK_APPROVED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="LEAK_REPORT",
        target_ref=report.public_id,
        details={
            "leaked_question_public_id": report.question.public_id,
            "replacement_question_public_id": replacement.public_id,
            "regenerated_paper_public_ids": regenerated_paper_pubs,
            "reason": reason.strip(),
        },
    )
    db.commit()
    from app.services import violation_detector_service

    for rp_pub in regenerated_paper_pubs:
        rp_id = db.scalar(select(Paper.id).where(Paper.public_id == rp_pub))
        if rp_id is not None:
            violation_detector_service.detect_violations_for_paper_safe(
                int(rp_id), "PAPER_REGENERATION"
            )

    # Repackage affected assignments cleanly into v(N+1) SEP3B packages; Phase 3C release stays REVOKED until re-released
    repackaged_pubs: list[str] = []
    for a_pub, c_pub, had_ak in affected_assignments_info:
        pkg, _ = package_service.generate_package_for_assignment(
            db,
            assignment_public_id=a_pub,
            centre_public_id=c_pub,
            actor=actor,
            force_regenerate=True,
            regenerate_reason=f"Leak replacement approved: {reason.strip()}",
        )
        repackaged_pubs.append(pkg.public_id)
        if had_ak:
            answer_key_service.provision_sealed_answer_key(
                db, assignment_public_id=a_pub, actor=actor
            )

    return {
        "report_public_id": report.public_id,
        "status": report.status,
        "regenerated_paper_public_ids": regenerated_paper_pubs,
        "repackaged_package_public_ids": repackaged_pubs,
        "requires_fresh_phase3c_release": True,
        "resolution_reason": report.resolution_reason or "",
    }


def unlock_false_alarm(
    db: Session,
    *,
    report_public_id: str,
    reason: str,
    actor: User,
) -> dict[str, object]:
    """Admin-only false-alarm unlock with mandatory written reason requiring fresh repackage & Phase 3C release."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can resolve false-alarm locks")

    report = db.scalar(
        select(LeakReport)
        .options(joinedload(LeakReport.question), joinedload(LeakReport.paper))
        .where(LeakReport.public_id == report_public_id)
    )
    if report is None:
        raise NotFoundError("Leak report not found")
    if report.status != LeakReportStatus.ACTIVE_LOCK:
        raise InvalidStateError("Leak report lock is already resolved")

    now = utc_now()
    # Restore question if no other ACTIVE_LOCK report targets it
    other_active = db.scalar(
        select(LeakReport.id).where(
            LeakReport.question_id == report.question_id,
            LeakReport.id != report.id,
            LeakReport.status == LeakReportStatus.ACTIVE_LOCK,
        )
    )
    if other_active is None:
        report.question.status = QuestionStatus.APPROVED
        report.question.updated_at = now
        if report.question.security_status == QuestionSecurityStatus.SUSPECTED:
            from app.services import quarantine_service

            quarantine_service.transition_question_security_status(
                db,
                question=report.question,
                target_status=QuestionSecurityStatus.ACTIVE,
                actor=actor,
                reason=f"False-alarm leak unlock: {reason.strip()}",
                clear_false_alarm_metadata=True,
            )

    if report.locked_paper_public_ids_json:
        try:
            pub_list = json.loads(report.locked_paper_public_ids_json)
        except Exception:
            pub_list = []
        if pub_list:
            target_papers = list(
                db.scalars(
                    select(Paper).where(Paper.public_id.in_(pub_list)).order_by(Paper.id.asc())
                ).all()
            )
        else:
            target_papers = (
                [report.paper]
                if report.paper is not None
                else _resolve_target_papers(db, question=report.question, paper_public_id=None)
            )
    else:
        target_papers = (
            [report.paper]
            if report.paper is not None
            else _resolve_target_papers(db, question=report.question, paper_public_id=None)
        )

    from app.services import quarantine_service

    affected_assignments_info: list[tuple[str, str]] = []
    paper_pubs: list[str] = []
    for paper in target_papers:
        paper.leak_status = "NONE"
        paper.leak_locked_at = None
        paper.leak_lock_reason = None
        paper.is_paper_leaked = False
        paper.paper_leaked_at = None
        paper.paper_leaked_by_username = None
        paper.paper_leak_reason = None
        paper.leaked_question_public_id = None
        paper.leaked_setter_username = None
        paper.leak_source = None
        paper_pubs.append(paper.public_id)

        locked_others = list(
            db.scalars(
                select(Question)
                .join(PaperQuestion, PaperQuestion.question_id == Question.id)
                .where(
                    PaperQuestion.paper_id == paper.id,
                    Question.status == QuestionStatus.LOCKED,
                )
            ).all()
        )
        for q_other in locked_others:
            q_other.status = QuestionStatus.APPROVED
            q_other.updated_at = now
            if q_other.security_status == QuestionSecurityStatus.SUSPECTED:
                other_q_active = db.scalar(
                    select(LeakReport.id).where(
                        LeakReport.question_id == q_other.id,
                        LeakReport.id != report.id,
                        LeakReport.status == LeakReportStatus.ACTIVE_LOCK,
                    )
                )
                if other_q_active is None:
                    quarantine_service.transition_question_security_status(
                        db,
                        question=q_other,
                        target_status=QuestionSecurityStatus.ACTIVE,
                        actor=actor,
                        reason=f"False-alarm leak unlock: {reason.strip()}",
                        clear_false_alarm_metadata=True,
                    )

        assignments = list(
            db.scalars(
                select(CentreExamAssignment)
                .options(
                    joinedload(CentreExamAssignment.exam_session),
                    joinedload(CentreExamAssignment.centre),
                )
                .where(CentreExamAssignment.paper_id == paper.id)
            )
            .unique()
            .all()
        )
        for assignment in assignments:
            assignment.exam_session.status = ExamSessionStatus.ACTIVE
            assignment.exam_session.leak_locked_at = None
            assignment.exam_session.leak_lock_reason = None
            affected_assignments_info.append(
                (assignment.public_id, assignment.centre.public_id)
            )

    report.status = LeakReportStatus.RESOLVED_FALSE_ALARM
    report.resolved_by = actor.id
    report.resolution_reason = reason.strip()
    report.resolved_at = now

    record_audit_event(
        db,
        event_type="LEAK_UNLOCK_FALSE_ALARM",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="LEAK_REPORT",
        target_ref=report.public_id,
        details={
            "question_public_id": report.question.public_id,
            "paper_public_ids": paper_pubs,
            "reason": reason.strip(),
        },
    )
    db.commit()

    repackaged_pubs: list[str] = []
    for a_pub, c_pub in affected_assignments_info:
        pkg, _ = package_service.generate_package_for_assignment(
            db,
            assignment_public_id=a_pub,
            centre_public_id=c_pub,
            actor=actor,
            force_regenerate=True,
            regenerate_reason=f"False alarm unlock: {reason.strip()}",
        )
        repackaged_pubs.append(pkg.public_id)

    return {
        "report_public_id": report.public_id,
        "status": report.status,
        "regenerated_paper_public_ids": paper_pubs,
        "repackaged_package_public_ids": repackaged_pubs,
        "requires_fresh_phase3c_release": True,
        "resolution_reason": report.resolution_reason or "",
    }


def unlock_bulk_false_alarm(
    db: Session,
    *,
    report_public_ids: list[str],
    reason: str,
    actor: User,
    token_scope_type: StepupScopeType | None = None,
    token_paper_id: int | None = None,
) -> dict[str, object]:
    """Apply false-alarm unlock independently per selected lock; one failure never blocks others."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can resolve false-alarm locks")

    results: list[dict[str, object]] = []
    succeeded = 0
    failed = 0

    for report_pub in report_public_ids:
        cleaned_pub = report_pub.strip()
        if not cleaned_pub:
            continue
        try:
            report = db.scalar(
                select(LeakReport)
                .options(joinedload(LeakReport.question), joinedload(LeakReport.paper))
                .where(LeakReport.public_id == cleaned_pub)
            )
            if report is None:
                raise NotFoundError("Leak report not found")

            if token_scope_type == StepupScopeType.PAPER:
                target_paper = report.paper
                if target_paper is None and report.question is not None:
                    papers = _resolve_target_papers(
                        db, question=report.question, paper_public_id=None
                    )
                    target_paper = papers[0] if papers else None
                if target_paper is None or target_paper.id != token_paper_id:
                    raise ForbiddenError(
                        "Step-up edit token rejected (TOKEN_PAPER_SCOPE_MISMATCH)"
                    )

            res = unlock_false_alarm(
                db,
                report_public_id=cleaned_pub,
                reason=reason,
                actor=actor,
            )
            status_val = res["status"]
            status_str = (
                status_val.value if hasattr(status_val, "value") else str(status_val)
            )
            results.append(
                {
                    "report_public_id": cleaned_pub,
                    "ok": True,
                    "status": status_str,
                    "regenerated_paper_public_ids": list(res["regenerated_paper_public_ids"]),  # type: ignore[arg-type]
                    "repackaged_package_public_ids": list(res["repackaged_package_public_ids"]),  # type: ignore[arg-type]
                    "requires_fresh_phase3c_release": bool(
                        res["requires_fresh_phase3c_release"]
                    ),
                    "error": None,
                }
            )
            succeeded += 1
        except ServiceError as exc:
            db.rollback()
            failed += 1
            results.append(
                {
                    "report_public_id": cleaned_pub,
                    "ok": False,
                    "status": None,
                    "regenerated_paper_public_ids": [],
                    "repackaged_package_public_ids": [],
                    "requires_fresh_phase3c_release": False,
                    "error": getattr(exc, "detail", None) or str(exc),
                }
            )
        except Exception as exc:  # pragma: no cover - defensive per-item isolation
            db.rollback()
            failed += 1
            results.append(
                {
                    "report_public_id": cleaned_pub,
                    "ok": False,
                    "status": None,
                    "regenerated_paper_public_ids": [],
                    "repackaged_package_public_ids": [],
                    "requires_fresh_phase3c_release": False,
                    "error": str(exc) or "Unexpected error unlocking report",
                }
            )

    return {
        "total_requested": len(results),
        "succeeded_count": succeeded,
        "failed_count": failed,
        "reason": reason.strip(),
        "results": results,
    }


def list_leaked_papers(db: Session) -> list[dict[str, object]]:
    """List all papers currently or historically flagged PAPER LEAKED / LEAK_LOCKED for Admin report view."""
    papers = list(
        db.scalars(
            select(Paper)
            .where(or_(Paper.is_paper_leaked.is_(True), Paper.leak_status == "LEAK_LOCKED"))
            .order_by(Paper.paper_leaked_at.desc(), Paper.id.desc())
        ).all()
    )
    results: list[dict[str, object]] = []
    for p in papers:
        inv_case = db.scalar(
            select(LeakInvestigationCase)
            .where(
                or_(
                    LeakInvestigationCase.primary_paper_id == p.id,
                    LeakInvestigationCase.primary_question.has(
                        Question.public_id == (p.leaked_question_public_id or "")
                    ),
                )
            )
            .order_by(LeakInvestigationCase.id.desc())
            .limit(1)
        )
        report = db.scalar(
            select(LeakReport)
            .where(
                or_(
                    LeakReport.paper_id == p.id,
                    LeakReport.locked_paper_public_ids_json.contains(p.public_id),
                )
            )
            .order_by(LeakReport.id.desc())
            .limit(1)
        )
        results.append(
            {
                "paper_id": p.id,
                "paper_public_id": p.public_id,
                "unique_paper_key": p.unique_paper_key,
                "version_number": int(getattr(p, "version_number", 1) or 1),
                "leak_status": p.leak_status,
                "is_paper_leaked": bool(getattr(p, "is_paper_leaked", False)),
                "recovery_status": getattr(p, "recovery_status", "NONE"),
                "reporter_username": (
                    p.paper_leaked_by_username
                    or (report.reporter_username if report else None)
                ),
                "leak_source": p.leak_source or (report.source.value if report else None),
                "leaked_question_public_id": (
                    p.leaked_question_public_id
                    or (report.question.public_id if report and report.question else None)
                ),
                "leaked_setter_username": (
                    p.leaked_setter_username
                    or (report.affected_setter_username if report else None)
                ),
                "paper_leaked_at": p.paper_leaked_at or p.leak_locked_at,
                "paper_leak_reason": p.paper_leak_reason or p.leak_lock_reason,
                "investigation_case_public_id": inv_case.public_id if inv_case else None,
                "investigation_case_reference": inv_case.case_reference if inv_case else None,
                "investigation_flag": "NEEDS_INVESTIGATION",
            }
        )
    return results
