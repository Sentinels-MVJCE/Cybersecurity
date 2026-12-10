"""Authoritative Compromised Question Blocking, Quarantine, Generation Exclusion, and Replacement Service."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
import json
import threading
from typing import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.permissions import SessionContext
from app.models import (
    AssignmentRelease,
    AssignmentStatus,
    AuditLog,
    CentreExamAssignment,
    CompromisedQuestionAffectedPaper,
    CompromisedQuestionHistory,
    ExamPackage,
    ExamSession,
    ExamSessionStatus,
    InvestigationStatus,
    LeakInvestigationCase,
    LeakInvestigationEvidence,
    LeakInvestigationStatusHistory,
    LeakReport,
    LeakReportStatus,
    PackageDownload,
    PackageDownloadStatus,
    PackageStatus,
    Paper,
    PaperQuestion,
    Question,
    QuestionEditHistory,
    QuestionSecurityStatus,
    QuestionStatus,
    QuestionVersionFingerprint,
    ReleaseStatus,
    StepupScopeType,
    Topic,
    User,
    UserRole,
)
from app.models.entities import new_uuid, utc_now
from app.security.audit import record_audit_event
from app.services import stepup_service
from app.services.exceptions import (
    DuplicateQuestionError,
    FieldValidationError,
    ForbiddenError,
    InsufficientQuestionPoolError,
    InvalidStateError,
    NotFoundError,
)
from app.services.package_service import invalidate_readiness_checks

SETTER_RESTRICTED_MESSAGE = (
    "This question is unavailable for examination generation due to a security restriction. "
    "Contact Admin if you believe this is an error."
)

QUARANTINE_LIMITATION_NOTICE = (
    "Quarantine prevents future paper generation and unreleased centre use only. "
    "It cannot recall or erase copies that were already downloaded, photographed, or shared externally."
)

# Strict state machine enforced exclusively through transition_question_security_status
ALLOWED_SECURITY_TRANSITIONS: dict[QuestionSecurityStatus, set[QuestionSecurityStatus]] = {
    QuestionSecurityStatus.ACTIVE: {
        QuestionSecurityStatus.SUSPECTED,
        QuestionSecurityStatus.REPLACED,
    },
    QuestionSecurityStatus.SUSPECTED: {
        QuestionSecurityStatus.ACTIVE,
        QuestionSecurityStatus.QUARANTINED,
    },
    QuestionSecurityStatus.QUARANTINED: {
        QuestionSecurityStatus.PERMANENTLY_BLOCKED,
        QuestionSecurityStatus.ACTIVE,
    },
    QuestionSecurityStatus.PERMANENTLY_BLOCKED: set(),
    QuestionSecurityStatus.REPLACED: set(),
}

# Module-level generation pool cache (explicitly invalidated on every security/question change;
# ALWAYS bypassed during pre-persist validation immediately before DB writes).
_CACHE_LOCK = threading.Lock()
_CACHE_EPOCH = 0
_ELIGIBLE_ID_CACHE: dict[tuple[str, str, str, str], tuple[int, tuple[int, ...]]] = {}


def invalidate_question_pool_cache() -> None:
    """Invalidate cached eligible question pools on any status or security state change."""
    global _CACHE_EPOCH
    with _CACHE_LOCK:
        _CACHE_EPOCH += 1
        _ELIGIBLE_ID_CACHE.clear()


def _get_cache_epoch() -> int:
    with _CACHE_LOCK:
        return _CACHE_EPOCH


def _has_confirmed_compromise_record(
    db: Session,
    question: Question,
    *,
    confirmed_qids: set[int] | None = None,
) -> bool:
    if question.quarantined_at is not None or question.permanently_blocked_at is not None:
        return True
    if confirmed_qids is not None:
        return question.id in confirmed_qids
    latest_hist = db.scalar(
        select(CompromisedQuestionHistory.new_status)
        .where(CompromisedQuestionHistory.question_id == question.id)
        .order_by(CompromisedQuestionHistory.id.desc())
        .limit(1)
    )
    if latest_hist in {
        QuestionSecurityStatus.QUARANTINED.value,
        QuestionSecurityStatus.PERMANENTLY_BLOCKED.value,
    }:
        return True
    return False


def is_question_eligible_for_generation(
    db: Session | None,
    question: Question,
    *,
    required_status: QuestionStatus = QuestionStatus.APPROVED,
    confirmed_qids: set[int] | None = None,
    suspected_policy: str | None = None,
) -> tuple[bool, str | None]:
    """Single authoritative eligibility check used by every query, generator, validator, and pre-persist gate."""
    if question.status != required_status:
        return False, f"question status is {question.status.value}, expected {required_status.value}"

    if question.duplicate_flag_status == "FLAGGED":
        return False, "question has an unreviewed derivative/duplicate security flag"

    sec = question.security_status
    policy = (suspected_policy or get_settings().suspected_policy).strip().upper()

    if sec in {
        QuestionSecurityStatus.QUARANTINED,
        QuestionSecurityStatus.PERMANENTLY_BLOCKED,
        QuestionSecurityStatus.REPLACED,
    }:
        return False, f"question security_status is {sec.value}"

    if sec == QuestionSecurityStatus.SUSPECTED:
        if policy != "ALLOW":
            return False, "question security_status is SUSPECTED and SUSPECTED_POLICY=EXCLUDE"

    if sec == QuestionSecurityStatus.ACTIVE:
        if db is not None:
            if _has_confirmed_compromise_record(db, question, confirmed_qids=confirmed_qids):
                return False, "question is linked to a confirmed compromise record"
        elif question.quarantined_at is not None or question.permanently_blocked_at is not None:
            return False, "question carries compromise timestamps"

    return True, None


def get_eligible_questions_for_generation(
    db: Session,
    *,
    required_status: QuestionStatus = QuestionStatus.APPROVED,
    topic_ids: Sequence[int] | None = None,
    ignore_cache: bool = False,
) -> list[Question]:
    """Load eligible questions via the single eligibility predicate, honoring cache when allowed."""
    settings = get_settings()
    policy = settings.suspected_policy.upper()
    db_url = settings.database_url
    topic_key = ",".join(str(t) for t in sorted(set(topic_ids))) if topic_ids else "*"
    cache_key = (db_url, policy, topic_key, required_status.value)

    cached_ids: tuple[int, ...] | None = None
    if not ignore_cache:
        with _CACHE_LOCK:
            entry = _ELIGIBLE_ID_CACHE.get(cache_key)
            if entry is not None and entry[0] == _CACHE_EPOCH:
                cached_ids = entry[1]

    stmt = (
        select(Question)
        .options(joinedload(Question.topic), joinedload(Question.setter))
        .where(Question.status == required_status)
    )
    if topic_ids is not None:
        stmt = stmt.where(Question.topic_id.in_(list(topic_ids)))

    if cached_ids is not None:
        stmt = stmt.where(Question.id.in_(list(cached_ids)))

    stmt = stmt.order_by(Question.public_id.asc(), Question.id.asc())
    rows = list(db.scalars(stmt).unique().all())

    # Preload latest compromised_question_history status per question once for batch efficiency
    confirmed_qids: set[int] = set()
    if rows:
        subq = (
            select(
                CompromisedQuestionHistory.question_id,
                func.max(CompromisedQuestionHistory.id).label("max_id"),
            )
            .group_by(CompromisedQuestionHistory.question_id)
            .subquery()
        )
        latest_rows = db.execute(
            select(
                CompromisedQuestionHistory.question_id,
                CompromisedQuestionHistory.new_status,
            ).join(subq, CompromisedQuestionHistory.id == subq.c.max_id)
        ).all()
        for qid, st in latest_rows:
            if st in {
                QuestionSecurityStatus.QUARANTINED.value,
                QuestionSecurityStatus.PERMANENTLY_BLOCKED.value,
            }:
                confirmed_qids.add(int(qid))

    eligible: list[Question] = []
    for q in rows:
        ok, _reason = is_question_eligible_for_generation(
            db,
            q,
            required_status=required_status,
            confirmed_qids=confirmed_qids,
            suspected_policy=policy,
        )
        if ok:
            eligible.append(q)

    if not ignore_cache:
        with _CACHE_LOCK:
            _ELIGIBLE_ID_CACHE[cache_key] = (
                _CACHE_EPOCH,
                tuple(q.id for q in eligible),
            )

    return eligible


def assert_questions_eligible_before_persist(
    db: Session,
    *,
    question_ids: Sequence[int],
    required_status: QuestionStatus = QuestionStatus.APPROVED,
    actor: User | None = None,
    paper_public_id: str | None = None,
) -> None:
    """Re-verify selected questions directly from DB (ignoring cache) right before paper persistence."""
    unique_ids = sorted(set(question_ids))
    if not unique_ids:
        return
    fresh_rows = {
        q.id: q
        for q in db.scalars(
            select(Question)
            .options(joinedload(Question.topic), joinedload(Question.setter))
            .where(Question.id.in_(unique_ids))
        )
        .unique()
        .all()
    }
    for qid in unique_ids:
        q = fresh_rows.get(qid)
        if q is None:
            raise InvalidStateError(f"Question {qid} no longer exists prior to paper persistence")
        # Force expire so mid-generation DB commits are always visible inside SQLite/ORM sessions
        db.refresh(q)
        ok, why = is_question_eligible_for_generation(
            db, q, required_status=required_status, suspected_policy=get_settings().suspected_policy
        )
        if not ok:
            record_audit_event(
                db,
                event_type="COMPROMISED_QUESTION_GENERATION_REJECTED",
                actor_user_id=actor.id if actor else None,
                actor_username=actor.username if actor else "system",
                target_type="QUESTION",
                target_ref=q.public_id,
                details={
                    "paper_public_id": paper_public_id,
                    "previous_status": q.security_status.value,
                    "new_status": q.security_status.value,
                    "reason": why or "ineligible_before_persist",
                },
            )
            raise InsufficientQuestionPoolError(
                f"Pre-persist security check aborted generation: {q.public_id} ({why})"
            )


def build_topic_difficulty_shortfall_detail(
    db: Session,
    *,
    topic_id: int,
    topic_name: str,
    required_quota: int,
    available_count: int,
) -> str:
    """Explain exact shortfall by topic and difficulty when eligible pool shrinks due to blocked items."""
    by_diff = Counter(
        q.difficulty.value
        for q in get_eligible_questions_for_generation(db, topic_ids=[topic_id], ignore_cache=True)
    )
    diff_summary = (
        f"EASY={by_diff.get('EASY', 0)}, MEDIUM={by_diff.get('MEDIUM', 0)}, HARD={by_diff.get('HARD', 0)}"
    )
    return f"{topic_name} ({available_count}/{required_quota}; eligible by difficulty: {diff_summary})"


def transition_question_security_status(
    db: Session,
    *,
    question: Question,
    target_status: QuestionSecurityStatus,
    actor: User | None,
    reason: str,
    investigation_id: int | None = None,
    paper_id: int | None = None,
    allow_system_suspected: bool = False,
    clear_false_alarm_metadata: bool = False,
) -> CompromisedQuestionHistory:
    """Exclusive single-entry state machine mutator for Question.security_status."""
    if not allow_system_suspected and (actor is None or actor.role != UserRole.ADMIN):
        raise ForbiddenError("Only administrators can modify question security status")

    cleaned_reason = " ".join(reason.strip().split())
    if len(cleaned_reason) < 5:
        raise FieldValidationError(
            "reason",
            "Security status transition requires a written reason of at least 5 characters",
        )

    prev_status = question.security_status
    allowed = ALLOWED_SECURITY_TRANSITIONS.get(prev_status, set())
    if target_status not in allowed:
        raise InvalidStateError(
            f"Invalid security status transition: {prev_status.value} -> {target_status.value}"
        )

    now = utc_now()
    question.security_status = target_status
    question.updated_at = now

    if target_status == QuestionSecurityStatus.QUARANTINED:
        question.quarantined_at = now
        question.quarantined_by = actor.id if actor else None
        question.quarantine_reason = cleaned_reason
    elif target_status == QuestionSecurityStatus.PERMANENTLY_BLOCKED:
        if question.quarantined_at is None:
            question.quarantined_at = now
            question.quarantined_by = actor.id if actor else None
            question.quarantine_reason = cleaned_reason
        question.permanently_blocked_at = now
        question.permanently_blocked_by = actor.id if actor else None
        question.permanently_blocked_reason = cleaned_reason
    elif target_status == QuestionSecurityStatus.ACTIVE and clear_false_alarm_metadata:
        # Preserve forensic CompromisedQuestionHistory and AuditLog; clear active block gate fields
        question.quarantined_at = None
        question.quarantined_by = None
        question.quarantine_reason = None

    hist = CompromisedQuestionHistory(
        public_id=new_uuid(),
        question_id=question.id,
        previous_status=prev_status.value,
        new_status=target_status.value,
        actor_id=actor.id if actor else None,
        actor_username=actor.username if actor else "system",
        investigation_id=investigation_id,
        paper_id=paper_id,
        reason=cleaned_reason,
        created_at=now,
    )
    db.add(hist)
    db.flush()

    event_map = {
        QuestionSecurityStatus.SUSPECTED: "QUESTION_MARKED_SUSPECTED",
        QuestionSecurityStatus.QUARANTINED: "QUESTION_QUARANTINED",
        QuestionSecurityStatus.PERMANENTLY_BLOCKED: "QUESTION_PERMANENTLY_BLOCKED",
        QuestionSecurityStatus.ACTIVE: "QUESTION_SECURITY_CLEARED",
        QuestionSecurityStatus.REPLACED: "QUESTION_REPLACED",
    }
    record_audit_event(
        db,
        event_type=event_map[target_status],
        actor_user_id=actor.id if actor else None,
        actor_username=actor.username if actor else "system",
        target_type="QUESTION",
        target_ref=question.public_id,
        details={
            "question_public_id": question.public_id,
            "investigation_id": investigation_id,
            "paper_id": paper_id,
            "previous_status": prev_status.value,
            "new_status": target_status.value,
            "reason": cleaned_reason,
            "timestamp": now.isoformat(),
        },
    )
    invalidate_question_pool_cache()
    return hist


def _compute_paper_state_snapshot(db: Session, paper: Paper) -> tuple[str, list[str], list[str], int]:
    """Inspect existing assignments, downloads, releases, and lock state cleanly."""
    assignments = list(
        db.scalars(
            select(CentreExamAssignment)
            .options(joinedload(CentreExamAssignment.exam_session))
            .where(CentreExamAssignment.paper_id == paper.id)
        )
        .unique()
        .all()
    )
    pkg_statuses: list[str] = []
    rel_statuses: list[str] = []
    has_completed = False
    has_released = False
    has_downloaded = False
    has_packaged = False
    revoked_now = 0

    for asgn in assignments:
        sess = asgn.exam_session
        if asgn.status == AssignmentStatus.COMPLETED or (
            sess is not None and sess.status == ExamSessionStatus.COMPLETED
        ):
            has_completed = True

        releases = list(
            db.scalars(
                select(AssignmentRelease).where(AssignmentRelease.assignment_id == asgn.id)
            ).all()
        )
        for r in releases:
            rel_statuses.append(r.status.value)
            if r.status == ReleaseStatus.DECRYPTED:
                has_released = True

        pkgs = list(
            db.scalars(
                select(ExamPackage).where(ExamPackage.assignment_id == asgn.id)
            ).all()
        )
        for p in pkgs:
            pkg_statuses.append(p.status.value)
            has_packaged = True
            dl = db.scalar(
                select(PackageDownload).where(
                    PackageDownload.package_id == p.id,
                    PackageDownload.status == PackageDownloadStatus.COMPLETED,
                )
            )
            if dl is not None:
                has_downloaded = True

    if paper.leak_status == "LEAK_LOCKED":
        state = "LOCKED"
    elif has_completed:
        state = "COMPLETED"
    elif has_released:
        state = "RELEASED"
    elif has_downloaded:
        state = "DOWNLOADED"
    elif has_packaged:
        state = "PACKAGED"
    elif assignments:
        state = "ASSIGNED"
    else:
        state = "GENERATED"

    return state, sorted(set(pkg_statuses)), sorted(set(rel_statuses)), revoked_now


def _collect_lineage_question_ids(db: Session, root_question_id: int) -> set[int]:
    """Follow replaces_question_id links (forward/backward) plus root ID so all linked versions are traced."""
    visited: set[int] = {root_question_id}
    frontier = [root_question_id]
    while frontier:
        cur = frontier.pop()
        q = db.get(Question, cur)
        if q is not None and q.replaces_question_id and q.replaces_question_id not in visited:
            visited.add(q.replaces_question_id)
            frontier.append(q.replaces_question_id)
        children = db.scalars(
            select(Question.id).where(Question.replaces_question_id == cur)
        ).all()
        for cid in children:
            if cid not in visited:
                visited.add(int(cid))
                frontier.append(int(cid))
    return visited


def _identify_and_revoke_affected_papers(
    db: Session,
    *,
    question: Question,
    case: LeakInvestigationCase | None,
    actor: User,
    reason: str,
) -> list[dict[str, object]]:
    """Record every affected paper and revoke unreleased packages via Phase 3A REVOKED semantics."""
    qids = _collect_lineage_question_ids(db, question.id)
    paper_rows = list(
        db.scalars(
            select(Paper)
            .join(PaperQuestion, PaperQuestion.paper_id == Paper.id)
            .where(PaperQuestion.question_id.in_(list(qids)))
            .order_by(Paper.id.asc())
        )
        .unique()
        .all()
    )
    latest_ver = db.scalar(
        select(func.max(QuestionVersionFingerprint.version_number)).where(
            QuestionVersionFingerprint.question_id == question.id
        )
    )
    now = utc_now()
    affected_out: list[dict[str, object]] = []

    for paper in paper_rows:
        # Revoke ONLY unreleased/non-completed packages; never touch completed/released papers or candidate answers!
        assignments = list(
            db.scalars(
                select(CentreExamAssignment)
                .options(joinedload(CentreExamAssignment.exam_session))
                .where(CentreExamAssignment.paper_id == paper.id)
            )
            .unique()
            .all()
        )
        revoked_count = 0
        revoked_pubs: list[str] = []
        for asgn in assignments:
            is_completed = asgn.status == AssignmentStatus.COMPLETED or (
                asgn.exam_session is not None
                and asgn.exam_session.status == ExamSessionStatus.COMPLETED
            )
            has_decrypted_release = (
                db.scalar(
                    select(AssignmentRelease.id).where(
                        AssignmentRelease.assignment_id == asgn.id,
                        AssignmentRelease.status == ReleaseStatus.DECRYPTED,
                    )
                )
                is not None
            )
            if is_completed or has_decrypted_release:
                # Released/completed exam packages, candidate answers, and results stay untouched
                continue

            unreleased_pkgs = list(
                db.scalars(
                    select(ExamPackage).where(
                        ExamPackage.assignment_id == asgn.id,
                        ExamPackage.status.notin_(
                            (PackageStatus.REVOKED, PackageStatus.SUPERSEDED)
                        ),
                    )
                ).all()
            )
            for pkg in unreleased_pkgs:
                pkg.status = PackageStatus.REVOKED
                pkg.is_current = False
                pkg.revoke_reason = f"Confirmed compromised question: {reason}"
                pkg.revoked_by = actor.id
                pkg.revoked_at = now
                pkg.updated_at = now
                invalidate_readiness_checks(
                    db,
                    assignment_id=pkg.assignment_id,
                    package_id=pkg.id,
                    reason=f"Compromised question quarantine ({question.public_id})",
                )
                revoked_count += 1
                revoked_pubs.append(pkg.public_id)

        if revoked_pubs:
            record_audit_event(
                db,
                event_type="PACKAGES_REVOKED",
                actor_user_id=actor.id,
                actor_username=actor.username,
                target_type="PAPER",
                target_ref=paper.public_id,
                details={
                    "question_public_id": question.public_id,
                    "investigation_public_id": case.public_id if case else None,
                    "package_public_ids": revoked_pubs,
                    "reason": reason,
                },
            )

        state_snap, pkg_statuses, rel_statuses, _ = _compute_paper_state_snapshot(db, paper)
        existing_link = db.scalar(
            select(CompromisedQuestionAffectedPaper).where(
                CompromisedQuestionAffectedPaper.question_id == question.id,
                CompromisedQuestionAffectedPaper.paper_id == paper.id,
            )
        )
        if existing_link is None:
            existing_link = CompromisedQuestionAffectedPaper(
                public_id=new_uuid(),
                question_id=question.id,
                investigation_id=case.id if case else None,
                paper_id=paper.id,
                question_version_number=int(latest_ver) if latest_ver is not None else None,
                paper_state_snapshot=state_snap,
                package_revoked_count=revoked_count,
                identified_by=actor.id,
                identified_at=now,
            )
            db.add(existing_link)
            db.flush()
            record_audit_event(
                db,
                event_type="AFFECTED_PAPER_IDENTIFIED",
                actor_user_id=actor.id,
                actor_username=actor.username,
                target_type="PAPER",
                target_ref=paper.public_id,
                details={
                    "question_public_id": question.public_id,
                    "investigation_public_id": case.public_id if case else None,
                    "paper_public_id": paper.public_id,
                    "paper_state_snapshot": state_snap,
                    "package_revoked_count": revoked_count,
                    "reason": reason,
                    "timestamp": now.isoformat(),
                },
            )
        else:
            existing_link.paper_state_snapshot = state_snap
            existing_link.package_revoked_count += revoked_count

        affected_out.append(
            {
                "public_id": existing_link.public_id,
                "paper_id": paper.id,
                "paper_public_id": paper.public_id,
                "question_version_number": existing_link.question_version_number,
                "paper_state_snapshot": state_snap,
                "paper_leak_status": paper.leak_status,
                "package_revoked_count": existing_link.package_revoked_count,
                "package_statuses": pkg_statuses,
                "release_statuses": rel_statuses,
                "identified_at": existing_link.identified_at,
            }
        )

    return affected_out


def confirm_leak_on_case(
    db: Session,
    *,
    case_public_id: str,
    disposition: str,
    reason: str,
    question_public_id: str | None,
    version_number: int | None,
    actor: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> dict[str, object]:
    """Admin step-up protected CONFIRM_LEAK action moving question to QUARANTINED or PERMANENTLY_BLOCKED."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can confirm leaked questions")

    stepup_service.require_valid_edit_token(
        db,
        admin=actor,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.INVESTIGATION,
        expected_target_ref=case_public_id,
    )

    case = db.scalar(
        select(LeakInvestigationCase)
        .options(
            joinedload(LeakInvestigationCase.primary_question).joinedload(Question.topic),
            joinedload(LeakInvestigationCase.primary_question).joinedload(Question.setter),
            joinedload(LeakInvestigationCase.primary_question).joinedload(Question.quarantiner),
            joinedload(LeakInvestigationCase.primary_question).joinedload(
                Question.permanently_blocker
            ),
        )
        .where(LeakInvestigationCase.public_id == case_public_id.strip())
    )
    if case is None:
        raise NotFoundError("Investigation case not found")

    target_disp = QuestionSecurityStatus(disposition)
    if target_disp not in {
        QuestionSecurityStatus.QUARANTINED,
        QuestionSecurityStatus.PERMANENTLY_BLOCKED,
    }:
        raise FieldValidationError(
            "disposition", "Disposition must be QUARANTINED or PERMANENTLY_BLOCKED"
        )

    q = case.primary_question
    if q is None:
        raise InvalidStateError("Investigation case has no primary question linked")

    if question_public_id and question_public_id.strip() != q.public_id:
        raise FieldValidationError(
            "question_public_id",
            "Specified question does not match the investigation case's primary question",
        )

    latest_ver = db.scalar(
        select(func.max(QuestionVersionFingerprint.version_number)).where(
            QuestionVersionFingerprint.question_id == q.id
        )
    )
    if version_number is not None:
        ver_exists = db.scalar(
            select(QuestionVersionFingerprint.id).where(
                QuestionVersionFingerprint.question_id == q.id,
                QuestionVersionFingerprint.version_number == version_number,
            )
        )
        if ver_exists is None:
            raise FieldValidationError(
                "version_number",
                "Specified question version does not exist on this question",
            )

    # Idempotent replay check: same case + same confirmation disposition already recorded
    prior_confirm = db.scalar(
        select(CompromisedQuestionHistory).where(
            CompromisedQuestionHistory.question_id == q.id,
            CompromisedQuestionHistory.investigation_id == case.id,
            CompromisedQuestionHistory.new_status == target_disp.value,
        )
    )
    if prior_confirm is not None and q.security_status == target_disp:
        affected_links = _serialize_affected_papers_for_question(db, q.id)
        approver_uname = (
            q.permanently_blocker.username
            if target_disp == QuestionSecurityStatus.PERMANENTLY_BLOCKED
            and q.permanently_blocker
            else (q.quarantiner.username if q.quarantiner else prior_confirm.actor_username)
        )
        confirmed_ts = (
            q.permanently_blocked_at
            if target_disp == QuestionSecurityStatus.PERMANENTLY_BLOCKED
            else q.quarantined_at
        ) or prior_confirm.created_at
        return {
            "question_public_id": q.public_id,
            "version_number": int(latest_ver) if latest_ver is not None else None,
            "version_fingerprint_status": "AVAILABLE" if latest_ver is not None else "NOT AVAILABLE",
            "topic_name": q.topic.name,
            "original_setter_username": q.setter.username,
            "investigation_reference": case.case_reference,
            "case_public_id": case.public_id,
            "security_status": q.security_status,
            "affected_papers": affected_links,
            "confirmed_at": confirmed_ts,
            "approving_admin_username": approver_uname,
            "reason": (
                q.permanently_blocked_reason
                if target_disp == QuestionSecurityStatus.PERMANENTLY_BLOCKED
                else q.quarantine_reason
            )
            or prior_confirm.reason,
            "idempotent_replay": True,
        }

    # Verify case workflow state (cannot confirm leak directly from NEEDS_INVESTIGATION or NEW)
    if case.status not in {
        InvestigationStatus.UNDER_INVESTIGATION,
        InvestigationStatus.SUSPECTED_SOURCE_IDENTIFIED,
    }:
        raise InvalidStateError(
            f"Investigation case must be UNDER_INVESTIGATION or SUSPECTED_SOURCE_IDENTIFIED before confirmation (current: {case.status.value})"
        )

    cleaned_reason = " ".join(reason.strip().split())
    if len(cleaned_reason) < 5:
        raise FieldValidationError(
            "reason", "Leak confirmation requires a written reason of at least 5 characters"
        )

    # Walk valid security state transitions deterministically
    if q.security_status == QuestionSecurityStatus.PERMANENTLY_BLOCKED:
        raise InvalidStateError("Question is already PERMANENTLY_BLOCKED and cannot change disposition")
    if q.security_status == QuestionSecurityStatus.REPLACED:
        raise InvalidStateError("Question is already REPLACED")

    if q.security_status == QuestionSecurityStatus.ACTIVE:
        transition_question_security_status(
            db,
            question=q,
            target_status=QuestionSecurityStatus.SUSPECTED,
            actor=actor,
            reason=f"Confirmation escalation: {cleaned_reason}",
            investigation_id=case.id,
            paper_id=case.primary_paper_id,
        )
    if q.security_status == QuestionSecurityStatus.SUSPECTED:
        transition_question_security_status(
            db,
            question=q,
            target_status=QuestionSecurityStatus.QUARANTINED,
            actor=actor,
            reason=cleaned_reason,
            investigation_id=case.id,
            paper_id=case.primary_paper_id,
        )
    if target_disp == QuestionSecurityStatus.PERMANENTLY_BLOCKED:
        transition_question_security_status(
            db,
            question=q,
            target_status=QuestionSecurityStatus.PERMANENTLY_BLOCKED,
            actor=actor,
            reason=cleaned_reason,
            investigation_id=case.id,
            paper_id=case.primary_paper_id,
        )

    now = utc_now()
    if case.status == InvestigationStatus.UNDER_INVESTIGATION:
        prev_case_status = case.status
        case.status = InvestigationStatus.SUSPECTED_SOURCE_IDENTIFIED
        case.suspected_source = f"Confirmed {target_disp.value}: {q.public_id}"
        case.updated_at = now
        db.add(
            LeakInvestigationStatusHistory(
                public_id=new_uuid(),
                case_id=case.id,
                from_status=prev_case_status,
                to_status=InvestigationStatus.SUSPECTED_SOURCE_IDENTIFIED,
                reason=cleaned_reason,
                changed_by=actor.id,
                changed_at=now,
            )
        )

    affected_links = _identify_and_revoke_affected_papers(
        db,
        question=q,
        case=case,
        actor=actor,
        reason=cleaned_reason,
    )

    from app.services import recovery_service

    recovery_service.create_recovery_cases_for_compromise(
        db,
        question=q,
        investigation=case,
        actor=actor,
    )

    confirmed_ts = (
        q.permanently_blocked_at
        if target_disp == QuestionSecurityStatus.PERMANENTLY_BLOCKED
        else q.quarantined_at
    ) or now

    db.commit()
    invalidate_question_pool_cache()

    return {
        "question_public_id": q.public_id,
        "version_number": int(latest_ver) if latest_ver is not None else None,
        "version_fingerprint_status": "AVAILABLE" if latest_ver is not None else "NOT AVAILABLE",
        "topic_name": q.topic.name,
        "original_setter_username": q.setter.username,
        "investigation_reference": case.case_reference,
        "case_public_id": case.public_id,
        "security_status": q.security_status,
        "affected_papers": affected_links,
        "confirmed_at": confirmed_ts,
        "approving_admin_username": actor.username,
        "reason": cleaned_reason,
        "idempotent_replay": False,
    }


