"""Tests for Feature: Leak-Response Lock (Share trigger, manual admin lock, replacement/false-alarm unlock)."""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.core.config import get_settings
from app.models import (
    AssignmentRelease,
    AuditLog,
    AuthCodeStatus,
    CandidateAnswer,
    CentreAuthCode,
    CentreExamAssignment,
    ExamPackage,
    ExamSession,
    ExamSessionStatus,
    PackageStatus,
    Paper,
    PaperBatch,
    PaperQuestion,
    Question,
    QuestionStatus,
    ReleaseStatus,
    Topic,
    User,
)
from app.models.entities import utc_now
from app.security import audit
from app.services import batch_job_service, paper_generation_service
from app.services.exceptions import InvalidStateError
from app.services.release_memory import released_paper_store, share_vault
from tests.conftest import login_client
from tests.test_phase3c_secure_release import (
    _provision_and_validate_code,
    _submit_three_custodian_shares,
)
from tests.test_phase3d_offline_cbt import (
    _candidate_login,
    _setup_released_exam_with_candidates,
)


def _create_and_approve_question(
    client,
    seeded_db,
    test_env,
    *,
    setter_username: str,
    setter_password: str,
    topic_id: int,
    text: str,
    difficulty: str = "MEDIUM",
    replaces_question_public_id: str | None = None,
    approve: bool = True,
) -> dict:
    login_client(client, setter_username, setter_password)
    payload: dict[str, object] = {
        "topic_id": topic_id,
        "difficulty": difficulty,
        "text": text,
        "option_a": f"Alpha option for {uuid.uuid4().hex[:6]}",
        "option_b": f"Beta option for {uuid.uuid4().hex[:6]}",
        "option_c": f"Gamma option for {uuid.uuid4().hex[:6]}",
        "option_d": f"Delta option for {uuid.uuid4().hex[:6]}",
        "correct_option": "B",
    }
    if replaces_question_public_id is not None:
        payload["replaces_question_public_id"] = replaces_question_public_id
    resp = client.post("/api/questions", json=payload)
    assert resp.status_code == 201, resp.text
    created = resp.json()

    if approve:
        login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
        q_row = seeded_db.scalar(
            select(Question).where(Question.public_id == created["public_id"])
        )
        assert q_row is not None
        app_resp = client.post(f"/api/admin/questions/{q_row.id}/approve")
        assert app_resp.status_code == 200, app_resp.text
        return app_resp.json()
    return created


def test_1_share_payload_excludes_text_options_and_answers(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, _batch, paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9101
        )
    )
    pq = seeded_db.scalar(
        select(PaperQuestion).where(PaperQuestion.paper_id == paper.id).limit(1)
    )
    assert pq is not None
    question = seeded_db.get(Question, pq.question_id)
    assert question is not None
    setter = seeded_db.get(User, question.setter_id)
    assert setter is not None

    setter_pw = (
        test_env["SEED_SETTER1_PASSWORD"]
        if setter.username == test_env["SEED_SETTER1_USERNAME"]
        else test_env["SEED_SETTER2_PASSWORD"]
    )
    login_client(client, setter.username, setter_pw)
    resp = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": question.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "share-decoy-check-1",
            "reason": "Setter share click test",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    decoy = body["decoy_share"]
    assert decoy is not None
    assert question.public_id in decoy["reference_id"]
    assert question.public_id in decoy["text"]

    combined = f"{decoy['title']} {decoy['text']} {decoy['url']} {decoy['reference_id']}"
    assert question.text not in combined
    assert question.option_a not in combined
    assert question.option_b not in combined
    assert question.option_c not in combined
    assert question.option_d not in combined
    assert f"correct_option" not in combined.lower()


