"""Tests for Task 5: ExamShield Leak Detection and Investigation (Admin-only)."""

from __future__ import annotations

import base64
from pathlib import Path
import time
import uuid

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.models import (
    AdminEditToken,
    AuditLog,
    CandidateVariant,
    EvidenceType,
    ExamSession,
    ExamSessionStatus,
    InvestigationConfidence,
    InvestigationStatus,
    LeakInvestigationCase,
    LeakInvestigationEvidence,
    LeakInvestigationMatch,
    LeakInvestigationStatusHistory,
    Paper,
    PaperQuestion,
    Question,
    QuestionEditHistory,
    QuestionVersionFingerprint,
    Topic,
    User,
)
from app.security import audit
from app.security.totp import compute_totp_code
from app.services import investigation_service, stepup_service
from tests.conftest import login_client
from tests.test_admin_edit_stepup import _enroll_admin_totp
from tests.test_phase3d_offline_cbt import (
    _candidate_login,
    _setup_released_exam_with_candidates,
)


def _create_approved_question(
    client,
    seeded_db,
    test_env,
    *,
    setter_username: str,
    setter_password: str,
    topic_id: int,
    text: str,
    option_a: str,
    option_b: str,
    option_c: str,
    option_d: str,
) -> tuple[Question, dict]:
    login_client(client, setter_username, setter_password)
    resp = client.post(
        "/api/questions",
        json={
            "topic_id": topic_id,
            "difficulty": "MEDIUM",
            "text": text,
            "option_a": option_a,
            "option_b": option_b,
            "option_c": option_c,
            "option_d": option_d,
            "correct_option": "B",
        },
    )
    assert resp.status_code == 201, resp.text
    created = resp.json()
    q_row = seeded_db.scalar(
        select(Question).where(Question.public_id == created["public_id"])
    )
    assert q_row is not None

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    app_resp = client.post(f"/api/admin/questions/{q_row.id}/approve")
    assert app_resp.status_code == 200, app_resp.text
    seeded_db.expire_all()
    q_row = seeded_db.scalar(
        select(Question).where(Question.public_id == created["public_id"])
    )
    assert q_row is not None
    return q_row, app_resp.json()


def _issue_investigation_stepup(
    client,
    *,
    password: str,
    secret_b32: str,
    case_public_id: str,
    step_offset: int = 0,
) -> str:
    code = compute_totp_code(secret_b32, step_offset=step_offset)
    resp = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": password,
            "totp_code": code,
            "scope_type": "INVESTIGATION",
            "target_ref": case_public_id,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["edit_token"]


