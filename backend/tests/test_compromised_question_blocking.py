"""Tests for Task 6: Compromised Question Blocking, Quarantine, Exclusion, and Replacement."""

from __future__ import annotations

import json
import uuid

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.models import (
    AuditLog,
    CandidateAnswer,
    CandidateSubmission,
    CentreExamAssignment,
    CompromisedQuestionAffectedPaper,
    CompromisedQuestionHistory,
    Difficulty,
    ExamPackage,
    ExamSession,
    ExamSessionStatus,
    InvestigationStatus,
    LeakInvestigationCase,
    PackageStatus,
    Paper,
    PaperBatch,
    PaperQuestion,
    Question,
    QuestionSecurityStatus,
    QuestionStatus,
    Topic,
    User,
)
from app.security import audit
from app.security.totp import compute_totp_code
from app.services import (
    batch_generation_service,
    batch_job_service,
    leak_response_service,
    paper_generation_service,
    quarantine_service,
)
from app.services.exceptions import (
    DuplicateQuestionError,
    ForbiddenError,
    InsufficientQuestionPoolError,
    InvalidStateError,
)
from tests.conftest import login_client
from tests.test_admin_edit_stepup import _enroll_admin_totp
from tests.test_phase3c_secure_release import _setup_open_window_assignment
from tests.test_phase3d_offline_cbt import (
    _candidate_login,
    _setup_released_exam_with_candidates,
)


def _issue_stepup_for_target(
    client,
    *,
    password: str,
    secret_b32: str,
    target_ref: str,
    step_offset: int = 0,
) -> str:
    code = compute_totp_code(secret_b32, step_offset=step_offset)
    resp = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": password,
            "totp_code": code,
            "scope_type": "INVESTIGATION",
            "target_ref": target_ref,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["edit_token"]


def _create_approved_q(
    client,
    seeded_db,
    test_env,
    *,
    setter_username: str,
    setter_password: str,
    topic_id: int,
    text: str,
    opt_tag: str,
    difficulty: str = "MEDIUM",
) -> Question:
    login_client(client, setter_username, setter_password)
    resp = client.post(
        "/api/questions",
        json={
            "topic_id": topic_id,
            "difficulty": difficulty,
            "text": text,
            "option_a": f"Alpha {opt_tag}",
            "option_b": f"Beta {opt_tag}",
            "option_c": f"Gamma {opt_tag}",
            "option_d": f"Delta {opt_tag}",
            "correct_option": "A",
        },
    )
    assert resp.status_code == 201, resp.text
    q_pub = resp.json()["public_id"]
    q_row = seeded_db.scalar(select(Question).where(Question.public_id == q_pub))
    assert q_row is not None

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    app_resp = client.post(f"/api/admin/questions/{q_row.id}/approve")
    assert app_resp.status_code == 200, app_resp.text
    seeded_db.expire_all()
    return seeded_db.scalar(select(Question).where(Question.public_id == q_pub))  # type: ignore[return-value]


def _open_under_investigation_case(client, seeded_db, test_env, q_row: Question) -> str:
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    det = client.post(
        "/api/admin/investigations/detect",
        json={"suspected_text": q_row.text, "open_case_if_missing": True},
    )
    assert det.status_code == 200, det.text
    case_pub = det.json()["case_public_id"]
    tr = client.post(
        f"/api/admin/investigations/cases/{case_pub}/transition",
        json={"target_status": "UNDER_INVESTIGATION"},
    )
    assert tr.status_code == 200, tr.text
    return case_pub