def test_2_report_locks_whole_paper_only_other_papers_unaffected(
    client, seeded_db, issued_shares, test_env
) -> None:
    # Paper 1 from released exam
    _centre, _assignment, _batch, paper1, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9102
        )
    )

    # Create two completely isolated topics + 2 approved questions for Paper 2 (Phase 2 batch)
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    t_iso_1 = client.post("/api/topics", json={"name": "Isolated Topic A"}).json()
    t_iso_2 = client.post("/api/topics", json={"name": "Isolated Topic B"}).json()
    _create_and_approve_question(
        client,
        seeded_db,
        test_env,
        setter_username=test_env["SEED_SETTER1_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
        topic_id=t_iso_1["id"],
        text="Isolated topic alpha security question text for independent paper check?",
    )
    _create_and_approve_question(
        client,
        seeded_db,
        test_env,
        setter_username=test_env["SEED_SETTER2_USERNAME"],
        setter_password=test_env["SEED_SETTER2_PASSWORD"],
        topic_id=t_iso_2["id"],
        text="Isolated topic beta cryptography question text for independent paper check?",
    )
    admin = seeded_db.scalar(select(User).where(User.username == "admin"))
    assert admin is not None
    cfg2 = client.post(
        "/api/admin/generation-configs",
        json={
            "name": "Isolated Config P2",
            "num_papers": 1,
            "questions_per_paper": 2,
            "topic_quotas": {str(t_iso_1["id"]): 1, str(t_iso_2["id"]): 1},
            "max_per_setter": 2,
            "difficulty_map": {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0},
            "fairness_target_spread": 1.0,
        },
    )
    assert cfg2.status_code == 201, cfg2.text
    job2, batch2, _ = batch_job_service.enqueue_batch_generation(
        seeded_db, config_public_id=cfg2.json()["public_id"], seed=9922, actor=admin, run_sync=True
    )
    assert batch2 is not None
    paper2 = seeded_db.scalar(select(Paper).where(Paper.batch_id == batch2.id))
    assert paper2 is not None

    p1_pqs = list(
        seeded_db.scalars(select(PaperQuestion).where(PaperQuestion.paper_id == paper1.id)).all()
    )
    p2_pqs = list(
        seeded_db.scalars(select(PaperQuestion).where(PaperQuestion.paper_id == paper2.id)).all()
    )
    assert len(p1_pqs) == 4 and len(p2_pqs) == 2

    target_q = seeded_db.get(Question, p1_pqs[0].question_id)
    assert target_q is not None
    setter = seeded_db.get(User, target_q.setter_id)
    assert setter is not None
    setter_pw = (
        test_env["SEED_SETTER1_PASSWORD"]
        if setter.username == test_env["SEED_SETTER1_USERNAME"]
        else test_env["SEED_SETTER2_PASSWORD"]
    )
    login_client(client, setter.username, setter_pw)
    r = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": target_q.public_id,
            "paper_public_id": paper1.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "lock-scope-check-1",
            "reason": "Testing scoped lock",
        },
    )
    assert r.status_code == 201, r.text

    seeded_db.expire_all()
    p1_after = seeded_db.get(Paper, paper1.id)
    p2_after = seeded_db.get(Paper, paper2.id)
    assert p1_after is not None and p1_after.leak_status == "LEAK_LOCKED"
    assert p2_after is not None and p2_after.leak_status == "NONE"

    assert seeded_db.get(Question, target_q.id).status == QuestionStatus.LEAKED  # type: ignore[union-attr]
    for pq in p1_pqs[1:]:
        assert seeded_db.get(Question, pq.question_id).status == QuestionStatus.LOCKED  # type: ignore[union-attr]
    for pq in p2_pqs:
        assert seeded_db.get(Question, pq.question_id).status == QuestionStatus.APPROVED  # type: ignore[union-attr]


def test_3_423_on_delivery_autosave_submit_while_locked_and_answers_preserved(
    client, seeded_db, issued_shares, test_env
) -> None:
    from fastapi.testclient import TestClient

    centre, assignment, _batch, paper, _pkg, _rel_pub, cands = (
        _setup_released_exam_with_candidates(
            client,
            seeded_db,
            issued_shares,
            test_env,
            seed=9103,
            roll_passcodes=[("LOCK-01", "Pass1111")],
        )
    )
    a_pub = assignment["public_id"]
    c_code = centre["centre_code"]

    # Candidate logs in, reads Q0, saves answer rev 1
    assert _candidate_login(client, a_pub, c_code, "LOCK-01", "Pass1111", fp="pc-lock").status_code == 200
    q0 = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-lock"}).json()
    save_resp = client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0["question_ref"],
            "selected_slot_index": 1,
            "revision": 1,
            "client_request_id": "pre-lock-save-1",
        },
        headers={"X-Client-Fingerprint": "pc-lock"},
    )
    assert save_resp.status_code == 200, save_resp.text

    # Trigger share-click leak report on Q0's question using separate cookie jar (no lifespan restart)
    pq = seeded_db.scalar(select(PaperQuestion).where(PaperQuestion.paper_id == paper.id).limit(1))
    assert pq is not None
    leaked_q = seeded_db.get(Question, pq.question_id)
    assert leaked_q is not None
    setter = seeded_db.get(User, leaked_q.setter_id)
    assert setter is not None
    setter_pw = (
        test_env["SEED_SETTER1_PASSWORD"]
        if setter.username == test_env["SEED_SETTER1_USERNAME"]
        else test_env["SEED_SETTER2_PASSWORD"]
    )
    staff_client = TestClient(client.app)
    login_client(staff_client, setter.username, setter_pw)
    rep = staff_client.post(
        "/api/leak-reports",
        json={
            "question_public_id": leaked_q.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "mid-exam-lock-1",
        },
    )
    assert rep.status_code == 201, rep.text

    # Candidate delivery, autosave, and submit MUST return 423 Locked
    d_res = client.get("/api/cbt/questions/1", headers={"X-Client-Fingerprint": "pc-lock"})
    assert d_res.status_code == 423, d_res.text

    a_res = client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0["question_ref"],
            "selected_slot_index": 2,
            "revision": 2,
            "client_request_id": "post-lock-save-2",
        },
        headers={"X-Client-Fingerprint": "pc-lock"},
    )
    assert a_res.status_code == 423, a_res.text

    s_res = client.post(
        "/api/cbt/submit",
        json={"client_request_id": "post-lock-submit-1"},
        headers={"X-Client-Fingerprint": "pc-lock"},
    )
    assert s_res.status_code == 423, s_res.text

    # Saved answer rev 1 before lock is preserved in DB
    seeded_db.expire_all()
    saved_rows = list(
        seeded_db.scalars(
            select(CandidateAnswer).where(CandidateAnswer.question_ref == q0["question_ref"])
        ).all()
    )
    assert len(saved_rows) == 1
    assert saved_rows[0].revision == 1