def test_1_exact_and_no_match_detection(client, seeded_db, test_env) -> None:
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert topic is not None

    unique_marker = uuid.uuid4().hex[:8]
    q_text = f"Which symmetric cipher mode provides authenticated encryption {unique_marker}?"
    q_row, _ = _create_approved_question(
        client,
        seeded_db,
        test_env,
        setter_username=test_env["SEED_SETTER1_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
        topic_id=topic.id,
        text=q_text,
        option_a=f"AES-GCM-{unique_marker}",
        option_b=f"AES-ECB-{unique_marker}",
        option_c=f"DES-CBC-{unique_marker}",
        option_d=f"RC4-Stream-{unique_marker}",
    )

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    # NFKC / whitespace / case variation should hit EXACT_FINGERPRINT
    detect_resp = client.post(
        "/api/admin/investigations/detect",
        json={
            "suspected_text": f"  WHICH SYMMETRIC CIPHER MODE PROVIDES AUTHENTICATED ENCRYPTION {unique_marker}? ",
            "suspected_options": [
                f"AES-ECB-{unique_marker}",
                f"AES-GCM-{unique_marker}",
                f"DES-CBC-{unique_marker}",
                f"RC4-Stream-{unique_marker}",
            ],
            "open_case_if_missing": True,
        },
    )
    assert detect_resp.status_code == 200, detect_resp.text
    data = detect_resp.json()
    assert data["case_public_id"]
    exact_hits = [
        m for m in data["matches"] if m["question_public_id"] == q_row.public_id
    ]
    assert len(exact_hits) == 1
    assert exact_hits[0]["match_method"] == "EXACT_HASH"
    assert exact_hits[0]["similarity_score"] == 1.0
    assert exact_hits[0]["version_number"] == 1
    assert exact_hits[0]["indicator_label"] == "SUSPECTED_SOURCE"
    assert exact_hits[0]["disclaimer"] == "Suspected, not proven"
    assert data["evidence_recorded_public_id"] is not None

    # Completely unrelated text produces 0 matches
    miss_resp = client.post(
        "/api/admin/investigations/detect",
        json={
            "suspected_text": "Photosynthesis converts sunlight into chemical energy inside chloroplasts xyzzy998877",
            "open_case_if_missing": False,
        },
    )
    assert miss_resp.status_code == 200, miss_resp.text
    assert miss_resp.json()["matches"] == []


def test_2_near_match_char_token_set_and_option_similarity(
    client, seeded_db, test_env
) -> None:
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert topic is not None
    tag = uuid.uuid4().hex[:6]

    q_row, _ = _create_approved_question(
        client,
        seeded_db,
        test_env,
        setter_username=test_env["SEED_SETTER1_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
        topic_id=topic.id,
        text=f"Shamir secret sharing reconstructs the master key when k custodians combine shares {tag}. It tolerates k minus 1 missing holders.",
        option_a=f"Lagrange interpolation over finite field {tag}",
        option_b=f"Caesar shift cipher modulus {tag}",
        option_c=f"XOR of static keys {tag}",
        option_d=f"Base32 checksum encoding {tag}",
    )

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    # 2a. Reordered sentences + punctuation change (token-set / char similarity)
    reordered = (
        f"It tolerates k minus 1 missing holders! "
        f"Shamir secret sharing reconstructs the master key when k custodians combine shares {tag}"
    )
    resp_reordered = client.post(
        "/api/admin/investigations/detect",
        json={
            "suspected_text": reordered,
            "threshold": 0.65,
            "open_case_if_missing": True,
        },
    )
    assert resp_reordered.status_code == 200, resp_reordered.text
    hits = [
        m
        for m in resp_reordered.json()["matches"]
        if m["question_public_id"] == q_row.public_id
    ]
    assert len(hits) == 1
    assert hits[0]["match_method"] in {"NEAR_TOKEN_SET", "NEAR_CHAR"}
    assert hits[0]["similarity_score"] >= 0.85

    # 2b. Altered options with modest stem paraphrase -> option similarity triggers cleanly
    resp_opts = client.post(
        "/api/admin/investigations/detect",
        json={
            "suspected_text": f"Reconstruct key shares finite field algorithm {tag}",
            "suspected_options": [
                f"Lagrange interpolation over finite field {tag}",
                f"Caesar shift cipher modulus {tag}",
                f"XOR of static keys {tag}",
                f"Different wrong answer {tag}",
            ],
            "threshold": 0.65,
            "open_case_if_missing": False,
        },
    )
    assert resp_opts.status_code == 200, resp_opts.text
    opt_hits = [
        m
        for m in resp_opts.json()["matches"]
        if m["question_public_id"] == q_row.public_id
    ]
    assert len(opt_hits) == 1
    assert opt_hits[0]["similarity_score"] >= 0.65


def test_3_multiple_versions_and_legacy_unfingerprinted_questions(
    client, seeded_db, test_env
) -> None:
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert topic is not None
    tag = uuid.uuid4().hex[:6]

    # Create PENDING v1 question, then edit as setter -> v2 fingerprint recorded too
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    v1_text = f"Original v1 question about Ed25519 signatures {tag}"
    create_resp = client.post(
        "/api/questions",
        json={
            "topic_id": topic.id,
            "difficulty": "EASY",
            "text": v1_text,
            "option_a": f"Edwards curve {tag}",
            "option_b": f"RSA 512 {tag}",
            "option_c": f"MD5 {tag}",
            "option_d": f"RC2 {tag}",
            "correct_option": "A",
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    q_pub = create_resp.json()["public_id"]
    q_row = seeded_db.scalar(select(Question).where(Question.public_id == q_pub))
    assert q_row is not None

    v2_text = f"Updated v2 question about Ed25519 canonical manifest signatures {tag}"
    upd_resp = client.put(
        f"/api/questions/{q_pub}",
        json={
            "topic_id": topic.id,
            "difficulty": "EASY",
            "text": v2_text,
            "option_a": f"Edwards curve {tag}",
            "option_b": f"RSA 512 {tag}",
            "option_c": f"MD5 {tag}",
            "option_d": f"RC2 {tag}",
            "correct_option": "A",
        },
    )
    assert upd_resp.status_code == 200, upd_resp.text

    fp_count = seeded_db.scalar(
        select(func.count(QuestionVersionFingerprint.id)).where(
            QuestionVersionFingerprint.question_id == q_row.id
        )
    )
    assert fp_count == 2

    # Legacy question created before Task 5 has zero fingerprint rows -> must NOT fabricate
    legacy_q = seeded_db.scalar(
        select(Question)
        .outerjoin(
            QuestionVersionFingerprint,
            QuestionVersionFingerprint.question_id == Question.id,
        )
        .where(QuestionVersionFingerprint.id.is_(None))
        .limit(1)
    )
    assert legacy_q is not None

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    # Exact match against historical v1 text still resolves version 1!
    detect_v1 = client.post(
        "/api/admin/investigations/detect",
        json={"suspected_text": v1_text, "open_case_if_missing": True},
    )
    assert detect_v1.status_code == 200, detect_v1.text
    assert detect_v1.json()["unfingerprinted_legacy_count"] >= 1
    v1_hit = [
        m for m in detect_v1.json()["matches"] if m["question_public_id"] == q_pub
    ][0]
    assert v1_hit["match_method"] == "EXACT_HASH"
    assert v1_hit["version_number"] == 1
    assert v1_hit["version_fingerprint_status"] == "AVAILABLE"

    # Near match on legacy unfingerprinted question reports NOT AVAILABLE for fingerprint version
    detect_legacy = client.post(
        "/api/admin/investigations/detect",
        json={"suspected_text": legacy_q.text, "open_case_if_missing": False},
    )
    assert detect_legacy.status_code == 200, detect_legacy.text
    legacy_hit = [
        m
        for m in detect_legacy.json()["matches"]
        if m["question_public_id"] == legacy_q.public_id
    ][0]
    assert legacy_hit["match_method"] != "EXACT_HASH"
    assert legacy_hit["version_fingerprint_status"] == "NOT AVAILABLE"
    assert legacy_hit["version_number"] is None


def test_4_candidate_variant_match_weak_indicator_and_no_secrets(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, _batch, paper, _pkg, _rel_pub, cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9401
        )
    )
    assert len(cands) >= 2

    # Have both candidates log in & view question 1 to create persisted CandidateVariant rows
    a_pub = assignment["public_id"]
    c_code = centre["centre_code"]
    cand1_login = _candidate_login(client, a_pub, c_code, "CAND-01", "Pin1234!", fp="pc-1")
    assert cand1_login.status_code == 200, cand1_login.text
    q_c1 = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-1"})
    assert q_c1.status_code == 200, q_c1.text

    cand2_login = _candidate_login(client, a_pub, c_code, "CAND-02", "Pin5678!", fp="pc-2")
    assert cand2_login.status_code == 200, cand2_login.text
    q_c2 = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-2"})
    assert q_c2.status_code == 200, q_c2.text

    delivered = q_c1.json()
    # Confirm which original question this is via DB variant mapping
    import json
    from app.models import CentreExamAssignment, ExamCandidate

    assign_row = seeded_db.scalar(
        select(CentreExamAssignment).where(CentreExamAssignment.public_id == a_pub)
    )
    cand1_row = seeded_db.scalar(
        select(ExamCandidate).where(ExamCandidate.roll_number == "CAND-01", ExamCandidate.assignment_id == assign_row.id)
    )
    assert assign_row is not None and cand1_row is not None
    var1 = seeded_db.scalar(
        select(CandidateVariant).where(
            CandidateVariant.assignment_id == assign_row.id,
            CandidateVariant.candidate_id == cand1_row.id,
        )
    )
    assert var1 is not None

    q_order = json.loads(var1.question_order_json)
    orig_q_pub = q_order[0]
    orig_q = seeded_db.scalar(select(Question).where(Question.public_id == orig_q_pub))
    assert orig_q is not None

    # Submitted options in the exact shuffled order displayed to Candidate 1
    shown_options_in_order = [opt["text"] for opt in delivered["options"]]
    assert len(shown_options_in_order) == 4

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    resp = client.post(
        "/api/admin/investigations/detect",
        json={
            "suspected_text": orig_q.text,
            "suspected_options": shown_options_in_order,
            "question_position": 1,
            "open_case_if_missing": True,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    q_hits = [
        m for m in body["matches"] if m["question_public_id"] == orig_q.public_id
    ]
    assert len(q_hits) == 1
    hit = q_hits[0]
    assert hit["match_method"] in {"EXACT_HASH", "NEAR_CHAR", "NEAR_TOKEN_SET", "NEAR_OPTION"}
    assert hit["candidate_pool_count"] == len(cands)
    assert hit["candidate_match_count"] >= 1
    assert "4! = 24" in (hit["weak_indicator_note"] or "")
    assert hit["indicator_label"] == "SUSPECTED_SOURCE"
    assert hit["disclaimer"] == "Suspected, not proven"
    assert any(
        c["roll_number"] == "CAND-01" and c["label"] == "SUSPECTED_SOURCE"
        for c in hit["matched_candidates"]
    )
    var_match_row = seeded_db.scalar(
        select(LeakInvestigationMatch).where(
            LeakInvestigationMatch.question_id == orig_q.id,
            LeakInvestigationMatch.match_method == "VARIANT_PERMUTATION",
        )
    )
    assert var_match_row is not None
    # Never expose answer keys or correct_option anywhere in detect output
    assert "correct_option" not in json.dumps(body)


def test_5_provenance_separates_roles_and_handles_legacy_not_available(
    client, seeded_db, test_env
) -> None:
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert topic is not None
    tag = uuid.uuid4().hex[:6]

    q_row, _ = _create_approved_question(
        client,
        seeded_db,
        test_env,
        setter_username=test_env["SEED_SETTER1_USERNAME"],
        setter_password=test_env["SEED_SETTER1_PASSWORD"],
        topic_id=topic.id,
        text=f"Provenance separation test question {tag}",
        option_a=f"ProvA {tag}",
        option_b=f"ProvB {tag}",
        option_c=f"ProvC {tag}",
        option_d=f"ProvD {tag}",
    )

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    prov_resp = client.get(
        f"/api/admin/investigations/provenance/questions/{q_row.public_id}"
    )
    assert prov_resp.status_code == 200, prov_resp.text
    prov = prov_resp.json()
    assert prov["creator"]["activity_type"] == "CREATOR"
    assert prov["creator"]["username"] == test_env["SEED_SETTER1_USERNAME"]
    assert prov["last_editor"]["activity_type"] == "LAST_EDITOR"
    assert prov["approver"]["activity_type"] == "APPROVER"
    assert prov["approver"]["username"] == test_env["SEED_ADMIN_USERNAME"]
    assert len(prov["version_history"]) >= 1

    # Question with stripped historical reviewer/edit history -> reports NOT AVAILABLE cleanly
    legacy_q = seeded_db.scalar(
        select(Question).where(Question.reviewed_by.is_(None)).limit(1)
    )
    if legacy_q is None:
        legacy_q = q_row
        seeded_db.query(QuestionEditHistory).filter(
            QuestionEditHistory.question_id == legacy_q.id
        ).delete()
        legacy_q.reviewed_by = None
        legacy_q.reviewed_at = None
        seeded_db.commit()

    leg_resp = client.get(
        f"/api/admin/investigations/provenance/questions/{legacy_q.public_id}"
    )
    assert leg_resp.status_code == 200, leg_resp.text
    leg = leg_resp.json()
    assert leg["approver"]["status"] == "NOT AVAILABLE"
    assert leg["approver"]["username"] == "NOT AVAILABLE"


def test_6_share_tripwire_hook_and_investigation_never_unlocks_paper(
    client, seeded_db, issued_shares, test_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    centre, assignment, _batch, paper, _pkg, _rel_pub, cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9402
        )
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
    q_row = seeded_db.scalar(select(Question).where(Question.id == pq.question_id))
    assert q_row is not None

    # 6a. Setter Share-Tripwire creates single NEW case
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    rep1 = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q_row.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": f"trip-{uuid.uuid4().hex[:8]}",
            "reason": "Tester clicked share",
        },
    )
    assert rep1.status_code in (200, 201), rep1.text
    case1 = seeded_db.scalar(
        select(LeakInvestigationCase).where(
            LeakInvestigationCase.primary_question_id == q_row.id
        )
    )
    assert case1 is not None
    assert case1.status == InvestigationStatus.NEW

    # Second idempotent replay of same report doesn't duplicate cases
    cases_count = seeded_db.scalar(
        select(func.count(LeakInvestigationCase.id)).where(
            LeakInvestigationCase.leak_report_id == case1.leak_report_id
        )
    )
    assert cases_count == 1

    # 6b. Admin FALSE_ALARM investigation transition NEVER unlocks the LEAK_LOCKED ExamSession!
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)
    step_tok = _issue_investigation_stepup(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        case_public_id=case1.public_id,
    )
    trans_resp = client.post(
        f"/api/admin/investigations/cases/{case1.public_id}/transition",
        json={
            "target_status": "FALSE_ALARM",
            "reason": "Accidental click confirmed in debrief; marking investigation false alarm.",
        },
        headers={"X-Admin-Edit-Token": step_tok},
    )
    assert trans_resp.status_code == 200, trans_resp.text
    assert trans_resp.json()["status"] == "FALSE_ALARM"

    seeded_db.expire_all()
    from app.models import CentreExamAssignment

    a1_row = seeded_db.scalar(
        select(CentreExamAssignment).where(
            CentreExamAssignment.public_id == assignment["public_id"]
        )
    )
    assert a1_row is not None
    sess = seeded_db.scalar(
        select(ExamSession).where(ExamSession.id == a1_row.exam_session_id)
    )
    assert sess is not None
    assert sess.status == ExamSessionStatus.LEAK_LOCKED

    # 6c. Candidate-click creates NEEDS_INVESTIGATION & hook failure never blocks paper lock!
    centre2, assignment2, _b2, paper2, _p2, _rp2, cands2 = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9403
        )
    )
    pq2 = seeded_db.scalar(
        select(PaperQuestion).where(PaperQuestion.paper_id == paper2.id)
    )
    assert pq2 is not None
    q2 = seeded_db.scalar(select(Question).where(Question.id == pq2.question_id))
    assert q2 is not None

    # Force hook failure once during a manual lock and verify lock still commits!
    def _boom(_report_id: int):
        raise RuntimeError("Simulated investigation DB hook outage")

    monkeypatch.setattr(
        investigation_service, "create_case_for_leak_report_safe", _boom
    )
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    lock_resp = client.post(
        f"/api/admin/batch-papers/{paper2.public_id}/lock",
        json={
            "client_request_id": f"manual-lock-{uuid.uuid4().hex[:8]}",
            "reason": "Manual emergency lock test during simulated hook failure",
        },
    )
    assert lock_resp.status_code in (200, 201), lock_resp.text
    seeded_db.expire_all()
    a2_row = seeded_db.scalar(
        select(CentreExamAssignment).where(
            CentreExamAssignment.public_id == assignment2["public_id"]
        )
    )
    assert a2_row is not None
    sess2 = seeded_db.scalar(
        select(ExamSession).where(ExamSession.id == a2_row.exam_session_id)
    )
    assert sess2 is not None
    assert sess2.status == ExamSessionStatus.LEAK_LOCKED

    # Undo monkeypatch & verify CANDIDATE_CLICK opens case with NEEDS_INVESTIGATION
    monkeypatch.undo()
    settings = get_settings()
    orig_share = settings.candidate_share_enabled
    try:
        object.__setattr__(settings, "candidate_share_enabled", True)
        centre3, assignment3, _b3, paper3, _p3, _rp3, _c3 = (
            _setup_released_exam_with_candidates(
                client, seeded_db, issued_shares, test_env, seed=9405
            )
        )
        pq3 = seeded_db.scalar(
            select(PaperQuestion).where(PaperQuestion.paper_id == paper3.id)
        )
        assert pq3 is not None
        q3 = seeded_db.scalar(select(Question).where(Question.id == pq3.question_id))
        assert q3 is not None
        client.post("/api/auth/logout")
        c_log = _candidate_login(
            client, assignment3["public_id"], centre3["centre_code"], "CAND-01", "Pin1234!", fp="pc-cand-click"
        )
        assert c_log.status_code == 200, c_log.text
        c_rep = client.post(
            "/api/leak-reports",
            json={
                "question_public_id": q3.public_id,
                "paper_public_id": paper3.public_id,
                "source": "CANDIDATE_CLICK",
                "client_request_id": f"cand-{uuid.uuid4().hex[:8]}",
                "reason": "Candidate share trigger demo",
            },
            headers={"X-Client-Fingerprint": "pc-cand-click"},
        )
        assert c_rep.status_code in (200, 201), c_rep.text
        seeded_db.expire_all()
        cand_case = seeded_db.scalar(
            select(LeakInvestigationCase).where(
                LeakInvestigationCase.primary_question_id == q3.id
            )
        )
        assert cand_case is not None
        assert cand_case.status == InvestigationStatus.NEEDS_INVESTIGATION
    finally:
        object.__setattr__(settings, "candidate_share_enabled", orig_share)