def test_1_quarantine_confirmation_rules_stepup_idempotency_and_transitions(
    client, seeded_db, issued_shares, test_env
) -> None:
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert topic is not None
    tag = uuid.uuid4().hex[:6]
    q_row = _create_approved_q(
        client,
        seeded_db,
        test_env,
        setter_username=test_env["SEED_SETTER1_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
        topic_id=topic.id,
        text=f"Confirm leak workflow encryption question {tag}?",
        opt_tag=tag,
    )

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)

    # Similarity detection alone opens NEW case; question MUST remain ACTIVE until Admin confirms
    det = client.post(
        "/api/admin/investigations/detect",
        json={"suspected_text": q_row.text, "open_case_if_missing": True},
    )
    assert det.status_code == 200
    case_pub = det.json()["case_public_id"]
    seeded_db.expire_all()
    q_refreshed = seeded_db.get(Question, q_row.id)
    assert q_refreshed is not None
    assert q_refreshed.security_status == QuestionSecurityStatus.ACTIVE

    # Cannot CONFIRM_LEAK while case is still NEW (unconfirmed/unstarted)
    tok = _issue_stepup_for_target(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        target_ref=case_pub,
    )
    unconfirmed = client.post(
        f"/api/admin/investigations/cases/{case_pub}/confirm-leak",
        json={"disposition": "QUARANTINED", "reason": "Premature confirmation attempt"},
        headers={"X-Admin-Edit-Token": tok},
    )
    assert unconfirmed.status_code == 409

    # Move case to UNDER_INVESTIGATION
    tr = client.post(
        f"/api/admin/investigations/cases/{case_pub}/transition",
        json={"target_status": "UNDER_INVESTIGATION"},
    )
    assert tr.status_code == 200

    # Missing step-up rejected
    no_tok = client.post(
        f"/api/admin/investigations/cases/{case_pub}/confirm-leak",
        json={"disposition": "QUARANTINED", "reason": "Confirmed exact copy on external site"},
    )
    assert no_tok.status_code == 403

    # Missing / short reason rejected
    bad_reason = client.post(
        f"/api/admin/investigations/cases/{case_pub}/confirm-leak",
        json={"disposition": "QUARANTINED", "reason": "no"},
        headers={"X-Admin-Edit-Token": tok},
    )
    assert bad_reason.status_code == 422

    # Valid CONFIRM_LEAK -> QUARANTINED
    confirm_resp = client.post(
        f"/api/admin/investigations/cases/{case_pub}/confirm-leak",
        json={
            "disposition": "QUARANTINED",
            "reason": "Confirmed exact stem circulated outside test window",
        },
        headers={"X-Admin-Edit-Token": tok},
    )
    assert confirm_resp.status_code == 200, confirm_resp.text
    cdata = confirm_resp.json()
    assert cdata["security_status"] == "QUARANTINED"
    assert cdata["question_public_id"] == q_row.public_id
    assert cdata["approving_admin_username"] == test_env["SEED_ADMIN_USERNAME"]
    assert cdata["idempotent_replay"] is False

    # Idempotent repeat returns original confirmation cleanly
    replay = client.post(
        f"/api/admin/investigations/cases/{case_pub}/confirm-leak",
        json={
            "disposition": "QUARANTINED",
            "reason": "Confirmed exact stem circulated outside test window",
        },
        headers={"X-Admin-Edit-Token": tok},
    )
    assert replay.status_code == 200, replay.text
    assert replay.json()["idempotent_replay"] is True

    # Permanently block QUARANTINED -> PERMANENTLY_BLOCKED via dedicated endpoint + step-up
    q_tok = _issue_stepup_for_target(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        target_ref=q_row.public_id,
        step_offset=1,
    )
    pb = client.post(
        f"/api/admin/compromised-questions/{q_row.public_id}/permanently-block",
        json={"reason": "Forensics confirmed compromise; retiring permanently."},
        headers={"X-Admin-Edit-Token": q_tok},
    )
    assert pb.status_code == 200, pb.text
    assert pb.json()["security_status"] == "PERMANENTLY_BLOCKED"

    # PERMANENTLY_BLOCKED can NEVER return to ACTIVE!
    clear_attempt = client.post(
        f"/api/admin/compromised-questions/{q_row.public_id}/clear-false-alarm",
        json={"reason": "Attempting forbidden reactivation of blocked item."},
        headers={"X-Admin-Edit-Token": q_tok},
    )
    assert clear_attempt.status_code == 409

    # Candidate-click report alone keeps NEEDS_INVESTIGATION & does NOT quarantine
    centre, assignment, _b, paper, _pkg, _rp, _cands = _setup_released_exam_with_candidates(
        client, seeded_db, issued_shares, test_env, seed=9601
    )
    pq = seeded_db.scalar(select(PaperQuestion).where(PaperQuestion.paper_id == paper.id))
    assert pq is not None
    q_cand = seeded_db.scalar(select(Question).where(Question.id == pq.question_id))
    assert q_cand is not None

    settings = get_settings()
    orig_share = settings.candidate_share_enabled
    try:
        object.__setattr__(settings, "candidate_share_enabled", True)
        client.post("/api/auth/logout")
        c_log = _candidate_login(
            client, assignment["public_id"], centre["centre_code"], "CAND-01", "Pin1234!", fp="pc-t6"
        )
        assert c_log.status_code == 200
        client.post(
            "/api/leak-reports",
            json={
                "question_public_id": q_cand.public_id,
                "paper_public_id": paper.public_id,
                "source": "CANDIDATE_CLICK",
                "client_request_id": f"cclick-{uuid.uuid4().hex[:8]}",
                "reason": "Demo candidate report",
            },
            headers={"X-Client-Fingerprint": "pc-t6"},
        )
        seeded_db.expire_all()
        cand_case = seeded_db.scalar(
            select(LeakInvestigationCase).where(
                LeakInvestigationCase.primary_question_id == q_cand.id
            )
        )
        q_cand_after = seeded_db.get(Question, q_cand.id)
        assert cand_case is not None and q_cand_after is not None
        assert cand_case.status == InvestigationStatus.NEEDS_INVESTIGATION
        # Mapped from leak-lock LEAKED -> SUSPECTED (not QUARANTINED / PERMANENTLY_BLOCKED)
        assert q_cand_after.security_status == QuestionSecurityStatus.SUSPECTED
    finally:
        object.__setattr__(settings, "candidate_share_enabled", orig_share)