def screen_question_against_blocked(
    db: Session,
    *,
    text: str,
    option_a: str,
    option_b: str,
    option_c: str,
    option_d: str,
    actor: User,
    ignore_question_id: int | None = None,
) -> tuple[str, str | None]:
    """Screen new/edited/replacement questions against QUARANTINED and PERMANENTLY_BLOCKED questions.

    - Exact hash / NFKC version fingerprint match -> REJECT (409 DuplicateQuestionError) + audit.
    - Near match above threshold -> FLAG for Admin review (never auto-block).
    """
    from app.services import investigation_service, question_service

    blocked_qs = list(
        db.scalars(
            select(Question).where(
                Question.security_status.in_(
                    (
                        QuestionSecurityStatus.QUARANTINED,
                        QuestionSecurityStatus.PERMANENTLY_BLOCKED,
                    )
                )
            )
        ).all()
    )
    if ignore_question_id is not None:
        blocked_qs = [q for q in blocked_qs if q.id != ignore_question_id]
    if not blocked_qs:
        return "NONE", None

    blocked_ids = [q.id for q in blocked_qs]
    blocked_by_id = {q.id: q for q in blocked_qs}

    norm_hash = question_service.compute_question_normalized_hash(
        text=text,
        option_a=option_a,
        option_b=option_b,
        option_c=option_c,
        option_d=option_d,
    )
    exact_text_sha = question_service.compute_exact_text_sha256(text)
    exact_full_sha = question_service.compute_exact_full_sha256(
        text=text,
        option_a=option_a,
        option_b=option_b,
        option_c=option_c,
        option_d=option_d,
    )

    for bq in blocked_qs:
        if bq.normalized_hash == norm_hash:
            record_audit_event(
                db,
                event_type="COMPROMISED_QUESTION_GENERATION_REJECTED",
                actor_user_id=actor.id,
                actor_username=actor.username,
                target_type="QUESTION",
                target_ref=bq.public_id,
                details={
                    "blocked_question_public_id": bq.public_id,
                    "previous_status": bq.security_status.value,
                    "new_status": bq.security_status.value,
                    "reason": "EXACT_NORMALIZED_HASH_MATCH",
                },
            )
            db.commit()
            raise DuplicateQuestionError(
                "Submitted content matches a compromised/blocked question fingerprint and was rejected"
            )

    fp_match = db.scalar(
        select(QuestionVersionFingerprint).where(
            QuestionVersionFingerprint.question_id.in_(blocked_ids),
            (QuestionVersionFingerprint.normalized_text_sha256 == exact_text_sha)
            | (QuestionVersionFingerprint.normalized_full_sha256 == exact_full_sha),
        )
    )
    if fp_match is not None:
        bq = blocked_by_id[fp_match.question_id]
        record_audit_event(
            db,
            event_type="COMPROMISED_QUESTION_GENERATION_REJECTED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="QUESTION",
            target_ref=bq.public_id,
            details={
                "blocked_question_public_id": bq.public_id,
                "version_number": fp_match.version_number,
                "previous_status": bq.security_status.value,
                "new_status": bq.security_status.value,
                "reason": "EXACT_VERSION_FINGERPRINT_MATCH",
            },
        )
        db.commit()
        raise DuplicateQuestionError(
            "Submitted content matches a compromised question version fingerprint and was rejected"
        )

    # Near-match derivative screening (flag for Admin review; never auto-block)
    settings = get_settings()
    threshold = settings.leak_near_match_threshold
    submitted_opts = [option_a, option_b, option_c, option_d]
    flagged_matches: list[dict[str, object]] = []

    latest_ver_by_qid: dict[int, int] = {}
    for qid, max_ver in db.execute(
        select(
            QuestionVersionFingerprint.question_id,
            func.max(QuestionVersionFingerprint.version_number),
        )
        .where(QuestionVersionFingerprint.question_id.in_(blocked_ids))
        .group_by(QuestionVersionFingerprint.question_id)
    ).all():
        latest_ver_by_qid[int(qid)] = int(max_ver)

    for bq in blocked_qs:
        char_score = investigation_service.compute_near_char_score(text, bq.text)
        tok_score = investigation_service.compute_near_token_set_score(text, bq.text)
        opt_score = investigation_service.compute_near_option_score(
            submitted_opts, (bq.option_a, bq.option_b, bq.option_c, bq.option_d)
        )
        best_method, best_score = max(
            [("NEAR_CHAR", char_score), ("NEAR_TOKEN_SET", tok_score), ("NEAR_OPTION", opt_score)],
            key=lambda item: item[1],
        )
        if best_score >= threshold:
            ver_num = latest_ver_by_qid.get(bq.id)
            flagged_matches.append(
                {
                    "blocked_question_public_id": bq.public_id,
                    "blocked_security_status": bq.security_status.value,
                    "match_method": best_method,
                    "similarity_score": round(best_score, 4),
                    "threshold_used": threshold,
                    "version_number": ver_num,
                    "version_fingerprint_status": "AVAILABLE" if ver_num is not None else "NOT AVAILABLE",
                }
            )

    if flagged_matches:
        record_audit_event(
            db,
            event_type="QUESTION_DERIVATIVE_FLAGGED",
            actor_user_id=actor.id,
            actor_username=actor.username,
            target_type="QUESTION",
            target_ref=str(flagged_matches[0]["blocked_question_public_id"]),
            details={
                "reason_code": "DERIVATIVE_NEAR_MATCH_FLAG",
                "matched_count": len(flagged_matches),
                "top_method": flagged_matches[0]["match_method"],
                "top_score": flagged_matches[0]["similarity_score"],
                "investigation_flag": "NEEDS_INVESTIGATION",
            },
        )
        return "FLAGGED", json.dumps(flagged_matches, sort_keys=True)

    return "NONE", None