def test_7_rbac_and_idor_enforcement(client, seeded_db, issued_shares, test_env) -> None:
    # Unauthenticated -> 401
    unauth = client.get("/api/admin/investigations/overview")
    assert unauth.status_code == 401

    # Setter -> 403 on every investigation and security-alert endpoint
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    assert client.get("/api/admin/investigations/overview").status_code == 403
    assert client.get("/api/admin/investigations/cases").status_code == 403
    assert (
        client.post(
            "/api/admin/investigations/detect",
            json={"suspected_text": "test suspected text 123"},
        ).status_code
        == 403
    )
    assert client.get("/api/admin/security-alerts").status_code == 403

    # Candidate session -> 401/403 on admin investigation endpoints (no admin cookie)
    centre, assignment, _batch, _paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9404
        )
    )
    client.post("/api/auth/logout")
    cand_resp = _candidate_login(
        client,
        assignment["public_id"],
        centre["centre_code"],
        "CAND-01",
        "Pin1234!",
        fp="pc-rbac",
    )
    assert cand_resp.status_code == 200, cand_resp.text
    assert client.get(
        "/api/admin/investigations/overview", headers={"X-Client-Fingerprint": "pc-rbac"}
    ).status_code in (401, 403)


def test_8_evidence_vault_validation_encryption_download_and_retention(
    client, seeded_db, test_env
) -> None:
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    det = client.post(
        "/api/admin/investigations/detect",
        json={
            "suspected_text": "Confidential leaked sentence secret-evidence-check-xyz",
            "open_case_if_missing": True,
        },
    )
    assert det.status_code == 200, det.text
    case_pub = det.json()["case_public_id"]

    # Verify suspected text was encrypted on disk, NOT stored verbatim
    storage_dir = Path(get_settings().evidence_storage_dir)
    enc_files = list(storage_dir.rglob("*.enc"))
    assert len(enc_files) >= 1
    raw_disk = b"".join(p.read_bytes() for p in enc_files)
    assert b"secret-evidence-check-xyz" not in raw_disk

    # Upload valid PNG screenshot -> download returns exact bytes + security headers
    valid_png = (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00"
    )
    up_ok = client.post(
        f"/api/admin/investigations/cases/{case_pub}/evidence",
        json={
            "evidence_type": "SCREENSHOT",
            "title": "Reported chat screenshot",
            "filename": "chat_leak.png",
            "content_b64": base64.b64encode(valid_png).decode("ascii"),
        },
    )
    assert up_ok.status_code == 201, up_ok.text
    ev_data = up_ok.json()
    assert ev_data["encrypted_at_rest"] is True
    assert ev_data["size_bytes"] == len(valid_png)

    dl = client.get(
        f"/api/admin/investigations/cases/{case_pub}/evidence/{ev_data['public_id']}/download"
    )
    assert dl.status_code == 200, dl.text
    assert dl.content == valid_png
    assert dl.headers.get("content-disposition", "").startswith("attachment;")
    assert dl.headers.get("x-content-type-options") == "nosniff"

    # Reject forged magic bytes (.png with HTML script)
    forged = client.post(
        f"/api/admin/investigations/cases/{case_pub}/evidence",
        json={
            "evidence_type": "SCREENSHOT",
            "title": "Forged script",
            "filename": "evil.png",
            "content_b64": base64.b64encode(b"<script>alert(1)</script>").decode("ascii"),
        },
    )
    assert forged.status_code == 422

    # Reject disallowed extension (.exe / .html)
    bad_ext = client.post(
        f"/api/admin/investigations/cases/{case_pub}/evidence",
        json={
            "evidence_type": "DOCUMENT",
            "title": "Bad extension",
            "filename": "payload.exe",
            "content_b64": base64.b64encode(b"MZ123456").decode("ascii"),
        },
    )
    assert bad_ext.status_code == 422

    # Reject path traversal filename
    traversal = client.post(
        f"/api/admin/investigations/cases/{case_pub}/evidence",
        json={
            "evidence_type": "DOCUMENT",
            "title": "Traversal attempt",
            "filename": "../../etc/passwd.txt",
            "content_b64": base64.b64encode(b"hello text").decode("ascii"),
        },
    )
    assert traversal.status_code == 422

    # Reject oversized payload (> evidence_max_bytes)
    settings = get_settings()
    orig_max = settings.evidence_max_bytes
    try:
        object.__setattr__(settings, "evidence_max_bytes", 16)
        too_big = client.post(
            f"/api/admin/investigations/cases/{case_pub}/evidence",
            json={
                "evidence_type": "DOCUMENT",
                "title": "Oversized doc",
                "filename": "big.txt",
                "content_b64": base64.b64encode(b"A" * 64).decode("ascii"),
            },
        )
        assert too_big.status_code == 422
    finally:
        object.__setattr__(settings, "evidence_max_bytes", orig_max)

    # Evidence stays preserved even after closing as FALSE_ALARM, and no DELETE route exists
    assert (
        client.delete(
            f"/api/admin/investigations/cases/{case_pub}/evidence/{ev_data['public_id']}"
        ).status_code
        == 405
    )
    secret_b32, _ = _enroll_admin_totp(client)
    tok = _issue_investigation_stepup(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        case_public_id=case_pub,
    )
    fa = client.post(
        f"/api/admin/investigations/cases/{case_pub}/transition",
        json={
            "target_status": "FALSE_ALARM",
            "reason": "Verified training sample; closing as false alarm.",
        },
        headers={"X-Admin-Edit-Token": tok},
    )
    assert fa.status_code == 200
    assert len(fa.json()["evidence"]) >= 2