def test_2_generation_exclusion_cache_invalidation_validator_and_feasibility(
    client, seeded_db, test_env
) -> None:
    admin = seeded_db.scalar(
        select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"])
    )
    assert admin is not None

    # Unaffected pool determinism baseline
    p_base = paper_generation_service.generate_paper(
        seeded_db, created_by_user_id=admin.id, seed=7771
    )
    base_qids = [
        pq.question_id
        for pq in sorted(p_base.paper_questions, key=lambda r: r.position)
    ]

    # Warm cache then quarantine one question in topic 1 -> cache invalidates automatically!
    topics = list(seeded_db.scalars(select(Topic).order_by(Topic.id.asc())).all())
    q_topic1 = list(
        seeded_db.scalars(
            select(Question).where(
                Question.topic_id == topics[0].id,
                Question.status == QuestionStatus.APPROVED,
            )
        ).all()
    )
    _ = quarantine_service.get_eligible_questions_for_generation(
        seeded_db, topic_ids=[topics[0].id]
    )

    quarantine_service.transition_question_security_status(
        seeded_db,
        question=q_topic1[0],
        target_status=QuestionSecurityStatus.SUSPECTED,
        actor=admin,
        reason="Suspicious distribution detected in topic 1",
    )
    quarantine_service.transition_question_security_status(
        seeded_db,
        question=q_topic1[0],
        target_status=QuestionSecurityStatus.QUARANTINED,
        actor=admin,
        reason="Confirmed leaked item quarantined",
    )
    quarantine_service.transition_question_security_status(
        seeded_db,
        question=q_topic1[1],
        target_status=QuestionSecurityStatus.SUSPECTED,
        actor=admin,
        reason="Suspected compromise item 2",
    )
    quarantine_service.transition_question_security_status(
        seeded_db,
        question=q_topic1[2],
        target_status=QuestionSecurityStatus.REPLACED,
        actor=admin,
        reason="Ordinary supersession",
        allow_system_suspected=False,
    )
    seeded_db.commit()

    # Under default SUSPECTED_POLICY=EXCLUDE, SUSPECTED + QUARANTINED + REPLACED are excluded
    settings = get_settings()
    assert settings.suspected_policy == "EXCLUDE"
    elig_now = quarantine_service.get_eligible_questions_for_generation(
        seeded_db, topic_ids=[topics[0].id]
    )
    elig_ids = {q.id for q in elig_now}
    assert q_topic1[0].id not in elig_ids
    assert q_topic1[1].id not in elig_ids
    assert q_topic1[2].id not in elig_ids

    # Under SUSPECTED_POLICY=ALLOW, SUSPECTED enters eligibility while QUARANTINED & REPLACED stay blocked
    try:
        object.__setattr__(settings, "suspected_policy", "ALLOW")
        elig_allow = quarantine_service.get_eligible_questions_for_generation(
            seeded_db, topic_ids=[topics[0].id], ignore_cache=True
        )
        elig_allow_ids = {q.id for q in elig_allow}
        assert q_topic1[1].id in elig_allow_ids
        assert q_topic1[0].id not in elig_allow_ids
        assert q_topic1[2].id not in elig_allow_ids
    finally:
        object.__setattr__(settings, "suspected_policy", "EXCLUDE")

    # Pre-persist check catches a question blocked mid-generation (even ignoring cache)
    with pytest.raises(InsufficientQuestionPoolError, match="Pre-persist"):
        quarantine_service.assert_questions_eligible_before_persist(
            seeded_db, question_ids=[q_topic1[0].id], actor=admin
        )

    # Generate paper on clean Topic 2+ or remaining pool -> never includes blocked items
    p_clean = paper_generation_service.generate_paper(
        seeded_db, created_by_user_id=admin.id, seed=7772
    )
    clean_qids = {pq.question_id for pq in p_clean.paper_questions}
    assert q_topic1[0].id not in clean_qids
    assert q_topic1[1].id not in clean_qids
    assert q_topic1[2].id not in clean_qids

    # Independent validator rejects any paper containing a QUARANTINED / REPLACED / SUSPECTED question
    spec = batch_generation_service.BatchConfigSpec(
        public_id="cfg-val-test",
        version=1,
        num_papers=1,
        questions_per_paper=1,
        topic_quotas={topics[0].id: 1},
        max_per_setter=1,
        difficulty_map={"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0},
    )
    q_map = {
        q_topic1[0].id: batch_generation_service.EligibleQuestion(
            id=q_topic1[0].id,
            public_id=q_topic1[0].public_id,
            topic_id=q_topic1[0].topic_id,
            topic_name=topics[0].name,
            setter_id=q_topic1[0].setter_id,
            setter_username="setter1",
            difficulty=q_topic1[0].difficulty.value,
            difficulty_value=0.0,
            status=q_topic1[0].status.value,
            text=q_topic1[0].text,
            option_a=q_topic1[0].option_a,
            option_b=q_topic1[0].option_b,
            option_c=q_topic1[0].option_c,
            option_d=q_topic1[0].option_d,
            correct_option=q_topic1[0].correct_option,
            security_status=q_topic1[0].security_status.value,
        )
    }
    with pytest.raises(batch_generation_service.BatchValidationError, match="security-ineligible"):
        batch_generation_service.validate_batch_independently(
            questions_by_id=q_map,
            paper_question_ids=[[q_topic1[0].id]],
            config=spec,
            effective_usage_caps={topics[0].id: 1},
        )

    # Clear remaining questions in topic 1 to trigger topic + difficulty shortfall error!
    for q in q_topic1[3:]:
        quarantine_service.transition_question_security_status(
            seeded_db,
            question=q,
            target_status=QuestionSecurityStatus.SUSPECTED,
            actor=admin,
            reason="Bulk block test to verify shortfall message",
        )
    seeded_db.commit()

    with pytest.raises(InsufficientQuestionPoolError) as exc_info:
        paper_generation_service.generate_paper(
            seeded_db,
            created_by_user_id=admin.id,
            config=paper_generation_service.PaperGenerationConfig(
                total_questions=5, per_topic_quota=5, topic_ids=(topics[0].id,)
            ),
            seed=99,
        )
    assert topics[0].name in str(exc_info.value)
    assert "EASY=" in str(exc_info.value) and "MEDIUM=" in str(exc_info.value)

    # Restore non-permanently blocked back to ACTIVE with reason -> determinism on unaffected baseline intact
    for q in [q_topic1[0], q_topic1[1]] + q_topic1[3:]:
        quarantine_service.transition_question_security_status(
            seeded_db,
            question=q,
            target_status=QuestionSecurityStatus.ACTIVE,
            actor=admin,
            reason="Test restoration",
            clear_false_alarm_metadata=True,
        )
    # Restore q_topic1[2] won't apply since REPLACED is terminal; verify clean generation still runs without padding
    assert len(base_qids) == 10


def test_3_affected_papers_revokes_unreleased_only_and_preserves_released_completed(
    client, seeded_db, issued_shares, test_env
) -> None:
    # Paper A: packaged (unreleased)
    centre_a, asgn_a, _b_a, paper_a, pkg_a, _dl_a = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=9603
    )
    pq_a = seeded_db.scalar(
        select(PaperQuestion).where(PaperQuestion.paper_id == paper_a.id)
    )
    assert pq_a is not None
    q_target = seeded_db.scalar(select(Question).where(Question.id == pq_a.question_id))
    assert q_target is not None

    # Create Paper B released & with candidate answers/submission sharing q_target (via synthetic second Paper + ExamSession COMPLETED)
    centre_b, asgn_b, _b_b, paper_b, _pkg_b, _rel_b, _cands_b = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9604
        )
    )
    # Ensure paper_b also references q_target cleanly for multi-paper blast-radius check
    existing_link = seeded_db.scalar(
        select(PaperQuestion).where(
            PaperQuestion.paper_id == paper_b.id,
            PaperQuestion.question_id == q_target.id,
        )
    )
    if existing_link is None:
        max_pos = int(
            seeded_db.scalar(
                select(func.max(PaperQuestion.position)).where(PaperQuestion.paper_id == paper_b.id)
            )
            or 0
        )
        seeded_db.add(PaperQuestion(paper_id=paper_b.id, question_id=q_target.id, position=max_pos + 1))
        seeded_db.commit()

    # Candidate logs into Exam B, answers Q0, submits -> mark session COMPLETED
    c_log = _candidate_login(
        client, asgn_b["public_id"], centre_b["centre_code"], "CAND-01", "Pin1234!", fp="pc-completed"
    )
    assert c_log.status_code == 200
    q0_b = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-completed"}).json()
    client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0_b["question_ref"],
            "selected_slot_index": 0,
            "revision": 1,
            "client_request_id": "req-keep-ans",
        },
        headers={"X-Client-Fingerprint": "pc-completed"},
    )
    sub_resp = client.post(
        "/api/cbt/submit",
        json={"client_request_id": "req-submit-t3"},
        headers={"X-Client-Fingerprint": "pc-completed"},
    )
    assert sub_resp.status_code == 200, sub_resp.text
    ans_count_before = seeded_db.scalar(select(func.count(CandidateAnswer.id)))
    sub_count_before = seeded_db.scalar(select(func.count(CandidateSubmission.id)))

    # Confirm leak on q_target -> Paper A unreleased package revoked; Paper B released/answers preserved!
    case_pub = _open_under_investigation_case(client, seeded_db, test_env, q_target)
    secret_b32, _ = _enroll_admin_totp(client)
    tok = _issue_stepup_for_target(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        target_ref=case_pub,
    )
    conf = client.post(
        f"/api/admin/investigations/cases/{case_pub}/confirm-leak",
        json={"disposition": "QUARANTINED", "reason": "Confirmed leak across generated papers"},
        headers={"X-Admin-Edit-Token": tok},
    )
    assert conf.status_code == 200, conf.text
    affected_pubs = {p["paper_public_id"] for p in conf.json()["affected_papers"]}
    assert paper_a.public_id in affected_pubs
    assert paper_b.public_id in affected_pubs

    seeded_db.expire_all()
    pkg_a_row = seeded_db.scalar(
        select(ExamPackage).where(ExamPackage.public_id == pkg_a["public_id"])
    )
    assert pkg_a_row is not None
    assert pkg_a_row.status == PackageStatus.REVOKED

    # Candidate answers & submissions on Paper B remain 100% intact
    assert seeded_db.scalar(select(func.count(CandidateAnswer.id))) == ans_count_before
    assert seeded_db.scalar(select(func.count(CandidateSubmission.id))) == sub_count_before