def test_4_memory_wipe_packages_revoked_and_releases_invalidated(
    client, seeded_db, issued_shares, test_env
) -> None:
    from datetime import timedelta
    from tests.test_phase3c_secure_release import _setup_open_window_assignment

    centre, assignment, batch, paper, pkg_dict, rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9104
        )
    )
    a_pub = assignment["public_id"]

    # Assignment 2: validate auth code -> active ShareVault session waiting for shares
    centre2, assignment2, _batch2, paper2, _pkg2, _dl2 = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=91041
    )
    a2_pub = assignment2["public_id"]
    c2_pub = centre2["public_id"]
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    c2_code_resp = client.post(
        "/api/admin/releases/auth-codes",
        json={"assignment_public_id": a2_pub, "centre_public_id": c2_pub},
    )
    assert c2_code_resp.status_code == 201, c2_code_resp.text
    c2_code = c2_code_resp.json()["raw_authorization_code"]
    rel2_resp = client.post(
        "/api/admin/releases/validate-code",
        json={"assignment_public_id": a2_pub, "centre_public_id": c2_pub, "authorization_code": c2_code},
    )
    assert rel2_resp.status_code == 200, rel2_resp.text
    rel2_pub = rel2_resp.json()["public_id"]
    assert share_vault.is_active_and_unexpired(rel2_pub) is True

    # Assignment 3: bind `paper` to `centre2` with an UNUSED ACTIVE auth code (not yet validated)
    start3 = utc_now() + timedelta(minutes=15)
    s3_resp = client.post(
        "/api/admin/exam-sessions",
        json={
            "title": "Unused Code Lock Check",
            "exam_date": start3.date().isoformat(),
            "start_utc": start3.isoformat(),
            "end_utc": (start3 + timedelta(minutes=60)).isoformat(),
            "timezone": "UTC",
            "duration_minutes": 60,
            "batch_public_id": batch.public_id,
            "centre_public_id": c2_pub,
            "paper_public_ids": [paper.public_id],
        },
    )
    assert s3_resp.status_code == 201, s3_resp.text
    a3_pub = s3_resp.json()["assignments"][0]["public_id"]
    assert (
        client.post(
            f"/api/admin/assignments/{a3_pub}/transition",
            json={"target_status": "SCHEDULED", "reason": "Scheduled"},
        ).status_code
        == 200
    )
    pkg3 = client.post(
        "/api/admin/packages/generate",
        json={"assignment_public_id": a3_pub, "centre_public_id": c2_pub},
    ).json()
    assert (
        client.post(
            f"/api/admin/packages/{pkg3['public_id']}/download/start",
            json={"centre_public_id": c2_pub},
        ).status_code
        == 200
    )
    assert (
        client.post(
            f"/api/admin/packages/{pkg3['public_id']}/verify",
            json={"target": "centre", "centre_public_id": c2_pub},
        ).status_code
        == 200
    )
    c3_code = client.post(
        "/api/admin/releases/auth-codes",
        json={"assignment_public_id": a3_pub, "centre_public_id": c2_pub},
    )
    assert c3_code.status_code == 201, c3_code.text

    # Verify Assignment 1 memory handle exists, then lock Paper 1 -> wipes handle, revokes packages, revokes rel1 & active code3
    assert released_paper_store.get_handle_by_assignment(a_pub) is not None
    lock_resp = client.post(
        f"/api/admin/batch-papers/{paper.public_id}/lock",
        json={
            "reason": "Emergency containment check for memory and packages",
            "client_request_id": "mem-pkg-wipe-1",
        },
    )
    assert lock_resp.status_code == 200, lock_resp.text
    assert released_paper_store.get_handle_by_assignment(a_pub) is None

    # Lock Paper 2 -> also wipes share_vault for rel2_pub
    lock2_resp = client.post(
        f"/api/admin/batch-papers/{paper2.public_id}/lock",
        json={
            "reason": "Emergency containment check on pending release",
            "client_request_id": "mem-pkg-wipe-2",
        },
    )
    assert lock2_resp.status_code == 200, lock2_resp.text
    assert share_vault.is_active_and_unexpired(rel2_pub) is False

    seeded_db.expire_all()
    pkg_row = seeded_db.scalar(
        select(ExamPackage).where(ExamPackage.public_id == pkg_dict["public_id"])
    )
    assert pkg_row is not None and pkg_row.status == PackageStatus.REVOKED
    assert pkg_row.is_current is False

    rel_row = seeded_db.scalar(
        select(AssignmentRelease).where(AssignmentRelease.public_id == rel_pub)
    )
    assert rel_row is not None and rel_row.status == ReleaseStatus.REVOKED

    a3_id = seeded_db.scalar(
        select(CentreExamAssignment.id).where(CentreExamAssignment.public_id == a3_pub)
    )
    codes3 = list(
        seeded_db.scalars(
            select(CentreAuthCode).where(CentreAuthCode.assignment_id == a3_id)
        ).all()
    )
    assert len(codes3) == 1 and codes3[0].status == AuthCodeStatus.REVOKED