def clear_replacement_duplicate_flag(
    db: Session,
    *,
    replacement_public_id: str,
    reason: str,
    actor: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> Question:
    """Admin step-up protected human review clearing a derivative duplicate flag on a replacement question."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can clear derivative duplicate flags")
    stepup_service.require_valid_edit_token(
        db,
        admin=actor,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.INVESTIGATION,
        expected_target_ref=replacement_public_id,
    )
    q = db.scalar(
        select(Question)
        .options(joinedload(Question.topic), joinedload(Question.setter))
        .where(Question.public_id == replacement_public_id.strip())
    )
    if q is None:
        raise NotFoundError("Question not found")
    if q.duplicate_flag_status != "FLAGGED":
        raise InvalidStateError("Question does not have an unreviewed duplicate flag")

    cleaned_reason = " ".join(reason.strip().split())
    if len(cleaned_reason) < 5:
        raise FieldValidationError("reason", "Written review reason (>=5 chars) is required")

    now = utc_now()
    q.duplicate_flag_status = "CLEARED"
    q.duplicate_flag_cleared_by = actor.id
    q.duplicate_flag_cleared_at = now
    q.duplicate_flag_clear_reason = cleaned_reason
    q.updated_at = now

    record_audit_event(
        db,
        event_type="QUESTION_DUPLICATE_FLAG_CLEARED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="QUESTION",
        target_ref=q.public_id,
        details={"reason": cleaned_reason, "timestamp": now.isoformat()},
    )
    db.commit()
    invalidate_question_pool_cache()
    return q


def approve_compromised_replacement(
    db: Session,
    *,
    replacement_public_id: str,
    reason: str,
    actor: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> dict[str, object]:
    """Admin step-up approval of replacement question, permanently blocking the original compromised question."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can approve replacement questions")

    stepup_service.require_valid_edit_token(
        db,
        admin=actor,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.INVESTIGATION,
        expected_target_ref=replacement_public_id,
    )

    rep = db.scalar(
        select(Question)
        .options(joinedload(Question.topic), joinedload(Question.setter))
        .where(Question.public_id == replacement_public_id.strip())
    )
    if rep is None:
        raise NotFoundError("Replacement question not found")
    if rep.replaces_question_id is None:
        raise InvalidStateError("Question does not reference any compromised question via replaces_question_id")
    if rep.id == rep.replaces_question_id:
        raise InvalidStateError("Replacement question must be a different record")
    if rep.setter_id == actor.id:
        raise ForbiddenError("Administrators cannot approve replacement questions they authored")
    if rep.duplicate_flag_status == "FLAGGED":
        raise InvalidStateError(
            "Replacement approval is blocked while an unreviewed derivative/duplicate flag exists"
        )
    if rep.status == QuestionStatus.APPROVED:
        raise InvalidStateError("Replacement question is already APPROVED")
    if rep.status != QuestionStatus.PENDING:
        raise InvalidStateError(f"Only PENDING replacements can be approved (current: {rep.status.value})")

    orig = db.scalar(
        select(Question)
        .options(joinedload(Question.topic), joinedload(Question.setter))
        .where(Question.id == rep.replaces_question_id)
    )
    if orig is None:
        raise NotFoundError("Referenced compromised question not found")

    cleaned_reason = " ".join(reason.strip().split())
    if len(cleaned_reason) < 5:
        raise FieldValidationError("reason", "Written approval reason (>=5 chars) is required")

    now = utc_now()
    rep.status = QuestionStatus.APPROVED
    rep.security_status = QuestionSecurityStatus.ACTIVE
    rep.reviewed_by = actor.id
    rep.reviewed_at = now
    rep.rejection_reason = None
    rep.replacement_approval_reason = cleaned_reason
    rep.updated_at = now

    # Ensure original question reaches PERMANENTLY_BLOCKED and never returns to ACTIVE
    if orig.security_status == QuestionSecurityStatus.ACTIVE:
        transition_question_security_status(
            db,
            question=orig,
            target_status=QuestionSecurityStatus.SUSPECTED,
            actor=actor,
            reason=f"Replacement approved ({rep.public_id}): {cleaned_reason}",
        )
    if orig.security_status == QuestionSecurityStatus.SUSPECTED:
        transition_question_security_status(
            db,
            question=orig,
            target_status=QuestionSecurityStatus.QUARANTINED,
            actor=actor,
            reason=f"Replacement approved ({rep.public_id}): {cleaned_reason}",
        )
    if orig.security_status == QuestionSecurityStatus.QUARANTINED:
        transition_question_security_status(
            db,
            question=orig,
            target_status=QuestionSecurityStatus.PERMANENTLY_BLOCKED,
            actor=actor,
            reason=f"Permanently blocked upon replacement approval ({rep.public_id}): {cleaned_reason}",
        )

    record_audit_event(
        db,
        event_type="QUESTION_REPLACEMENT_APPROVED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="QUESTION",
        target_ref=rep.public_id,
        details={
            "question_public_id": rep.public_id,
            "replaces_question_public_id": orig.public_id,
            "previous_status": QuestionStatus.PENDING.value,
            "new_status": QuestionStatus.APPROVED.value,
            "original_security_status": orig.security_status.value,
            "reason": cleaned_reason,
            "timestamp": now.isoformat(),
        },
    )
    db.commit()
    invalidate_question_pool_cache()

    return {
        "replacement_public_id": rep.public_id,
        "replacement_status": rep.status.value,
        "replacement_security_status": rep.security_status.value,
        "original_question_public_id": orig.public_id,
        "original_security_status": orig.security_status.value,
        "approving_admin_username": actor.username,
        "reason": cleaned_reason,
    }