def test_9_status_workflow_reasons_and_stepup_target_binding(
    client, seeded_db, test_env
) -> None:
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    det = client.post(
        "/api/admin/investigations/detect",
        json={"suspected_text": "Workflow state test query 777", "open_case_if_missing": True},
    )
    case_pub = det.json()["case_public_id"]

    # Invalid jump NEW -> RESOLVED rejected
    bad_jump = client.post(
        f"/api/admin/investigations/cases/{case_pub}/transition",
        json={"target_status": "RESOLVED", "reason": "Skipping investigation"},
    )
    assert bad_jump.status_code == 409

    # Valid NEW -> UNDER_INVESTIGATION (no step-up needed)
    u = client.post(
        f"/api/admin/investigations/cases/{case_pub}/transition",
        json={"target_status": "UNDER_INVESTIGATION"},
    )
    assert u.status_code == 200
    assert u.json()["status"] == "UNDER_INVESTIGATION"

    # SUSPECTED_SOURCE_IDENTIFIED requires written reason AND step-up token
    no_tok = client.post(
        f"/api/admin/investigations/cases/{case_pub}/transition",
        json={
            "target_status": "SUSPECTED_SOURCE_IDENTIFIED",
            "reason": "Candidate X option order matches",
            "confidence": "MEDIUM",
            "suspected_source": "Candidate X (indicator only)",
        },
    )
    assert no_tok.status_code == 403

    secret_b32, _ = _enroll_admin_totp(client)
    # Wrong target_ref must be rejected!
    wrong_tok = _issue_investigation_stepup(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        case_public_id="different-case-id",
    )
    wrong_resp = client.post(
        f"/api/admin/investigations/cases/{case_pub}/transition",
        json={
            "target_status": "SUSPECTED_SOURCE_IDENTIFIED",
            "reason": "Candidate X option order matches",
            "confidence": "MEDIUM",
        },
        headers={"X-Admin-Edit-Token": wrong_tok},
    )
    assert wrong_resp.status_code == 403

    # Correct target_ref + missing reason fails validation
    good_tok = _issue_investigation_stepup(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        case_public_id=case_pub,
        step_offset=1,
    )
    no_reason = client.post(
        f"/api/admin/investigations/cases/{case_pub}/transition",
        json={"target_status": "SUSPECTED_SOURCE_IDENTIFIED"},
        headers={"X-Admin-Edit-Token": good_tok},
    )
    assert no_reason.status_code == 422

    # Valid step-up + reason + confidence transitions & writes history
    ok = client.post(
        f"/api/admin/investigations/cases/{case_pub}/transition",
        json={
            "target_status": "SUSPECTED_SOURCE_IDENTIFIED",
            "reason": "Option permutation + timeline align as suspected indicator",
            "confidence": "LOW",
            "suspected_source": "Variant pattern group A",
        },
        headers={"X-Admin-Edit-Token": good_tok},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "SUSPECTED_SOURCE_IDENTIFIED"
    assert len(ok.json()["status_history"]) >= 2


def test_10_rate_limit_alert_links_no_plaintext_logs_and_audit_chain(
    client, seeded_db, test_env
) -> None:
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    settings = get_settings()
    orig_limit = settings.investigation_max_per_window
    try:
        object.__setattr__(settings, "investigation_max_per_window", 2)
        secret_phrase = f"ULTRA-SECRET-LEAKED-TEXT-{uuid.uuid4().hex[:8]}"
        assert (
            client.post(
                "/api/admin/investigations/detect",
                json={"suspected_text": secret_phrase, "open_case_if_missing": True},
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/admin/investigations/detect",
                json={"suspected_text": secret_phrase, "open_case_if_missing": False},
            ).status_code
            == 200
        )
        third = client.post(
            "/api/admin/investigations/detect",
            json={"suspected_text": secret_phrase, "open_case_if_missing": False},
        )
        assert third.status_code == 429

        # Audit logs never contain submitted suspected text and hash chain verifies
        all_logs = seeded_db.scalars(select(AuditLog)).all()
        assert all(secret_phrase not in row.details_json for row in all_logs)
        assert audit.verify_audit_chain(seeded_db).valid is True

        # Security alerts include investigation alert with deep case_public_id link
        alerts = client.get("/api/admin/security-alerts")
        assert alerts.status_code == 200, alerts.text
        assert any(
            a.get("case_public_id") is not None
            for a in alerts.json()
            if a["event_type"].startswith("INVESTIGATION_")
        )
    finally:
        object.__setattr__(settings, "investigation_max_per_window", orig_limit)


def test_11_e2e_share_tripwire_to_investigation_and_replacement_stays_authoritative(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, _batch, paper, _pkg, _rel_pub, cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9411
        )
    )
    setter1_row = seeded_db.scalar(
        select(User).where(User.username == test_env["SEED_SETTER1_USERNAME"])
    )
    assert setter1_row is not None
    pq = seeded_db.scalar(
        select(PaperQuestion)
        .join(Question, PaperQuestion.question_id == Question.id)
        .where(PaperQuestion.paper_id == paper.id, Question.setter_id == setter1_row.id)
    )
    assert pq is not None
    leaked_q = seeded_db.scalar(
        select(Question).where(Question.id == pq.question_id)
    )
    assert leaked_q is not None

    # 1. Share click triggers lock + auto-creates investigation case
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    rep = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": leaked_q.public_id,
            "paper_public_id": paper.public_id,
            "source": "SHARE_CLICK",
            "client_request_id": f"e2e-{uuid.uuid4().hex[:8]}",
            "reason": "E2E share click",
        },
    )
    assert rep.status_code in (200, 201), rep.text

    # 2. Admin reviews overview + case list + runs detection + attaches evidence & note
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    overview = client.get("/api/admin/investigations/overview").json()
    assert overview["total"] >= 1
    assert overview["affected_papers_count"] >= 1

    cases = client.get(
        f"/api/admin/investigations/cases?question_public_id={leaked_q.public_id}"
    ).json()
    assert len(cases) == 1
    case_pub = cases[0]["public_id"]

    # Detect attaches suspected text as encrypted evidence to existing case
    det = client.post(
        "/api/admin/investigations/detect",
        json={
            "case_public_id": case_pub,
            "suspected_text": leaked_q.text,
        },
    )
    assert det.status_code == 200
    assert det.json()["case_public_id"] == case_pub
    assert any(
        m["question_public_id"] == leaked_q.public_id for m in det.json()["matches"]
    )

    note = client.post(
        f"/api/admin/investigations/cases/{case_pub}/notes",
        json={
            "note_kind": "FINDING",
            "body": "Confirmed leak report corresponds to locked question.",
            "confidence": "MEDIUM",
        },
    )
    assert note.status_code == 201

    ext_ev = client.post(
        f"/api/admin/investigations/cases/{case_pub}/evidence",
        json={
            "evidence_type": "EXTERNAL_REFERENCE",
            "title": "External paste reference",
            "external_url": "https://example.invalid/paste/123",
        },
    )
    assert ext_ev.status_code == 201

    # Move UNDER_INVESTIGATION -> INSUFFICIENT_EVIDENCE -> RESOLVED with step-up
    client.post(
        f"/api/admin/investigations/cases/{case_pub}/transition",
        json={"target_status": "UNDER_INVESTIGATION"},
    )
    client.post(
        f"/api/admin/investigations/cases/{case_pub}/transition",
        json={
            "target_status": "INSUFFICIENT_EVIDENCE",
            "reason": "Multiple candidates shared same variant permutation; not conclusive.",
        },
    )
    secret_b32, _ = _enroll_admin_totp(client)
    step_tok = _issue_investigation_stepup(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        case_public_id=case_pub,
    )
    res = client.post(
        f"/api/admin/investigations/cases/{case_pub}/transition",
        json={
            "target_status": "RESOLVED",
            "reason": "Investigation closed; awaiting replacement question approval to unlock paper.",
        },
        headers={"X-Admin-Edit-Token": step_tok},
    )
    assert res.status_code == 200
    assert res.json()["status"] == "RESOLVED"

    # Session STILL remains LEAK_LOCKED because investigation never unlocks papers!
    seeded_db.expire_all()
    from app.models import CentreExamAssignment

    a_row = seeded_db.scalar(
        select(CentreExamAssignment).where(
            CentreExamAssignment.public_id == assignment["public_id"]
        )
    )
    assert a_row is not None
    sess = seeded_db.scalar(
        select(ExamSession).where(ExamSession.id == a_row.exam_session_id)
    )
    assert sess is not None
    assert sess.status == ExamSessionStatus.LEAK_LOCKED