def test_5_locked_and_leaked_questions_excluded_from_generation(
    client, seeded_db, issued_shares, test_env
) -> None:
    _centre, _assignment, _batch, paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9105
        )
    )
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    lock_resp = client.post(
        f"/api/admin/batch-papers/{paper.public_id}/lock",
        json={
            "reason": "Lock 4 questions so pool shrinks from 20 to 16",
            "client_request_id": "pool-exclusion-1",
        },
    )
    assert lock_resp.status_code == 200, lock_resp.text

    seeded_db.expire_all()
    topics = list(seeded_db.scalars(select(Topic).order_by(Topic.id.asc())).all())
    admin = seeded_db.scalar(select(User).where(User.username == "admin"))
    assert admin is not None

    # Each topic initially had 10 approved; locking a 4-question paper (2 per topic) leaves 8 per topic.
    # Requesting 9 per topic in Phase 2 MUST fail pool validation because LOCKED/LEAKED are excluded.
    cfg_too_big = client.post(
        "/api/admin/generation-configs",
        json={
            "name": "Pool Exclusion Check Too Big",
            "num_papers": 1,
            "questions_per_paper": 18,
            "topic_quotas": {str(topics[0].id): 9, str(topics[1].id): 9},
            "max_per_setter": 10,
            "difficulty_map": {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0},
            "fairness_target_spread": 2.0,
        },
    )
    assert cfg_too_big.status_code == 201, cfg_too_big.text
    job, batch, _ = batch_job_service.enqueue_batch_generation(
        seeded_db, config_public_id=cfg_too_big.json()["public_id"], seed=11, actor=admin, run_sync=True
    )
    assert job.status.value == "FAILED"
    assert batch is None

    # Phase 1 paper generation demanding all 8 remaining per topic -> succeeds using ONLY non-locked/non-leaked
    p1_paper = paper_generation_service.generate_paper(
        seeded_db,
        created_by_user_id=admin.id,
        seed=44,
        config=paper_generation_service.PaperGenerationConfig(total_questions=16, per_topic_quota=8),
    )
    selected_qids = [
        pq.question_id
        for pq in seeded_db.scalars(
            select(PaperQuestion).where(PaperQuestion.paper_id == p1_paper.id)
        ).all()
    ]
    for qid in selected_qids:
        assert seeded_db.get(Question, qid).status == QuestionStatus.APPROVED  # type: ignore[union-attr]


