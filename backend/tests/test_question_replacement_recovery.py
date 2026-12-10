"""Tests for Task 7: Replacement Question and Examination Recovery Workflow."""

from __future__ import annotations

import json
import uuid

from sqlalchemy import func, select

from app.models import (
    ActiveExamRecoveryPolicy,
    AuditLog,
    CandidateAnswer,
    CandidateSession,
    CandidateVariant,
    CentreAuthCode,
    Difficulty,
    EncryptedAnswerBackup,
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
    RecoveryStatus,
    ReleaseStatus,
    Topic,
    User,
    UserRole,
)
from app.security import audit
from app.security.totp import compute_totp_code
from app.services import quarantine_service
from tests.conftest import login_client
from tests.test_admin_edit_stepup import _enroll_admin_totp
from tests.test_phase3c_secure_release import (
    _provision_and_validate_code,
    _submit_three_custodian_shares,
)
from tests.test_phase3d_offline_cbt import (
    _candidate_login,
    _setup_released_exam_with_candidates,
)


def _issue_case_stepup(
    client,
    *,
    password: str,
    secret_b32: str,
    case_public_id: str,
    step_offset: int = 0,
    recovery_code: str | None = None,
) -> str:
    payload: dict[str, str] = {
        "password": password,
        "scope_type": "INVESTIGATION",
        "target_ref": case_public_id,
    }
    if recovery_code is not None:
        payload["recovery_code"] = recovery_code
    else:
        payload["totp_code"] = compute_totp_code(secret_b32, step_offset=step_offset)
    resp = client.post("/api/admin/stepup/issue", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()["edit_token"]


def _trigger_confirm_leak_on_paper_question(
    client,
    seeded_db,
    test_env,
    *,
    paper: Paper,
    setter_username: str,
    setter_password: str,
    secret_b32: str,
    step_offset: int = 0,
):
    setter_user = seeded_db.scalar(select(User).where(User.username == setter_username))
    assert setter_user is not None
    pq = seeded_db.scalar(
        select(PaperQuestion)
        .join(Question, PaperQuestion.question_id == Question.id)
        .where(PaperQuestion.paper_id == paper.id, Question.setter_id == setter_user.id)
        .order_by(PaperQuestion.position.asc())
    )
    assert pq is not None
    orig_q = seeded_db.scalar(select(Question).where(Question.id == pq.question_id))
    assert orig_q is not None

    login_client(client, setter_username, setter_password)
    lr = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": orig_q.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": f"t7-lr-{uuid.uuid4().hex[:8]}",
            "reason": "Suspected leak trigger for recovery test",
        },
    )
    assert lr.status_code in (200, 201), lr.text

    inv = seeded_db.scalar(
        select(LeakInvestigationCase).where(
            LeakInvestigationCase.primary_question_id == orig_q.id
        )
    )
    assert inv is not None

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    tr = client.post(
        f"/api/admin/investigations/cases/{inv.public_id}/transition",
        json={"target_status": InvestigationStatus.UNDER_INVESTIGATION.value},
    )
    assert tr.status_code == 200, tr.text

    tok = _issue_case_stepup(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        case_public_id=inv.public_id,
        step_offset=step_offset,
    )
    conf = client.post(
        f"/api/admin/investigations/cases/{inv.public_id}/confirm-leak",
        json={"disposition": "QUARANTINED", "reason": "Confirmed leak in investigation"},
        headers={"X-Admin-Edit-Token": tok},
    )
    assert conf.status_code == 200, conf.text
    seeded_db.expire_all()
    return orig_q, inv


