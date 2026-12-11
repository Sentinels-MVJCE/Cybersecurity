"""Tests for Feature: Setter-Limit Violation Detector (Report-Only, Exam Continues)."""

from __future__ import annotations

import json
import uuid
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

from app.core.config import get_settings
from app.models import (
    AuditLog,
    CreatedVia,
    ExamSession,
    ExamSessionStatus,
    InvestigationStatus,
    LeakInvestigationCase,
    PackageStatus,
    Paper,
    PaperQuestion,
    Question,
    QuestionSecurityStatus,
    QuestionStatus,
    SetterLimitViolation,
    Topic,
    User,
    UserSession,
)
from app.models.entities import new_uuid, utc_now
from app.security import audit
from app.security.totp import compute_totp_code
from app.services import fingerprint_service, stepup_service, violation_detector_service
from app.services.release_memory import released_paper_store
from tests.conftest import BACKEND_DIR, login_client
from tests.test_admin_edit_stepup import _enroll_admin_totp
from tests.test_phase3d_offline_cbt import (
    _candidate_login,
    _setup_released_exam_with_candidates,
)


def _create_q(
    seeded_db,
    *,
    setter: User,
    author: User | None = None,
    topic_id: int,
    tag: str,
    created_via: CreatedVia = CreatedVia.SETTER,
    source_ip: str | None = None,
    device_fingerprint: str | None = None,
) -> Question:
    q = Question(
        setter_id=setter.id,
        author_user_id=(author.id if author else setter.id),
        topic_id=topic_id,
        difficulty=Question.__table__.c.difficulty.type.enum_class("MEDIUM"),
        text=f"Violation check item {tag} in topic {topic_id}?",
        option_a=f"Option A {tag}",
        option_b=f"Option B {tag}",
        option_c=f"Option C {tag}",
        option_d=f"Option D {tag}",
        correct_option="B",
        status=QuestionStatus.APPROVED,
        normalized_hash=fingerprint_service.compute_sha256_hex(f"viol:{tag}"),
        security_status=QuestionSecurityStatus.ACTIVE,
        created_via=created_via,
        source_ip=source_ip,
        device_fingerprint=device_fingerprint,
        created_at=utc_now(),
        updated_at=utc_now(),
    )
    seeded_db.add(q)
    seeded_db.flush()
    return q