def test_6_replacement_plus_admin_approval_unlocks_while_setter_or_invalid_fails(
    client, seeded_db, issued_shares, test_env
) -> None:
    _centre, assignment, _batch, paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9106
        )
    )
    pq = seeded_db.scalar(select(PaperQuestion).where(PaperQuestion.paper_id == paper.id).limit(1))
    assert pq is not None
    leaked_q = seeded_db.get(Question, pq.question_id)
    assert leaked_q is not None
    setter = seeded_db.get(User, leaked_q.setter_id)
    assert setter is not None
    setter_pw = (
        test_env["SEED_SETTER1_PASSWORD"]
        if setter.username == test_env["SEED_SETTER1_USERNAME"]
        else test_env["SEED_SETTER2_PASSWORD"]
    )

    login_client(client, setter.username, setter_pw)
    rep = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": leaked_q.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "unlock-flow-rep-1",
        },
    ).json()
    report_pub = rep["public_id"]

    # 1. Setter inserts PENDING replacement pointing to leaked question -> does NOT unlock, and Setter cannot unlock
    pending_rep = _create_and_approve_question(
        client,
        seeded_db,
        test_env,
        setter_username=setter.username,
        setter_password=setter_pw,
        topic_id=leaked_q.topic_id,
        difficulty=leaked_q.difficulty.value,
        text="Replacement question still pending approval should not unlock paper?",
        replaces_question_public_id=leaked_q.public_id,
        approve=False,
    )
    login_client(client, setter.username, setter_pw)
    setter_unlock = client.post(
        f"/api/admin/leak-reports/{report_pub}/unlock-with-replacement",
        json={"replacement_question_public_id": pending_rep["public_id"], "reason": "Setter self unlock"},
    )
    assert setter_unlock.status_code == 403

    seeded_db.expire_all()
    assert (
        seeded_db.scalar(
            select(ExamSession).where(ExamSession.public_id == assignment["exam_session"]["public_id"])
        ).status
        == ExamSessionStatus.LEAK_LOCKED
    )

    # 2. Admin rejects self-replacement, unreferenced question, and PENDING replacement (with step-up header)
    from tests.test_admin_edit_stepup import _enroll_admin_totp, _issue_stepup_for_paper

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    sec, _ = _enroll_admin_totp(client)
    stepup = _issue_stepup_for_paper(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=sec,
        paper_ref=paper.public_id,
    )
    stepup_hdr = {"X-Admin-Edit-Token": stepup["edit_token"]}
    same_fail = client.post(
        f"/api/admin/leak-reports/{report_pub}/unlock-with-replacement",
        json={"replacement_question_public_id": leaked_q.public_id, "reason": "Invalid self replace"},
        headers=stepup_hdr,
    )
    assert same_fail.status_code == 422

    pend_fail = client.post(
        f"/api/admin/leak-reports/{report_pub}/unlock-with-replacement",
        json={"replacement_question_public_id": pending_rep["public_id"], "reason": "Still pending"},
        headers=stepup_hdr,
    )
    assert pend_fail.status_code == 409

    # 3. Admin approves replacement -> setter alone still hadn't unlocked; now Admin approves unlock -> unlocks & repackages!
    pending_row = seeded_db.scalar(
        select(Question).where(Question.public_id == pending_rep["public_id"])
    )
    assert pending_row is not None
    assert client.post(f"/api/admin/questions/{pending_row.id}/approve").status_code == 200

    unlock_res = client.post(
        f"/api/admin/leak-reports/{report_pub}/unlock-with-replacement",
        json={
            "replacement_question_public_id": pending_rep["public_id"],
            "reason": "Verified clean replacement inserted and approved",
        },
        headers=stepup_hdr,
    )
    assert unlock_res.status_code == 200, unlock_res.text
    u_data = unlock_res.json()
    assert u_data["status"] == "RESOLVED_REPLACED"
    assert u_data["requires_fresh_phase3c_release"] is True
    assert len(u_data["regenerated_paper_public_ids"]) == 1
    assert len(u_data["repackaged_package_public_ids"]) == 1

    # Leaked question remains permanently LEAKED; replacement is APPROVED
    seeded_db.expire_all()
    assert seeded_db.get(Question, leaked_q.id).status == QuestionStatus.LEAKED  # type: ignore[union-attr]
    assert seeded_db.get(Question, pending_row.id).status == QuestionStatus.APPROVED  # type: ignore[union-attr]

    # Package version incremented to 2
    new_pkg = seeded_db.scalar(
        select(ExamPackage).where(ExamPackage.public_id == u_data["repackaged_package_public_ids"][0])
    )
    assert new_pkg is not None and new_pkg.version == 2 and new_pkg.is_current is True