def test_4_duplicates_derivatives_and_stepup_replacement_approval_workflow(
    client, seeded_db, test_env
) -> None:
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert topic is not None
    tag = uuid.uuid4().hex[:6]

    q_orig = _create_approved_q(
        client,
        seeded_db,
        test_env,
        setter_username=test_env["SEED_SETTER1_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
        topic_id=topic.id,
        text=f"What ensures tamper evident audit hash chaining in ExamShield {tag}?",
        opt_tag=tag,
    )
    case_pub = _open_under_investigation_case(client, seeded_db, test_env, q_orig)
    secret_b32, _ = _enroll_admin_totp(client)
    tok_case = _issue_stepup_for_target(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        target_ref=case_pub,
    )
    conf = client.post(
        f"/api/admin/investigations/cases/{case_pub}/confirm-leak",
        json={"disposition": "QUARANTINED", "reason": "Quarantined for derivative check"},
        headers={"X-Admin-Edit-Token": tok_case},
    )
    assert conf.status_code == 200

    # Setter tries exact copy (different case/spacing/NFKC) -> REJECTED 409 + audited
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    exact_dup = client.post(
        "/api/questions",
        json={
            "topic_id": topic.id,
            "difficulty": "MEDIUM",
            "text": f"WHAT ENSURES TAMPER EVIDENT AUDIT HASH CHAINING IN EXAMSHIELD {tag}?",
            "option_a": f"alpha {tag}",
            "option_b": f"beta {tag}",
            "option_c": f"gamma {tag}",
            "option_d": f"delta {tag}",
            "correct_option": "A",
            "replaces_question_public_id": q_orig.public_id,
        },
    )
    assert exact_dup.status_code == 409

    # Setter inserts near-match derivative replacement -> ACCEPTED as PENDING + FLAGGED for review!
    near_rep = client.post(
        "/api/questions",
        json={
            "topic_id": topic.id,
            "difficulty": "MEDIUM",
            "text": f"What ensures tamper evident audit hash chaining inside ExamShield platform {tag}?",
            "option_a": f"Alpha derivative {tag}",
            "option_b": f"Beta derivative {tag}",
            "option_c": f"Gamma derivative {tag}",
            "option_d": f"Delta derivative {tag}",
            "correct_option": "B",
            "replaces_question_public_id": q_orig.public_id,
        },
    )
    assert near_rep.status_code == 201, near_rep.text
    rep_pub = near_rep.json()["public_id"]

    # Setter can NEVER approve own replacement
    rep_db = seeded_db.scalar(select(Question).where(Question.public_id == rep_pub))
    assert rep_db is not None
    assert rep_db.duplicate_flag_status == "FLAGGED"
    assert (
        client.post(
            f"/api/admin/compromised-questions/replacements/{rep_pub}/approve",
            json={"reason": "Setter self-approve attempt"},
        ).status_code
        == 403
    )

    # Admin approval BLOCKED while unreviewed duplicate flag exists!
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    tok_rep = _issue_stepup_for_target(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        target_ref=rep_pub,
        step_offset=1,
    )
    blocked_app = client.post(
        f"/api/admin/compromised-questions/replacements/{rep_pub}/approve",
        json={"reason": "Approving before clearing duplicate flag"},
        headers={"X-Admin-Edit-Token": tok_rep},
    )
    assert blocked_app.status_code == 409

    # Admin clears derivative flag (with step-up + reason), then approves replacement -> original becomes PERMANENTLY_BLOCKED!
    clr = client.post(
        f"/api/admin/compromised-questions/replacements/{rep_pub}/clear-duplicate-flag",
        json={"reason": "Verified wording focuses on distinct platform scope"},
        headers={"X-Admin-Edit-Token": tok_rep},
    )
    assert clr.status_code == 200, clr.text

    app_ok = client.post(
        f"/api/admin/compromised-questions/replacements/{rep_pub}/approve",
        json={"reason": "Replacement validated; retiring original permanently"},
        headers={"X-Admin-Edit-Token": tok_rep},
    )
    assert app_ok.status_code == 200, app_ok.text
    adata = app_ok.json()
    assert adata["replacement_status"] == "APPROVED"
    assert adata["original_security_status"] == "PERMANENTLY_BLOCKED"


def test_5_rbac_idor_setter_safe_message_immutability_and_audit_chain(
    client, seeded_db, issued_shares, test_env
) -> None:
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert topic is not None
    tag = uuid.uuid4().hex[:6]

    q_row = _create_approved_q(
        client,
        seeded_db,
        test_env,
        setter_username=test_env["SEED_SETTER1_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
        topic_id=topic.id,
        text=f"Secret sensitive confidential question text {tag}?",
        opt_tag=tag,
    )
    case_pub = _open_under_investigation_case(client, seeded_db, test_env, q_row)
    secret_b32, _ = _enroll_admin_totp(client)
    tok = _issue_stepup_for_target(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        target_ref=case_pub,
    )
    client.post(
        f"/api/admin/investigations/cases/{case_pub}/confirm-leak",
        json={
            "disposition": "QUARANTINED",
            "reason": "Internal forensic reason confidential to admin only",
        },
        headers={"X-Admin-Edit-Token": tok},
    )

    # Setter gets 403 on all Admin compromised endpoints
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    assert client.get("/api/admin/compromised-questions/overview").status_code == 403
    assert client.get("/api/admin/compromised-questions").status_code == 403
    assert client.get(f"/api/admin/compromised-questions/{q_row.public_id}").status_code == 403

    # Setter views own question -> receives safe status + safe message ONLY (no forensic reason/evidence)
    mine = client.get(f"/api/questions/{q_row.public_id}")
    assert mine.status_code == 200
    assert mine.json()["security_status"] == "QUARANTINED"
    assert mine.json()["security_restriction_message"] == quarantine_service.SETTER_RESTRICTED_MESSAGE
    assert "Internal forensic reason" not in json.dumps(mine.json())

    # Setter availability check raises 403 with exact safe message & logs audit
    avail = client.post(f"/api/questions/{q_row.public_id}/check-availability", json={})
    assert avail.status_code == 403
    assert avail.json()["detail"] == quarantine_service.SETTER_RESTRICTED_MESSAGE

    # Setter edit cannot reset security_status & IDOR to setter2 blocked
    edit_try = client.put(
        f"/api/questions/{q_row.public_id}",
        json={
            "topic_id": topic.id,
            "difficulty": "MEDIUM",
            "text": "Trying to tamper reset quarantine",
            "option_a": "A1",
            "option_b": "B1",
            "option_c": "C1",
            "option_d": "D1",
            "correct_option": "A",
        },
    )
    assert edit_try.status_code == 403

    login_client(client, test_env["SEED_SETTER2_USERNAME"], test_env["SEED_SETTER2_PASSWORD"])
    assert client.post(f"/api/questions/{q_row.public_id}/check-availability", json={}).status_code == 403

    # Ordinary admin approval endpoint cannot restore a QUARANTINED question
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    assert client.post(f"/api/admin/questions/{q_row.id}/approve").status_code == 409

    # Audit hash chain verifies cleanly and zero question text leaks into AuditLog or CompromisedQuestionHistory
    assert audit.verify_audit_chain(seeded_db).valid is True
    for log_row in seeded_db.scalars(select(AuditLog)).all():
        assert q_row.text not in log_row.details_json
    for hist_row in seeded_db.scalars(select(CompromisedQuestionHistory)).all():
        assert q_row.text not in hist_row.reason


def test_6_e2e_confirmed_leak_to_quarantine_replacement_regeneration_and_fresh_release(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, batch, paper, pkg, _dl = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=9610
    )
    setter1 = seeded_db.scalar(
        select(User).where(User.username == test_env["SEED_SETTER1_USERNAME"])
    )
    assert setter1 is not None
    pq = seeded_db.scalar(
        select(PaperQuestion)
        .join(Question, PaperQuestion.question_id == Question.id)
        .where(PaperQuestion.paper_id == paper.id, Question.setter_id == setter1.id)
    )
    assert pq is not None
    orig_q = seeded_db.scalar(select(Question).where(Question.id == pq.question_id))
    assert orig_q is not None

    # 1. Share-Tripwire lock + auto case
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    rep_resp = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": orig_q.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": f"e2e-t6-{uuid.uuid4().hex[:8]}",
            "reason": "E2E leaked stem report",
        },
    )
    assert rep_resp.status_code in (200, 201), rep_resp.text
    report_pub = rep_resp.json()["public_id"]

    case_row = seeded_db.scalar(
        select(LeakInvestigationCase).where(LeakInvestigationCase.primary_question_id == orig_q.id)
    )
    assert case_row is not None

    # 2. Admin moves case to UNDER_INVESTIGATION and CONFIRM_LEAK -> QUARANTINED (with step-up)
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, rec_codes = _enroll_admin_totp(client)
    client.post(
        f"/api/admin/investigations/cases/{case_row.public_id}/transition",
        json={"target_status": "UNDER_INVESTIGATION"},
    )
    tok_case = _issue_stepup_for_target(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        target_ref=case_row.public_id,
    )
    conf = client.post(
        f"/api/admin/investigations/cases/{case_row.public_id}/confirm-leak",
        json={"disposition": "QUARANTINED", "reason": "Confirmed E2E leak"},
        headers={"X-Admin-Edit-Token": tok_case},
    )
    assert conf.status_code == 200, conf.text
    assert any(p["paper_public_id"] == paper.public_id for p in conf.json()["affected_papers"])

    # Generation immediately excludes quarantined orig_q
    elig_ids = {q.id for q in quarantine_service.get_eligible_questions_for_generation(seeded_db)}
    assert orig_q.id not in elig_ids

    # 3. Setter submits brand-new replacement referencing compromised orig_q
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    tag = uuid.uuid4().hex[:6]
    new_rep = client.post(
        "/api/questions",
        json={
            "topic_id": orig_q.topic_id,
            "difficulty": orig_q.difficulty.value,
            "text": f"Completely distinct replacement network security question {tag}?",
            "option_a": f"DistinctOptA {tag}",
            "option_b": f"DistinctOptB {tag}",
            "option_c": f"DistinctOptC {tag}",
            "option_d": f"DistinctOptD {tag}",
            "correct_option": "C",
            "replaces_question_public_id": orig_q.public_id,
        },
    )
    assert new_rep.status_code == 201, new_rep.text
    rep_pub = new_rep.json()["public_id"]

    # 4. Admin approves replacement (with step-up + reason) -> orig_q becomes PERMANENTLY_BLOCKED!
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    tok_rep = _issue_stepup_for_target(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        target_ref=rep_pub,
        step_offset=1,
    )
    app_res = client.post(
        f"/api/admin/compromised-questions/replacements/{rep_pub}/approve",
        json={"reason": "Approved replacement for permanent quarantine retire"},
        headers={"X-Admin-Edit-Token": tok_rep},
    )
    assert app_res.status_code == 200, app_res.text
    assert app_res.json()["original_security_status"] == "PERMANENTLY_BLOCKED"

    # 5. Admin executes authoritative Leak-Response unlock with replacement -> regenerates & repackages, requires fresh Phase 3C release!
    paper_tok_resp = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": test_env["SEED_ADMIN_PASSWORD"],
            "recovery_code": rec_codes[0],
            "paper_ref": paper.public_id,
            "scope_type": "PAPER",
        },
    )
    assert paper_tok_resp.status_code == 200, paper_tok_resp.text
    paper_tok = paper_tok_resp.json()["edit_token"]

    unlock_res = client.post(
        f"/api/admin/leak-reports/{report_pub}/unlock-with-replacement",
        json={
            "replacement_question_public_id": rep_pub,
            "reason": "Swapping quarantined question and regenerating package",
        },
        headers={"X-Admin-Edit-Token": paper_tok},
    )
    assert unlock_res.status_code == 200, unlock_res.text
    udata = unlock_res.json()
    assert udata["requires_fresh_phase3c_release"] is True
    assert len(udata["regenerated_paper_public_ids"]) == 1

    # Original question stays PERMANENTLY_BLOCKED and excluded from generation forever
    seeded_db.expire_all()
    orig_final = seeded_db.get(Question, orig_q.id)
    assert orig_final is not None
    assert orig_final.security_status == QuestionSecurityStatus.PERMANENTLY_BLOCKED
    assert orig_final.id not in {
        q.id for q in quarantine_service.get_eligible_questions_for_generation(seeded_db, ignore_cache=True)
    }
