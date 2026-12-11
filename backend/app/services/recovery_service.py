"""Task 7: Replacement Question and Examination Recovery Workflow service."""

from __future__ import annotations

import json
import secrets
from collections import Counter
from dataclasses import asdict
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.permissions import SessionContext
from app.models import (
    ActiveExamRecoveryPolicy,
    AnswerKeyPackage,
    AnswerKeyReleaseStatus,
    AssignmentRelease,
    AuthCodeStatus,
    CandidateAnswer,
    CandidateSession,
    CandidateVariant,
    CentreAuthCode,
    CentreExamAssignment,
    CompromisedQuestionHistory,
    ExamCandidate,
    ExamPackage,
    ExamRecoveryCase,
    ExamRecoveryHistory,
    ExamSession,
    ExamSessionStatus,
    GenerationConfig,
    LeakInvestigationCase,
    LeakReport,
    LeakReportStatus,
    MasterKeyConfig,
    PackageStatus,
    Paper,
    PaperBatch,
    PaperQuestion,
    Question,
    QuestionSecurityStatus,
    QuestionStatus,
    QuestionVersionFingerprint,
    RecoveryStatus,
    ReleaseStatus,
    SetterReplacementRequest,
    StepupScopeType,
    User,
    UserRole,
)
from sqlalchemy import or_
from app.models.entities import new_uuid, utc_now
from app.schemas.question import QuestionCreate
from app.security.audit import record_audit_event
from app.services import (
    batch_generation_service,
    fingerprint_service,
    package_service,
    quarantine_service,
    stepup_service,
)
from app.services.exceptions import (
    DuplicateResourceError,
    FieldValidationError,
    ForbiddenError,
    InsufficientQuestionPoolError,
    InvalidStateError,
    NotFoundError,
)
from app.services.release_memory import released_paper_store, share_vault

ACTIVE_RECOVERY_CASE_STATUSES = {
    RecoveryStatus.RECOVERY_REQUIRED,
    RecoveryStatus.AWAITING_REPLACEMENT,
    RecoveryStatus.PENDING_APPROVAL,
    RecoveryStatus.REPLACEMENT_REJECTED,
    RecoveryStatus.APPROVED_AWAITING_REGENERATION,
    RecoveryStatus.REGENERATION_FAILED,
    RecoveryStatus.VALIDATED_AWAITING_PACKAGING,
    RecoveryStatus.READY_FOR_RELEASE,
}


def _clean_reason(reason: str, *, min_len: int = 5) -> str:
    cleaned = " ".join(reason.strip().split())
    if len(cleaned) < min_len:
        raise FieldValidationError(
            "reason", f"Written reason of at least {min_len} characters is required"
        )
    return cleaned


def _generate_case_reference(db: Session) -> str:
    year = utc_now().year
    base_count = int(db.scalar(select(func.count(ExamRecoveryCase.id))) or 0) + 1
    for offset in range(100):
        candidate = f"REC-{year}-{base_count + offset:04d}"
        if (
            db.scalar(
                select(ExamRecoveryCase.id).where(
                    ExamRecoveryCase.case_reference == candidate
                )
            )
            is None
        ):
            return candidate
    return f"REC-{year}-{secrets.token_hex(4).upper()}"


def _case_query_full():
    return select(ExamRecoveryCase).options(
        joinedload(ExamRecoveryCase.investigation),
        joinedload(ExamRecoveryCase.compromised_question).joinedload(Question.topic),
        joinedload(ExamRecoveryCase.compromised_question).joinedload(Question.setter),
        joinedload(ExamRecoveryCase.approved_replacement).joinedload(Question.setter),
        joinedload(ExamRecoveryCase.approved_replacement).joinedload(Question.topic),
        joinedload(ExamRecoveryCase.affected_paper),
        joinedload(ExamRecoveryCase.regenerated_paper),
        joinedload(ExamRecoveryCase.assigned_admin),
    )


def _get_case_or_404(db: Session, case_public_id: str) -> ExamRecoveryCase:
    case = db.scalar(
        _case_query_full().where(ExamRecoveryCase.public_id == case_public_id.strip())
    )
    if case is None:
        raise NotFoundError("Recovery case not found")
    return case


def _append_recovery_history(
    db: Session,
    *,
    case: ExamRecoveryCase,
    from_status: RecoveryStatus | str | None,
    to_status: RecoveryStatus | str,
    actor: User | None,
    reason: str | None = None,
    details: dict[str, object] | None = None,
) -> ExamRecoveryHistory:
    row = ExamRecoveryHistory(
        public_id=new_uuid(),
        recovery_case_id=case.id,
        from_status=from_status.value if hasattr(from_status, "value") else from_status,
        to_status=to_status.value if hasattr(to_status, "value") else str(to_status),
        actor_id=actor.id if actor else None,
        actor_username=actor.username if actor else "system",
        reason=reason,
        details_json=json.dumps(details or {}, sort_keys=True),
        created_at=utc_now(),
    )
    db.add(row)
    return row