def reject_compromised_replacement(
    db: Session,
    *,
    replacement_public_id: str,
    reason: str,
    actor: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> Question:
    """Admin step-up rejection of a replacement question with mandatory written reason."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can reject replacement questions")

    stepup_service.require_valid_edit_token(
        db,
        admin=actor,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.INVESTIGATION,
        expected_target_ref=replacement_public_id,
    )

    rep = db.scalar(
        select(Question)
        .options(joinedload(Question.topic), joinedload(Question.setter))
        .where(Question.public_id == replacement_public_id.strip())
    )
    if rep is None:
        raise NotFoundError("Replacement question not found")
    if rep.status == QuestionStatus.APPROVED:
        raise InvalidStateError("Approved questions cannot be rejected")
    if rep.status != QuestionStatus.PENDING:
        raise InvalidStateError(f"Only PENDING replacements can be rejected (current: {rep.status.value})")

    cleaned_reason = " ".join(reason.strip().split())
    if len(cleaned_reason) < 5:
        raise FieldValidationError("reason", "Written rejection reason (>=5 chars) is required")

    now = utc_now()
    rep.status = QuestionStatus.REJECTED
    rep.reviewed_by = actor.id
    rep.reviewed_at = now
    rep.rejection_reason = cleaned_reason
    rep.updated_at = now

    record_audit_event(
        db,
        event_type="QUESTION_REPLACEMENT_REJECTED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="QUESTION",
        target_ref=rep.public_id,
        details={
            "question_public_id": rep.public_id,
            "previous_status": QuestionStatus.PENDING.value,
            "new_status": QuestionStatus.REJECTED.value,
            "reason": cleaned_reason,
            "timestamp": now.isoformat(),
        },
    )
    db.commit()
    return rep


def clear_false_alarm_question_security(
    db: Session,
    *,
    question_public_id: str,
    reason: str,
    actor: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> Question:
    """Admin step-up clearance SUSPECTED -> ACTIVE or QUARANTINED -> ACTIVE with mandatory written reason."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can clear question security status")
    stepup_service.require_valid_edit_token(
        db,
        admin=actor,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.INVESTIGATION,
        expected_target_ref=question_public_id,
    )
    q = db.scalar(
        select(Question)
        .options(joinedload(Question.topic), joinedload(Question.setter))
        .where(Question.public_id == question_public_id.strip())
    )
    if q is None:
        raise NotFoundError("Question not found")
    if q.security_status == QuestionSecurityStatus.PERMANENTLY_BLOCKED:
        raise InvalidStateError("PERMANENTLY_BLOCKED questions can never return to ACTIVE")
    if q.security_status not in {
        QuestionSecurityStatus.SUSPECTED,
        QuestionSecurityStatus.QUARANTINED,
    }:
        raise InvalidStateError(
            f"Only SUSPECTED or QUARANTINED questions can be cleared to ACTIVE (current: {q.security_status.value})"
        )

    transition_question_security_status(
        db,
        question=q,
        target_status=QuestionSecurityStatus.ACTIVE,
        actor=actor,
        reason=reason,
        clear_false_alarm_metadata=True,
    )
    db.commit()
    invalidate_question_pool_cache()
    return q