def test_7_manual_admin_lock_and_false_alarm_unlock(
    client, seeded_db, issued_shares, test_env
) -> None:
    _centre, _assignment, _batch, paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9107
        )
    )
    # Non-admin (setter) blocked from manual lock
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    forbidden = client.post(
        f"/api/admin/batch-papers/{paper.public_id}/lock",
        json={"reason": "Setter cannot call admin manual lock", "client_request_id": "nonadmin-1"},
    )
    assert forbidden.status_code == 403

    # Admin requires written reason (>= 5 chars)
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    bad_reason = client.post(
        f"/api/admin/batch-papers/{paper.public_id}/lock",
        json={"reason": "no", "client_request_id": "admin-bad-reason"},
    )
    assert bad_reason.status_code == 422

    # Valid admin manual lock
    ok = client.post(
        f"/api/admin/batch-papers/{paper.public_id}/lock",
        json={"reason": "Suspected unauthorized print observed", "client_request_id": "admin-lock-1"},
    )
    assert ok.status_code == 200, ok.text
    report_data = ok.json()
    assert report_data["source"] == "ADMIN_MANUAL"

    # Admin false-alarm unlock requires written reason + step-up token and restores cleanly
    from tests.test_admin_edit_stepup import _enroll_admin_totp, _issue_stepup_for_paper

    sec, _ = _enroll_admin_totp(client)
    stepup = _issue_stepup_for_paper(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=sec,
        paper_ref=paper.public_id,
    )
    fa = client.post(
        f"/api/admin/leak-reports/{report_data['public_id']}/unlock-false-alarm",
        json={"reason": "Confirmed photocopy was training blank from archive"},
        headers={"X-Admin-Edit-Token": stepup["edit_token"]},
    )
    assert fa.status_code == 200, fa.text
    fa_data = fa.json()
    assert fa_data["status"] == "RESOLVED_FALSE_ALARM"
    assert fa_data["requires_fresh_phase3c_release"] is True


def test_8_idempotency_rate_limit_idor_and_candidate_flag(
    client, seeded_db, issued_shares, test_env, monkeypatch
) -> None:
    from fastapi.testclient import TestClient

    centre, assignment, _batch, paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client,
            seeded_db,
            issued_shares,
            test_env,
            seed=9108,
            roll_passcodes=[("FLAG-01", "Pin1234!")],
        )
    )
    pqs = list(seeded_db.scalars(select(PaperQuestion).where(PaperQuestion.paper_id == paper.id)).all())
    q0 = seeded_db.get(Question, pqs[0].question_id)
    assert q0 is not None
    owner = seeded_db.get(User, q0.setter_id)
    assert owner is not None
    other_setter_uname = (
        test_env["SEED_SETTER2_USERNAME"]
        if owner.username == test_env["SEED_SETTER1_USERNAME"]
        else test_env["SEED_SETTER1_USERNAME"]
    )
    other_setter_pw = (
        test_env["SEED_SETTER2_PASSWORD"]
        if owner.username == test_env["SEED_SETTER1_USERNAME"]
        else test_env["SEED_SETTER1_PASSWORD"]
    )
    owner_pw = (
        test_env["SEED_SETTER1_PASSWORD"]
        if owner.username == test_env["SEED_SETTER1_USERNAME"]
        else test_env["SEED_SETTER2_PASSWORD"]
    )

    # 1. IDOR: another setter cannot report owner's question
    login_client(client, other_setter_uname, other_setter_pw)
    idor_resp = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q0.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "idor-attempt-1",
        },
    )
    assert idor_resp.status_code == 403

    # 2. Candidate click rejected when CANDIDATE_SHARE_ENABLED=false; accepted with NEEDS_INVESTIGATION when true
    cand_client = TestClient(client.app)
    assert (
        _candidate_login(
            cand_client,
            assignment["public_id"],
            centre["centre_code"],
            "FLAG-01",
            "Pin1234!",
            fp="pc-flag",
        ).status_code
        == 200
    )
    blocked_cand = cand_client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q0.public_id,
            "source": "CANDIDATE_CLICK",
            "client_request_id": "cand-blocked-1",
        },
        headers={"X-Client-Fingerprint": "pc-flag"},
    )
    assert blocked_cand.status_code == 403

    monkeypatch.setenv("CANDIDATE_SHARE_ENABLED", "true")
    get_settings.cache_clear()
    flagged = cand_client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q0.public_id,
            "source": "CANDIDATE_CLICK",
            "client_request_id": "cand-demo-flag-1",
        },
        headers={"X-Client-Fingerprint": "pc-flag"},
    )
    assert flagged.status_code == 201, flagged.text
    assert flagged.json()["investigation_flag"] == "NEEDS_INVESTIGATION"
    assert flagged.json()["source"] == "CANDIDATE_CLICK"

    # 3. Idempotent duplicate report for owner
    login_client(client, owner.username, owner_pw)
    first = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q0.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "idem-key-1",
        },
    )
    assert first.status_code == 201
    assert first.json()["idempotent_replay"] is False

    second = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q0.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "idem-key-1",
        },
    )
    assert second.status_code == 201
    assert second.json()["idempotent_replay"] is True
    assert second.json()["public_id"] == first.json()["public_id"]

    # 4. Rate limit works (default window max is 5; test tightening via monkeypatch env)
    monkeypatch.setenv("LEAK_REPORT_MAX_PER_WINDOW", "1")
    get_settings.cache_clear()
    rate_hit = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q0.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "rate-limit-second-key",
        },
    )
    assert rate_hit.status_code == 429
    monkeypatch.setenv("LEAK_REPORT_MAX_PER_WINDOW", "5")
    get_settings.cache_clear()