def _snapshot_paper_assignments_and_packages(
    db: Session,
    *,
    paper_id: int,
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    assignments = list(
        db.scalars(
            select(CentreExamAssignment)
            .options(
                joinedload(CentreExamAssignment.centre),
                joinedload(CentreExamAssignment.exam_session),
            )
            .where(CentreExamAssignment.paper_id == paper_id)
            .order_by(CentreExamAssignment.id.asc())
        )
        .unique()
        .all()
    )
    a_ids = [a.id for a in assignments]
    pkgs = (
        list(
            db.scalars(
                select(ExamPackage)
                .where(ExamPackage.assignment_id.in_(a_ids))
                .order_by(ExamPackage.id.asc())
            ).all()
        )
        if a_ids
        else []
    )
    assign_snap = [
        {
            "assignment_public_id": a.public_id,
            "centre_code": a.centre.centre_code,
            "centre_name": a.centre.name,
            "exam_session_public_id": a.exam_session.public_id,
            "exam_session_title": a.exam_session.title,
            "exam_session_status": a.exam_session.status.value,
            "assignment_status": a.status.value,
        }
        for a in assignments
    ]
    pkg_snap = [
        {
            "package_public_id": p.public_id,
            "assignment_id": p.assignment_id,
            "version": int(p.version),
            "status": p.status.value,
            "is_current": bool(p.is_current),
        }
        for p in pkgs
    ]
    return assign_snap, pkg_snap


def create_recovery_cases_for_compromise(
    db: Session,
    *,
    question: Question,
    investigation: LeakInvestigationCase | None,
    actor: User | None,
) -> list[ExamRecoveryCase]:
    """Idempotently create recovery cases for all papers containing a confirmed compromised question."""
    if question.security_status not in {
        QuestionSecurityStatus.QUARANTINED,
        QuestionSecurityStatus.PERMANENTLY_BLOCKED,
    }:
        return []

    affected_papers = list(
        db.scalars(
            select(Paper)
            .join(PaperQuestion, PaperQuestion.paper_id == Paper.id)
            .where(PaperQuestion.question_id == question.id)
            .order_by(Paper.id.asc())
        )
        .unique()
        .all()
    )
    if not affected_papers:
        return []

    latest_q_ver = db.scalar(
        select(func.max(QuestionVersionFingerprint.version_number)).where(
            QuestionVersionFingerprint.question_id == question.id
        )
    )
    inv_id = investigation.id if investigation else None
    created_cases: list[ExamRecoveryCase] = []
    now = utc_now()

    for paper in affected_papers:
        if paper.recovery_status == "SUPERSEDED":
            continue
        existing_stmt = select(ExamRecoveryCase).where(
            ExamRecoveryCase.compromised_question_id == question.id,
            ExamRecoveryCase.affected_paper_id == paper.id,
        )
        if inv_id is not None:
            existing = db.scalar(
                existing_stmt.where(
                    (ExamRecoveryCase.investigation_id == inv_id)
                    | (
                        ExamRecoveryCase.investigation_id.is_(None)
                        & (ExamRecoveryCase.recovery_status != RecoveryStatus.RECOVERED)
                    )
                )
            )
        else:
            existing = db.scalar(
                existing_stmt.where(ExamRecoveryCase.recovery_status != RecoveryStatus.RECOVERED)
            )
        if existing is not None:
            if existing.investigation_id is None and inv_id is not None:
                existing.investigation_id = inv_id
            continue

        assign_snap, pkg_snap = _snapshot_paper_assignments_and_packages(
            db, paper_id=paper.id
        )
        case = ExamRecoveryCase(
            public_id=new_uuid(),
            case_reference=_generate_case_reference(db),
            investigation_id=inv_id,
            compromised_question_id=question.id,
            compromised_question_version=int(latest_q_ver) if latest_q_ver is not None else None,
            affected_paper_id=paper.id,
            affected_paper_version=int(getattr(paper, "version_number", 1) or 1),
            regenerated_paper_id=None,
            approved_replacement_question_id=None,
            assigned_admin_id=actor.id if actor else None,
            recovery_status=RecoveryStatus.RECOVERY_REQUIRED,
            active_exam_policy=ActiveExamRecoveryPolicy.MANUAL_ADMIN_DECISION,
            affected_assignments_snapshot_json=json.dumps(assign_snap, sort_keys=True),
            package_statuses_snapshot_json=json.dumps(pkg_snap, sort_keys=True),
            recovery_requested_at=now,
            created_at=now,
            updated_at=now,
        )
        db.add(case)
        db.flush()

        if paper.recovery_status not in {"RECOVERED", "SUPERSEDED"}:
            paper.recovery_status = "RECOVERY_REQUIRED"

        _append_recovery_history(
            db,
            case=case,
            from_status=None,
            to_status=RecoveryStatus.RECOVERY_REQUIRED,
            actor=actor,
            reason=f"Confirmed compromise of question {question.public_id} affecting paper {paper.public_id}",
            details={
                "affected_assignments_count": len(assign_snap),
                "package_snapshots_count": len(pkg_snap),
            },
        )
        record_audit_event(
            db,
            event_type="RECOVERY_CASE_CREATED",
            actor_user_id=actor.id if actor else None,
            actor_username=actor.username if actor else "system",
            target_type="RECOVERY_CASE",
            target_ref=case.public_id,
            details={
                "case_reference": case.case_reference,
                "investigation_reference": investigation.case_reference if investigation else None,
                "compromised_question_public_id": question.public_id,
                "affected_paper_public_id": paper.public_id,
                "affected_paper_version": case.affected_paper_version,
                "affected_assignments_count": len(assign_snap),
            },
        )
        created_cases.append(case)

    return created_cases


def create_recovery_cases_for_leak_lock(
    db: Session,
    *,
    report: LeakReport,
    investigation: LeakInvestigationCase | None,
) -> list[ExamRecoveryCase]:
    """Open idempotent ExamRecoveryCase rows for locked suspected setter questions & leaked primary question.

    Sibling locked setter questions are inserted first and the primary reported question last so
    newest-first listings retain the triggered question case first.
    """
    target_papers: list[Paper] = []
    if getattr(report, "locked_paper_public_ids_json", None):
        try:
            pub_ids = json.loads(report.locked_paper_public_ids_json or "[]")
        except Exception:
            pub_ids = []
        if pub_ids:
            target_papers = list(
                db.scalars(
                    select(Paper)
                    .where(
                        Paper.public_id.in_(pub_ids),
                        Paper.recovery_status != "SUPERSEDED",
                    )
                    .order_by(Paper.id.asc())
                ).all()
            )
    if not target_papers:
        if report.paper is not None and report.paper.recovery_status != "SUPERSEDED":
            target_papers = [report.paper]
        else:
            target_papers = list(
                db.scalars(
                    select(Paper)
                    .join(PaperQuestion, PaperQuestion.paper_id == Paper.id)
                    .where(
                        PaperQuestion.question_id == report.question_id,
                        Paper.recovery_status != "SUPERSEDED",
                    )
                    .order_by(Paper.id.asc())
                )
                .unique()
                .all()
            )
    if not target_papers:
        return []

    paper_ids = [p.id for p in target_papers]
    suspected_qs = list(
        db.scalars(
            select(Question)
            .join(PaperQuestion, PaperQuestion.question_id == Question.id)
            .where(
                PaperQuestion.paper_id.in_(paper_ids),
                Question.security_status.in_(
                    (
                        QuestionSecurityStatus.SUSPECTED,
                        QuestionSecurityStatus.QUARANTINED,
                        QuestionSecurityStatus.PERMANENTLY_BLOCKED,
                    )
                ),
            )
            .order_by(Question.id.asc())
        )
        .unique()
        .all()
    )
    ordered_qs = [q for q in suspected_qs if q.id != report.question_id]
    if report.question is not None:
        ordered_qs.append(report.question)

    now = utc_now()
    inv_id = investigation.id if investigation else None
    actor = report.reporter_user
    created_cases: list[ExamRecoveryCase] = []

    for q in ordered_qs:
        q_paper_ids = set(
            db.scalars(
                select(PaperQuestion.paper_id).where(
                    PaperQuestion.question_id == q.id,
                    PaperQuestion.paper_id.in_(paper_ids),
                )
            ).all()
        )
        if q.id == report.question_id and not q_paper_ids:
            q_paper_ids = set(paper_ids)
        latest_q_ver = db.scalar(
            select(func.max(QuestionVersionFingerprint.version_number)).where(
                QuestionVersionFingerprint.question_id == q.id
            )
        )
        for paper in target_papers:
            if paper.id not in q_paper_ids:
                continue
            existing = db.scalar(
                select(ExamRecoveryCase).where(
                    ExamRecoveryCase.compromised_question_id == q.id,
                    ExamRecoveryCase.affected_paper_id == paper.id,
                    ExamRecoveryCase.recovery_status != RecoveryStatus.RECOVERED,
                )
            )
            if existing is not None:
                if existing.investigation_id is None and inv_id is not None:
                    existing.investigation_id = inv_id
                continue

            assign_snap, pkg_snap = _snapshot_paper_assignments_and_packages(
                db, paper_id=paper.id
            )
            case = ExamRecoveryCase(
                public_id=new_uuid(),
                case_reference=_generate_case_reference(db),
                investigation_id=inv_id,
                compromised_question_id=q.id,
                compromised_question_version=int(latest_q_ver) if latest_q_ver is not None else None,
                affected_paper_id=paper.id,
                affected_paper_version=int(getattr(paper, "version_number", 1) or 1),
                regenerated_paper_id=None,
                approved_replacement_question_id=None,
                assigned_admin_id=actor.id if (actor and actor.role == UserRole.ADMIN) else None,
                recovery_status=RecoveryStatus.RECOVERY_REQUIRED,
                active_exam_policy=ActiveExamRecoveryPolicy.MANUAL_ADMIN_DECISION,
                affected_assignments_snapshot_json=json.dumps(assign_snap, sort_keys=True),
                package_statuses_snapshot_json=json.dumps(pkg_snap, sort_keys=True),
                recovery_requested_at=now,
                created_at=now,
                updated_at=now,
            )
            db.add(case)
            db.flush()

            if paper.recovery_status not in {"RECOVERED", "SUPERSEDED"}:
                paper.recovery_status = "RECOVERY_REQUIRED"

            _append_recovery_history(
                db,
                case=case,
                from_status=None,
                to_status=RecoveryStatus.RECOVERY_REQUIRED,
                actor=actor,
                reason=f"Setter-scoped security lock opened recovery case for question {q.public_id} (needs investigation)",
                details={
                    "affected_assignments_count": len(assign_snap),
                    "package_snapshots_count": len(pkg_snap),
                },
            )
            record_audit_event(
                db,
                event_type="RECOVERY_CASE_CREATED",
                actor_user_id=actor.id if actor else None,
                actor_username=report.reporter_username,
                target_type="RECOVERY_CASE",
                target_ref=case.public_id,
                details={
                    "case_reference": case.case_reference,
                    "investigation_reference": investigation.case_reference if investigation else None,
                    "compromised_question_public_id": q.public_id,
                    "affected_paper_public_id": paper.public_id,
                    "affected_paper_version": case.affected_paper_version,
                    "affected_assignments_count": len(assign_snap),
                },
            )
            created_cases.append(case)

    return created_cases


def admin_request_replacement(
    db: Session,
    *,
    case_public_id: str,
    actor: User,
    setter_username: str | None = None,
    note: str | None = None,
) -> SetterReplacementRequest:
    """Admin requests a replacement question from a setter without exposing leak investigation secrets."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can request replacement questions")

    case = _get_case_or_404(db, case_public_id)
    if case.recovery_status == RecoveryStatus.RECOVERED:
        raise InvalidStateError("Recovery case is already RECOVERED")

    if setter_username and setter_username.strip():
        target_setter = db.scalar(
            select(User).where(User.username == setter_username.strip())
        )
        if target_setter is None or target_setter.role != UserRole.SETTER:
            raise FieldValidationError(
                "setter_username", "Specified user must be a valid SETTER account"
            )
        if not target_setter.is_active:
            raise FieldValidationError(
                "setter_username", "Target setter account is deactivated"
            )
    else:
        orig_setter = case.compromised_question.setter
        if orig_setter is None or not orig_setter.is_active or orig_setter.role != UserRole.SETTER:
            raise FieldValidationError(
                "setter_username",
                "Original setter is inactive; please specify an active target setter",
            )
        target_setter = orig_setter

    now = utc_now()
    req = SetterReplacementRequest(
        public_id=new_uuid(),
        recovery_case_id=case.id,
        target_setter_id=target_setter.id,
        compromised_question_id=case.compromised_question_id,
        requested_by_admin_id=actor.id,
        note=note,
        status="OPEN",
        created_at=now,
        fulfilled_at=None,
    )
    db.add(req)

    prev_status = case.recovery_status
    if case.recovery_status in {
        RecoveryStatus.RECOVERY_REQUIRED,
        RecoveryStatus.REPLACEMENT_REJECTED,
    }:
        case.recovery_status = RecoveryStatus.AWAITING_REPLACEMENT
        case.assigned_admin_id = actor.id
        case.updated_at = now
        _append_recovery_history(
            db,
            case=case,
            from_status=prev_status,
            to_status=RecoveryStatus.AWAITING_REPLACEMENT,
            actor=actor,
            reason=f"Requested replacement from setter '{target_setter.username}'",
            details={"setter_username": target_setter.username},
        )

    record_audit_event(
        db,
        event_type="RECOVERY_REPLACEMENT_REQUESTED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="RECOVERY_CASE",
        target_ref=case.public_id,
        details={
            "case_reference": case.case_reference,
            "target_setter_username": target_setter.username,
            "compromised_question_public_id": case.compromised_question.public_id,
        },
    )
    db.commit()
    db.refresh(req)
    return db.scalar(
        select(SetterReplacementRequest)
        .options(
            joinedload(SetterReplacementRequest.recovery_case),
            joinedload(SetterReplacementRequest.compromised_question).joinedload(Question.topic),
        )
        .where(SetterReplacementRequest.id == req.id)
    )  # type: ignore[return-value]


def list_setter_replacement_requests(
    db: Session,
    *,
    setter: User,
) -> list[SetterReplacementRequest]:
    """Return replacement requests assigned to the authenticated setter (strictly IDOR & secrecy safe)."""
    if setter.role != UserRole.SETTER:
        raise ForbiddenError("Only setters can view setter replacement requests")
    return list(
        db.scalars(
            select(SetterReplacementRequest)
            .options(
                joinedload(SetterReplacementRequest.recovery_case),
                joinedload(SetterReplacementRequest.compromised_question).joinedload(
                    Question.topic
                ),
            )
            .where(SetterReplacementRequest.target_setter_id == setter.id)
            .order_by(SetterReplacementRequest.created_at.desc(), SetterReplacementRequest.id.desc())
        )
        .unique()
        .all()
    )


def resolve_recovery_case_for_submission(
    db: Session,
    *,
    payload: QuestionCreate,
    replaces_question: Question | None,
) -> ExamRecoveryCase | None:
    """Resolve and validate any linked ExamRecoveryCase prior to inserting a replacement question."""
    if payload.recovery_case_public_id is None:
        return None

    case = _get_case_or_404(db, payload.recovery_case_public_id)
    if case.recovery_status in {
        RecoveryStatus.APPROVED_AWAITING_REGENERATION,
        RecoveryStatus.VALIDATED_AWAITING_PACKAGING,
        RecoveryStatus.READY_FOR_RELEASE,
        RecoveryStatus.RECOVERED,
    }:
        raise InvalidStateError(
            f"Recovery case '{case.case_reference}' already has an approved replacement or is recovered"
        )
    if (
        replaces_question is not None
        and replaces_question.id != case.compromised_question_id
    ):
        raise FieldValidationError(
            "replaces_question_public_id",
            "Referenced question does not match the compromised question on this recovery case",
        )
    comp_q = case.compromised_question

    if payload.topic_id != comp_q.topic_id:
        raise FieldValidationError(
            "topic_id",
            f"Replacement question topic must match compromised question topic ({comp_q.topic.name})",
        )
    if payload.difficulty != comp_q.difficulty:
        raise FieldValidationError(
            "difficulty",
            f"Replacement question difficulty must match compromised question difficulty ({comp_q.difficulty.value})",
        )
    return case


def bind_submitted_replacement_to_case(
    db: Session,
    *,
    case: ExamRecoveryCase,
    replacement_question: Question,
    actor: User,
) -> None:
    """Bind newly created PENDING replacement question to its recovery case inside the creation transaction."""
    now = utc_now()
    replacement_question.recovery_case_id = case.id
    replacement_question.replaces_question_id = case.compromised_question_id

    open_reqs = list(
        db.scalars(
            select(SetterReplacementRequest).where(
                SetterReplacementRequest.recovery_case_id == case.id,
                SetterReplacementRequest.target_setter_id == actor.id,
                SetterReplacementRequest.status == "OPEN",
            )
        ).all()
    )
    for req in open_reqs:
        req.status = "SUBMITTED"
        req.fulfilled_at = now

    prev_status = case.recovery_status
    if prev_status in {
        RecoveryStatus.RECOVERY_REQUIRED,
        RecoveryStatus.AWAITING_REPLACEMENT,
        RecoveryStatus.REPLACEMENT_REJECTED,
    }:
        case.recovery_status = RecoveryStatus.PENDING_APPROVAL
        case.updated_at = now
        _append_recovery_history(
            db,
            case=case,
            from_status=prev_status,
            to_status=RecoveryStatus.PENDING_APPROVAL,
            actor=actor,
            reason=f"Replacement question {replacement_question.public_id} submitted for review",
            details={"replacement_question_public_id": replacement_question.public_id},
        )

    record_audit_event(
        db,
        event_type="RECOVERY_REPLACEMENT_SUBMITTED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="RECOVERY_CASE",
        target_ref=case.public_id,
        details={
            "case_reference": case.case_reference,
            "replacement_question_public_id": replacement_question.public_id,
            "compromised_question_public_id": case.compromised_question.public_id,
        },
    )


def approve_recovery_replacement(
    db: Session,
    *,
    case_public_id: str,
    replacement_public_id: str,
    reason: str,
    actor: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> ExamRecoveryCase:
    """Admin step-up approval of replacement question (keeps paper/session LEAK_LOCKED)."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can approve replacement questions")

    case = _get_case_or_404(db, case_public_id)
    stepup_service.require_valid_edit_token(
        db,
        admin=actor,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.INVESTIGATION,
        expected_target_ref=case.public_id,
    )

    if case.recovery_status in {
        RecoveryStatus.APPROVED_AWAITING_REGENERATION,
        RecoveryStatus.VALIDATED_AWAITING_PACKAGING,
        RecoveryStatus.READY_FOR_RELEASE,
        RecoveryStatus.RECOVERED,
    }:
        raise InvalidStateError(
            f"Recovery case already has an approved replacement (status: {case.recovery_status.value})"
        )

    rep = db.scalar(
        select(Question)
        .options(joinedload(Question.topic), joinedload(Question.setter))
        .where(Question.public_id == replacement_public_id.strip())
    )
    if rep is None:
        raise NotFoundError("Replacement question not found")
    if rep.id == case.compromised_question_id:
        raise InvalidStateError("Replacement question must be a distinct new database record")
    if rep.replaces_question_id != case.compromised_question_id:
        raise InvalidStateError(
            "Replacement question does not reference the case's compromised question"
        )
    if rep.recovery_case_id is not None and rep.recovery_case_id != case.id:
        bound_case = db.get(ExamRecoveryCase, rep.recovery_case_id)
        if bound_case is None or bound_case.compromised_question_id != case.compromised_question_id:
            raise InvalidStateError("Replacement question is bound to a different recovery case")
    if rep.setter_id == actor.id:
        raise ForbiddenError("Setters and administrators cannot approve their own replacement questions")
    if rep.topic_id != case.compromised_question.topic_id:
        raise FieldValidationError(
            "replacement_public_id", "Replacement question topic does not match compromised question"
        )
    if rep.difficulty != case.compromised_question.difficulty:
        raise FieldValidationError(
            "replacement_public_id",
            "Replacement question difficulty does not match compromised question",
        )
    if rep.duplicate_flag_status == "FLAGGED":
        raise InvalidStateError(
            "Replacement approval is blocked while an unreviewed derivative/duplicate flag exists"
        )
    if rep.security_status != QuestionSecurityStatus.ACTIVE:
        raise InvalidStateError("Replacement question must have security_status ACTIVE")
    if rep.status != QuestionStatus.PENDING:
        raise InvalidStateError(
            f"Only PENDING replacements can be approved (current: {rep.status.value})"
        )

    cleaned_reason = _clean_reason(reason)
    now = utc_now()

    rep.status = QuestionStatus.APPROVED
    rep.security_status = QuestionSecurityStatus.ACTIVE
    rep.reviewed_by = actor.id
    rep.reviewed_at = now
    rep.rejection_reason = None
    rep.replacement_approval_reason = cleaned_reason
    rep.recovery_case_id = case.id
    rep.updated_at = now

    comp_q = case.compromised_question
    if comp_q.security_status == QuestionSecurityStatus.ACTIVE:
        quarantine_service.transition_question_security_status(
            db,
            question=comp_q,
            target_status=QuestionSecurityStatus.SUSPECTED,
            actor=actor,
            reason=f"Recovery replacement approved ({rep.public_id}): {cleaned_reason}",
            investigation_id=case.investigation_id,
            paper_id=case.affected_paper_id,
        )
    if comp_q.security_status == QuestionSecurityStatus.SUSPECTED:
        quarantine_service.transition_question_security_status(
            db,
            question=comp_q,
            target_status=QuestionSecurityStatus.QUARANTINED,
            actor=actor,
            reason=f"Recovery replacement approved ({rep.public_id}): {cleaned_reason}",
            investigation_id=case.investigation_id,
            paper_id=case.affected_paper_id,
        )
    if comp_q.security_status == QuestionSecurityStatus.QUARANTINED:
        quarantine_service.transition_question_security_status(
            db,
            question=comp_q,
            target_status=QuestionSecurityStatus.PERMANENTLY_BLOCKED,
            actor=actor,
            reason=f"Permanently blocked upon recovery replacement approval ({rep.public_id}): {cleaned_reason}",
            investigation_id=case.investigation_id,
            paper_id=case.affected_paper_id,
        )

    for req in db.scalars(
        select(SetterReplacementRequest).where(
            SetterReplacementRequest.recovery_case_id == case.id,
            SetterReplacementRequest.status.in_(("OPEN", "SUBMITTED")),
        )
    ).all():
        req.status = "APPROVED"
        req.fulfilled_at = req.fulfilled_at or now

    prev_status = case.recovery_status
    case.approved_replacement_question_id = rep.id
    case.assigned_admin_id = actor.id
    case.recovery_status = RecoveryStatus.APPROVED_AWAITING_REGENERATION
    case.failure_reason = None
    case.updated_at = now

    _append_recovery_history(
        db,
        case=case,
        from_status=prev_status,
        to_status=RecoveryStatus.APPROVED_AWAITING_REGENERATION,
        actor=actor,
        reason=cleaned_reason,
        details={
            "replacement_public_id": rep.public_id,
            "compromised_question_public_id": comp_q.public_id,
            "compromised_security_status": comp_q.security_status.value,
        },
    )
    record_audit_event(
        db,
        event_type="RECOVERY_REPLACEMENT_APPROVED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="RECOVERY_CASE",
        target_ref=case.public_id,
        details={
            "case_reference": case.case_reference,
            "replacement_question_public_id": rep.public_id,
            "compromised_question_public_id": comp_q.public_id,
            "compromised_security_status": comp_q.security_status.value,
            "reason": cleaned_reason,
        },
    )
    db.commit()
    quarantine_service.invalidate_question_pool_cache()
    from app.services import violation_detector_service

    violation_detector_service.detect_violations_for_paper_safe(
        case.affected_paper_id, "REPLACEMENT_APPROVAL"
    )
    return _get_case_or_404(db, case.public_id)