def permanently_block_question(
    db: Session,
    *,
    question_public_id: str,
    reason: str,
    actor: User,
    ctx: SessionContext,
    raw_edit_token: str | None,
) -> Question:
    """Admin step-up escalation QUARANTINED -> PERMANENTLY_BLOCKED with mandatory written reason."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can permanently block questions")
    stepup_service.require_valid_edit_token(
        db,
        admin=actor,
        ctx=ctx,
        raw_token=raw_edit_token,
        expected_scope=StepupScopeType.INVESTIGATION,
        expected_target_ref=question_public_id,
    )
    q = db.scalar(
        select(Question)
        .options(joinedload(Question.topic), joinedload(Question.setter))
        .where(Question.public_id == question_public_id.strip())
    )
    if q is None:
        raise NotFoundError("Question not found")
    if q.security_status != QuestionSecurityStatus.QUARANTINED:
        raise InvalidStateError(
            f"Only QUARANTINED questions can transition to PERMANENTLY_BLOCKED (current: {q.security_status.value})"
        )
    transition_question_security_status(
        db,
        question=q,
        target_status=QuestionSecurityStatus.PERMANENTLY_BLOCKED,
        actor=actor,
        reason=reason,
    )
    _identify_and_revoke_affected_papers(
        db,
        question=q,
        case=None,
        actor=actor,
        reason=" ".join(reason.strip().split()),
    )

    from app.services import recovery_service

    recovery_service.create_recovery_cases_for_compromise(
        db,
        question=q,
        investigation=None,
        actor=actor,
    )

    db.commit()
    invalidate_question_pool_cache()
    return q


def check_setter_question_availability(
    db: Session,
    *,
    question_public_id: str,
    setter: User,
    paper_public_id: str | None = None,
) -> dict[str, object]:
    """Setter-facing generation availability check. Rejects compromised questions with safe message only."""
    q = db.scalar(
        select(Question).where(Question.public_id == question_public_id.strip())
    )
    if q is None:
        raise NotFoundError("Question not found")
    if setter.role == UserRole.SETTER and q.setter_id != setter.id:
        raise ForbiddenError("You are not authorized to access another setter's question")

    ok, _why = is_question_eligible_for_generation(db, q)
    if not ok and q.security_status != QuestionSecurityStatus.ACTIVE:
        record_audit_event(
            db,
            event_type="COMPROMISED_QUESTION_GENERATION_REJECTED",
            actor_user_id=setter.id,
            actor_username=setter.username,
            target_type="QUESTION",
            target_ref=q.public_id,
            details={
                "paper_public_id": paper_public_id,
                "previous_status": q.security_status.value,
                "new_status": q.security_status.value,
                "reason": "setter_availability_check_restricted",
            },
        )
        db.commit()
        raise ForbiddenError(SETTER_RESTRICTED_MESSAGE)

    return {
        "question_public_id": q.public_id,
        "security_status": q.security_status,
        "eligible": ok,
        "message": None if ok else SETTER_RESTRICTED_MESSAGE,
    }


def _serialize_affected_papers_for_question(
    db: Session, question_id: int
) -> list[dict[str, object]]:
    links = list(
        db.scalars(
            select(CompromisedQuestionAffectedPaper)
            .options(joinedload(CompromisedQuestionAffectedPaper.paper))
            .where(CompromisedQuestionAffectedPaper.question_id == question_id)
            .order_by(CompromisedQuestionAffectedPaper.id.asc())
        ).all()
    )
    results: list[dict[str, object]] = []
    for link in links:
        state_now, pkg_statuses, rel_statuses, _ = _compute_paper_state_snapshot(
            db, link.paper
        )
        results.append(
            {
                "public_id": link.public_id,
                "paper_id": link.paper_id,
                "paper_public_id": link.paper.public_id,
                "question_version_number": link.question_version_number,
                "paper_state_snapshot": state_now,
                "paper_leak_status": link.paper.leak_status,
                "package_revoked_count": link.package_revoked_count,
                "package_statuses": pkg_statuses,
                "release_statuses": rel_statuses,
                "identified_at": link.identified_at,
            }
        )
    return results


def get_compromised_overview(db: Session) -> dict[str, int]:
    all_q = list(db.scalars(select(Question)).all())
    affected_papers_count = int(
        db.scalar(
            select(func.count(func.distinct(CompromisedQuestionAffectedPaper.paper_id)))
        )
        or 0
    )
    pending_reps = sum(
        1
        for q in all_q
        if q.replaces_question_id is not None and q.status == QuestionStatus.PENDING
    )
    flagged_dups = sum(1 for q in all_q if q.duplicate_flag_status == "FLAGGED")
    return {
        "suspected_count": sum(
            1 for q in all_q if q.security_status == QuestionSecurityStatus.SUSPECTED
        ),
        "quarantined_count": sum(
            1 for q in all_q if q.security_status == QuestionSecurityStatus.QUARANTINED
        ),
        "permanently_blocked_count": sum(
            1
            for q in all_q
            if q.security_status == QuestionSecurityStatus.PERMANENTLY_BLOCKED
        ),
        "replaced_count": sum(
            1 for q in all_q if q.security_status == QuestionSecurityStatus.REPLACED
        ),
        "pending_replacements_count": pending_reps,
        "flagged_duplicates_count": flagged_dups,
        "affected_papers_count": affected_papers_count,
    }


def list_compromised_questions(
    db: Session,
    *,
    security_status: QuestionSecurityStatus | None = None,
    topic_id: int | None = None,
    setter: str | None = None,
    date_from: str | None = None,
    paper_public_id: str | None = None,
) -> list[dict[str, object]]:
    stmt = (
        select(Question)
        .options(
            joinedload(Question.topic),
            joinedload(Question.setter),
            joinedload(Question.quarantiner),
            joinedload(Question.permanently_blocker),
        )
        .where(
            (Question.security_status != QuestionSecurityStatus.ACTIVE)
            | (Question.duplicate_flag_status == "FLAGGED")
            | (Question.replaces_question_id.is_not(None))
        )
        .order_by(Question.updated_at.desc(), Question.id.desc())
    )
    if security_status is not None:
        stmt = stmt.where(Question.security_status == security_status)
    if topic_id is not None:
        stmt = stmt.where(Question.topic_id == topic_id)
    rows = list(db.scalars(stmt).unique().all())

    results: list[dict[str, object]] = []
    for q in rows:
        if setter and q.setter.username.lower() != setter.strip().lower():
            continue
        ts_ref = q.quarantined_at or q.permanently_blocked_at or q.updated_at
        if date_from and ts_ref.date().isoformat() < date_from.strip():
            continue

        affected_count = int(
            db.scalar(
                select(func.count(CompromisedQuestionAffectedPaper.id)).where(
                    CompromisedQuestionAffectedPaper.question_id == q.id
                )
            )
            or 0
        )
        if paper_public_id:
            match_paper = db.scalar(
                select(CompromisedQuestionAffectedPaper.id)
                .join(Paper, CompromisedQuestionAffectedPaper.paper_id == Paper.id)
                .where(
                    CompromisedQuestionAffectedPaper.question_id == q.id,
                    Paper.public_id == paper_public_id.strip(),
                )
            )
            in_paper_row = db.scalar(
                select(PaperQuestion.paper_id)
                .join(Paper, PaperQuestion.paper_id == Paper.id)
                .where(
                    PaperQuestion.question_id == q.id,
                    Paper.public_id == paper_public_id.strip(),
                )
            )
            if match_paper is None and in_paper_row is None:
                continue

        latest_ver = db.scalar(
            select(func.max(QuestionVersionFingerprint.version_number)).where(
                QuestionVersionFingerprint.question_id == q.id
            )
        )
        case = db.scalar(
            select(LeakInvestigationCase)
            .where(LeakInvestigationCase.primary_question_id == q.id)
            .order_by(LeakInvestigationCase.id.desc())
            .limit(1)
        )
        reps = list(
            db.scalars(
                select(Question).where(Question.replaces_question_id == q.id)
            ).all()
        )
        pending_rep = sum(1 for r in reps if r.status == QuestionStatus.PENDING)
        approved_rep = sum(1 for r in reps if r.status == QuestionStatus.APPROVED)
        if approved_rep > 0:
            rep_status = "APPROVED"
        elif pending_rep > 0:
            rep_status = "PENDING_REVIEW"
        elif reps:
            rep_status = reps[-1].status.value
        else:
            rep_status = "NONE"

        results.append(
            {
                "question_public_id": q.public_id,
                "topic_id": q.topic_id,
                "topic_name": q.topic.name,
                "difficulty": q.difficulty.value,
                "setter_username": q.setter.username,
                "latest_version_number": int(latest_ver) if latest_ver is not None else None,
                "version_fingerprint_status": "AVAILABLE" if latest_ver is not None else "NOT AVAILABLE",
                "investigation_public_id": case.public_id if case else None,
                "investigation_reference": case.case_reference if case else None,
                "question_status": q.status,
                "security_status": q.security_status,
                "quarantined_at": q.quarantined_at,
                "approving_admin_username": q.quarantiner.username if q.quarantiner else None,
                "quarantine_reason": q.quarantine_reason,
                "permanently_blocked_at": q.permanently_blocked_at,
                "permanently_blocked_by_username": (
                    q.permanently_blocker.username if q.permanently_blocker else None
                ),
                "replacement_status": rep_status,
                "pending_replacements_count": pending_rep,
                "affected_papers_count": affected_count,
                "duplicate_flag_status": q.duplicate_flag_status,
            }
        )
    return results


def get_compromised_question_detail(
    db: Session, *, question_public_id: str
) -> dict[str, object]:
    from app.services import investigation_service

    q = db.scalar(
        select(Question)
        .options(
            joinedload(Question.topic),
            joinedload(Question.setter),
            joinedload(Question.quarantiner),
            joinedload(Question.permanently_blocker),
        )
        .where(Question.public_id == question_public_id.strip())
    )
    if q is None:
        raise NotFoundError("Question not found")

    summary_list = list_compromised_questions(db)
    summary = next(
        (item for item in summary_list if item["question_public_id"] == q.public_id),
        None,
    )
    if summary is None:
        latest_ver = db.scalar(
            select(func.max(QuestionVersionFingerprint.version_number)).where(
                QuestionVersionFingerprint.question_id == q.id
            )
        )
        summary = {
            "question_public_id": q.public_id,
            "topic_id": q.topic_id,
            "topic_name": q.topic.name,
            "difficulty": q.difficulty.value,
            "setter_username": q.setter.username,
            "latest_version_number": int(latest_ver) if latest_ver is not None else None,
            "version_fingerprint_status": "AVAILABLE" if latest_ver is not None else "NOT AVAILABLE",
            "investigation_public_id": None,
            "investigation_reference": None,
            "question_status": q.status,
            "security_status": q.security_status,
            "quarantined_at": q.quarantined_at,
            "approving_admin_username": q.quarantiner.username if q.quarantiner else None,
            "quarantine_reason": q.quarantine_reason,
            "permanently_blocked_at": q.permanently_blocked_at,
            "permanently_blocked_by_username": (
                q.permanently_blocker.username if q.permanently_blocker else None
            ),
            "replacement_status": "NONE",
            "pending_replacements_count": 0,
            "affected_papers_count": 0,
            "duplicate_flag_status": q.duplicate_flag_status,
        }

    provenance = investigation_service.get_question_provenance(
        db, question_public_id=q.public_id
    )
    cases = list(
        db.scalars(
            select(LeakInvestigationCase)
            .where(LeakInvestigationCase.primary_question_id == q.id)
            .order_by(LeakInvestigationCase.id.desc())
        ).all()
    )
    case_ids = [c.id for c in cases]
    investigations_out = [
        {
            "public_id": c.public_id,
            "case_reference": c.case_reference,
            "status": c.status.value,
            "opened_via": c.opened_via,
            "created_at": c.created_at.isoformat(),
        }
        for c in cases
    ]

    ev_rows = (
        list(
            db.scalars(
                select(LeakInvestigationEvidence)
                .options(joinedload(LeakInvestigationEvidence.uploader))
                .where(LeakInvestigationEvidence.case_id.in_(case_ids))
                .order_by(LeakInvestigationEvidence.id.desc())
            ).all()
        )
        if case_ids
        else []
    )
    evidence_refs = [
        {
            "public_id": e.public_id,
            "case_id": e.case_id,
            "evidence_type": e.evidence_type.value,
            "title": e.title,
            "sha256_hex": e.sha256_hex,
            "encrypted_at_rest": bool(e.storage_rel_path),
            "uploaded_by_username": e.uploader.username,
            "created_at": e.created_at.isoformat(),
        }
        for e in ev_rows
    ]

    hist_rows = list(
        db.scalars(
            select(CompromisedQuestionHistory)
            .options(
                joinedload(CompromisedQuestionHistory.investigation),
                joinedload(CompromisedQuestionHistory.paper),
            )
            .where(CompromisedQuestionHistory.question_id == q.id)
            .order_by(CompromisedQuestionHistory.id.asc())
        ).all()
    )
    history_out = [
        {
            "public_id": h.public_id,
            "previous_status": h.previous_status,
            "new_status": h.new_status,
            "actor_username": h.actor_username,
            "investigation_public_id": h.investigation.public_id if h.investigation else None,
            "investigation_reference": h.investigation.case_reference if h.investigation else None,
            "paper_public_id": h.paper.public_id if h.paper else None,
            "reason": h.reason,
            "created_at": h.created_at,
        }
        for h in hist_rows
    ]

    rep_rows = list(
        db.scalars(
            select(Question)
            .options(
                joinedload(Question.topic),
                joinedload(Question.setter),
                joinedload(Question.reviewer),
                joinedload(Question.duplicate_clearer),
            )
            .where(Question.replaces_question_id == q.id)
            .order_by(Question.id.desc())
        ).all()
    )
    reps_out: list[dict[str, object]] = []
    for r in rep_rows:
        dup_matches = (
            json.loads(r.duplicate_flag_details_json)
            if r.duplicate_flag_details_json
            else []
        )
        dup_out = (
            {
                "status": r.duplicate_flag_status,
                "matches": dup_matches,
                "cleared_by_username": r.duplicate_clearer.username if r.duplicate_clearer else None,
                "cleared_at": r.duplicate_flag_cleared_at,
                "clear_reason": r.duplicate_flag_clear_reason,
            }
            if r.duplicate_flag_status != "NONE" or dup_matches
            else None
        )
        reps_out.append(
            {
                "public_id": r.public_id,
                "status": r.status,
                "security_status": r.security_status,
                "setter_username": r.setter.username,
                "topic_name": r.topic.name,
                "difficulty": r.difficulty.value,
                "duplicate_flag_status": r.duplicate_flag_status,
                "duplicate_flag_details": dup_out,
                "reviewer_username": r.reviewer.username if r.reviewer else None,
                "reviewed_at": r.reviewed_at,
                "replacement_approval_reason": r.replacement_approval_reason,
                "rejection_reason": r.rejection_reason,
                "created_at": r.created_at,
            }
        )

    audit_rows = list(
        db.scalars(
            select(AuditLog)
            .where(
                (AuditLog.target_ref == q.public_id)
                | (AuditLog.details_json.contains(q.public_id))
            )
            .order_by(AuditLog.id.desc())
            .limit(40)
        ).all()
    )
    audit_out = [
        {
            "event_type": row.event_type,
            "actor_username": row.actor_username,
            "target_type": row.target_type,
            "target_ref": row.target_ref,
            "details": json.loads(row.details_json),
            "created_at": row.created_at.isoformat(),
        }
        for row in audit_rows
    ]

    return {
        **summary,
        "provenance": provenance,
        "investigations": investigations_out,
        "evidence_references": evidence_refs,
        "affected_papers": _serialize_affected_papers_for_question(db, q.id),
        "status_history": history_out,
        "replacements": reps_out,
        "related_audit_events": audit_out,
        "quarantine_limitation_notice": QUARANTINE_LIMITATION_NOTICE,
    }