def _build_paper(seeded_db, *, creator: User, qs: list[Question], seed: int) -> Paper:
    now = utc_now()
    pub = str(uuid.uuid4())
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
        paper_public_id=pub,
        paper_index=1,
        ordered_questions=split_inputs,
        config_public_id="standalone",
        seed=seed,
        snapshot_hash="standalone",
        algorithm_version="test-viol-1.0.0",
        generated_at=now,
        job_public_id="standalone",
        creator_username=creator.username,
        duration_ms=0,
    )
    p = Paper(
        public_id=pub,
        unique_paper_key=fingerprint_service.build_unique_paper_key(
            paper_public_id=pub,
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


def _stepup_token(
    client,
    *,
    password: str,
    secret_b32: str,
    scope_type: str,
    target_ref: str,
    step_offset: int = 0,
) -> str:
    payload: dict[str, str] = {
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


def test_1_seven_questions_violation_vs_six_clean_idempotent_and_clear(
    client, seeded_db, test_env
) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    s1 = seeded_db.scalar(select(User).where(User.username == test_env["SEED_SETTER1_USERNAME"]))
    s2 = seeded_db.scalar(select(User).where(User.username == test_env["SEED_SETTER2_USERNAME"]))
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert admin and s1 and s2 and topic

    # Paper A: 6 by setter1 + 6 by setter2 -> NO violation
    s1_six = [_create_q(seeded_db, setter=s1, topic_id=topic.id, tag=f"ok-s1-{i}-{uuid.uuid4().hex[:4]}") for i in range(6)]
    s2_six = [_create_q(seeded_db, setter=s2, topic_id=topic.id, tag=f"ok-s2-{i}-{uuid.uuid4().hex[:4]}") for i in range(6)]
    p_ok = _build_paper(seeded_db, creator=admin, qs=s1_six + s2_six, seed=701)

    res_ok = violation_detector_service.detect_violations_for_paper(
        seeded_db, paper_id=p_ok.id, detection_point="PAPER_GENERATION"
    )
    seeded_db.commit()
    assert res_ok == {"new_violations": 0, "updated_violations": 0, "cleared_violations": 0}
    assert seeded_db.get(Paper, p_ok.id).has_setter_limit_violation is False
    assert seeded_db.get(Paper, p_ok.id).setter_limit_violation_badge is None

    # Paper B: 7 by setter1 -> DIRECT_SETTER_LIMIT violation, badge "QP LEAKED (SUSPECTED)", ONE case, alert
    s1_seven = [_create_q(seeded_db, setter=s1, topic_id=topic.id, tag=f"bad-s1-{i}-{uuid.uuid4().hex[:4]}") for i in range(7)]
    p_bad = _build_paper(seeded_db, creator=admin, qs=s1_seven + s2_six[:2], seed=702)

    login_client(client, admin.username, test_env["SEED_ADMIN_PASSWORD"])
    scan1 = client.post("/api/admin/violations/scan")
    assert scan1.status_code == 200, scan1.text
    assert scan1.json()["new_violations"] == 1

    # Repeat check updates count cleanly without creating duplicates or duplicate cases
    extra_q = _create_q(seeded_db, setter=s1, topic_id=topic.id, tag=f"bad-s1-8-{uuid.uuid4().hex[:4]}")
    seeded_db.add(PaperQuestion(paper_id=p_bad.id, question_id=extra_q.id, position=10))
    seeded_db.commit()
    scan2 = client.post("/api/admin/violations/scan")
    assert scan2.status_code == 200
    assert scan2.json()["new_violations"] == 0

    viols = client.get(f"/api/admin/violations?paper_public_id={p_bad.public_id}").json()
    assert len(viols) == 1
    v = viols[0]
    assert v["violation_type"] == "DIRECT_SETTER_LIMIT"
    assert v["setter_username"] == s1.username
    assert v["question_count"] == 8
    assert v["limit_value"] == 6
    assert v["paper_badge"] == "QP LEAKED (SUSPECTED)"
    assert v["status"] == "OPEN"
    assert v["investigation_case_public_id"]

    # Paper summary & detail both expose badge, paper stays NONE leak_status (NEVER locked!)
    p_detail = client.get(f"/api/admin/papers/{p_bad.id}").json()
    assert p_detail["has_setter_limit_violation"] is True
    assert p_detail["setter_limit_violation_badge"] == "QP LEAKED (SUSPECTED)"
    assert p_detail["leak_status"] == "NONE"

    # Admin alert panel contains SETTER_LIMIT_VIOLATION_DETECTED with paper_public_id link
    alerts_resp = client.get("/api/admin/security-alerts")
    assert alerts_resp.status_code == 200, alerts_resp.text
    alerts = alerts_resp.json()
    assert any(
        a["event_type"] == "SETTER_LIMIT_VIOLATION_DETECTED"
        and a["paper_public_id"] == p_bad.public_id
        for a in alerts
    )

    # One NEEDS_INVESTIGATION Task 5 case linked, no duplicates
    cases = list(
        seeded_db.scalars(
            select(LeakInvestigationCase).where(
                LeakInvestigationCase.primary_paper_id == p_bad.id
            )
        ).all()
    )
    assert len(cases) == 1
    assert cases[0].status == InvestigationStatus.NEEDS_INVESTIGATION

    # Removing 2 questions directly in DB drops setter1 back to 6 -> scheduled rescan clears + audits
    seeded_db.query(PaperQuestion).filter(
        PaperQuestion.paper_id == p_bad.id,
        PaperQuestion.question_id.in_((s1_seven[6].id, extra_q.id)),
    ).delete()
    seeded_db.commit()
    scan3 = client.post("/api/admin/violations/scan")
    assert scan3.status_code == 200
    assert scan3.json()["cleared_violations"] == 1

    seeded_db.expire_all()
    assert seeded_db.get(Paper, p_bad.id).has_setter_limit_violation is False
    assert seeded_db.get(Paper, p_bad.id).setter_limit_violation_badge is None
    assert (
        seeded_db.scalar(
            select(AuditLog.id).where(AuditLog.event_type == "SETTER_LIMIT_VIOLATION_CLEARED")
        )
        is not None
    )


def test_2_exam_continues_uninterrupted_and_rbac_idor_secrecy(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, _batch, paper, pkg, rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9302, roll_passcodes=[("CONT-01", "Pin1234!")]
        )
    )
    a_pub = assignment["public_id"]
    c_code = centre["centre_code"]

    # Introduce direct over-limit directly in DB (7 questions for setter1 on released paper)
    s1 = seeded_db.scalar(select(User).where(User.username == test_env["SEED_SETTER1_USERNAME"]))
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert s1 and topic
    existing_s1_cnt = int(
        seeded_db.scalar(
            select(PaperQuestion.question_id)
            .join(Question, Question.id == PaperQuestion.question_id)
            .where(PaperQuestion.paper_id == paper.id, Question.setter_id == s1.id)
        )
        is not None
    )
    _ = existing_s1_cnt
    max_pos = int(
        seeded_db.scalar(
            select(PaperQuestion.position).where(PaperQuestion.paper_id == paper.id).order_by(PaperQuestion.position.desc()).limit(1)
        )
        or 0
    )
    for i in range(6):
        q_ex = _create_q(seeded_db, setter=s1, topic_id=topic.id, tag=f"cont-{i}-{uuid.uuid4().hex[:6]}")
        seeded_db.add(PaperQuestion(paper_id=paper.id, question_id=q_ex.id, position=max_pos + i + 1))
    seeded_db.commit()

    # Run detection (note: batch.config.max_per_setter=3 -> 6+ > 3 triggers immediately!)
    res = violation_detector_service.scan_all_non_completed_papers(seeded_db)
    assert res["new_violations"] >= 1

    seeded_db.expire_all()
    p_ref = seeded_db.get(Paper, paper.id)
    assert p_ref is not None
    assert p_ref.has_setter_limit_violation is True
    assert p_ref.setter_limit_violation_badge == "QP LEAKED (SUSPECTED)"
    # Paper is NEVER locked; session stays ACTIVE; package stays non-REVOKED; memory handle STILL active!
    assert p_ref.leak_status == "NONE"
    assert (
        seeded_db.scalar(
            select(ExamSession.status).where(ExamSession.public_id == assignment["exam_session"]["public_id"])
        )
        == ExamSessionStatus.ACTIVE
    )
    assert seeded_db.scalar(select(type(p_ref)).where(type(p_ref).id == paper.id)) is not None
    from app.models import ExamPackage

    assert seeded_db.scalar(select(ExamPackage.status).where(ExamPackage.public_id == pkg["public_id"])) != PackageStatus.REVOKED
    assert released_paper_store.get_handle_by_assignment(a_pub) is not None

    # Candidate continues CBT delivery, autosave, and submit with ZERO 423 and ZERO badge/setter leak
    cand_client = TestClient(client.app)
    assert _candidate_login(cand_client, a_pub, c_code, "CONT-01", "Pin1234!", fp="pc-cont").status_code == 200
    q0_resp = cand_client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-cont"})
    assert q0_resp.status_code == 200
    q0_blob = json.dumps(q0_resp.json())
    assert "QP LEAKED" not in q0_blob
    assert s1.username not in q0_blob

    save_resp = cand_client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0_resp.json()["question_ref"],
            "selected_slot_index": 1,
            "revision": 1,
            "client_request_id": "cont-save-1",
        },
        headers={"X-Client-Fingerprint": "pc-cont"},
    )
    assert save_resp.status_code == 200
    sub_resp = cand_client.post(
        "/api/cbt/submit",
        json={"client_request_id": "cont-sub-1"},
        headers={"X-Client-Fingerprint": "pc-cont"},
    )
    assert sub_resp.status_code == 200

    # Candidate & Setter get 401/403 on all /api/admin/violations routes; invalid IDOR/missing ref -> 404
    assert cand_client.get("/api/admin/violations").status_code == 401
    login_client(client, s1.username, test_env["SEED_SETTER1_PASSWORD"])
    assert client.get("/api/admin/violations").status_code == 403
    assert client.post("/api/admin/violations/scan").status_code == 403
    assert client.get("/api/admin/violations/nonexistent-id").status_code == 403

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    assert client.get("/api/admin/violations/nonexistent-id-000").status_code == 404
    assert client.get("/api/admin/violations?paper_public_id=nonexistent-paper").json() == []