def test_9_share_config_disabled_by_default(client) -> None:
    resp = client.get("/api/cbt/share-config")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"candidate_share_enabled": False}


def test_10_audit_chain_verifies_and_zero_secrets_or_question_text_logged(
    client, seeded_db, issued_shares, test_env
) -> None:
    _centre, _assignment, _batch, paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9110
        )
    )
    pq = seeded_db.scalar(select(PaperQuestion).where(PaperQuestion.paper_id == paper.id).limit(1))
    assert pq is not None
    q0 = seeded_db.get(Question, pq.question_id)
    assert q0 is not None
    setter = seeded_db.get(User, q0.setter_id)
    assert setter is not None
    setter_pw = (
        test_env["SEED_SETTER1_PASSWORD"]
        if setter.username == test_env["SEED_SETTER1_USERNAME"]
        else test_env["SEED_SETTER2_PASSWORD"]
    )
    login_client(client, setter.username, setter_pw)
    assert (
        client.post(
            "/api/leak-reports",
            json={
                "question_public_id": q0.public_id,
                "paper_public_id": paper.public_id,
                "source": "SHARE_CLICK",
                "client_request_id": "audit-verify-1",
            },
        ).status_code
        == 201
    )

    seeded_db.expire_all()
    chain = audit.verify_audit_chain(seeded_db)
    assert chain.valid is True, f"Broken chain at sequence {chain.broken_at_sequence}"

    events = list(seeded_db.scalars(select(AuditLog).order_by(AuditLog.id.asc())).all())
    event_types = {e.event_type for e in events}
    assert {"LEAK_REPORTED", "PAPER_LOCKED", "PACKAGES_REVOKED"}.issubset(event_types)

    leak_events = [
        e
        for e in events
        if e.event_type in {"LEAK_REPORTED", "PAPER_LOCKED", "PACKAGES_REVOKED"}
    ]
    joined_leak_details = "\n".join(e.details_json for e in leak_events)
    assert q0.text not in joined_leak_details
    assert "option_a" not in joined_leak_details
    assert "correct_option" not in joined_leak_details
    assert "V1-" not in joined_leak_details