def reject_recovery_replacement(
    db: Session,
    *,
    case_public_id: str,
    replacement_public_id: str,
    reason: str,
    actor: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> ExamRecoveryCase:
    """Admin step-up rejection of a submitted replacement question with mandatory written reason."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can reject replacement questions")

    case = _get_case_or_404(db, case_public_id)
    stepup_service.require_valid_edit_token(
        db,
        admin=actor,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.INVESTIGATION,
        expected_target_ref=case.public_id,
    )

    rep = db.scalar(
        select(Question).where(Question.public_id == replacement_public_id.strip())
    )
    if rep is None:
        raise NotFoundError("Replacement question not found")
    if rep.replaces_question_id != case.compromised_question_id:
        raise InvalidStateError("Question does not reference the case's compromised question")
    if rep.status != QuestionStatus.PENDING:
        raise InvalidStateError(
            f"Only PENDING replacement questions can be rejected (current: {rep.status.value})"
        )

    cleaned_reason = _clean_reason(reason)
    now = utc_now()

    rep.status = QuestionStatus.REJECTED
    rep.reviewed_by = actor.id
    rep.reviewed_at = now
    rep.rejection_reason = cleaned_reason
    rep.recovery_case_id = case.id
    rep.updated_at = now

    for req in db.scalars(
        select(SetterReplacementRequest).where(
            SetterReplacementRequest.recovery_case_id == case.id,
            SetterReplacementRequest.target_setter_id == rep.setter_id,
            SetterReplacementRequest.status == "SUBMITTED",
        )
    ).all():
        req.status = "REJECTED"

    prev_status = case.recovery_status
    case.assigned_admin_id = actor.id
    case.recovery_status = RecoveryStatus.REPLACEMENT_REJECTED
    case.failure_reason = cleaned_reason
    case.updated_at = now

    _append_recovery_history(
        db,
        case=case,
        from_status=prev_status,
        to_status=RecoveryStatus.REPLACEMENT_REJECTED,
        actor=actor,
        reason=cleaned_reason,
        details={"rejected_replacement_public_id": rep.public_id},
    )
    record_audit_event(
        db,
        event_type="RECOVERY_REPLACEMENT_REJECTED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="RECOVERY_CASE",
        target_ref=case.public_id,
        details={
            "case_reference": case.case_reference,
            "rejected_replacement_public_id": rep.public_id,
            "reason": cleaned_reason,
        },
    )
    db.commit()
    quarantine_service.invalidate_question_pool_cache()
    return _get_case_or_404(db, case.public_id)


def _question_to_eligible_record(q: Question, *, treat_locked_as_approved: bool = False) -> batch_generation_service.EligibleQuestion:
    diff_val = (
        float(q.difficulty_value)
        if q.difficulty_value is not None
        else batch_generation_service.DEFAULT_DIFFICULTY_MAP[q.difficulty.value]
    )
    status_str = (
        QuestionStatus.APPROVED.value
        if (treat_locked_as_approved and q.status == QuestionStatus.LOCKED)
        else q.status.value
    )
    return batch_generation_service.EligibleQuestion(
        id=q.id,
        public_id=q.public_id,
        topic_id=q.topic_id,
        topic_name=q.topic.name,
        setter_id=q.setter_id,
        setter_username=q.setter.username,
        difficulty=q.difficulty.value,
        difficulty_value=diff_val,
        status=status_str,
        text=q.text,
        option_a=q.option_a,
        option_b=q.option_b,
        option_c=q.option_c,
        option_d=q.option_d,
        correct_option=q.correct_option,
        security_status=q.security_status.value,
        has_confirmed_leak=False,
    )


def _pick_eligible_substitute_for_compromised_sibling(
    db: Session,
    *,
    sibling: Question,
    excluded_ids: set[int],
    setter_counts: Counter[int],
    max_per_setter: int,
) -> Question:
    """Pick a replacement from the active eligible pool matching topic, difficulty, and setter limit."""
    pool = quarantine_service.get_eligible_questions_for_generation(
        db,
        required_status=QuestionStatus.APPROVED,
        topic_ids=[sibling.topic_id],
        ignore_cache=True,
    )
    candidates = [
        q
        for q in sorted(pool, key=lambda item: item.public_id)
        if q.id not in excluded_ids
        and q.difficulty == sibling.difficulty
        and setter_counts.get(q.setter_id, 0) < max_per_setter
    ]
    if not candidates:
        raise InsufficientQuestionPoolError(
            f"Insufficient eligible replacement questions for sibling compromise in topic "
            f"'{sibling.topic.name}' and difficulty '{sibling.difficulty.value}' respecting setter limit {max_per_setter}"
        )
    return db.scalar(
        select(Question)
        .options(joinedload(Question.topic), joinedload(Question.setter))
        .where(Question.id == candidates[0].id)
    )  # type: ignore[return-value]


def _find_approved_sibling_replacement(
    db: Session,
    *,
    old_paper_id: int,
    sibling: Question,
    used_ids: set[int],
) -> Question | None:
    """Prefer an admin-approved replacement for a compromised sibling before drawing from pool."""
    sib_case = db.scalar(
        select(ExamRecoveryCase)
        .where(
            ExamRecoveryCase.affected_paper_id == old_paper_id,
            ExamRecoveryCase.compromised_question_id == sibling.id,
            ExamRecoveryCase.approved_replacement_question_id.is_not(None),
        )
        .order_by(ExamRecoveryCase.id.desc())
        .limit(1)
    )
    cand_q: Question | None = None
    if sib_case is not None and sib_case.approved_replacement_question_id is not None:
        cand_q = db.scalar(
            select(Question)
            .options(joinedload(Question.topic), joinedload(Question.setter))
            .where(Question.id == sib_case.approved_replacement_question_id)
        )
    if cand_q is None:
        cand_q = db.scalar(
            select(Question)
            .options(joinedload(Question.topic), joinedload(Question.setter))
            .where(
                Question.replaces_question_id == sibling.id,
                Question.status == QuestionStatus.APPROVED,
                Question.security_status == QuestionSecurityStatus.ACTIVE,
            )
            .order_by(Question.id.desc())
            .limit(1)
        )
    if cand_q is not None and cand_q.id not in used_ids:
        ok, _why = quarantine_service.is_question_eligible_for_generation(db, cand_q)
        if ok:
            return cand_q
    return None


def _build_minimal_change_questions(
    db: Session,
    *,
    old_paper: Paper,
    old_pq_rows: list[PaperQuestion],
    compromised_question_id: int,
    rep: Question,
    confirmed_compromised_ids: set[int],
    max_per_setter: int,
) -> tuple[list[Question], list[dict[str, object]], int]:
    """Keep all unaffected unlocked questions identical; swap only compromised/locked slots."""
    used_ids: set[int] = {compromised_question_id}
    setter_counts: Counter[int] = Counter()
    prelim_slots: list[Question | None] = []
    pending_swaps: list[tuple[int, Question]] = []
    swaps_info: list[dict[str, object]] = []
    kept_count = 0

    for idx, pq in enumerate(old_pq_rows):
        sib = pq.question
        if sib.id == compromised_question_id:
            prelim_slots.append(rep)
            used_ids.add(rep.id)
            setter_counts[rep.setter_id] += 1
            swaps_info.append(
                {
                    "position": pq.position,
                    "replaced_public_id": sib.public_id,
                    "new_public_id": rep.public_id,
                    "source": "APPROVED_REPLACEMENT",
                }
            )
            continue
        sib_ok = (
            sib.security_status == QuestionSecurityStatus.ACTIVE
            and sib.id not in confirmed_compromised_ids
            and sib.status in {QuestionStatus.APPROVED, QuestionStatus.LOCKED}
        )
        if sib_ok:
            prelim_slots.append(sib)
            used_ids.add(sib.id)
            setter_counts[sib.setter_id] += 1
            kept_count += 1
        else:
            prelim_slots.append(None)
            used_ids.add(sib.id)
            pending_swaps.append((idx, sib))

    for slot_idx, comp_sib in pending_swaps:
        approved_sib_rep = _find_approved_sibling_replacement(
            db,
            old_paper_id=old_paper.id,
            sibling=comp_sib,
            used_ids=used_ids,
        )
        if (
            approved_sib_rep is not None
            and setter_counts.get(approved_sib_rep.setter_id, 0) < max_per_setter
        ):
            sub_q = approved_sib_rep
            swap_src = "APPROVED_SIBLING_REPLACEMENT"
        else:
            sub_q = _pick_eligible_substitute_for_compromised_sibling(
                db,
                sibling=comp_sib,
                excluded_ids=used_ids,
                setter_counts=setter_counts,
                max_per_setter=max_per_setter,
            )
            swap_src = "ELIGIBLE_POOL_SUBSTITUTE"
        prelim_slots[slot_idx] = sub_q
        used_ids.add(sub_q.id)
        setter_counts[sub_q.setter_id] += 1
        swaps_info.append(
            {
                "position": old_pq_rows[slot_idx].position,
                "replaced_public_id": comp_sib.public_id,
                "new_public_id": sub_q.public_id,
                "source": swap_src,
            }
        )

    return [q for q in prelim_slots if q is not None], swaps_info, kept_count


def _build_full_regeneration_questions(
    db: Session,
    *,
    old_paper: Paper,
    old_pq_rows: list[PaperQuestion],
    compromised_question_id: int,
    rep: Question,
    confirmed_compromised_ids: set[int],
    max_per_setter: int,
) -> list[Question]:
    """Full regeneration preserving topic quotas & setter limits with approved replacement anchored."""
    pool = quarantine_service.get_eligible_questions_for_generation(
        db,
        required_status=QuestionStatus.APPROVED,
        ignore_cache=True,
    )
    pool_by_id: dict[int, Question] = {
        q.id: q
        for q in sorted(pool, key=lambda item: item.public_id)
        if q.id != compromised_question_id
        and q.id not in confirmed_compromised_ids
        and q.security_status == QuestionSecurityStatus.ACTIVE
    }
    pool_by_id[rep.id] = rep

    # Include any approved replacements for compromised siblings too
    for pq in old_pq_rows:
        if pq.question.id != compromised_question_id and pq.question.security_status != QuestionSecurityStatus.ACTIVE:
            srep = _find_approved_sibling_replacement(
                db,
                old_paper_id=old_paper.id,
                sibling=pq.question,
                used_ids={compromised_question_id},
            )
            if srep is not None:
                pool_by_id[srep.id] = srep

    ordered_slots: list[Question | None] = [None] * len(old_pq_rows)
    used_ids: set[int] = {compromised_question_id, rep.id}
    setter_counts: Counter[int] = Counter({rep.setter_id: 1})
    rep_placed = False

    for idx, pq in enumerate(old_pq_rows):
        if pq.question_id == compromised_question_id:
            ordered_slots[idx] = rep
            rep_placed = True
            break
    if not rep_placed:
        ordered_slots[0] = rep

    old_qids = {pq.question_id for pq in old_pq_rows}
    candidates = sorted(
        [q for q in pool_by_id.values() if q.id not in used_ids],
        key=lambda item: (item.id not in old_qids, item.public_id),
    )

    for idx, pq in enumerate(old_pq_rows):
        if ordered_slots[idx] is not None:
            continue
        target_tid = pq.question.topic_id
        target_diff = pq.question.difficulty
        # Prefer exact difficulty + topic from setters with lowest usage first
        exact_diff = [
            q
            for q in candidates
            if q.id not in used_ids
            and q.topic_id == target_tid
            and q.difficulty == target_diff
            and setter_counts[q.setter_id] < max_per_setter
        ]
        exact_diff.sort(key=lambda item: (setter_counts[item.setter_id], item.public_id))
        chosen = exact_diff[0] if exact_diff else None
        if chosen is None:
            any_diff = [
                q
                for q in candidates
                if q.id not in used_ids
                and q.topic_id == target_tid
                and setter_counts[q.setter_id] < max_per_setter
            ]
            any_diff.sort(key=lambda item: (setter_counts[item.setter_id], item.public_id))
            chosen = any_diff[0] if any_diff else None
        if chosen is None:
            raise InsufficientQuestionPoolError(
                f"Insufficient active eligible questions in topic '{pq.question.topic.name}' "
                f"satisfying max_per_setter={max_per_setter} during full regeneration"
            )
        ordered_slots[idx] = chosen
        used_ids.add(chosen.id)
        setter_counts[chosen.setter_id] += 1

    full_ids = [q.id for q in ordered_slots if q is not None]
    loaded_map = {
        q.id: q
        for q in db.scalars(
            select(Question)
            .options(joinedload(Question.topic), joinedload(Question.setter))
            .where(Question.id.in_(full_ids))
        )
        .unique()
        .all()
    }
    return [loaded_map[qid] for qid in full_ids]


def _validate_candidate_paper(
    db: Session,
    *,
    old_paper: Paper,
    old_pq_rows: list[PaperQuestion],
    ordered_questions: list[Question],
    compromised_question_id: int,
    rep: Question,
    confirmed_compromised_ids: set[int],
    max_per_setter: int,
    paper_cap: int,
    batch: PaperBatch | None,
    config_obj: GenerationConfig | None,
    enforce_exact_difficulty: bool,
) -> dict[str, object]:
    """Run independent hard-constraint, security, and full-batch fairness/overlap validation."""
    new_q_ids = [q.id for q in ordered_questions]
    if len(ordered_questions) != len(old_pq_rows):
        raise batch_generation_service.BatchValidationError(
            f"Question count mismatch: expected {len(old_pq_rows)}, got {len(ordered_questions)}"
        )
    if len(ordered_questions) > paper_cap:
        raise batch_generation_service.BatchValidationError(
            f"Paper cap exceeded: {len(ordered_questions)} > {paper_cap}"
        )
    if len(set(new_q_ids)) != len(new_q_ids):
        raise batch_generation_service.BatchValidationError(
            "Regenerated paper contains duplicate questions"
        )
    if compromised_question_id in set(new_q_ids):
        raise batch_generation_service.BatchValidationError(
            "Regenerated paper still contains compromised question"
        )
    if rep.id not in set(new_q_ids):
        raise batch_generation_service.BatchValidationError(
            "Regenerated paper is missing the approved replacement question"
        )

    old_topics = Counter(pq.question.topic_id for pq in old_pq_rows)
    new_topics = Counter(q.topic_id for q in ordered_questions)
    if new_topics != old_topics:
        raise batch_generation_service.BatchValidationError(
            "Topic distribution changed after paper regeneration"
        )

    old_diffs = Counter(pq.question.difficulty.value for pq in old_pq_rows)
    new_diffs = Counter(q.difficulty.value for q in ordered_questions)
    if enforce_exact_difficulty and new_diffs != old_diffs:
        raise batch_generation_service.BatchValidationError(
            "Difficulty distribution changed after paper regeneration"
        )

    setter_counts = Counter(q.setter_id for q in ordered_questions)
    for sid, cnt in setter_counts.items():
        if cnt > max_per_setter:
            raise batch_generation_service.BatchValidationError(
                f"Setter limit exceeded for setter #{sid}: {cnt} > {max_per_setter}"
            )

    for q_item in ordered_questions:
        if (
            q_item.security_status != QuestionSecurityStatus.ACTIVE
            or q_item.id in confirmed_compromised_ids
        ):
            raise batch_generation_service.BatchValidationError(
                f"Ineligible question {q_item.public_id} found in regenerated paper"
            )

    validation_report: dict[str, object] = {
        "paper_question_count": len(ordered_questions),
        "topic_distribution_matched": True,
        "difficulty_distribution_matched": new_diffs == old_diffs,
        "setter_cap": max_per_setter,
        "max_setter_count_observed": max(setter_counts.values()) if setter_counts else 0,
        "compromised_excluded": True,
        "all_questions_active": True,
        "batch_validation_mode": "STANDALONE_PAPER",
    }

    if batch is not None and config_obj is not None:
        topic_quotas = {
            int(k): int(v) for k, v in json.loads(config_obj.topic_quotas_json).items()
        }
        diff_map = json.loads(config_obj.difficulty_map_json)
        cfg_spec = batch_generation_service.BatchConfigSpec(
            public_id=config_obj.public_id,
            version=int(config_obj.version),
            num_papers=int(config_obj.num_papers),
            questions_per_paper=int(config_obj.questions_per_paper),
            topic_quotas=topic_quotas,
            max_per_setter=int(config_obj.max_per_setter),
            difficulty_map={str(k): float(v) for k, v in diff_map.items()},
            fairness_target_spread=float(config_obj.fairness_target_spread),
            max_question_usage=config_obj.max_question_usage,
            usage_cap_buffer=int(config_obj.usage_cap_buffer),
            max_pairwise_overlap=config_obj.max_pairwise_overlap,
            overlap_is_hard=bool(config_obj.overlap_is_hard),
        )
        batch_papers = list(
            db.scalars(
                select(Paper)
                .where(
                    Paper.batch_id == batch.id,
                    Paper.recovery_status != "SUPERSEDED",
                )
                .order_by(Paper.id.asc())
            ).all()
        )
        if len(batch_papers) == cfg_spec.num_papers:
            batch_paper_qids: list[list[int]] = []
            elig_by_id: dict[int, batch_generation_service.EligibleQuestion] = {
                q_item.id: _question_to_eligible_record(
                    q_item, treat_locked_as_approved=True
                )
                for q_item in ordered_questions
            }
            for bp in batch_papers:
                if bp.id == old_paper.id:
                    batch_paper_qids.append(new_q_ids)
                    continue
                bp_qs = list(
                    db.scalars(
                        select(Question)
                        .options(joinedload(Question.topic), joinedload(Question.setter))
                        .join(PaperQuestion, PaperQuestion.question_id == Question.id)
                        .where(PaperQuestion.paper_id == bp.id)
                        .order_by(PaperQuestion.position.asc())
                    )
                    .unique()
                    .all()
                )
                qids_for_bp: list[int] = []
                for q_bp in bp_qs:
                    qids_for_bp.append(q_bp.id)
                    if q_bp.id not in elig_by_id:
                        elig_by_id[q_bp.id] = _question_to_eligible_record(
                            q_bp, treat_locked_as_approved=True
                        )
                batch_paper_qids.append(qids_for_bp)

            for pool_q in quarantine_service.get_eligible_questions_for_generation(
                db, required_status=QuestionStatus.APPROVED, ignore_cache=True
            ):
                if pool_q.id not in elig_by_id:
                    elig_by_id[pool_q.id] = _question_to_eligible_record(pool_q)

            eff_caps = {
                tid: batch_generation_service.effective_topic_usage_cap(
                    num_papers=cfg_spec.num_papers,
                    topic_quota=quota,
                    topic_pool_size=sum(
                        1 for eq in elig_by_id.values() if eq.topic_id == tid
                    ),
                    explicit_cap=cfg_spec.max_question_usage,
                    buffer=cfg_spec.usage_cap_buffer,
                )
                for tid, quota in cfg_spec.topic_quotas.items()
            }
            fairness_stats, overlap_stats = batch_generation_service.validate_batch_independently(
                questions_by_id=elig_by_id,
                paper_question_ids=batch_paper_qids,
                config=cfg_spec,
                effective_usage_caps=eff_caps,
            )
            validation_report["batch_validation_mode"] = "FULL_BATCH_VALIDATED"
            validation_report["fairness"] = [asdict(f) for f in fairness_stats]
            validation_report["overlap"] = asdict(overlap_stats)

    return validation_report


def regenerate_and_validate_paper(
    db: Session,
    *,
    case_public_id: str,
    actor: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
    regeneration_mode: str = "MINIMAL_CHANGE",
) -> ExamRecoveryCase:
    """Create a new immutable Paper version supporting MINIMAL_CHANGE (with FULL fallback) or FULL regeneration."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can regenerate recovery papers")

    requested_mode = (regeneration_mode or "MINIMAL_CHANGE").strip().upper()
    if requested_mode not in {"MINIMAL_CHANGE", "FULL"}:
        raise FieldValidationError(
            "regeneration_mode", "regeneration_mode must be MINIMAL_CHANGE or FULL"
        )

    case = _get_case_or_404(db, case_public_id)
    stepup_service.require_valid_edit_token(
        db,
        admin=actor,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.INVESTIGATION,
        expected_target_ref=case.public_id,
    )

    if case.approved_replacement_question_id is None:
        raise InvalidStateError("An approved replacement question is required before regenerating the paper")
    if case.recovery_status not in {
        RecoveryStatus.APPROVED_AWAITING_REGENERATION,
        RecoveryStatus.REGENERATION_FAILED,
    }:
        raise InvalidStateError(
            f"Case cannot regenerate paper from status '{case.recovery_status.value}'"
        )

    rep = db.scalar(
        select(Question)
        .options(joinedload(Question.topic), joinedload(Question.setter))
        .where(Question.id == case.approved_replacement_question_id)
    )
    if rep is None:
        raise NotFoundError("Approved replacement question not found")

    old_paper = case.affected_paper
    old_pq_rows = list(
        db.scalars(
            select(PaperQuestion)
            .options(
                joinedload(PaperQuestion.question).joinedload(Question.topic),
                joinedload(PaperQuestion.question).joinedload(Question.setter),
            )
            .where(PaperQuestion.paper_id == old_paper.id)
            .order_by(PaperQuestion.position.asc())
        )
        .unique()
        .all()
    )
    if not old_pq_rows:
        raise InvalidStateError("Affected paper has no questions")

    batch: PaperBatch | None = None
    max_per_setter = stepup_service.DEFAULT_SETTER_LIMIT_PER_PAPER
    config_obj: GenerationConfig | None = None
    if old_paper.batch_id is not None:
        batch = db.scalar(
            select(PaperBatch)
            .options(joinedload(PaperBatch.config), joinedload(PaperBatch.job))
            .where(PaperBatch.id == old_paper.batch_id)
        )
        if batch is not None and batch.config is not None:
            config_obj = batch.config
            max_per_setter = int(config_obj.max_per_setter)

    paper_cap, _, _ = stepup_service.get_effective_paper_question_cap(db)
    confirmed_compromised_ids = {
        int(qid)
        for qid in db.scalars(
            select(CompromisedQuestionHistory.question_id).where(
                CompromisedQuestionHistory.new_status.in_(
                    (
                        QuestionSecurityStatus.QUARANTINED.value,
                        QuestionSecurityStatus.PERMANENTLY_BLOCKED.value,
                    )
                )
            )
        ).all()
    }

    ordered_questions: list[Question] = []
    validation_report: dict[str, object] = {}

    try:
        ok_rep, rep_why = quarantine_service.is_question_eligible_for_generation(
            db, rep
        )
        if not ok_rep:
            raise InsufficientQuestionPoolError(f"Approved replacement question ineligible: {rep_why}")

        if requested_mode == "FULL":
            ordered_questions = _build_full_regeneration_questions(
                db,
                old_paper=old_paper,
                old_pq_rows=old_pq_rows,
                compromised_question_id=case.compromised_question_id,
                rep=rep,
                confirmed_compromised_ids=confirmed_compromised_ids,
                max_per_setter=max_per_setter,
            )
            validation_report = _validate_candidate_paper(
                db,
                old_paper=old_paper,
                old_pq_rows=old_pq_rows,
                ordered_questions=ordered_questions,
                compromised_question_id=case.compromised_question_id,
                rep=rep,
                confirmed_compromised_ids=confirmed_compromised_ids,
                max_per_setter=max_per_setter,
                paper_cap=paper_cap,
                batch=batch,
                config_obj=config_obj,
                enforce_exact_difficulty=False,
            )
            validation_report["regeneration_mode"] = "FULL"
            validation_report["fallback_reason"] = None
        else:
            try:
                ordered_questions, swaps_info, kept_count = _build_minimal_change_questions(
                    db,
                    old_paper=old_paper,
                    old_pq_rows=old_pq_rows,
                    compromised_question_id=case.compromised_question_id,
                    rep=rep,
                    confirmed_compromised_ids=confirmed_compromised_ids,
                    max_per_setter=max_per_setter,
                )
                validation_report = _validate_candidate_paper(
                    db,
                    old_paper=old_paper,
                    old_pq_rows=old_pq_rows,
                    ordered_questions=ordered_questions,
                    compromised_question_id=case.compromised_question_id,
                    rep=rep,
                    confirmed_compromised_ids=confirmed_compromised_ids,
                    max_per_setter=max_per_setter,
                    paper_cap=paper_cap,
                    batch=batch,
                    config_obj=config_obj,
                    enforce_exact_difficulty=True,
                )
                validation_report["regeneration_mode"] = "MINIMAL_CHANGE"
                validation_report["fallback_reason"] = None
                validation_report["kept_unchanged_count"] = kept_count
                validation_report["swapped_positions"] = swaps_info
            except (
                InsufficientQuestionPoolError,
                batch_generation_service.BatchValidationError,
            ) as minimal_exc:
                # Automatically fall back to FULL regeneration when MINIMAL_CHANGE hits constraint limits
                ordered_questions = _build_full_regeneration_questions(
                    db,
                    old_paper=old_paper,
                    old_pq_rows=old_pq_rows,
                    compromised_question_id=case.compromised_question_id,
                    rep=rep,
                    confirmed_compromised_ids=confirmed_compromised_ids,
                    max_per_setter=max_per_setter,
                )
                validation_report = _validate_candidate_paper(
                    db,
                    old_paper=old_paper,
                    old_pq_rows=old_pq_rows,
                    ordered_questions=ordered_questions,
                    compromised_question_id=case.compromised_question_id,
                    rep=rep,
                    confirmed_compromised_ids=confirmed_compromised_ids,
                    max_per_setter=max_per_setter,
                    paper_cap=paper_cap,
                    batch=batch,
                    config_obj=config_obj,
                    enforce_exact_difficulty=False,
                )
                validation_report["regeneration_mode"] = "FULL_FALLBACK"
                validation_report["fallback_reason"] = str(minimal_exc)
                validation_report["kept_unchanged_count"] = sum(
                    1
                    for oq, nq in zip(old_pq_rows, ordered_questions)
                    if oq.question_id == nq.id
                )

        new_q_ids = [q.id for q in ordered_questions]

    except (
        InsufficientQuestionPoolError,
        batch_generation_service.BatchValidationError,
    ) as exc:
        prev_st = case.recovery_status
        case.recovery_status = RecoveryStatus.REGENERATION_FAILED
        case.assigned_admin_id = actor.id
        case.failure_reason = str(exc)
        case.validation_report_json = json.dumps({"error": str(exc)}, sort_keys=True)
        case.updated_at = utc_now()
        _append_recovery_history(
            db,
            case=case,
            from_status=prev_st,
            to_status=RecoveryStatus.REGENERATION_FAILED,
            actor=actor,
            reason=str(exc),
        )
        record_audit_event(
            db,
            event_type="RECOVERY_REGENERATION_FAILED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="RECOVERY_CASE",
            target_ref=case.public_id,
            details={"case_reference": case.case_reference, "error": str(exc)},
        )
        db.commit()
        if isinstance(exc, InsufficientQuestionPoolError):
            raise
        raise InvalidStateError(f"Regenerated paper failed independent validation: {exc}") from exc

    # Persist brand-new immutable Paper version (old_paper stays unmodified)
    now = utc_now()
    new_paper_pub = new_uuid()
    new_ver = int(getattr(old_paper, "version_number", 1) or 1) + 1
    new_paper = Paper(
        public_id=new_paper_pub,
        created_by=actor.id,
        batch_id=old_paper.batch_id,
        paper_index=old_paper.paper_index,
        created_at=now,
        random_seed=old_paper.random_seed,
        manifest_json="{}",
        fingerprint_sha256="0" * 64,
        version_number=new_ver,
        supersedes_paper_id=old_paper.id,
        recovery_status="VALIDATED_AWAITING_PACKAGING",
        leak_status="LEAK_LOCKED",
        leak_locked_at=old_paper.leak_locked_at,
        leak_lock_reason=old_paper.leak_lock_reason,
    )

    split_inputs = [
        fingerprint_service.PaperQuestionContentInput(
            position=pos,
            public_id=q_item.public_id,
            topic_id=q_item.topic_id,
            topic_name=q_item.topic.name,
            setter_username=q_item.setter.username,
            difficulty=q_item.difficulty.value,
            difficulty_value=float(
                q_item.difficulty_value if q_item.difficulty_value is not None else 0.0
            ),
            text=q_item.text,
            option_a=q_item.option_a,
            option_b=q_item.option_b,
            option_c=q_item.option_c,
            option_d=q_item.option_d,
            correct_option=q_item.correct_option,
        )
        for pos, q_item in enumerate(ordered_questions, start=1)
    ]

    if batch is not None:
        max_idx = int(
            db.scalar(select(func.max(Paper.paper_index)).where(Paper.batch_id == batch.id)) or 0
        )
        new_idx = max_idx + 1
        new_paper.paper_index = new_idx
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
    else:
        split_fp = fingerprint_service.build_split_paper_fingerprints(
            paper_public_id=new_paper_pub,
            paper_index=1,
            ordered_questions=split_inputs,
            config_public_id="standalone",
            seed=old_paper.random_seed,
            snapshot_hash="standalone",
            algorithm_version="recovery-swap-1.0.0",
            generated_at=now,
            job_public_id="standalone",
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
        question_ids=new_q_ids,
    )
    new_paper.manifest_json = fp.manifest_json
    new_paper.fingerprint_sha256 = fp.fingerprint_sha256
    new_paper.unique_paper_key = fingerprint_service.build_unique_paper_key(
        paper_public_id=new_paper_pub,
        fingerprint_sha256=fp.fingerprint_sha256,
        paper_content_hash=new_paper.paper_content_hash,
    )
    for pos, q_item in enumerate(ordered_questions, start=1):
        db.add(PaperQuestion(paper_id=new_paper.id, question_id=q_item.id, position=pos))

    prev_status = case.recovery_status
    case.regenerated_paper_id = new_paper.id
    case.regenerated_at = now
    case.assigned_admin_id = actor.id
    case.recovery_status = RecoveryStatus.VALIDATED_AWAITING_PACKAGING
    case.validation_report_json = json.dumps(validation_report, sort_keys=True)
    case.failure_reason = None
    case.updated_at = now

    _append_recovery_history(
        db,
        case=case,
        from_status=prev_status,
        to_status=RecoveryStatus.VALIDATED_AWAITING_PACKAGING,
        actor=actor,
        reason=f"Regenerated and validated paper v{new_ver} ({new_paper.public_id})",
        details={
            "regenerated_paper_public_id": new_paper.public_id,
            "regenerated_paper_version": new_ver,
            "validation_passed": True,
        },
    )
    record_audit_event(
        db,
        event_type="RECOVERY_PAPER_REGENERATED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="RECOVERY_CASE",
        target_ref=case.public_id,
        details={
            "case_reference": case.case_reference,
            "old_paper_public_id": old_paper.public_id,
            "new_paper_public_id": new_paper.public_id,
            "new_paper_version": new_ver,
        },
    )
    record_audit_event(
        db,
        event_type="RECOVERY_PAPER_VALIDATED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="RECOVERY_CASE",
        target_ref=case.public_id,
        details={
            "case_reference": case.case_reference,
            "new_paper_public_id": new_paper.public_id,
            "validation_mode": validation_report["batch_validation_mode"],
            "validation_passed": True,
        },
    )
    db.commit()
    from app.services import violation_detector_service

    violation_detector_service.detect_violations_for_paper_safe(
        new_paper.id, "PAPER_REGENERATION"
    )
    return _get_case_or_404(db, case.public_id)