def test_3_admin_stepup_proxy_signal_detector_hooks_failure_safety_and_ack(
    client, seeded_db, test_env, monkeypatch
) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    s1 = seeded_db.scalar(select(User).where(User.username == test_env["SEED_SETTER1_USERNAME"]))
    s2 = seeded_db.scalar(select(User).where(User.username == test_env["SEED_SETTER2_USERNAME"]))
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert admin and s1 and s2 and topic

    # Build a 6-question paper (all 6 by s1 -> at exact limit 6, zero violation initially)
    s1_qs = [_create_q(seeded_db, setter=s1, topic_id=topic.id, tag=f"prx-base-{i}-{uuid.uuid4().hex[:5]}") for i in range(6)]
    p = _build_paper(seeded_db, creator=admin, qs=s1_qs, seed=703)

    # Setter1 has a recent active session from shared IP/device fingerprint
    client.headers.update({"X-Client-Fingerprint": "shared-setter1-laptop"})
    login_client(client, s1.username, test_env["SEED_SETTER1_PASSWORD"])
    assert client.get("/api/me").status_code == 200

    # Admin logs in from that SAME device fingerprint, enrolls TOTP, and inserts 1 ADMIN_STEPUP question (6 + 1 proxy = 7!)
    login_client(client, admin.username, test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)
    tok_paper = _stepup_token(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        scope_type="PAPER",
        target_ref=p.public_id,
        step_offset=0,
    )

    ins = client.post(
        f"/api/admin/papers/{p.public_id}/questions",
        json={
            "topic_id": topic.id,
            "difficulty": "MEDIUM",
            "text": f"Admin step-up proxy addition {uuid.uuid4().hex[:6]}?",
            "option_a": "ProxyA",
            "option_b": "ProxyB",
            "option_c": "ProxyC",
            "option_d": "ProxyD",
            "correct_option": "A",
        },
        headers={"X-Admin-Edit-Token": tok_paper},
    )
    assert ins.status_code == 201, ins.text

    # Detector hook fired post-commit at ADMIN_STEPUP_INSERT and flagged SETTER_LIMIT_SUSPECTED_PROXY!
    viols = client.get(f"/api/admin/violations?paper_public_id={p.public_id}").json()
    proxy_viols = [v for v in viols if v["violation_type"] == "SETTER_LIMIT_SUSPECTED_PROXY"]
    assert len(proxy_viols) == 1
    pv = proxy_viols[0]
    assert pv["setter_username"] == s1.username
    assert pv["question_count"] == 7
    assert pv["detection_point"] == "ADMIN_STEPUP_INSERT"
    assert pv["severity"] == "HIGH"
    v_pub = pv["public_id"]

    # ACKNOWLEDGED and FALSE_ALARM require written reason and step-up token
    no_tok = client.post(
        f"/api/admin/violations/{v_pub}/acknowledge",
        json={"reason": "Should fail without step-up token"},
    )
    assert no_tok.status_code == 403
    bad_reason = client.post(
        f"/api/admin/violations/{v_pub}/acknowledge",
        json={"reason": "no"},
        headers={"X-Admin-Edit-Token": tok_paper},
    )
    assert bad_reason.status_code == 422

    ack = client.post(
        f"/api/admin/violations/{v_pub}/acknowledge",
        json={"reason": "Reviewed proxy signal with examination controller"},
        headers={"X-Admin-Edit-Token": tok_paper},
    )
    assert ack.status_code == 200, ack.text
    assert ack.json()["status"] == "ACKNOWLEDGED"

    # Manual admin lock still works when Admin chooses it, NEVER auto-triggered
    fa = client.post(
        f"/api/admin/violations/{v_pub}/false-alarm",
        json={"reason": "Confirmed shared central workstation approved during incident"},
        headers={"X-Admin-Edit-Token": tok_paper},
    )
    assert fa.status_code == 200, fa.text
    assert fa.json()["status"] == "FALSE_ALARM"
    assert fa.json()["paper_badge"] is None

    # Non-blocking failure check: even if detector raises inside post-commit hook, caller succeeds + audit alert recorded!
    monkeypatch.setattr(
        violation_detector_service,
        "detect_violations_for_paper",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("simulated-detector-crash")),
    )
    # Trigger post-commit hook during package creation / edit
    edit_q = s1_qs[0]
    ed_resp = client.put(
        f"/api/admin/papers/{p.public_id}/questions/{edit_q.public_id}",
        json={
            "topic_id": topic.id,
            "difficulty": "MEDIUM",
            "text": f"Edited step-up question survives detector crash {uuid.uuid4().hex[:6]}?",
            "option_a": "EA",
            "option_b": "EB",
            "option_c": "EC",
            "option_d": "ED",
            "correct_option": "B",
        },
        headers={"X-Admin-Edit-Token": tok_paper},
    )
    assert ed_resp.status_code == 200, ed_resp.text
    fail_alerts = client.get("/api/admin/security-alerts").json()
    assert any(a["event_type"] == "VIOLATION_DETECTOR_FAILED" for a in fail_alerts)

    # Audit chain verified & zero question text or secrets in AuditLog
    assert audit.verify_audit_chain(seeded_db).valid is True
    for row in seeded_db.scalars(
        select(AuditLog).where(
            AuditLog.event_type.in_(
                (
                    "SETTER_LIMIT_VIOLATION_DETECTED",
                    "SETTER_LIMIT_VIOLATION_ACKNOWLEDGED",
                    "SETTER_LIMIT_VIOLATION_FALSE_ALARM",
                    "VIOLATION_DETECTOR_FAILED",
                )
            )
        )
    ).all():
        assert "Violation check item" not in row.details_json
        assert "Proxy addition" not in row.details_json


