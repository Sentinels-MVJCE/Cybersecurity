"""Tests for Setter-Scoped Leak Lock, Replacement Rules, Paper-Leaked Report, and Unique Paper Key."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

from app.models import (
    ActiveExamRecoveryPolicy,
    AuditLog,
    CandidateAnswer,
    CandidateSession,
    ExamCandidate,
    ExamPackage,
    ExamRecoveryCase,
    ExamSession,
    ExamSessionStatus,
    JobStatus,
    LeakInvestigationCase,
    PackageStatus,
    Paper,
    PaperBatch,
    PaperQuestion,
    Question,
    QuestionSecurityStatus,
    QuestionStatus,
    RecoveryStatus,
    Topic,
    User,
)
from app.models.entities import utc_now
from app.schemas.batch import GenerationConfigCreateRequest
from app.security import audit
from app.security.totp import compute_totp_code
from app.services import batch_job_service, fingerprint_service, paper_generation_service
from app.services.release_memory import released_paper_store
from tests.conftest import BACKEND_DIR, login_client
from tests.test_admin_edit_stepup import _enroll_admin_totp
from tests.test_phase3c_secure_release import (
    _provision_and_validate_code,
    _submit_three_custodian_shares,
)


def _issue_stepup_for_target(
    client,
    *,
    password: str,
    secret_b32: str,
    target_ref: str,
    scope_type: str = "INVESTIGATION",
    step_offset: int = 0,
) -> str:
    payload = {
        "password": password,
        "totp_code": compute_totp_code(secret_b32, step_offset=step_offset),
        "scope_type": scope_type,
    }
    if scope_type == "PAPER":
        payload["paper_ref"] = target_ref
    else:
        payload["target_ref"] = target_ref
    resp = client.post("/api/admin/stepup/issue", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()["edit_token"]
from tests.test_phase3d_offline_cbt import (
    _candidate_login,
    _setup_released_exam_with_candidates,
)


def _create_approved_q(
    seeded_db,
    *,
    setter: User,
    topic_id: int,
    difficulty: str = "MEDIUM",
    tag: str,
) -> Question:
    diff_enum = Question.__table__.c.difficulty.type.enum_class(difficulty)
    q = Question(
        setter_id=setter.id,
        author_user_id=setter.id,
        topic_id=topic_id,
        difficulty=diff_enum,
        text=f"Setter-scoped verification item {tag} in topic {topic_id}?",
        option_a=f"Alpha {tag}",
        option_b=f"Beta {tag}",
        option_c=f"Gamma {tag}",
        option_d=f"Delta {tag}",
        correct_option="B",
        status=QuestionStatus.APPROVED,
        normalized_hash=fingerprint_service.compute_sha256_hex(f"norm:{tag}"),
        security_status=QuestionSecurityStatus.ACTIVE,
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    seeded_db.add(q)
    seeded_db.flush()
    return q


def _make_paper_with_questions(
    seeded_db, *, creator: User, qs: list[Question], seed: int
) -> Paper:
    now = utc_now()
    p_pub = str(uuid.uuid4())
    split_inputs = [
        fingerprint_service.PaperQuestionContentInput(
            position=pos,
            public_id=q.public_id,
            topic_id=q.topic_id,
            topic_name=q.topic.name,
            setter_username=q.setter.username,
            difficulty=q.difficulty.value,
            difficulty_value=0.0,
            text=q.text,
            option_a=q.option_a,
            option_b=q.option_b,
            option_c=q.option_c,
            option_d=q.option_d,
            correct_option=q.correct_option,
        )
        for pos, q in enumerate(qs, start=1)
    ]
    split_fp = fingerprint_service.build_split_paper_fingerprints(
        paper_public_id=p_pub,
        paper_index=1,
        ordered_questions=split_inputs,
        config_public_id="standalone",
        seed=seed,
        snapshot_hash="standalone",
        algorithm_version="test-1.0.0",
        generated_at=now,
        job_public_id="standalone",
        creator_username=creator.username,
        duration_ms=0,
    )
    p = Paper(
        public_id=p_pub,
        unique_paper_key=fingerprint_service.build_unique_paper_key(
            paper_public_id=p_pub,
            fingerprint_sha256=split_fp.manifest_content_hash,
            paper_content_hash=split_fp.paper_content_hash,
        ),
        created_by=creator.id,
        created_at=now,
        random_seed=seed,
        manifest_json="{}",
        fingerprint_sha256="0" * 64,
        manifest_content_json=split_fp.manifest_content_json,
        manifest_content_hash=split_fp.manifest_content_hash,
        manifest_metadata_json=split_fp.manifest_metadata_json,
        paper_content_json=split_fp.paper_content_json,
        paper_content_hash=split_fp.paper_content_hash,
    )
    seeded_db.add(p)
    seeded_db.flush()
    fp = fingerprint_service.create_paper_fingerprint(
        paper_id=p.id, generated_at=now, question_ids=[q.id for q in qs]
    )
    p.manifest_json = fp.manifest_json
    p.fingerprint_sha256 = fp.fingerprint_sha256
    for pos, q in enumerate(qs, start=1):
        seeded_db.add(PaperQuestion(paper_id=p.id, question_id=q.id, position=pos))
    seeded_db.commit()
    return p


def test_1_setter_scoped_lock_modes_and_isolation(client, seeded_db, test_env) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    s1 = seeded_db.scalar(select(User).where(User.username == test_env["SEED_SETTER1_USERNAME"]))
    s2 = seeded_db.scalar(select(User).where(User.username == test_env["SEED_SETTER2_USERNAME"]))
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert admin and s1 and s2 and topic

    # Construct 4 papers testing exact scope propagation:
    # P1: [q_leak(s1), q_s1_shared(s1), q_s2_p1(s2)]
    # P2: [q_s1_shared(s1), q_s2_p2(s2)] -> shares q_s1_shared with P1!
    # P3: [q_s2_only(s2), q_s2_only2(s2)] -> zero Setter1 questions!
    # P4: [q_s1_unrelated(s1), q_s2_p4(s2)] -> Setter1 question NOT in P1!
    q_leak = _create_approved_q(seeded_db, setter=s1, topic_id=topic.id, tag=f"leak-{uuid.uuid4().hex[:6]}")
    q_s1_shared = _create_approved_q(seeded_db, setter=s1, topic_id=topic.id, tag=f"s1shared-{uuid.uuid4().hex[:6]}")
    q_s1_unrelated = _create_approved_q(seeded_db, setter=s1, topic_id=topic.id, tag=f"s1other-{uuid.uuid4().hex[:6]}")
    q_s2_p1 = _create_approved_q(seeded_db, setter=s2, topic_id=topic.id, tag=f"s2p1-{uuid.uuid4().hex[:6]}")
    q_s2_p2 = _create_approved_q(seeded_db, setter=s2, topic_id=topic.id, tag=f"s2p2-{uuid.uuid4().hex[:6]}")
    q_s2_only = _create_approved_q(seeded_db, setter=s2, topic_id=topic.id, tag=f"s2only-{uuid.uuid4().hex[:6]}")
    q_s2_only2 = _create_approved_q(seeded_db, setter=s2, topic_id=topic.id, tag=f"s2only2-{uuid.uuid4().hex[:6]}")
    q_s2_p4 = _create_approved_q(seeded_db, setter=s2, topic_id=topic.id, tag=f"s2p4-{uuid.uuid4().hex[:6]}")

    p1 = _make_paper_with_questions(seeded_db, creator=admin, qs=[q_leak, q_s1_shared, q_s2_p1], seed=101)
    p2 = _make_paper_with_questions(seeded_db, creator=admin, qs=[q_s1_shared, q_s2_p2], seed=102)
    p3 = _make_paper_with_questions(seeded_db, creator=admin, qs=[q_s2_only, q_s2_only2], seed=103)
    p4 = _make_paper_with_questions(seeded_db, creator=admin, qs=[q_s1_unrelated, q_s2_p4], seed=104)

    # Setters cannot inspect or update LEAK_SETTER_SCOPE
    login_client(client, s1.username, test_env["SEED_SETTER1_PASSWORD"])
    assert client.get("/api/admin/settings/leak-setter-scope").status_code == 403
    assert (
        client.put(
            "/api/admin/settings/leak-setter-scope",
            json={"leak_setter_scope": "PAPER_ONLY"},
        ).status_code
        == 403
    )

    # 1. Test PAPER_ONLY mode first
    login_client(client, admin.username, test_env["SEED_ADMIN_PASSWORD"])
    sc_po = client.put(
        "/api/admin/settings/leak-setter-scope",
        json={"leak_setter_scope": "PAPER_ONLY", "reason": "Test paper-only scope"},
    )
    assert sc_po.status_code == 200 and sc_po.json()["leak_setter_scope"] == "PAPER_ONLY"

    login_client(client, s1.username, test_env["SEED_SETTER1_PASSWORD"])
    r_po = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q_leak.public_id,
            "paper_public_id": p1.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "scope-po-1",
        },
    )
    assert r_po.status_code == 201, r_po.text
    assert r_po.json()["leak_setter_scope"] == "PAPER_ONLY"

    seeded_db.expire_all()
    assert seeded_db.get(Paper, p1.id).leak_status == "LEAK_LOCKED"
    assert seeded_db.get(Paper, p1.id).is_paper_leaked is True
    assert seeded_db.get(Paper, p2.id).leak_status == "NONE"  # PAPER_ONLY does not lock P2
    assert seeded_db.get(Question, q_s1_shared.id).security_status == QuestionSecurityStatus.ACTIVE

    # Restore via false alarm so we test SETTER_IN_AFFECTED_PAPERS next cleanly
    login_client(client, admin.username, test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)
    tok_p1 = _issue_stepup_for_target(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        target_ref=p1.public_id,
        scope_type="PAPER",
    )
    fa_res = client.post(
        f"/api/admin/leak-reports/{r_po.json()['public_id']}/unlock-false-alarm",
        json={"reason": "Clear test lock before checking setter affected papers scope"},
        headers={"X-Admin-Edit-Token": tok_p1},
    )
    assert fa_res.status_code == 200, fa_res.text

    # 2. Switch to SETTER_IN_AFFECTED_PAPERS (default)
    sc_def = client.put(
        "/api/admin/settings/leak-setter-scope",
        json={"leak_setter_scope": "SETTER_IN_AFFECTED_PAPERS", "reason": "Enable affected papers scope"},
    )
    assert sc_def.status_code == 200

    login_client(client, s1.username, test_env["SEED_SETTER1_PASSWORD"])
    r_aff = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q_leak.public_id,
            "paper_public_id": p1.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "scope-aff-1",
        },
    )
    assert r_aff.status_code == 201, r_aff.text
    aff_body = r_aff.json()
    assert aff_body["leak_setter_scope"] == "SETTER_IN_AFFECTED_PAPERS"
    assert aff_body["affected_setter_username"] == s1.username
    assert aff_body["locked_setter_questions_count"] == 2  # q_leak + q_s1_shared
    assert set(aff_body["locked_paper_public_ids"]) == {p1.public_id, p2.public_id}
    assert "needs investigation" in aff_body["setter_precaution_notice"].lower()

    seeded_db.expire_all()
    # q_leak and q_s1_shared are SUSPECTED; q_s2_* stay ACTIVE; q_s1_unrelated stays ACTIVE & APPROVED!
    assert seeded_db.get(Question, q_leak.id).status == QuestionStatus.LEAKED
    assert seeded_db.get(Question, q_leak.id).security_status == QuestionSecurityStatus.SUSPECTED
    assert seeded_db.get(Question, q_s1_shared.id).status == QuestionStatus.LOCKED
    assert seeded_db.get(Question, q_s1_shared.id).security_status == QuestionSecurityStatus.SUSPECTED
    assert seeded_db.get(Question, q_s2_p1.id).security_status == QuestionSecurityStatus.ACTIVE
    assert seeded_db.get(Question, q_s1_unrelated.id).status == QuestionStatus.APPROVED
    assert seeded_db.get(Question, q_s1_unrelated.id).security_status == QuestionSecurityStatus.ACTIVE
    # P1 & P2 locked + PAPER LEAKED; P3 & P4 completely untouched!
    assert seeded_db.get(Paper, p1.id).is_paper_leaked is True
    assert seeded_db.get(Paper, p2.id).is_paper_leaked is True
    assert seeded_db.get(Paper, p3.id).leak_status == "NONE"
    assert seeded_db.get(Paper, p4.id).leak_status == "NONE"

    # Second report for same question+paper reuses SAME single Task 5 investigation case (no duplicates!)
    r_aff2 = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q_leak.public_id,
            "paper_public_id": p1.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "scope-aff-2-diff-req",
        },
    )
    assert r_aff2.status_code == 201
    cases_for_q = list(
        seeded_db.scalars(
            select(LeakInvestigationCase).where(
                LeakInvestigationCase.primary_question_id == q_leak.id
            )
        ).all()
    )
    assert len(cases_for_q) == 1

    # Verify SETTER_QUESTIONS_LOCKED audit log entry contains setter ref, count, paper ids, and zero question text
    audit_rows = list(
        seeded_db.scalars(
            select(AuditLog).where(AuditLog.event_type == "SETTER_QUESTIONS_LOCKED")
        ).all()
    )
    assert len(audit_rows) >= 1
    assert audit.verify_audit_chain(seeded_db).valid is True
    for ar in audit_rows:
        assert "Setter-scoped verification item" not in ar.details_json
        details = json.loads(ar.details_json)
        assert "question_refs" in details and "count" in details and "paper_ids" in details

    # 3. Switch to SETTER_ALL_QUESTIONS -> locks q_s1_unrelated + P4 too, still leaving P3 untouched!
    login_client(client, admin.username, test_env["SEED_ADMIN_PASSWORD"])
    assert (
        client.put(
            "/api/admin/settings/leak-setter-scope",
            json={"leak_setter_scope": "SETTER_ALL_QUESTIONS", "reason": "Full setter escalation"},
        ).status_code
        == 200
    )
    r_all = client.post(
        f"/api/admin/papers/{p1.id}/lock",
        json={"reason": "Manual admin escalation under all-questions scope", "client_request_id": "scope-all-1"},
    )
    assert r_all.status_code == 200, r_all.text
    seeded_db.expire_all()
    assert seeded_db.get(Question, q_s1_unrelated.id).status == QuestionStatus.LOCKED
    assert seeded_db.get(Question, q_s1_unrelated.id).security_status == QuestionSecurityStatus.SUSPECTED
    assert seeded_db.get(Paper, p4.id).leak_status == "LEAK_LOCKED"
    assert seeded_db.get(Paper, p4.id).is_paper_leaked is True
    assert seeded_db.get(Paper, p3.id).leak_status == "NONE"
    assert seeded_db.get(Paper, p3.id).is_paper_leaked is False


def test_2_paper_leaked_report_visibility_and_cbt_share_secrecy(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, batch, paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9202, roll_passcodes=[("VIS-01", "Pin1234!")]
        )
    )
    # Candidate view MUST NOT expose setter usernames or unique_paper_key
    assert _candidate_login(client, assignment["public_id"], centre["centre_code"], "VIS-01", "Pin1234!", fp="pc-vis").status_code == 200
    cbt_q0 = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-vis"})
    assert cbt_q0.status_code == 200
    cbt_blob = json.dumps(cbt_q0.json())
    assert "unique_paper_key" not in cbt_blob
    assert "setter_username" not in cbt_blob
    assert test_env["SEED_SETTER1_USERNAME"] not in cbt_blob

    # Trigger share-click leak on a question from paper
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
    sr = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": leaked_q.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "vis-share-1",
        },
    )
    assert sr.status_code == 201, sr.text
    decoy_blob = json.dumps(sr.json()["decoy_share"])
    assert "PAPER-" not in decoy_blob
    assert setter.username not in decoy_blob
    assert leaked_q.text not in decoy_blob

    # Setter visibility: sees own setter_username and public_id, NEVER id/setter_id, NEVER admin leaked-papers!
    mine = client.get("/api/questions/mine").json()["items"]
    assert all(
        item["setter_username"] == setter.username
        and "id" not in item
        and "setter_id" not in item
        and item["public_id"]
        for item in mine
    )
    assert client.get("/api/admin/leak-reports/leaked-papers").status_code == 403

    # Admin sees Paper-Leaked report, Unique Paper Key, and contributing setters on both batch & single paper endpoints
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    lp_resp = client.get("/api/admin/leak-reports/leaked-papers")
    assert lp_resp.status_code == 200, lp_resp.text
    lp_rows = lp_resp.json()
    matched = [r for r in lp_rows if r["paper_public_id"] == paper.public_id]
    assert len(matched) == 1
    assert matched[0]["is_paper_leaked"] is True
    assert matched[0]["leak_status"] == "LEAK_LOCKED"
    assert matched[0]["unique_paper_key"].startswith("PAPER-")
    assert matched[0]["reporter_username"] == setter.username
    assert matched[0]["leaked_setter_username"] == setter.username
    assert matched[0]["leaked_question_public_id"] == leaked_q.public_id
    assert matched[0]["investigation_flag"] == "NEEDS_INVESTIGATION"

    bdetail = client.get(f"/api/admin/batches/{batch.public_id}").json()
    bp_match = next(bp for bp in bdetail["papers"] if bp["public_id"] == paper.public_id)
    assert bp_match["unique_paper_key"] == matched[0]["unique_paper_key"]
    assert bp_match["is_paper_leaked"] is True
    assert len(bp_match["contributing_setters"]) >= 1
    assert sum(s["question_count"] for s in bp_match["contributing_setters"]) == 4

    # Phase 1 paper summary also exposes unique_paper_key + contributing_setters
    p1 = paper_generation_service.generate_paper(
        seeded_db,
        created_by_user_id=seeded_db.scalar(select(User.id).where(User.username == "admin")),  # type: ignore[arg-type]
        seed=555,
        config=paper_generation_service.PaperGenerationConfig(total_questions=6, per_topic_quota=3),
    )
    p1_list = client.get("/api/admin/papers").json()
    p1_sum = next(item for item in p1_list if item["id"] == p1.id)
    assert p1_sum["unique_paper_key"].startswith("PAPER-")
    assert sum(s["question_count"] for s in p1_sum["contributing_setters"]) == 6


def test_3_locked_setter_replacement_rules_and_minimal_fallback_e2e(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, _batch, paper, _pkg, old_rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9203, roll_passcodes=[("MIN-01", "Pin1234!")]
        )
    )
    a_pub = assignment["public_id"]
    c_pub = centre["public_id"]
    c_code = centre["centre_code"]

    # Candidate answers before leak
    cand_client = TestClient(client.app)
    assert _candidate_login(cand_client, a_pub, c_code, "MIN-01", "Pin1234!", fp="pc-min").status_code == 200
    q0 = cand_client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-min"}).json()
    assert (
        cand_client.post(
            "/api/cbt/answers",
            json={
                "question_index": 0,
                "question_ref": q0["question_ref"],
                "selected_slot_index": 0,
                "revision": 1,
                "client_request_id": "min-save-1",
            },
            headers={"X-Client-Fingerprint": "pc-min"},
        ).status_code
        == 200
    )

    # Pick a setter1 question in paper
    s1 = seeded_db.scalar(select(User).where(User.username == test_env["SEED_SETTER1_USERNAME"]))
    assert s1 is not None
    pq1 = seeded_db.scalar(
        select(PaperQuestion)
        .join(Question, PaperQuestion.question_id == Question.id)
        .where(PaperQuestion.paper_id == paper.id, Question.setter_id == s1.id)
        .order_by(PaperQuestion.position.asc())
    )
    assert pq1 is not None
    orig_q = seeded_db.get(Question, pq1.question_id)
    assert orig_q is not None

    # Find an unrelated unlocked setter1 question NOT on any paper
    unrelated_s1_q = seeded_db.scalar(
        select(Question)
        .where(
            Question.setter_id == s1.id,
            ~Question.id.in_(select(PaperQuestion.question_id)),
            Question.status == QuestionStatus.APPROVED,
        )
        .limit(1)
    )
    assert unrelated_s1_q is not None

    # Setter1 reports leak on orig_q
    login_client(client, s1.username, test_env["SEED_SETTER1_PASSWORD"])
    lr = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": orig_q.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "min-leak-1",
        },
    )
    assert lr.status_code == 201, lr.text
    assert released_paper_store.get_handle_by_assignment(a_pub) is None

    # Candidate receives 423 and saved answer stays intact
    assert cand_client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-min"}).status_code == 423

    # Locked setter CANNOT submit normal question (no replacement link) -> 403
    no_rep_resp = client.post(
        "/api/questions",
        json={
            "topic_id": orig_q.topic_id,
            "difficulty": orig_q.difficulty.value,
            "text": "Normal unlinked question from locked setter should fail?",
            "option_a": "OptA",
            "option_b": "OptB",
            "option_c": "OptC",
            "option_d": "OptD",
            "correct_option": "A",
        },
    )
    assert no_rep_resp.status_code == 403

    # Locked setter CANNOT target unlocked question with NO open recovery case -> 403/422
    no_case_resp = client.post(
        "/api/questions",
        json={
            "topic_id": unrelated_s1_q.topic_id,
            "difficulty": unrelated_s1_q.difficulty.value,
            "text": "Replacement for unlocked non-recovery question should fail?",
            "option_a": "OptA",
            "option_b": "OptB",
            "option_c": "OptC",
            "option_d": "OptD",
            "correct_option": "A",
            "replaces_question_public_id": unrelated_s1_q.public_id,
        },
    )
    assert no_case_resp.status_code in (403, 422)

    # Wrong difficulty -> 422
    wrong_diff = "HARD" if orig_q.difficulty.value != "HARD" else "EASY"
    bad_diff = client.post(
        "/api/questions",
        json={
            "topic_id": orig_q.topic_id,
            "difficulty": wrong_diff,
            "text": "Mismatched difficulty replacement question check?",
            "option_a": "OptA",
            "option_b": "OptB",
            "option_c": "OptC",
            "option_d": "OptD",
            "correct_option": "A",
            "replaces_question_public_id": orig_q.public_id,
        },
    )
    assert bad_diff.status_code == 422

    # Valid replacement for orig_q succeeds -> PENDING_APPROVAL
    tag = uuid.uuid4().hex[:6]
    ok_rep = client.post(
        "/api/questions",
        json={
            "topic_id": orig_q.topic_id,
            "difficulty": orig_q.difficulty.value,
            "text": f"Valid clean replacement for locked question {tag}?",
            "option_a": f"AlphaR {tag}",
            "option_b": f"BetaR {tag}",
            "option_c": f"GammaR {tag}",
            "option_d": f"DeltaR {tag}",
            "correct_option": "C",
            "replaces_question_public_id": orig_q.public_id,
        },
    )
    assert ok_rep.status_code == 201, ok_rep.text
    rep_pub = ok_rep.json()["public_id"]

    # Second replacement for the SAME locked question rejected (one replacement per locked question -> 409)
    dup_rep = client.post(
        "/api/questions",
        json={
            "topic_id": orig_q.topic_id,
            "difficulty": orig_q.difficulty.value,
            "text": f"Second concurrent replacement attempt for same question {tag}?",
            "option_a": f"AlphaR2 {tag}",
            "option_b": f"BetaR2 {tag}",
            "option_c": f"GammaR2 {tag}",
            "option_d": f"DeltaR2 {tag}",
            "correct_option": "D",
            "replaces_question_public_id": orig_q.public_id,
        },
    )
    assert dup_rep.status_code == 409

    # Admin confirms leak -> finds existing single recovery case (no duplicates) & approves replacement
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)
    inv = seeded_db.scalar(
        select(LeakInvestigationCase).where(LeakInvestigationCase.primary_question_id == orig_q.id)
    )
    assert inv is not None
    client.post(
        f"/api/admin/investigations/cases/{inv.public_id}/transition",
        json={"target_status": "UNDER_INVESTIGATION"},
    )
    tok_inv = _issue_stepup_for_target(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        target_ref=inv.public_id,
        step_offset=0,
    )
    assert (
        client.post(
            f"/api/admin/investigations/cases/{inv.public_id}/confirm-leak",
            json={"disposition": "QUARANTINED", "reason": "Confirmed for minimal change recovery"},
            headers={"X-Admin-Edit-Token": tok_inv},
        ).status_code
        == 200
    )

    cases = client.get("/api/admin/recovery-cases").json()
    matched_cases = [c for c in cases if c["compromised_question_public_id"] == orig_q.public_id]
    assert len(matched_cases) == 1
    case_pub = matched_cases[0]["public_id"]

    tok_rec = _issue_stepup_for_target(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        target_ref=case_pub,
        step_offset=1,
    )
    app_r = client.post(
        f"/api/admin/recovery-cases/{case_pub}/approve-replacement",
        json={"replacement_public_id": rep_pub, "reason": "Verified valid replacement"},
        headers={"X-Admin-Edit-Token": tok_rec},
    )
    assert app_r.status_code == 200, app_r.text

    # Regenerate in MINIMAL_CHANGE mode
    regen = client.post(
        f"/api/admin/recovery-cases/{case_pub}/regenerate",
        json={"regeneration_mode": "MINIMAL_CHANGE"},
        headers={"X-Admin-Edit-Token": tok_rec},
    )
    assert regen.status_code == 200, regen.text
    rdata = regen.json()
    assert rdata["recovery_status"] == RecoveryStatus.VALIDATED_AWAITING_PACKAGING.value
    assert rdata["regenerated_paper_unique_key"] != paper.unique_paper_key
    assert rdata["regeneration_mode"] in {"MINIMAL_CHANGE", "FULL_FALLBACK"}

    # Repackage with RESTART_REQUIRED (LEAK_LOCKED still active until fresh Phase 3C release)
    prep = client.post(
        f"/api/admin/recovery-cases/{case_pub}/package-and-prepare",
        json={
            "active_exam_policy": ActiveExamRecoveryPolicy.RESTART_REQUIRED.value,
            "reason": "Repackaged cleanly requiring restart after fresh release",
        },
        headers={"X-Admin-Edit-Token": tok_rec},
    )
    assert prep.status_code == 200, prep.text
    seeded_db.expire_all()
    assert (
        seeded_db.scalar(
            select(ExamSession.status).where(ExamSession.public_id == assignment["exam_session"]["public_id"])
        )
        == ExamSessionStatus.LEAK_LOCKED
    )

    new_pkg = seeded_db.scalar(
        select(ExamPackage).where(
            ExamPackage.assignment_id == seeded_db.scalar(select(ExamPackage.assignment_id).limit(1)),
            ExamPackage.is_current.is_(True),
        )
    )
    assert new_pkg is not None
    assert client.post(f"/api/admin/packages/{new_pkg.public_id}/download/start", json={"centre_public_id": c_pub}).status_code == 200
    assert client.post(f"/api/admin/packages/{new_pkg.public_id}/verify", json={"target": "centre", "centre_public_id": c_pub}).status_code == 200

    # Fresh Phase 3C release (rearm -> fresh code -> 3-of-5 shares -> unlock)
    assert client.post(f"/api/admin/releases/{old_rel_pub}/rearm", json={"reason": "Re-arm after recovery"}).status_code == 200
    _fc, fresh_rel = _provision_and_validate_code(client, c_pub, a_pub)
    _submit_three_custodian_shares(client, test_env, issued_shares, fresh_rel["public_id"], a_pub, c_pub)
    assert client.post(f"/api/admin/releases/{fresh_rel['public_id']}/unlock", json={}).status_code == 200

    # New paper unlocked & old paper marked SUPERSEDED + is_paper_leaked=True; old question PERMANENTLY_BLOCKED!
    seeded_db.expire_all()
    old_p_db = seeded_db.get(Paper, paper.id)
    new_p_db = seeded_db.scalar(select(Paper).where(Paper.public_id == rdata["regenerated_paper_public_id"]))
    assert old_p_db is not None and new_p_db is not None
    assert old_p_db.recovery_status == "SUPERSEDED"
    assert old_p_db.is_paper_leaked is True
    assert new_p_db.leak_status == "NONE"
    assert new_p_db.is_paper_leaked is False
    assert seeded_db.get(Question, orig_q.id).security_status == QuestionSecurityStatus.PERMANENTLY_BLOCKED

    # Prior candidate session invalidated (RESTART_REQUIRED) while old answer stays in DB untouched!
    assert cand_client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-min"}).status_code == 401
    assert len(list(seeded_db.scalars(select(CandidateAnswer)).all())) == 1
    assert _candidate_login(cand_client, a_pub, c_code, "MIN-01", "Pin1234!", fp="pc-min-2").status_code == 200
    assert cand_client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-min-2"}).status_code == 200


def test_4_minimal_change_fallback_and_migration_0015_downgrade(
    client, seeded_db, test_env, tmp_path: Path, monkeypatch
) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    s1 = seeded_db.scalar(select(User).where(User.username == test_env["SEED_SETTER1_USERNAME"]))
    s2 = seeded_db.scalar(select(User).where(User.username == test_env["SEED_SETTER2_USERNAME"]))
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert admin and s1 and s2 and topic

    # Build a small 4-question paper where Setter1 has 1 HARD (q_comp) and Setter2 has 3 EASY;
    # Make q_comp replaced by a MEDIUM question or exhaust HARD questions in pool except s1's MEDIUMs!
    # Wait: test fallback directly on regeneration when sibling has unique difficulty exhausted while topic has pool!
    # Scenario: q_comp (HARD) + q_sib (also HARD by s1, now SUSPECTED) + 2 MEDIUM by s2.
    # Leave NO spare HARD questions in topic, only MEDIUM by s1/s2 -> MINIMAL_CHANGE hits sibling HARD shortfall -> falls back to FULL!
    q_comp = _create_approved_q(seeded_db, setter=s1, topic_id=topic.id, difficulty="HARD", tag=f"fb-c-{uuid.uuid4().hex[:6]}")
    q_sib = _create_approved_q(seeded_db, setter=s1, topic_id=topic.id, difficulty="HARD", tag=f"fb-s-{uuid.uuid4().hex[:6]}")
    q_m1 = _create_approved_q(seeded_db, setter=s2, topic_id=topic.id, difficulty="MEDIUM", tag=f"fb-m1-{uuid.uuid4().hex[:6]}")
    q_m2 = _create_approved_q(seeded_db, setter=s2, topic_id=topic.id, difficulty="MEDIUM", tag=f"fb-m2-{uuid.uuid4().hex[:6]}")
    # Exhaust all OTHER HARD questions in this topic temporarily to force MINIMAL_CHANGE difficulty fallback
    from app.models import Difficulty

    for hq in seeded_db.scalars(
        select(Question).where(
            Question.topic_id == topic.id,
            Question.difficulty == Difficulty.HARD,
            Question.id.notin_((q_comp.id, q_sib.id)),
        )
    ).all():
        hq.status = QuestionStatus.PENDING
    seeded_db.commit()

    p = _make_paper_with_questions(seeded_db, creator=admin, qs=[q_comp, q_sib, q_m1, q_m2], seed=404)

    login_client(client, s1.username, test_env["SEED_SETTER1_PASSWORD"])
    lr = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q_comp.public_id,
            "paper_public_id": p.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": "fb-leak-1",
        },
    )
    assert lr.status_code == 201

    tag = uuid.uuid4().hex[:6]
    rep = client.post(
        "/api/questions",
        json={
            "topic_id": topic.id,
            "difficulty": "HARD",
            "text": f"Hard replacement for fallback test {tag}?",
            "option_a": f"H1 {tag}",
            "option_b": f"H2 {tag}",
            "option_c": f"H3 {tag}",
            "option_d": f"H4 {tag}",
            "correct_option": "A",
            "replaces_question_public_id": q_comp.public_id,
        },
    )
    assert rep.status_code == 201, rep.text

    login_client(client, admin.username, test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)
    cases = client.get("/api/admin/recovery-cases").json()
    case_pub = next(
        c["public_id"] for c in cases if c["compromised_question_public_id"] == q_comp.public_id
    )
    tok = _issue_stepup_for_target(
        client, password=test_env["SEED_ADMIN_PASSWORD"], secret_b32=secret_b32, target_ref=case_pub
    )
    assert (
        client.post(
            f"/api/admin/recovery-cases/{case_pub}/approve-replacement",
            json={"replacement_public_id": rep.json()["public_id"], "reason": "Approve HARD replacement"},
            headers={"X-Admin-Edit-Token": tok},
        ).status_code
        == 200
    )
    regen = client.post(
        f"/api/admin/recovery-cases/{case_pub}/regenerate",
        json={"regeneration_mode": "MINIMAL_CHANGE"},
        headers={"X-Admin-Edit-Token": tok},
    )
    assert regen.status_code == 200, regen.text
    rj = regen.json()
    assert rj["regeneration_mode"] == "FULL_FALLBACK"
    assert rj["fallback_reason"]

    # Migration 0015 fresh upgrade -> downgrade -> upgrade test
    from app.core.config import get_settings

    fresh_db = tmp_path / "fresh_0015.db"
    fresh_url = f"sqlite:///{fresh_db.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", fresh_url)
    get_settings.cache_clear()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", fresh_url)
    command.upgrade(cfg, "head")
    eng = create_engine(fresh_url)
    with eng.connect() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(papers)")).fetchall()}
        assert {"unique_paper_key", "is_paper_leaked", "leaked_setter_username"}.issubset(cols)
    eng.dispose()
    command.downgrade(cfg, "-1")
    command.upgrade(cfg, "head")
    get_settings.cache_clear()