def package_and_prepare_release(
    db: Session,
    *,
    case_public_id: str,
    active_exam_policy: ActiveExamRecoveryPolicy,
    reason: str,
    actor: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> ExamRecoveryCase:
    """Apply active-exam policy safely, revoke old releases/packages, rebind & generate fresh v(N+1) packages.

    Session remains LEAK_LOCKED until a fresh Phase 3C release (new auth code + 3-of-5 shares) completes.
    """
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can package recovery releases")

    case = _get_case_or_404(db, case_public_id)
    stepup_service.require_valid_edit_token(
        db,
        admin=actor,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.INVESTIGATION,
        expected_target_ref=case.public_id,
    )

    if case.regenerated_paper_id is None or case.regenerated_paper is None:
        raise InvalidStateError("Paper regeneration and validation must complete before packaging")
    if case.recovery_status not in {
        RecoveryStatus.VALIDATED_AWAITING_PACKAGING,
        RecoveryStatus.READY_FOR_RELEASE,
    }:
        raise InvalidStateError(
            f"Case cannot package release from status '{case.recovery_status.value}'"
        )

    cleaned_reason = _clean_reason(reason)
    old_paper = case.affected_paper
    new_paper = case.regenerated_paper
    rep = case.approved_replacement
    if rep is None:
        raise InvalidStateError("Approved replacement question is missing on recovery case")

    # Find assignments pointing to either old_paper or already rebound to new_paper
    assignments = list(
        db.scalars(
            select(CentreExamAssignment)
            .options(
                joinedload(CentreExamAssignment.exam_session),
                joinedload(CentreExamAssignment.centre),
            )
            .where(CentreExamAssignment.paper_id.in_((old_paper.id, new_paper.id)))
            .order_by(CentreExamAssignment.id.asc())
        )
        .unique()
        .all()
    )

    if assignments and db.scalar(select(MasterKeyConfig).limit(1)) is None:
        raise InvalidStateError(
            "Master X25519 key ceremony must be initialized before encrypted recovery packages can be generated"
        )

    old_q_pub = case.compromised_question.public_id
    new_q_count = int(
        db.scalar(
            select(func.count(PaperQuestion.question_id)).where(
                PaperQuestion.paper_id == new_paper.id
            )
        )
        or 0
    )

    # Validate active-exam continuity policy before modifying anything
    if active_exam_policy == ActiveExamRecoveryPolicy.RESUME_FROM_CHECKPOINT:
        assignment_ids = [a.id for a in assignments]
        if assignment_ids:
            # Verify any existing saved answers / variants can safely map cleanly
            for a in assignments:
                variants = list(
                    db.scalars(
                        select(CandidateVariant)
                        .join(ExamCandidate, CandidateVariant.candidate_id == ExamCandidate.id)
                        .where(ExamCandidate.assignment_id == a.id)
                    ).all()
                )
                for var in variants:
                    q_order = json.loads(var.question_order_json)
                    if len(q_order) != new_q_count:
                        raise InvalidStateError(
                            "RESUME_FROM_CHECKPOINT blocked: existing candidate variant length differs from regenerated paper"
                        )

    from app.services import answer_key_service

    old_pq_by_pos = list(
        db.scalars(
            select(PaperQuestion)
            .options(joinedload(PaperQuestion.question))
            .where(PaperQuestion.paper_id == old_paper.id)
            .order_by(PaperQuestion.position.asc())
        )
        .unique()
        .all()
    )
    new_pq_by_pos = list(
        db.scalars(
            select(PaperQuestion)
            .options(joinedload(PaperQuestion.question))
            .where(PaperQuestion.paper_id == new_paper.id)
            .order_by(PaperQuestion.position.asc())
        )
        .unique()
        .all()
    )
    swap_pub_map: dict[str, str] = {case.compromised_question.public_id: rep.public_id}
    for opq, npq in zip(old_pq_by_pos, new_pq_by_pos):
        if opq.question_id != npq.question_id:
            swap_pub_map[opq.question.public_id] = npq.question.public_id

    now = utc_now()
    had_ak_map: dict[int, bool] = {}
    for a in assignments:
        # Handle active candidate sessions safely without EVER deleting answers, submissions, or audit logs
        if active_exam_policy == ActiveExamRecoveryPolicy.RESTART_REQUIRED:
            active_sessions = list(
                db.scalars(
                    select(CandidateSession).where(
                        CandidateSession.assignment_id == a.id,
                        CandidateSession.is_active.is_(True),
                    )
                ).all()
            )
            for cs in active_sessions:
                cs.is_active = False
                cs.invalidated_reason = (
                    f"Exam session requires restart after recovery ({case.case_reference})"
                )
            variants = list(
                db.scalars(
                    select(CandidateVariant)
                    .join(ExamCandidate, CandidateVariant.candidate_id == ExamCandidate.id)
                    .where(ExamCandidate.assignment_id == a.id)
                ).all()
            )
            for var in variants:
                q_order = json.loads(var.question_order_json)
                var.question_order_json = json.dumps(
                    [swap_pub_map.get(ref, ref) for ref in q_order]
                )
                opt_orders = json.loads(var.option_orders_json)
                changed_opts = False
                for old_ref, new_ref in swap_pub_map.items():
                    if old_ref in opt_orders:
                        opt_orders[new_ref] = opt_orders.pop(old_ref)
                        changed_opts = True
                if changed_opts:
                    var.option_orders_json = json.dumps(opt_orders, sort_keys=True)
        elif active_exam_policy == ActiveExamRecoveryPolicy.RESUME_FROM_CHECKPOINT:
            variants = list(
                db.scalars(
                    select(CandidateVariant)
                    .join(ExamCandidate, CandidateVariant.candidate_id == ExamCandidate.id)
                    .where(ExamCandidate.assignment_id == a.id)
                ).all()
            )
            for var in variants:
                q_order = json.loads(var.question_order_json)
                var.question_order_json = json.dumps(
                    [swap_pub_map.get(ref, ref) for ref in q_order]
                )
                opt_orders = json.loads(var.option_orders_json)
                changed_opts = False
                for old_ref, new_ref in swap_pub_map.items():
                    if old_ref in opt_orders:
                        opt_orders[new_ref] = opt_orders.pop(old_ref)
                        changed_opts = True
                if changed_opts:
                    var.option_orders_json = json.dumps(opt_orders, sort_keys=True)

        # Ensure prior releases/auth codes/packages cannot be reused
        for rel in db.scalars(
            select(AssignmentRelease).where(
                AssignmentRelease.assignment_id == a.id,
                AssignmentRelease.status != ReleaseStatus.REVOKED,
            )
        ).all():
            share_vault.wipe_session(rel.public_id)
            released_paper_store.wipe_release(rel.public_id)
            rel.status = ReleaseStatus.REVOKED
            rel.revoked_by = actor.id
            rel.revoked_at = now
            rel.revoke_reason = f"Revoked for recovery repackaging ({case.case_reference})"
            rel.expires_at = None
            rel.updated_at = now

        for code in db.scalars(
            select(CentreAuthCode).where(
                CentreAuthCode.assignment_id == a.id,
                CentreAuthCode.status == AuthCodeStatus.ACTIVE,
            )
        ).all():
            code.status = AuthCodeStatus.REVOKED
            code.revoked_by = actor.id
            code.revoked_at = now
            code.revoke_reason = f"Revoked for recovery repackaging ({case.case_reference})"

        for old_pkg in db.scalars(
            select(ExamPackage).where(
                ExamPackage.assignment_id == a.id,
                ExamPackage.status.notin_((PackageStatus.REVOKED, PackageStatus.SUPERSEDED)),
            )
        ).all():
            old_pkg.status = PackageStatus.SUPERSEDED
            old_pkg.is_current = False
            old_pkg.updated_at = now
            package_service.invalidate_readiness_checks(
                db,
                assignment_id=a.id,
                package_id=old_pkg.id,
                reason=f"Superseded by recovery case {case.case_reference}",
            )

        had_ak = (
            db.scalar(
                select(AnswerKeyPackage.id).where(AnswerKeyPackage.assignment_id == a.id)
            )
            is not None
        )
        had_ak_map[a.id] = had_ak
        db.query(AnswerKeyPackage).filter(
            AnswerKeyPackage.assignment_id == a.id,
            AnswerKeyPackage.status != AnswerKeyReleaseStatus.DECRYPTED,
        ).delete()

        # Rebind assignment to regenerated paper & snapshot hashes (keep LEAK_LOCKED!)
        a.paper_id = new_paper.id
        a.paper_content_hash_snapshot = new_paper.paper_content_hash or new_paper.fingerprint_sha256
        a.manifest_hash_snapshot = new_paper.manifest_content_hash or new_paper.fingerprint_sha256
        a.updated_at = now

        a.exam_session.status = ExamSessionStatus.LEAK_LOCKED
        a.exam_session.leak_locked_at = a.exam_session.leak_locked_at or now
        a.exam_session.leak_lock_reason = (
            a.exam_session.leak_lock_reason
            or f"Awaiting fresh Phase 3C release for recovery case {case.case_reference}"
        )

    prev_status = case.recovery_status
    new_paper.recovery_status = "READY_FOR_RELEASE"
    case.active_exam_policy = active_exam_policy
    case.policy_reason = cleaned_reason
    case.assigned_admin_id = actor.id
    case.recovery_status = RecoveryStatus.READY_FOR_RELEASE
    case.packaged_at = now
    case.updated_at = now

    _append_recovery_history(
        db,
        case=case,
        from_status=prev_status,
        to_status=RecoveryStatus.READY_FOR_RELEASE,
        actor=actor,
        reason=f"Policy={active_exam_policy.value}: {cleaned_reason}",
        details={
            "active_exam_policy": active_exam_policy.value,
            "assignments_count": len(assignments),
            "regenerated_paper_public_id": new_paper.public_id,
        },
    )
    record_audit_event(
        db,
        event_type="RECOVERY_PACKAGE_GENERATED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="RECOVERY_CASE",
        target_ref=case.public_id,
        details={
            "case_reference": case.case_reference,
            "active_exam_policy": active_exam_policy.value,
            "policy_reason": cleaned_reason,
            "regenerated_paper_public_id": new_paper.public_id,
            "assignments_count": len(assignments),
        },
    )
    db.commit()

    # Issue fresh Phase 3B encrypted packages for each rebound assignment
    pkg_pubs: list[str] = []
    for a in assignments:
        pkg, _ = package_service.generate_package_for_assignment(
            db,
            assignment_public_id=a.public_id,
            centre_public_id=a.centre.public_id,
            actor=actor,
            force_regenerate=True,
            regenerate_reason=f"Recovery package ({case.case_reference}): {cleaned_reason}",
        )
        pkg_pubs.append(pkg.public_id)
        if had_ak_map.get(a.id):
            answer_key_service.provision_sealed_answer_key(
                db, assignment_public_id=a.public_id, actor=actor
            )

    # Refresh assignment/package snapshots on case
    refreshed = _get_case_or_404(db, case.public_id)
    a_snap, p_snap = _snapshot_paper_assignments_and_packages(db, paper_id=new_paper.id)
    refreshed.affected_assignments_snapshot_json = json.dumps(a_snap, sort_keys=True)
    refreshed.package_statuses_snapshot_json = json.dumps(p_snap, sort_keys=True)
    db.commit()
    from app.services import violation_detector_service

    violation_detector_service.detect_violations_for_paper_safe(
        new_paper.id, "PAPER_REGENERATION"
    )
    return _get_case_or_404(db, case.public_id)


def finalize_recovery_on_fresh_release(
    db: Session,
    *,
    assignment: CentreExamAssignment,
    release: AssignmentRelease,
    actor: User,
) -> ExamRecoveryCase | None:
    """Hook called when Phase 3C unlock_released_paper transitions a release to DECRYPTED.

    Unlocks the assignment's LEAK_LOCKED session ONLY when this fresh post-packaging release
    completes, and marks the recovery case RECOVERED once all assignments on the paper are released.
    """
    case = db.scalar(
        _case_query_full().where(
            ExamRecoveryCase.regenerated_paper_id == assignment.paper_id,
            ExamRecoveryCase.recovery_status == RecoveryStatus.READY_FOR_RELEASE,
        )
    )
    if case is None:
        return None

    now = utc_now()
    # Unlock this assignment's exam session if locked
    if assignment.exam_session.status == ExamSessionStatus.LEAK_LOCKED:
        assignment.exam_session.status = ExamSessionStatus.ACTIVE
        assignment.exam_session.leak_locked_at = None
        assignment.exam_session.leak_lock_reason = None

    case.latest_release_public_id = release.public_id
    case.released_at = now
    case.updated_at = now

    # Check if every non-revoked assignment bound to this regenerated paper has an active DECRYPTED release
    sibling_assignments = list(
        db.scalars(
            select(CentreExamAssignment).where(
                CentreExamAssignment.paper_id == assignment.paper_id,
            )
        ).all()
    )
    all_released = True
    for sa in sibling_assignments:
        has_fresh_decrypted = db.scalar(
            select(AssignmentRelease.id).where(
                AssignmentRelease.assignment_id == sa.id,
                AssignmentRelease.status == ReleaseStatus.DECRYPTED,
            )
        )
        if has_fresh_decrypted is None:
            all_released = False
            break

    if all_released:
        # Resolve active LeakReports tied to the compromised question / old paper
        rep_id = case.approved_replacement_question_id
        for lr in db.scalars(
            select(LeakReport).where(
                LeakReport.status == LeakReportStatus.ACTIVE_LOCK,
                or_(
                    LeakReport.question_id == case.compromised_question_id,
                    LeakReport.paper_id == case.affected_paper_id,
                ),
            )
        ).all():
            if lr.paper_id is None or lr.paper_id == case.affected_paper_id:
                lr.status = LeakReportStatus.RESOLVED_REPLACED
                lr.replacement_question_id = rep_id
                lr.resolved_by = actor.id
                lr.resolution_reason = f"Recovered via case {case.case_reference}"
                lr.resolved_at = now

        # Restore non-compromised LOCKED siblings on the old paper cleanly
        for sib_q in db.scalars(
            select(Question)
            .join(PaperQuestion, PaperQuestion.question_id == Question.id)
            .where(
                PaperQuestion.paper_id == case.affected_paper_id,
                Question.id != case.compromised_question_id,
                Question.status == QuestionStatus.LOCKED,
                Question.security_status == QuestionSecurityStatus.ACTIVE,
            )
        ).all():
            sib_q.status = QuestionStatus.APPROVED
            sib_q.updated_at = now

        old_paper = case.affected_paper
        old_paper.leak_status = "REPLACED_UNLOCKED"
        old_paper.recovery_status = "SUPERSEDED"
        # Preserve is_paper_leaked=True on old_paper so historical PAPER LEAKED record stays intact!

        if case.regenerated_paper is not None:
            case.regenerated_paper.leak_status = "NONE"
            case.regenerated_paper.is_paper_leaked = False
            case.regenerated_paper.paper_leaked_at = None
            case.regenerated_paper.paper_leaked_by_username = None
            case.regenerated_paper.paper_leak_reason = None
            case.regenerated_paper.leaked_question_public_id = None
            case.regenerated_paper.leaked_setter_username = None
            case.regenerated_paper.leak_source = None
            case.regenerated_paper.leak_locked_at = None
            case.regenerated_paper.leak_lock_reason = None
            case.regenerated_paper.recovery_status = "RECOVERED"

        new_paper_qids = set(
            db.scalars(
                select(PaperQuestion.question_id).where(
                    PaperQuestion.paper_id == assignment.paper_id
                )
            ).all()
        )
        for sib_case in db.scalars(
            select(ExamRecoveryCase).where(
                ExamRecoveryCase.affected_paper_id == case.affected_paper_id,
                ExamRecoveryCase.id != case.id,
                ExamRecoveryCase.recovery_status != RecoveryStatus.RECOVERED,
            )
        ).all():
            if sib_case.compromised_question_id not in new_paper_qids:
                sib_prev = sib_case.recovery_status
                sib_case.regenerated_paper_id = assignment.paper_id
                sib_case.latest_release_public_id = release.public_id
                sib_case.recovery_status = RecoveryStatus.RECOVERED
                sib_case.released_at = now
                sib_case.recovered_at = now
                sib_case.updated_at = now
                _append_recovery_history(
                    db,
                    case=sib_case,
                    from_status=sib_prev,
                    to_status=RecoveryStatus.RECOVERED,
                    actor=actor,
                    reason=f"Sibling compromised question resolved jointly via {case.case_reference}",
                )

        a_snap, p_snap = _snapshot_paper_assignments_and_packages(
            db, paper_id=assignment.paper_id
        )
        case.affected_assignments_snapshot_json = json.dumps(a_snap, sort_keys=True)
        case.package_statuses_snapshot_json = json.dumps(p_snap, sort_keys=True)

        prev_status = case.recovery_status
        case.recovery_status = RecoveryStatus.RECOVERED
        case.recovered_at = now

        _append_recovery_history(
            db,
            case=case,
            from_status=prev_status,
            to_status=RecoveryStatus.RECOVERED,
            actor=actor,
            reason=f"Fresh Phase 3C release ({release.public_id}) decrypted; examination unlocked and recovered",
            details={
                "release_public_id": release.public_id,
                "regenerated_paper_public_id": case.regenerated_paper.public_id
                if case.regenerated_paper
                else None,
            },
        )
        record_audit_event(
            db,
            event_type="RECOVERY_COMPLETED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="RECOVERY_CASE",
            target_ref=case.public_id,
            details={
                "case_reference": case.case_reference,
                "release_public_id": release.public_id,
                "active_exam_policy": case.active_exam_policy.value,
                "old_paper_public_id": old_paper.public_id,
                "regenerated_paper_public_id": case.regenerated_paper.public_id
                if case.regenerated_paper
                else None,
            },
        )
        quarantine_service.invalidate_question_pool_cache()

    return case


def _serialize_case_summary(case: ExamRecoveryCase) -> dict[str, object]:
    assign_snap = json.loads(case.affected_assignments_snapshot_json or "[]")
    pkg_snap = json.loads(case.package_statuses_snapshot_json or "[]")
    val_report = json.loads(case.validation_report_json) if case.validation_report_json else None
    val_passed: bool | None = None
    if isinstance(val_report, dict):
        if "error" in val_report:
            val_passed = False
        elif val_report:
            val_passed = True

    comp_q = case.compromised_question
    return {
        "public_id": case.public_id,
        "case_reference": case.case_reference,
        "investigation_public_id": case.investigation.public_id if case.investigation else None,
        "investigation_reference": case.investigation.case_reference if case.investigation else None,
        "compromised_question_public_id": comp_q.public_id,
        "compromised_question_version": case.compromised_question_version,
        "compromised_question_security_status": comp_q.security_status.value,
        "topic_id": comp_q.topic_id,
        "topic_name": comp_q.topic.name,
        "difficulty": comp_q.difficulty.value,
        "original_setter_username": comp_q.setter.username,
        "affected_paper_public_id": case.affected_paper.public_id,
        "affected_paper_unique_key": case.affected_paper.unique_paper_key,
        "affected_paper_version": int(case.affected_paper_version),
        "regenerated_paper_public_id": (
            case.regenerated_paper.public_id if case.regenerated_paper else None
        ),
        "regenerated_paper_unique_key": (
            case.regenerated_paper.unique_paper_key if case.regenerated_paper else None
        ),
        "regenerated_paper_version": (
            int(case.regenerated_paper.version_number) if case.regenerated_paper else None
        ),
        "regeneration_mode": (
            val_report.get("regeneration_mode") if isinstance(val_report, dict) else None
        ),
        "fallback_reason": (
            val_report.get("fallback_reason") if isinstance(val_report, dict) else None
        ),
        "approved_replacement_public_id": (
            case.approved_replacement.public_id if case.approved_replacement else None
        ),
        "assigned_admin_username": case.assigned_admin.username if case.assigned_admin else None,
        "recovery_status": case.recovery_status,
        "active_exam_policy": case.active_exam_policy,
        "policy_reason": case.policy_reason,
        "validation_passed": val_passed,
        "failure_reason": case.failure_reason,
        "affected_assignments_count": len(assign_snap),
        "package_statuses": [str(p.get("status", "")) for p in pkg_snap],
        "latest_release_public_id": case.latest_release_public_id,
        "created_at": case.created_at,
        "updated_at": case.updated_at,
        "recovered_at": case.recovered_at,
    }


def get_recovery_overview(db: Session) -> dict[str, int]:
    """Return Section 11A dashboard summary metrics."""
    rows = list(db.scalars(select(ExamRecoveryCase.recovery_status)).all())
    counts = Counter(rows)
    return {
        "total": len(rows),
        "recovery_required": counts.get(RecoveryStatus.RECOVERY_REQUIRED, 0),
        "awaiting_replacement": counts.get(RecoveryStatus.AWAITING_REPLACEMENT, 0),
        "pending_approval": counts.get(RecoveryStatus.PENDING_APPROVAL, 0),
        "rejected_replacements": counts.get(RecoveryStatus.REPLACEMENT_REJECTED, 0),
        "awaiting_regeneration": counts.get(RecoveryStatus.APPROVED_AWAITING_REGENERATION, 0),
        "regeneration_failures": counts.get(RecoveryStatus.REGENERATION_FAILED, 0),
        "awaiting_packaging": counts.get(RecoveryStatus.VALIDATED_AWAITING_PACKAGING, 0),
        "ready_for_release": counts.get(RecoveryStatus.READY_FOR_RELEASE, 0),
        "recovered": counts.get(RecoveryStatus.RECOVERED, 0),
    }


def list_recovery_cases(
    db: Session,
    *,
    status_filter: RecoveryStatus | None = None,
) -> list[dict[str, object]]:
    stmt = _case_query_full()
    if status_filter is not None:
        stmt = stmt.where(ExamRecoveryCase.recovery_status == status_filter)
    stmt = stmt.order_by(ExamRecoveryCase.created_at.desc(), ExamRecoveryCase.id.desc())
    cases = list(db.scalars(stmt).unique().all())
    return [_serialize_case_summary(c) for c in cases]


def get_recovery_case_detail(
    db: Session,
    *,
    case_public_id: str,
) -> dict[str, object]:
    from app.models import AuditLog

    case = _get_case_or_404(db, case_public_id)
    summary = _serialize_case_summary(case)

    assign_snap = json.loads(case.affected_assignments_snapshot_json or "[]")
    pkg_snap = json.loads(case.package_statuses_snapshot_json or "[]")
    val_report = json.loads(case.validation_report_json) if case.validation_report_json else None

    candidate_reps = list(
        db.scalars(
            select(Question)
            .options(joinedload(Question.topic), joinedload(Question.setter))
            .where(
                (Question.recovery_case_id == case.id)
                | (Question.replaces_question_id == case.compromised_question_id)
            )
            .order_by(Question.created_at.desc(), Question.id.desc())
        )
        .unique()
        .all()
    )
    cand_out = [
        {
            "public_id": rq.public_id,
            "setter_username": rq.setter.username,
            "topic_name": rq.topic.name,
            "difficulty": rq.difficulty.value,
            "status": rq.status.value,
            "security_status": rq.security_status.value,
            "duplicate_flag_status": rq.duplicate_flag_status,
            "rejection_reason": rq.rejection_reason,
            "created_at": rq.created_at.isoformat(),
        }
        for rq in candidate_reps
    ]

    reqs = list(
        db.scalars(
            select(SetterReplacementRequest)
            .options(
                joinedload(SetterReplacementRequest.recovery_case),
                joinedload(SetterReplacementRequest.compromised_question).joinedload(
                    Question.topic
                ),
            )
            .where(SetterReplacementRequest.recovery_case_id == case.id)
            .order_by(SetterReplacementRequest.created_at.desc(), SetterReplacementRequest.id.desc())
        )
        .unique()
        .all()
    )

    hist_rows = list(
        db.scalars(
            select(ExamRecoveryHistory)
            .where(ExamRecoveryHistory.recovery_case_id == case.id)
            .order_by(ExamRecoveryHistory.id.desc())
        ).all()
    )

    audits = list(
        db.scalars(
            select(AuditLog)
            .where(
                AuditLog.target_type == "RECOVERY_CASE",
                AuditLog.target_ref == case.public_id,
            )
            .order_by(AuditLog.id.desc())
            .limit(50)
        ).all()
    )

    summary.update(
        {
            "validation_report": val_report,
            "affected_assignments": assign_snap,
            "package_snapshots": pkg_snap,
            "candidate_replacements": cand_out,
            "setter_requests": reqs,
            "history": [
                {
                    "public_id": h.public_id,
                    "from_status": h.from_status,
                    "to_status": h.to_status,
                    "actor_username": h.actor_username,
                    "reason": h.reason,
                    "details": json.loads(h.details_json or "{}"),
                    "created_at": h.created_at,
                }
                for h in hist_rows
            ],
            "audit_events": [
                {
                    "event_type": a.event_type,
                    "actor_username": a.actor_username,
                    "details": json.loads(a.details_json or "{}"),
                    "created_at": a.created_at.isoformat(),
                }
                for a in audits
            ],
        }
    )
    return summary