def test_4_e2e_released_exam_continues_with_violation_ack_and_migration_0016(
    client, seeded_db, issued_shares, test_env, tmp_path: Path, monkeypatch
) -> None:
    centre, assignment, _batch, paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=9304, roll_passcodes=[("E2EV-01", "Pin1234!")]
        )
    )
    a_pub = assignment["public_id"]
    c_code = centre["centre_code"]

    cand_client = TestClient(client.app)
    assert _candidate_login(cand_client, a_pub, c_code, "E2EV-01", "Pin1234!", fp="pc-e2ev").status_code == 200
    q0 = cand_client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-e2ev"}).json()

    # Introduce direct over-limit in DB while candidates are mid-exam -> trigger scheduled scan
    s1 = seeded_db.scalar(select(User).where(User.username == test_env["SEED_SETTER1_USERNAME"]))
    topic = seeded_db.scalar(select(Topic).order_by(Topic.id.asc()))
    assert s1 and topic
    max_pos = int(
        seeded_db.scalar(
            select(PaperQuestion.position).where(PaperQuestion.paper_id == paper.id).order_by(PaperQuestion.position.desc()).limit(1)
        )
        or 0
    )
    for i in range(6):
        qe = _create_q(seeded_db, setter=s1, topic_id=topic.id, tag=f"e2ev-{i}-{uuid.uuid4().hex[:5]}")
        seeded_db.add(PaperQuestion(paper_id=paper.id, question_id=qe.id, position=max_pos + i + 1))
    seeded_db.commit()

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    assert client.post("/api/admin/violations/scan").json()["new_violations"] >= 1

    # Candidate keeps saving and submitting during active violation!
    assert (
        cand_client.post(
            "/api/cbt/answers",
            json={
                "question_index": 0,
                "question_ref": q0["question_ref"],
                "selected_slot_index": 2,
                "revision": 1,
                "client_request_id": "e2ev-save-1",
            },
            headers={"X-Client-Fingerprint": "pc-e2ev"},
        ).status_code
        == 200
    )
    assert (
        cand_client.post(
            "/api/cbt/submit",
            json={"client_request_id": "e2ev-submit-1"},
            headers={"X-Client-Fingerprint": "pc-e2ev"},
        ).status_code
        == 200
    )

    # Admin acknowledges with step-up
    secret_b32, _ = _enroll_admin_totp(client)
    viols = client.get(f"/api/admin/violations?paper_public_id={paper.public_id}").json()
    v_pub = viols[0]["public_id"]
    tok = _stepup_token(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        scope_type="INVESTIGATION",
        target_ref=viols[0]["investigation_case_public_id"],
        step_offset=0,
    )
    ack = client.post(
        f"/api/admin/violations/{v_pub}/acknowledge",
        json={"reason": "Exam allowed to finish safely under report-only policy"},
        headers={"X-Admin-Edit-Token": tok},
    )
    assert ack.status_code == 200 and ack.json()["status"] == "ACKNOWLEDGED"

    # Migration 0016 fresh upgrade -> downgrade -> upgrade test
    fresh_db = tmp_path / "fresh_0016.db"
    fresh_url = f"sqlite:///{fresh_db.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", fresh_url)
    get_settings.cache_clear()
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", fresh_url)
    command.upgrade(cfg, "head")
    eng = create_engine(fresh_url)
    with eng.connect() as conn:
        tables = {row[0] for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).fetchall()}
        assert "setter_limit_violations" in tables
        p_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(papers)")).fetchall()}
        assert {"has_setter_limit_violation", "setter_limit_violation_badge"}.issubset(p_cols)
    eng.dispose()
    command.downgrade(cfg, "-1")
    command.upgrade(cfg, "head")
    get_settings.cache_clear()