def test_1_recovery_case_auto_creation_idempotency_and_rbac(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, _batch, paper, pkg, _rel_pub, _cands = _setup_released_exam_with_candidates(
        client, seeded_db, issued_shares, test_env, seed=901
    )
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)

    orig_q, inv = _trigger_confirm_leak_on_paper_question(
        client,
        seeded_db,
        test_env,
        paper=paper,
        setter_username=test_env["SEED_SETTER1_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
        secret_b32=secret_b32,
    )

    # Overview & Case list created
    ov = client.get("/api/admin/recovery-cases/overview")
    assert ov.status_code == 200, ov.text
    assert ov.json()["recovery_required"] >= 1

    cases_resp = client.get("/api/admin/recovery-cases")
    assert cases_resp.status_code == 200
    cases = cases_resp.json()
    matched = [
        c
        for c in cases
        if c["compromised_question_public_id"] == orig_q.public_id
        and c["affected_paper_public_id"] == paper.public_id
    ]
    assert len(matched) == 1
    case_out = matched[0]
    assert case_out["recovery_status"] == RecoveryStatus.RECOVERY_REQUIRED.value
    assert case_out["affected_assignments_count"] == 1
    assert case_out["compromised_question_security_status"] == QuestionSecurityStatus.QUARANTINED.value

    detail = client.get(f"/api/admin/recovery-cases/{case_out['public_id']}").json()
    assert detail["affected_assignments"][0]["assignment_public_id"] == assignment["public_id"]
    assert detail["affected_assignments"][0]["centre_code"] == centre["centre_code"]
    assert len(detail["package_snapshots"]) >= 1
    assert detail["investigation_reference"] == inv.case_reference

    # Escalate QUARANTINED -> PERMANENTLY_BLOCKED: must NOT duplicate recovery case
    tok2 = _issue_case_stepup(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        case_public_id=orig_q.public_id,
        step_offset=1,
    )
    pb_resp = client.post(
        f"/api/admin/compromised-questions/{orig_q.public_id}/permanently-block",
        json={"reason": "Escalated permanent block after recovery opened"},
        headers={"X-Admin-Edit-Token": tok2},
    )
    assert pb_resp.status_code == 200, pb_resp.text
    after_cases = [
        c
        for c in client.get("/api/admin/recovery-cases").json()
        if c["compromised_question_public_id"] == orig_q.public_id
        and c["affected_paper_public_id"] == paper.public_id
    ]
    assert len(after_cases) == 1

    # Setter cannot access admin recovery APIs
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    assert client.get("/api/admin/recovery-cases").status_code == 403
    assert client.get("/api/admin/recovery-cases/overview").status_code == 403

    chain_check = audit.verify_audit_chain(seeded_db)
    assert chain_check.valid, chain_check


def test_2_setter_replacement_request_submission_rules_and_idor(
    client, seeded_db, issued_shares, test_env
) -> None:
    _centre, _assignment, _batch, paper, _pkg, _rel_pub, _cands = _setup_released_exam_with_candidates(
        client, seeded_db, issued_shares, test_env, seed=902
    )
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)
    orig_q, _inv = _trigger_confirm_leak_on_paper_question(
        client,
        seeded_db,
        test_env,
        paper=paper,
        setter_username=test_env["SEED_SETTER1_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
        secret_b32=secret_b32,
    )

    case = client.get("/api/admin/recovery-cases").json()[0]
    case_pub = case["public_id"]

    # Admin requests replacement from Setter 1
    req_resp = client.post(
        f"/api/admin/recovery-cases/{case_pub}/request-replacement",
        json={"note": "Please provide a clean replacement item."},
    )
    assert req_resp.status_code == 201, req_resp.text
    assert (
        client.get(f"/api/admin/recovery-cases/{case_pub}").json()["recovery_status"]
        == RecoveryStatus.AWAITING_REPLACEMENT.value
    )

    # Setter 2 cannot see Setter 1's request (IDOR isolation)
    login_client(client, test_env["SEED_SETTER2_USERNAME"], test_env["SEED_SETTER2_PASSWORD"])
    s2_reqs = client.get("/api/questions/replacement-requests")
    assert s2_reqs.status_code == 200
    assert s2_reqs.json() == []

    # Setter 1 sees the safe request without confidential investigation details
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    s1_reqs = client.get("/api/questions/replacement-requests").json()
    assert len(s1_reqs) == 1
    req_item = s1_reqs[0]
    assert req_item["recovery_case_public_id"] == case_pub
    assert req_item["topic_id"] == orig_q.topic_id
    assert req_item["required_difficulty"] == orig_q.difficulty.value
    assert "investigation" not in json.dumps(req_item).lower()

    # Reject wrong topic & wrong difficulty
    other_topic = seeded_db.scalar(select(Topic).where(Topic.id != orig_q.topic_id))
    assert other_topic is not None
    wrong_topic_resp = client.post(
        "/api/questions/replacements",
        json={
            "topic_id": other_topic.id,
            "difficulty": orig_q.difficulty.value,
            "text": "Valid length wrong topic replacement question?",
            "option_a": "OptA",
            "option_b": "OptB",
            "option_c": "OptC",
            "option_d": "OptD",
            "correct_option": "A",
            "recovery_case_public_id": case_pub,
        },
    )
    assert wrong_topic_resp.status_code == 422

    other_diff = "HARD" if orig_q.difficulty != Difficulty.HARD else "EASY"
    wrong_diff_resp = client.post(
        "/api/questions/replacements",
        json={
            "topic_id": orig_q.topic_id,
            "difficulty": other_diff,
            "text": "Valid length wrong difficulty replacement question?",
            "option_a": "OptA",
            "option_b": "OptB",
            "option_c": "OptC",
            "option_d": "OptD",
            "correct_option": "A",
            "recovery_case_public_id": case_pub,
        },
    )
    assert wrong_diff_resp.status_code == 422

    # Reject exact copy of compromised question (409 Duplicate)
    dup_resp = client.post(
        "/api/questions/replacements",
        json={
            "topic_id": orig_q.topic_id,
            "difficulty": orig_q.difficulty.value,
            "text": orig_q.text,
            "option_a": orig_q.option_a,
            "option_b": orig_q.option_b,
            "option_c": orig_q.option_c,
            "option_d": orig_q.option_d,
            "correct_option": orig_q.correct_option,
            "recovery_case_public_id": case_pub,
        },
    )
    assert dup_resp.status_code == 409

    # Valid distinct replacement succeeds as PENDING and transitions case -> PENDING_APPROVAL
    tag = uuid.uuid4().hex[:6]
    ok_rep = client.post(
        "/api/questions/replacements",
        json={
            "topic_id": orig_q.topic_id,
            "difficulty": orig_q.difficulty.value,
            "text": f"Distinct secure engineering replacement question {tag}?",
            "option_a": f"First {tag}",
            "option_b": f"Second {tag}",
            "option_c": f"Third {tag}",
            "option_d": f"Fourth {tag}",
            "correct_option": "B",
            "recovery_case_public_id": case_pub,
        },
    )
    assert ok_rep.status_code == 201, ok_rep.text
    rep_data = ok_rep.json()
    assert rep_data["status"] == "PENDING"
    assert rep_data["replacement_workflow_status"] == "PENDING_APPROVAL"
    assert rep_data["recovery_case_public_id"] == case_pub

    # Setter cannot self-approve via recovery endpoint
    assert (
        client.post(
            f"/api/admin/recovery-cases/{case_pub}/approve-replacement",
            json={"replacement_public_id": rep_data["public_id"], "reason": "Trying self-approve"},
        ).status_code
        == 403
    )


def test_3_admin_stepup_approval_rejection_and_self_approval_block(
    client, seeded_db, issued_shares, test_env
) -> None:
    _centre, assignment, _batch, paper, _pkg, _rel_pub, _cands = _setup_released_exam_with_candidates(
        client, seeded_db, issued_shares, test_env, seed=903
    )
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, rec_codes = _enroll_admin_totp(client)
    orig_q, _inv = _trigger_confirm_leak_on_paper_question(
        client,
        seeded_db,
        test_env,
        paper=paper,
        setter_username=test_env["SEED_SETTER1_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
        secret_b32=secret_b32,
    )
    case_pub = client.get("/api/admin/recovery-cases").json()[0]["public_id"]

    # Setter submits first candidate replacement
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    t1 = uuid.uuid4().hex[:6]
    rep1_pub = client.post(
        "/api/questions",
        json={
            "topic_id": orig_q.topic_id,
            "difficulty": orig_q.difficulty.value,
            "text": f"Initial replacement attempt awaiting review {t1}?",
            "option_a": f"A1 {t1}",
            "option_b": f"B1 {t1}",
            "option_c": f"C1 {t1}",
            "option_d": f"D1 {t1}",
            "correct_option": "A",
            "recovery_case_public_id": case_pub,
        },
    ).json()["public_id"]

    # Admin rejection requires step-up token & written reason
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    no_tok = client.post(
        f"/api/admin/recovery-cases/{case_pub}/reject-replacement",
        json={"replacement_public_id": rep1_pub, "reason": "Insufficient clarity"},
    )
    assert no_tok.status_code == 403

    tok = _issue_case_stepup(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        case_public_id=case_pub,
        step_offset=1,
    )
    short_reason = client.post(
        f"/api/admin/recovery-cases/{case_pub}/reject-replacement",
        json={"replacement_public_id": rep1_pub, "reason": "bad"},
        headers={"X-Admin-Edit-Token": tok},
    )
    assert short_reason.status_code == 422

    rej = client.post(
        f"/api/admin/recovery-cases/{case_pub}/reject-replacement",
        json={"replacement_public_id": rep1_pub, "reason": "Stem ambiguity requires rewrite"},
        headers={"X-Admin-Edit-Token": tok},
    )
    assert rej.status_code == 200, rej.text
    assert rej.json()["recovery_status"] == RecoveryStatus.REPLACEMENT_REJECTED.value

    # Setter submits approved replacement
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    t2 = uuid.uuid4().hex[:6]
    rep2_pub = client.post(
        "/api/questions",
        json={
            "topic_id": orig_q.topic_id,
            "difficulty": orig_q.difficulty.value,
            "text": f"Revised high quality replacement question {t2}?",
            "option_a": f"A2 {t2}",
            "option_b": f"B2 {t2}",
            "option_c": f"C2 {t2}",
            "option_d": f"D2 {t2}",
            "correct_option": "C",
            "recovery_case_public_id": case_pub,
        },
    ).json()["public_id"]

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    tok2 = _issue_case_stepup(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        case_public_id=case_pub,
        recovery_code=rec_codes[0],
    )
    app = client.post(
        f"/api/admin/recovery-cases/{case_pub}/approve-replacement",
        json={"replacement_public_id": rep2_pub, "reason": "Verified unique & curriculum aligned"},
        headers={"X-Admin-Edit-Token": tok2},
    )
    assert app.status_code == 200, app.text
    adata = app.json()
    assert adata["recovery_status"] == RecoveryStatus.APPROVED_AWAITING_REGENERATION.value
    assert adata["approved_replacement_public_id"] == rep2_pub
    assert adata["compromised_question_security_status"] == QuestionSecurityStatus.PERMANENTLY_BLOCKED.value

    # Paper/session STILL LEAK_LOCKED!
    seeded_db.expire_all()
    sess = seeded_db.scalar(
        select(ExamSession).where(ExamSession.public_id == assignment["exam_session"]["public_id"])
    )
    assert sess is not None and sess.status == ExamSessionStatus.LEAK_LOCKED


def test_4_regeneration_independent_validation_and_shortfall_failure(
    client, seeded_db, issued_shares, test_env
) -> None:
    _centre, _assignment, _batch, paper, _pkg, _rel_pub, _cands = _setup_released_exam_with_candidates(
        client, seeded_db, issued_shares, test_env, seed=904
    )
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)
    orig_q, _inv = _trigger_confirm_leak_on_paper_question(
        client,
        seeded_db,
        test_env,
        paper=paper,
        setter_username=test_env["SEED_SETTER1_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
        secret_b32=secret_b32,
    )
    case_pub = client.get("/api/admin/recovery-cases").json()[0]["public_id"]

    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    tag = uuid.uuid4().hex[:6]
    rep_pub = client.post(
        "/api/questions",
        json={
            "topic_id": orig_q.topic_id,
            "difficulty": orig_q.difficulty.value,
            "text": f"Validated swap replacement question {tag}?",
            "option_a": f"Alpha {tag}",
            "option_b": f"Beta {tag}",
            "option_c": f"Gamma {tag}",
            "option_d": f"Delta {tag}",
            "correct_option": "D",
            "recovery_case_public_id": case_pub,
        },
    ).json()["public_id"]

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    tok = _issue_case_stepup(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        case_public_id=case_pub,
        step_offset=1,
    )
    assert (
        client.post(
            f"/api/admin/recovery-cases/{case_pub}/approve-replacement",
            json={"replacement_public_id": rep_pub, "reason": "Ready for regeneration"},
            headers={"X-Admin-Edit-Token": tok},
        ).status_code
        == 200
    )

    # First check clean shortfall failure when a sibling question in the paper is ALSO quarantined and pool exhausted
    sib_q = seeded_db.scalar(
        select(Question)
        .join(PaperQuestion, PaperQuestion.question_id == Question.id)
        .where(PaperQuestion.paper_id == paper.id, Question.id != orig_q.id)
        .order_by(PaperQuestion.position.asc())
    )
    assert sib_q is not None
    # Temporarily exhaust other approved ACTIVE questions in sib_q's topic (preserving rep_pub itself) & mark sib_q QUARANTINED
    other_pool_qs = list(
        seeded_db.scalars(
            select(Question).where(
                Question.topic_id == sib_q.topic_id,
                Question.status == QuestionStatus.APPROVED,
                Question.id != sib_q.id,
                Question.public_id != rep_pub,
            )
        ).all()
    )
    saved_statuses = [(q.id, q.status) for q in other_pool_qs]
    for q_pool in other_pool_qs:
        q_pool.status = QuestionStatus.PENDING
    sib_q_orig_sec = sib_q.security_status
    sib_q.security_status = QuestionSecurityStatus.QUARANTINED
    seeded_db.commit()

    fail_regen = client.post(
        f"/api/admin/recovery-cases/{case_pub}/regenerate",
        headers={"X-Admin-Edit-Token": tok},
    )
    assert fail_regen.status_code == 400, fail_regen.text
    case_after_fail = client.get(f"/api/admin/recovery-cases/{case_pub}").json()
    assert case_after_fail["recovery_status"] == RecoveryStatus.REGENERATION_FAILED.value
    assert case_after_fail["validation_passed"] is False

    # Restore pool & sibling to test clean regeneration
    for qid_s, st_s in saved_statuses:
        q_row = seeded_db.get(Question, qid_s)
        if q_row:
            q_row.status = st_s
    sib_row = seeded_db.get(Question, sib_q.id)
    assert sib_row is not None
    sib_row.security_status = sib_q_orig_sec
    seeded_db.commit()

    ok_regen = client.post(
        f"/api/admin/recovery-cases/{case_pub}/regenerate",
        headers={"X-Admin-Edit-Token": tok},
    )
    assert ok_regen.status_code == 200, ok_regen.text
    rdata = ok_regen.json()
    assert rdata["recovery_status"] == RecoveryStatus.VALIDATED_AWAITING_PACKAGING.value
    assert rdata["validation_passed"] is True
    assert rdata["regenerated_paper_version"] == rdata["affected_paper_version"] + 1
    assert rdata["regenerated_paper_public_id"] != paper.public_id

    # Original paper untouched, new paper has replacement and excludes compromised
    seeded_db.expire_all()
    old_q_ids = set(
        seeded_db.scalars(
            select(PaperQuestion.question_id).where(PaperQuestion.paper_id == paper.id)
        ).all()
    )
    assert orig_q.id in old_q_ids
    new_paper = seeded_db.scalar(
        select(Paper).where(Paper.public_id == rdata["regenerated_paper_public_id"])
    )
    assert new_paper is not None
    new_q_ids = set(
        seeded_db.scalars(
            select(PaperQuestion.question_id).where(PaperQuestion.paper_id == new_paper.id)
        ).all()
    )
    rep_row = seeded_db.scalar(select(Question).where(Question.public_id == rep_pub))
    assert rep_row is not None
    assert orig_q.id not in new_q_ids
    assert rep_row.id in new_q_ids


def test_5_end_to_end_active_exam_restart_required_fresh_phase3c_release_required(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, _batch, paper, old_pkg, old_rel_pub, _cands = _setup_released_exam_with_candidates(
        client,
        seeded_db,
        issued_shares,
        test_env,
        seed=905,
        roll_passcodes=[("REC-01", "Pin1234!")],
    )
    a_pub = assignment["public_id"]
    c_pub = centre["public_id"]
    c_code = centre["centre_code"]

    # Candidate logs in and saves an answer BEFORE leak occurs
    clogin = _candidate_login(client, a_pub, c_code, "REC-01", "Pin1234!", fp="pc-rec-1")
    assert clogin.status_code == 200
    q0 = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-rec-1"}).json()
    save_r = client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0["question_ref"],
            "selected_slot_index": 0,
            "revision": 1,
            "client_request_id": "rec-req-1",
        },
        headers={"X-Client-Fingerprint": "pc-rec-1"},
    )
    assert save_r.status_code == 200
    saved_ans_count = seeded_db.scalar(select(func.count(CandidateAnswer.id)))
    assert saved_ans_count == 1
    saved_bk_count = seeded_db.scalar(select(func.count(EncryptedAnswerBackup.id)))

    # Leak confirmed -> recovery case created
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)
    orig_q, _inv = _trigger_confirm_leak_on_paper_question(
        client,
        seeded_db,
        test_env,
        paper=paper,
        setter_username=test_env["SEED_SETTER1_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
        secret_b32=secret_b32,
    )
    case_pub = client.get("/api/admin/recovery-cases").json()[0]["public_id"]

    # Replacement submitted -> approved -> regenerated -> packaged with RESTART_REQUIRED
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    tag = uuid.uuid4().hex[:6]
    rep_pub = client.post(
        "/api/questions",
        json={
            "topic_id": orig_q.topic_id,
            "difficulty": orig_q.difficulty.value,
            "text": f"E2E active exam restart replacement {tag}?",
            "option_a": f"R1 {tag}",
            "option_b": f"R2 {tag}",
            "option_c": f"R3 {tag}",
            "option_d": f"R4 {tag}",
            "correct_option": "B",
            "recovery_case_public_id": case_pub,
        },
    ).json()["public_id"]

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    tok = _issue_case_stepup(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        case_public_id=case_pub,
        step_offset=1,
    )
    assert (
        client.post(
            f"/api/admin/recovery-cases/{case_pub}/approve-replacement",
            json={"replacement_public_id": rep_pub, "reason": "Approve E2E replacement"},
            headers={"X-Admin-Edit-Token": tok},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/admin/recovery-cases/{case_pub}/regenerate",
            headers={"X-Admin-Edit-Token": tok},
        ).status_code
        == 200
    )
    pkg_prep = client.post(
        f"/api/admin/recovery-cases/{case_pub}/package-and-prepare",
        json={
            "active_exam_policy": ActiveExamRecoveryPolicy.RESTART_REQUIRED.value,
            "reason": "Restart active candidate sessions for replaced paper version",
        },
        headers={"X-Admin-Edit-Token": tok},
    )
    assert pkg_prep.status_code == 200, pkg_prep.text
    pdata = pkg_prep.json()
    assert pdata["recovery_status"] == RecoveryStatus.READY_FOR_RELEASE.value

    # Saved answers & backups NEVER deleted; old session deactivated by RESTART_REQUIRED
    seeded_db.expire_all()
    assert seeded_db.scalar(select(func.count(CandidateAnswer.id))) == 1
    assert seeded_db.scalar(select(func.count(EncryptedAnswerBackup.id))) == saved_bk_count
    assert (
        seeded_db.scalar(
            select(func.count(CandidateSession.id)).where(CandidateSession.is_active.is_(True))
        )
        == 0
    )

    # Fresh package created & old package remains REVOKED/SUPERSEDED (not current)
    old_pkg_row = seeded_db.scalar(select(ExamPackage).where(ExamPackage.public_id == old_pkg["public_id"]))
    assert old_pkg_row is not None
    assert old_pkg_row.status in (PackageStatus.REVOKED, PackageStatus.SUPERSEDED)
    assert not old_pkg_row.is_current
    new_pkg_row = seeded_db.scalar(
        select(ExamPackage).where(
            ExamPackage.assignment_id == seeded_db.scalar(select(ExamPackage.assignment_id).where(ExamPackage.public_id == old_pkg["public_id"])),
            ExamPackage.is_current.is_(True),
        )
    )
    assert new_pkg_row is not None and new_pkg_row.public_id != old_pkg["public_id"]

    # Exam STILL blocked (409 release revoked / 423 session LEAK_LOCKED) before fresh Phase 3C release!
    assert (
        _candidate_login(client, a_pub, c_code, "REC-01", "Pin1234!", fp="pc-rec-1").status_code
        in (409, 423)
    )

    # Download & verify the new encrypted package to the centre store, then explicit re-arm + fresh code + 3-of-5 shares
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    dl_new = client.post(
        f"/api/admin/packages/{new_pkg_row.public_id}/download/start",
        json={"centre_public_id": c_pub},
    )
    assert dl_new.status_code in (200, 201) and dl_new.json()["status"] == "COMPLETED", dl_new.text
    ver_new = client.post(
        f"/api/admin/packages/{new_pkg_row.public_id}/verify",
        json={"target": "centre", "centre_public_id": c_pub},
    )
    assert ver_new.status_code == 200 and ver_new.json()["overall_status"] == "PASS", ver_new.text

    rearm_r = client.post(
        f"/api/admin/releases/{old_rel_pub}/rearm",
        json={"reason": "Explicit re-arm after recovery package generation"},
    )
    assert rearm_r.status_code == 200, rearm_r.text

    _fresh_code, fresh_rel = _provision_and_validate_code(client, c_pub, a_pub)
    fresh_rel_pub = fresh_rel["public_id"]
    _submit_three_custodian_shares(client, test_env, issued_shares, fresh_rel_pub, a_pub, c_pub)
    unlock = client.post(f"/api/admin/releases/{fresh_rel_pub}/unlock", json={})
    assert unlock.status_code == 200 and unlock.json()["status"] == "DECRYPTED"

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    final_case = client.get(f"/api/admin/recovery-cases/{case_pub}").json()
    assert final_case["recovery_status"] == RecoveryStatus.RECOVERED.value
    assert final_case["latest_release_public_id"] == fresh_rel_pub

    # Candidate logs back in fresh and sees regenerated questions without orig_q
    relogin = _candidate_login(client, a_pub, c_code, "REC-01", "Pin1234!", fp="pc-rec-1")
    assert relogin.status_code == 200, relogin.text
    seen_refs = set()
    for idx in range(4):
        q_resp = client.get(
            f"/api/cbt/questions/{idx}", headers={"X-Client-Fingerprint": "pc-rec-1"}
        )
        assert q_resp.status_code == 200
        seen_refs.add(q_resp.json()["question_ref"])
    assert orig_q.public_id not in seen_refs
    assert rep_pub in seen_refs

    chain_check = audit.verify_audit_chain(seeded_db)
    assert chain_check.valid, chain_check


def test_6_resume_from_checkpoint_preserves_session_and_remaps_variant(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, _batch, paper, _old_pkg, _old_rel_pub, _cands = _setup_released_exam_with_candidates(
        client,
        seeded_db,
        issued_shares,
        test_env,
        seed=906,
        roll_passcodes=[("CHK-01", "Pass1234!")],
    )
    a_pub = assignment["public_id"]
    c_pub = centre["public_id"]
    c_code = centre["centre_code"]

    clogin = _candidate_login(client, a_pub, c_code, "CHK-01", "Pass1234!", fp="pc-chk-1")
    assert clogin.status_code == 200
    q0 = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-chk-1"}).json()
    assert (
        client.post(
            "/api/cbt/answers",
            json={
                "question_index": 0,
                "question_ref": q0["question_ref"],
                "selected_slot_index": 1,
                "revision": 1,
                "client_request_id": "chk-req-1",
            },
            headers={"X-Client-Fingerprint": "pc-chk-1"},
        ).status_code
        == 200
    )

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)
    orig_q, _inv = _trigger_confirm_leak_on_paper_question(
        client,
        seeded_db,
        test_env,
        paper=paper,
        setter_username=test_env["SEED_SETTER1_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
        secret_b32=secret_b32,
    )
    case_pub = client.get("/api/admin/recovery-cases").json()[0]["public_id"]

    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    tag = uuid.uuid4().hex[:6]
    rep_pub = client.post(
        "/api/questions",
        json={
            "topic_id": orig_q.topic_id,
            "difficulty": orig_q.difficulty.value,
            "text": f"Checkpoint resume replacement {tag}?",
            "option_a": f"C1 {tag}",
            "option_b": f"C2 {tag}",
            "option_c": f"C3 {tag}",
            "option_d": f"C4 {tag}",
            "correct_option": "A",
            "recovery_case_public_id": case_pub,
        },
    ).json()["public_id"]

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    tok = _issue_case_stepup(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        case_public_id=case_pub,
        step_offset=1,
    )
    assert (
        client.post(
            f"/api/admin/recovery-cases/{case_pub}/approve-replacement",
            json={"replacement_public_id": rep_pub, "reason": "Approve checkpoint replacement"},
            headers={"X-Admin-Edit-Token": tok},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/admin/recovery-cases/{case_pub}/regenerate",
            headers={"X-Admin-Edit-Token": tok},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/admin/recovery-cases/{case_pub}/package-and-prepare",
            json={
                "active_exam_policy": ActiveExamRecoveryPolicy.RESUME_FROM_CHECKPOINT.value,
                "reason": "Preserve checkpoint session & remap compromised question slot",
            },
            headers={"X-Admin-Edit-Token": tok},
        ).status_code
        == 200
    )

    # Download & verify new package on centre, explicit Admin re-arm + Fresh release
    seeded_db.expire_all()
    new_pkg_row = seeded_db.scalar(
        select(ExamPackage).where(
            ExamPackage.assignment_id == seeded_db.scalar(select(ExamPackage.assignment_id).where(ExamPackage.public_id == _old_pkg["public_id"])),
            ExamPackage.is_current.is_(True),
        )
    )
    assert new_pkg_row is not None
    dl_new = client.post(
        f"/api/admin/packages/{new_pkg_row.public_id}/download/start",
        json={"centre_public_id": c_pub},
    )
    assert dl_new.status_code in (200, 201) and dl_new.json()["status"] == "COMPLETED", dl_new.text
    ver_new = client.post(
        f"/api/admin/packages/{new_pkg_row.public_id}/verify",
        json={"target": "centre", "centre_public_id": c_pub},
    )
    assert ver_new.status_code == 200 and ver_new.json()["overall_status"] == "PASS", ver_new.text
    assert (
        client.post(
            f"/api/admin/releases/{_old_rel_pub}/rearm",
            json={"reason": "Explicit re-arm for checkpoint resume after recovery"},
        ).status_code
        == 200
    )
    _fresh_code, fresh_rel = _provision_and_validate_code(client, c_pub, a_pub)
    fresh_rel_pub = fresh_rel["public_id"]
    _submit_three_custodian_shares(client, test_env, issued_shares, fresh_rel_pub, a_pub, c_pub)
    assert client.post(f"/api/admin/releases/{fresh_rel_pub}/unlock", json={}).status_code == 200

    # Active candidate session preserved and variant remapped cleanly
    assert (
        seeded_db.scalar(
            select(func.count(CandidateSession.id)).where(CandidateSession.is_active.is_(True))
        )
        == 1
    )
    var = seeded_db.scalar(select(CandidateVariant))
    assert var is not None
    q_order = json.loads(var.question_order_json)
    assert orig_q.public_id not in q_order
    assert rep_pub in q_order