def test_11_e2e_share_lock_to_replacement_repackage_and_fresh_release_resume(
    client, seeded_db, issued_shares, test_env
) -> None:
    from fastapi.testclient import TestClient

    centre, assignment, _batch, paper, pkg_dict, rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client,
            seeded_db,
            issued_shares,
            test_env,
            seed=9111,
            roll_passcodes=[("E2E-01", "PassE2E!")],
        )
    )
    a_pub = assignment["public_id"]
    c_pub = centre["public_id"]
    c_code = centre["centre_code"]

    cand_client = TestClient(client.app)
    # Step A: Candidate starts exam, loads Q0, saves answer rev 1
    assert _candidate_login(cand_client, a_pub, c_code, "E2E-01", "PassE2E!", fp="pc-e2e").status_code == 200
    q0_cbt = cand_client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-e2e"}).json()
    assert (
        cand_client.post(
            "/api/cbt/answers",
            json={
                "question_index": 0,
                "question_ref": q0_cbt["question_ref"],
                "selected_slot_index": 0,
                "revision": 1,
                "client_request_id": "e2e-save-before-lock",
            },
            headers={"X-Client-Fingerprint": "pc-e2e"},
        ).status_code
        == 200
    )

    # Pick another question from the same paper (Q1 in candidate order) to simulate leaking Q1
    q1_cbt = cand_client.get("/api/cbt/questions/1", headers={"X-Client-Fingerprint": "pc-e2e"}).json()
    leaked_q = seeded_db.scalar(
        select(Question).where(Question.public_id == q1_cbt["question_ref"])
    )
    assert leaked_q is not None
    setter = seeded_db.get(User, leaked_q.setter_id)
    assert setter is not None
    setter_pw = (
        test_env["SEED_SETTER1_PASSWORD"]
        if setter.username == test_env["SEED_SETTER1_USERNAME"]
        else test_env["SEED_SETTER2_PASSWORD"]
    )

    # Step B: Setter clicks Share on leaked_q -> paper locked, package REVOKED, handle wiped
    login_client(client, setter.username, setter_pw)
    share_res = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": leaked_q.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "e2e-share-lock-1",
            "reason": "Question shared externally",
        },
    )
    assert share_res.status_code == 201, share_res.text
    report_pub = share_res.json()["public_id"]
    assert released_paper_store.get_handle_by_assignment(a_pub) is None

    # Candidate receives 423 while locked
    assert (
        cand_client.get("/api/cbt/questions/1", headers={"X-Client-Fingerprint": "pc-e2e"}).status_code
        == 423
    )

    # Step C: Setter submits replacement with replaces_question_public_id, Admin approves replacement question
    rep_q = _create_and_approve_question(
        client,
        seeded_db,
        test_env,
        setter_username=setter.username,
        setter_password=setter_pw,
        topic_id=leaked_q.topic_id,
        difficulty=leaked_q.difficulty.value,
        text="Brand new clean replacement question after leak incident?",
        replaces_question_public_id=leaked_q.public_id,
        approve=True,
    )

    # Step D: Admin approves unlock with step-up -> paper regenerated & validated, repackaged v2, session unlocked
    from tests.test_admin_edit_stepup import _enroll_admin_totp, _issue_stepup_for_paper

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    sec, _ = _enroll_admin_totp(client)
    stepup = _issue_stepup_for_paper(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=sec,
        paper_ref=paper.public_id,
    )
    unlock_res = client.post(
        f"/api/admin/leak-reports/{report_pub}/unlock-with-replacement",
        json={
            "replacement_question_public_id": rep_q["public_id"],
            "reason": "Approved replacement for E2E re-release",
        },
        headers={"X-Admin-Edit-Token": stepup["edit_token"]},
    )
    assert unlock_res.status_code == 200, unlock_res.text
    unlock_body = unlock_res.json()
    new_pkg_pub = unlock_body["repackaged_package_public_ids"][0]

    # Download & verify new v2 SEP3B package before fresh Phase 3C release
    dl = client.post(
        f"/api/admin/packages/{new_pkg_pub}/download/start",
        json={"centre_public_id": c_pub},
    )
    assert dl.status_code == 200 and dl.json()["status"] == "COMPLETED", dl.text
    ver = client.post(
        f"/api/admin/packages/{new_pkg_pub}/verify",
        json={"target": "centre", "centre_public_id": c_pub},
    )
    assert ver.status_code == 200 and ver.json()["overall_status"] == "PASS", ver.text

    # Step E: Explicit Admin re-arm of REVOKED release, then fresh Phase 3C release (new code + 3-of-5 shares)
    rearm = client.post(
        f"/api/admin/releases/{rel_pub}/rearm",
        json={"reason": "Re-arm after leak replacement verification"},
    )
    assert rearm.status_code == 200, rearm.text

    _fresh_code, fresh_rel = _provision_and_validate_code(client, c_pub, a_pub)
    fresh_rel_pub = fresh_rel["public_id"]
    _submit_three_custodian_shares(client, test_env, issued_shares, fresh_rel_pub, a_pub, c_pub)
    re_unlock = client.post(f"/api/admin/releases/{fresh_rel_pub}/unlock", json={})
    assert re_unlock.status_code == 200 and re_unlock.json()["status"] == "DECRYPTED", re_unlock.text

    # Step F: Candidate resumes exam: previously saved Q0 answer is intact, Q1 now serves replacement question
    resumed_q0 = cand_client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-e2e"})
    assert resumed_q0.status_code == 200, resumed_q0.text
    assert resumed_q0.json()["question_ref"] == q0_cbt["question_ref"]
    assert resumed_q0.json()["selected_slot_index"] == 0

    resumed_q1 = cand_client.get("/api/cbt/questions/1", headers={"X-Client-Fingerprint": "pc-e2e"})
    assert resumed_q1.status_code == 200, resumed_q1.text
    assert resumed_q1.json()["question_ref"] == rep_q["public_id"]

    # Finalize exam successfully
    fin = cand_client.post(
        "/api/cbt/submit",
        json={"client_request_id": "e2e-final-submit"},
        headers={"X-Client-Fingerprint": "pc-e2e"},
    )
    assert fin.status_code == 200, fin.text
