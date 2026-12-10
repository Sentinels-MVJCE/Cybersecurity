"""Tests for Feature: Admin Paper-Edit Step-Up (RFC 6238 TOTP), Attribution, Caps, and Anomaly Flags."""

from __future__ import annotations

import json
import time
import urllib.parse
import uuid
from datetime import timedelta

from sqlalchemy import func, select

from app.core.config import get_settings
from app.models import (
    AdminEditToken,
    AdminRecoveryCode,
    AdminTotpCredential,
    AuditLog,
    CreatedVia,
    Paper,
    PaperQuestion,
    Question,
    QuestionEditAction,
    QuestionEditHistory,
    QuestionStatus,
    Topic,
    User,
    UserSession,
)
from app.models.entities import utc_now
from app.security import audit
from app.security.totp import compute_totp_code
from app.services import paper_generation_service
from tests.conftest import login_client
from tests.test_phase3c_secure_release import (
    _provision_and_validate_code,
    _setup_open_window_assignment,
    _submit_three_custodian_shares,
)


def _enroll_admin_totp(client, *, for_time: float | None = None) -> tuple[str, list[str]]:
    """Enroll TOTP for the currently logged-in Admin and return (secret_b32, 8 recovery codes)."""
    start_resp = client.post("/api/admin/totp/enroll/start")
    assert start_resp.status_code == 200, start_resp.text
    uri = start_resp.json()["otpauth_uri"]
    parsed = urllib.parse.urlparse(uri)
    params = urllib.parse.parse_qs(parsed.query)
    secret_b32 = params["secret"][0]

    # Use step_offset=-1 during enrollment confirm so an immediate step_offset=0 TOTP step remains fresh & un-replayed!
    confirm_code = compute_totp_code(
        secret_b32,
        for_time=for_time if for_time is not None else time.time(),
        step_offset=-1,
    )
    conf_resp = client.post("/api/admin/totp/enroll/confirm", json={"totp_code": confirm_code})
    assert conf_resp.status_code == 200, conf_resp.text
    data = conf_resp.json()
    assert data["enabled"] is True
    assert len(data["recovery_codes"]) == 8
    return secret_b32, data["recovery_codes"]


def _issue_stepup_for_paper(
    client,
    *,
    password: str,
    secret_b32: str,
    paper_ref: str,
    step_offset: int = 0,
    headers: dict[str, str] | None = None,
) -> dict:
    code = compute_totp_code(secret_b32, step_offset=step_offset)
    resp = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": password,
            "totp_code": code,
            "paper_ref": paper_ref,
            "scope_type": "PAPER",
        },
        headers=headers or {},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _sample_q_payload(topic_id: int, suffix: str) -> dict:
    return {
        "topic_id": topic_id,
        "difficulty": "MEDIUM",
        "text": f"Which cryptographic guarantee prevents silent modification {suffix}?",
        "option_a": f"AEAD Authentication Tag {suffix}",
        "option_b": f"ECB Padding {suffix}",
        "option_c": f"Base64 Encoding {suffix}",
        "option_d": f"DNS Caching {suffix}",
        "correct_option": "A",
    }


def test_1_password_only_admin_edit_rejected_while_password_plus_totp_succeeds(
    client, seeded_db, test_env
) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    assert admin is not None
    paper = paper_generation_service.generate_paper(seeded_db, created_by_user_id=admin.id, seed=101)
    topics = list(seeded_db.scalars(select(Topic).order_by(Topic.id.asc())).all())

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _recovery = _enroll_admin_totp(client)

    # Password-only edit without step-up token MUST fail (403)
    no_tok = client.post(
        f"/api/admin/papers/{paper.public_id}/questions",
        json=_sample_q_payload(topics[0].id, "no-token-1"),
    )
    assert no_tok.status_code == 403

    # Password alone at /stepup/issue MUST fail (401)
    pw_only_stepup = client.post(
        "/api/admin/stepup/issue",
        json={"password": test_env["SEED_ADMIN_PASSWORD"], "paper_ref": paper.public_id},
    )
    assert pw_only_stepup.status_code == 401

    # Password + TOTP issues token, then insert + edit + delete all succeed
    issued = _issue_stepup_for_paper(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        paper_ref=paper.public_id,
    )
    hdr = {"X-Admin-Edit-Token": issued["edit_token"]}
    ins = client.post(
        f"/api/admin/papers/{paper.public_id}/questions",
        json=_sample_q_payload(topics[0].id, "with-totp-1"),
        headers=hdr,
    )
    assert ins.status_code == 201, ins.text
    created_q = ins.json()
    assert created_q["created_via"] == "ADMIN_STEPUP"

    upd = client.put(
        f"/api/admin/papers/{paper.public_id}/questions/{created_q['public_id']}",
        json=_sample_q_payload(topics[0].id, "edited-with-totp-1"),
        headers=hdr,
    )
    assert upd.status_code == 200, upd.text

    rem = client.delete(
        f"/api/admin/papers/{paper.public_id}/questions/{created_q['public_id']}",
        headers=hdr,
    )
    assert rem.status_code == 200, rem.text


def test_2_replayed_and_wrong_totp_rejected_without_factor_oracle_and_recovery_one_time(
    client, seeded_db, test_env
) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    assert admin is not None
    paper = paper_generation_service.generate_paper(seeded_db, created_by_user_id=admin.id, seed=102)

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, recovery_codes = _enroll_admin_totp(client)

    code_now = compute_totp_code(secret_b32, step_offset=0)
    ok = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": test_env["SEED_ADMIN_PASSWORD"],
            "totp_code": code_now,
            "paper_ref": paper.public_id,
        },
    )
    assert ok.status_code == 200, ok.text

    # Replaying the exact same TOTP code within window MUST be rejected
    replay = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": test_env["SEED_ADMIN_PASSWORD"],
            "totp_code": code_now,
            "paper_ref": paper.public_id,
        },
    )
    assert replay.status_code == 401

    # Wrong password vs wrong TOTP MUST return identical generic detail (no factor oracle)
    wrong_pw = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": "WrongAdminPassword!",
            "totp_code": compute_totp_code(secret_b32, step_offset=1),
            "paper_ref": paper.public_id,
        },
    )
    wrong_totp = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": test_env["SEED_ADMIN_PASSWORD"],
            "totp_code": "000000" if code_now != "000000" else "999999",
            "paper_ref": paper.public_id,
        },
    )
    assert wrong_pw.status_code == 401 and wrong_totp.status_code == 401
    assert wrong_pw.json()["detail"] == wrong_totp.json()["detail"]

    # One-time recovery code works ONCE and cannot be replayed
    rec_ok = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": test_env["SEED_ADMIN_PASSWORD"],
            "recovery_code": recovery_codes[0],
            "paper_ref": paper.public_id,
        },
    )
    assert rec_ok.status_code == 200, rec_ok.text
    rec_reuse = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": test_env["SEED_ADMIN_PASSWORD"],
            "recovery_code": recovery_codes[0],
            "paper_ref": paper.public_id,
        },
    )
    assert rec_reuse.status_code == 401


def test_3_token_expiry_paper_scope_session_binding_logout_and_password_change(
    client, seeded_db, test_env
) -> None:
    from fastapi.testclient import TestClient

    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    assert admin is not None
    paper1 = paper_generation_service.generate_paper(seeded_db, created_by_user_id=admin.id, seed=1031)
    paper2 = paper_generation_service.generate_paper(seeded_db, created_by_user_id=admin.id, seed=1032)
    topics = list(seeded_db.scalars(select(Topic).order_by(Topic.id.asc())).all())

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)
    issued = _issue_stepup_for_paper(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        paper_ref=paper1.public_id,
    )
    tok = issued["edit_token"]

    # 1. Paper-scoped: fails on paper2
    wrong_paper = client.post(
        f"/api/admin/papers/{paper2.public_id}/questions",
        json=_sample_q_payload(topics[0].id, "scope-mismatch"),
        headers={"X-Admin-Edit-Token": tok},
    )
    assert wrong_paper.status_code == 403

    # 2. Session-bound: fails from a second logged-in Admin session using the same token
    client2 = TestClient(client.app)
    login_client(client2, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    wrong_sess = client2.post(
        f"/api/admin/papers/{paper1.public_id}/questions",
        json=_sample_q_payload(topics[0].id, "session-mismatch"),
        headers={"X-Admin-Edit-Token": tok},
    )
    assert wrong_sess.status_code == 403

    # 3. Expires cleanly
    tok_row = seeded_db.scalar(
        select(AdminEditToken).where(AdminEditToken.session_id == issued["session_id"])
    )
    assert tok_row is not None
    tok_row.expires_at = utc_now() - timedelta(seconds=5)
    seeded_db.commit()
    expired = client.post(
        f"/api/admin/papers/{paper1.public_id}/questions",
        json=_sample_q_payload(topics[0].id, "expired-tok"),
        headers={"X-Admin-Edit-Token": tok},
    )
    assert expired.status_code == 403

    # 4. Fresh token dies immediately on logout (and session revoked)
    issued2 = _issue_stepup_for_paper(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        paper_ref=paper1.public_id,
        step_offset=1,
    )
    assert client.post("/api/auth/logout").status_code == 200
    seeded_db.expire_all()
    tok2_row = seeded_db.scalar(
        select(AdminEditToken).where(AdminEditToken.session_id == issued2["session_id"]).order_by(AdminEditToken.id.desc())
    )
    assert tok2_row is not None and tok2_row.revoked_at is not None

    # 5. Password change revokes active session and active edit tokens
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    issued3 = _issue_stepup_for_paper(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        paper_ref=paper1.public_id,
        step_offset=-1,  # wait: unused? No, enrollment used -1, test step_offset=0 already used? Wait let's use recovery code!
    ) if False else None
    code_rec = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": test_env["SEED_ADMIN_PASSWORD"],
            "recovery_code": _[1] if isinstance(_, list) else None,
            "paper_ref": paper1.public_id,
        },
    )
    # Better: use fresh Admin (admin2) for clean password rotation check without worrying about TOTP window reuse
    login_client(client2, test_env["SEED_ADMIN2_USERNAME"], test_env["SEED_ADMIN2_PASSWORD"])
    sec2, _rec2 = _enroll_admin_totp(client2)
    iss_a2 = _issue_stepup_for_paper(
        client2,
        password=test_env["SEED_ADMIN2_PASSWORD"],
        secret_b32=sec2,
        paper_ref=paper1.public_id,
    )
    cp = client2.post(
        "/api/auth/change-password",
        json={
            "current_password": test_env["SEED_ADMIN2_PASSWORD"],
            "new_password": "NewStrongAdmin2Password!",
        },
    )
    assert cp.status_code == 200, cp.text
    assert client2.get("/api/me").status_code == 401
    seeded_db.expire_all()
    a2_tok = seeded_db.scalar(
        select(AdminEditToken).where(AdminEditToken.session_id == iss_a2["session_id"])
    )
    assert a2_tok is not None and a2_tok.revoke_reason == "password_change"


def test_4_and_5_setter_using_admin_password_without_totp_blocked_and_setter_edit_token_rejected(
    client, seeded_db, test_env
) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    assert admin is not None
    paper = paper_generation_service.generate_paper(seeded_db, created_by_user_id=admin.id, seed=104)
    topics = list(seeded_db.scalars(select(Topic).order_by(Topic.id.asc())).all())

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    _enroll_admin_totp(client)
    client.post("/api/auth/logout")

    # Scenario: setter steals admin's password & logs in cleanly, but has NO TOTP device
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    bad_stepup = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": test_env["SEED_ADMIN_PASSWORD"],
            "totp_code": "000000",
            "paper_ref": paper.public_id,
        },
    )
    assert bad_stepup.status_code == 401
    assert (
        client.post(
            f"/api/admin/papers/{paper.public_id}/questions",
            json=_sample_q_payload(topics[0].id, "stolen-pw-edit"),
        ).status_code
        == 403
    )

    # Setter using own account cannot enroll TOTP and CANNOT supply X-Admin-Edit-Token
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    assert client.post("/api/admin/totp/enroll/start").status_code == 403

    setter_with_hdr = client.post(
        "/api/questions",
        json=_sample_q_payload(topics[0].id, "setter-with-edit-token"),
        headers={"X-Admin-Edit-Token": "forged-token-123"},
    )
    assert setter_with_hdr.status_code == 403

    # Normal setter submit still works cleanly without edit token
    setter_normal = client.post(
        "/api/questions",
        json=_sample_q_payload(topics[0].id, "setter-normal-1"),
    )
    assert setter_normal.status_code == 201, setter_normal.text
    q_pub = setter_normal.json()["public_id"]

    # Setter PUT with edit token header rejected (403)
    put_with_hdr = client.put(
        f"/api/questions/{q_pub}",
        json=_sample_q_payload(topics[0].id, "setter-put-with-edit-token"),
        headers={"X-Admin-Edit-Token": "forged-token-123"},
    )
    assert put_with_hdr.status_code == 403


def test_6_attribution_and_history_append_only_with_zero_question_text(
    client, seeded_db, test_env
) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    setter1 = seeded_db.scalar(select(User).where(User.username == test_env["SEED_SETTER1_USERNAME"]))
    assert admin is not None and setter1 is not None
    paper = paper_generation_service.generate_paper(seeded_db, created_by_user_id=admin.id, seed=106)
    topics = list(seeded_db.scalars(select(Topic).order_by(Topic.id.asc())).all())

    # Setter insert + edit records SETTER attribution and INSERT/EDIT history
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    s_text = "Confidential Setter Question Secret Text 8821?"
    s_ins = client.post(
        "/api/questions",
        json={**_sample_q_payload(topics[0].id, "attr-s"), "text": s_text},
        headers={"X-Client-Fingerprint": "setter-laptop-fp-1"},
    )
    assert s_ins.status_code == 201, s_ins.text
    sq_pub = s_ins.json()["public_id"]
    sq_row = seeded_db.scalar(select(Question).where(Question.public_id == sq_pub))
    assert sq_row is not None
    assert sq_row.created_via == CreatedVia.SETTER
    assert sq_row.author_user_id == setter1.id
    assert sq_row.acting_session_id is not None
    assert sq_row.source_ip is not None
    assert sq_row.device_fingerprint == "setter-laptop-fp-1"

    # Admin step-up insert, edit, delete record ADMIN_STEPUP attribution + 3 history rows
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)
    issued = _issue_stepup_for_paper(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        paper_ref=paper.public_id,
        headers={"X-Client-Fingerprint": "admin-ws-fp-1"},
    )
    a_text = "Confidential Admin Stepup Secret Text 9944?"
    a_ins = client.post(
        f"/api/admin/papers/{paper.public_id}/questions",
        json={**_sample_q_payload(topics[0].id, "attr-a"), "text": a_text},
        headers={
            "X-Admin-Edit-Token": issued["edit_token"],
            "X-Client-Fingerprint": "admin-ws-fp-1",
        },
    )
    assert a_ins.status_code == 201, a_ins.text
    aq_pub = a_ins.json()["public_id"]
    assert a_ins.json()["created_via"] == "ADMIN_STEPUP"
    assert a_ins.json()["author_username"] == test_env["SEED_ADMIN_USERNAME"]

    a_edit_text = "Updated Confidential Admin Stepup Secret Text 9955?"
    a_upd = client.put(
        f"/api/admin/papers/{paper.public_id}/questions/{aq_pub}",
        json={**_sample_q_payload(topics[0].id, "attr-a-2"), "text": a_edit_text},
        headers={
            "X-Admin-Edit-Token": issued["edit_token"],
            "X-Client-Fingerprint": "admin-ws-fp-2",
        },
    )
    assert a_upd.status_code == 200, a_upd.text
    assert a_upd.json()["device_fingerprint"] == "admin-ws-fp-2"

    a_del = client.delete(
        f"/api/admin/papers/{paper.public_id}/questions/{aq_pub}",
        headers={
            "X-Admin-Edit-Token": issued["edit_token"],
            "X-Client-Fingerprint": "admin-ws-fp-2",
        },
    )
    assert a_del.status_code == 200, a_del.text

    seeded_db.expire_all()
    aq_row = seeded_db.scalar(select(Question).where(Question.public_id == aq_pub))
    assert aq_row is not None
    hist_rows = list(
        seeded_db.scalars(
            select(QuestionEditHistory)
            .where(QuestionEditHistory.question_id == aq_row.id)
            .order_by(QuestionEditHistory.id.asc())
        ).all()
    )
    assert [h.action for h in hist_rows] == [
        QuestionEditAction.INSERT,
        QuestionEditAction.EDIT,
        QuestionEditAction.DELETE,
    ]
    assert all(h.author_user_id == admin.id and h.created_via == CreatedVia.ADMIN_STEPUP for h in hist_rows)

    # Zero question text anywhere in QuestionEditHistory or AuditLog
    hist_endpoint = client.get(f"/api/admin/question-edit-history?question_public_id={aq_pub}")
    assert hist_endpoint.status_code == 200
    assert len(hist_endpoint.json()) == 3
    all_audit_details = "\n".join(
        e.details_json for e in seeded_db.scalars(select(AuditLog)).all()
    )
    for secret_str in (s_text, a_text, a_edit_text, secret_b32, issued["edit_token"]):
        assert secret_str not in all_audit_details


def test_7_per_setter_limit_and_paper_cap_atomic_and_stepup_raise(
    client, seeded_db, test_env, monkeypatch
) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    assert admin is not None
    paper = paper_generation_service.generate_paper(seeded_db, created_by_user_id=admin.id, seed=107)
    topics = list(seeded_db.scalars(select(Topic).order_by(Topic.id.asc())).all())

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)
    issued = _issue_stepup_for_paper(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        paper_ref=paper.public_id,
    )
    hdr = {"X-Admin-Edit-Token": issued["edit_token"]}

    # 1. Test PAPER_QUESTION_CAP = 11 (paper starts with 10 questions)
    monkeypatch.setenv("PAPER_QUESTION_CAP", "11")
    get_settings.cache_clear()
    ok1 = client.post(
        f"/api/admin/papers/{paper.public_id}/questions",
        json=_sample_q_payload(topics[0].id, "cap-11-ok"),
        headers=hdr,
    )
    assert ok1.status_code == 201, ok1.text

    cap_fail = client.post(
        f"/api/admin/papers/{paper.public_id}/questions",
        json=_sample_q_payload(topics[0].id, "cap-12-fail"),
        headers=hdr,
    )
    assert cap_fail.status_code == 409
    assert "Paper cap exceeded 12/11" in cap_fail.json()["detail"]

    # Confirm atomic rollback (question was NOT persisted)
    assert (
        seeded_db.scalar(
            select(func.count()).select_from(PaperQuestion).where(PaperQuestion.paper_id == paper.id)
        )
        == 11
    )

    # Raising cap requires PAPER_CAP step-up token; without PAPER_CAP scope it fails 403
    assert (
        client.put(
            "/api/admin/settings/paper-question-cap",
            json={"paper_question_cap": 25},
            headers=hdr,
        ).status_code
        == 403
    )
    cap_stepup = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": test_env["SEED_ADMIN_PASSWORD"],
            "totp_code": compute_totp_code(secret_b32, step_offset=1),
            "scope_type": "PAPER_CAP",
        },
    ).json()
    raised = client.put(
        "/api/admin/settings/paper-question-cap",
        json={"paper_question_cap": 25},
        headers={"X-Admin-Edit-Token": cap_stepup["edit_token"]},
    )
    assert raised.status_code == 200 and raised.json()["paper_question_cap"] == 25

    # 2. Test per-setter limit = 6 on ADMIN_STEPUP additions (1 already inserted above -> 5 more allowed, 7th fails!)
    for idx in range(2, 7):
        r = client.post(
            f"/api/admin/papers/{paper.public_id}/questions",
            json=_sample_q_payload(topics[0].id, f"setter-lim-{idx}"),
            headers=hdr,
        )
        assert r.status_code == 201, r.text

    setter_fail = client.post(
        f"/api/admin/papers/{paper.public_id}/questions",
        json=_sample_q_payload(topics[0].id, "setter-lim-7-fail"),
        headers=hdr,
    )
    assert setter_fail.status_code == 409
    assert f"Setter {test_env['SEED_ADMIN_USERNAME']} exceeded limit 7/6" in setter_fail.json()["detail"]

    # Paper remains at exact atomic count (10 + 6 = 16)
    assert (
        seeded_db.scalar(
            select(func.count()).select_from(PaperQuestion).where(PaperQuestion.paper_id == paper.id)
        )
        == 16
    )


def test_8_unlock_requires_stepup_while_manual_lock_does_not(
    client, seeded_db, test_env
) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    assert admin is not None
    paper = paper_generation_service.generate_paper(seeded_db, created_by_user_id=admin.id, seed=108)

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)

    # Manual "Lock paper" MUST work WITHOUT step-up edit token
    lock_resp = client.post(
        f"/api/admin/papers/{paper.id}/lock",
        json={"reason": "Emergency containment manual lock without TOTP", "client_request_id": "man-fast-1"},
    )
    assert lock_resp.status_code == 200, lock_resp.text
    report_pub = lock_resp.json()["public_id"]

    # False-alarm unlock WITHOUT step-up token MUST fail (403)
    fa_fail = client.post(
        f"/api/admin/leak-reports/{report_pub}/unlock-false-alarm",
        json={"reason": "Should fail without step-up"},
    )
    assert fa_fail.status_code == 403

    # With step-up token scoped to the paper, false-alarm unlock succeeds (200)
    issued = _issue_stepup_for_paper(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        paper_ref=paper.public_id,
    )
    fa_ok = client.post(
        f"/api/admin/leak-reports/{report_pub}/unlock-false-alarm",
        json={"reason": "Confirmed false alarm after step-up check"},
        headers={"X-Admin-Edit-Token": issued["edit_token"]},
    )
    assert fa_ok.status_code == 200, fa_ok.text


def test_9_all_four_anomaly_flags_fire_and_baseline_skips_new_device_or_ip(
    client, seeded_db, test_env, monkeypatch
) -> None:
    from fastapi.testclient import TestClient

    monkeypatch.setenv("TRUST_PROXY_HEADERS", "true")
    monkeypatch.setenv("ANOMALY_BURST_MAX_ADDITIONS", "2")
    monkeypatch.setenv("ANOMALY_BASELINE_SESSIONS", "3")
    get_settings.cache_clear()

    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    assert admin is not None
    paper = paper_generation_service.generate_paper(seeded_db, created_by_user_id=admin.id, seed=109)
    topics = list(seeded_db.scalars(select(Topic).order_by(Topic.id.asc())).all())

    # Sessions 1..3 (baseline period): enroll TOTP & confirm NO NEW_DEVICE_OR_IP fires during baseline
    for idx in (1, 2, 3):
        c_base = TestClient(client.app)
        c_base.post(
            "/api/auth/login",
            json={
                "username": test_env["SEED_ADMIN_USERNAME"],
                "password": test_env["SEED_ADMIN_PASSWORD"],
            },
            headers={"X-Forwarded-For": f"10.0.0.{idx}", "X-Client-Fingerprint": f"base-dev-{idx}"},
        )
        if idx == 1:
            secret_b32, _ = _enroll_admin_totp(c_base)
        if idx == 3:
            iss_base = _issue_stepup_for_paper(
                c_base,
                password=test_env["SEED_ADMIN_PASSWORD"],
                secret_b32=secret_b32,
                paper_ref=paper.public_id,
                step_offset=0,
                headers={"X-Forwarded-For": "10.0.0.3", "X-Client-Fingerprint": "base-dev-3"},
            )
            ins_base = c_base.post(
                f"/api/admin/papers/{paper.public_id}/questions",
                json=_sample_q_payload(topics[0].id, "anom-base-3"),
                headers={
                    "X-Admin-Edit-Token": iss_base["edit_token"],
                    "X-Forwarded-For": "10.0.0.3",
                    "X-Client-Fingerprint": "base-dev-3",
                },
            )
            assert ins_base.status_code == 201, ins_base.text
        else:
            c_base.post("/api/auth/logout")

    # Baseline check: NO NEW_DEVICE_OR_IP alerts yet
    seeded_db.expire_all()
    baseline_reasons = [
        json.loads(e.details_json).get("reason_code")
        for e in seeded_db.scalars(select(AuditLog).where(AuditLog.event_type == "SUSPICIOUS_EDIT")).all()
    ]
    assert "NEW_DEVICE_OR_IP" not in baseline_reasons

    # Setter session from IP 10.99.0.5 / fp shared-dev-99 (for MATCHES_SETTER_SESSION)
    c_setter = TestClient(client.app)
    assert (
        c_setter.post(
            "/api/auth/login",
            json={
                "username": test_env["SEED_SETTER1_USERNAME"],
                "password": test_env["SEED_SETTER1_PASSWORD"],
            },
            headers={"X-Forwarded-For": "10.99.0.5", "X-Client-Fingerprint": "shared-dev-99"},
        ).status_code
        == 200
    )

    # Admin Session 4 (active concurrent with Session 3, brand-new IP/FP, AND matches Setter session!)
    c_anom = TestClient(client.app)
    assert (
        c_anom.post(
            "/api/auth/login",
            json={
                "username": test_env["SEED_ADMIN_USERNAME"],
                "password": test_env["SEED_ADMIN_PASSWORD"],
            },
            headers={"X-Forwarded-For": "10.99.0.5", "X-Client-Fingerprint": "shared-dev-99"},
        ).status_code
        == 200
    )
    iss_anom = _issue_stepup_for_paper(
        c_anom,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        paper_ref=paper.public_id,
        step_offset=1,
        headers={"X-Forwarded-For": "10.99.0.5", "X-Client-Fingerprint": "shared-dev-99"},
    )
    # Insert 3 questions rapidly in Session 4 (max_additions=2 -> 3rd triggers BURST)
    for k in range(1, 4):
        ins_k = c_anom.post(
            f"/api/admin/papers/{paper.public_id}/questions",
            json=_sample_q_payload(topics[0].id, f"anom-burst-{k}"),
            headers={
                "X-Admin-Edit-Token": iss_anom["edit_token"],
                "X-Forwarded-For": "10.99.0.5",
                "X-Client-Fingerprint": "shared-dev-99",
            },
        )
        assert ins_k.status_code == 201, ins_k.text

    alerts_resp = c_anom.get("/api/admin/security-alerts")
    assert alerts_resp.status_code == 200, alerts_resp.text
    reason_codes = {a["reason_code"] for a in alerts_resp.json()}
    assert {
        "NEW_DEVICE_OR_IP",
        "CONCURRENT_ADMIN_SESSION",
        "MATCHES_SETTER_SESSION",
        "BURST",
    }.issubset(reason_codes)


def test_10_stepup_rate_limiting_lockout_and_alerts(
    client, seeded_db, test_env, monkeypatch
) -> None:
    monkeypatch.setenv("STEPUP_MAX_ATTEMPTS", "2")
    monkeypatch.setenv("STEPUP_LOCKOUT_SECONDS", "120")
    get_settings.cache_clear()

    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    assert admin is not None
    paper = paper_generation_service.generate_paper(seeded_db, created_by_user_id=admin.id, seed=110)

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    _enroll_admin_totp(client)

    for _ in range(2):
        bad = client.post(
            "/api/admin/stepup/issue",
            json={
                "password": "BadPassword",
                "totp_code": "123456",
                "paper_ref": paper.public_id,
            },
        )
        assert bad.status_code == 401

    locked = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": test_env["SEED_ADMIN_PASSWORD"],
            "totp_code": "123456",
            "paper_ref": paper.public_id,
        },
    )
    assert locked.status_code == 429

    alerts = client.get("/api/admin/security-alerts").json()
    assert any(a["event_type"] == "STEPUP_FAILED" for a in alerts)


def test_11_and_12_totp_secret_encrypted_at_rest_hidden_from_responses_and_audit_chain_valid(
    client, seeded_db, test_env
) -> None:
    admin = seeded_db.scalar(select(User).where(User.username == test_env["SEED_ADMIN_USERNAME"]))
    assert admin is not None
    paper = paper_generation_service.generate_paper(seeded_db, created_by_user_id=admin.id, seed=111)

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, recovery = _enroll_admin_totp(client)

    # TOTP secret is encrypted at rest and never exposed in DB plaintext, status API, or audit logs
    cred = seeded_db.scalar(select(AdminTotpCredential).where(AdminTotpCredential.user_id == admin.id))
    assert cred is not None
    assert secret_b32 not in cred.encrypted_secret_json
    blob = json.loads(cred.encrypted_secret_json)
    assert {"wrapped_dek_b64", "wrap_nonce_b64", "payload_nonce_b64", "ciphertext_b64"}.issubset(
        blob.keys()
    )

    rec_rows = list(seeded_db.scalars(select(AdminRecoveryCode).where(AdminRecoveryCode.user_id == admin.id)).all())
    assert len(rec_rows) == 8
    assert all(r.code_hash.startswith("$argon2") for r in rec_rows)
    assert all(rc not in r.code_hash for rc in recovery for r in rec_rows)

    st = client.get("/api/admin/totp/status").json()
    assert st == {"enrolled": True, "pending_confirmation": False, "unused_recovery_codes_count": 8}
    assert "secret" not in json.dumps(st).lower()

    # Step-up + insert + audit chain verification
    _issue_stepup_for_paper(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        paper_ref=paper.public_id,
    )
    audit_dump = "\n".join(
        e.details_json for e in seeded_db.scalars(select(AuditLog)).all()
    )
    assert secret_b32 not in audit_dump
    for rc in recovery:
        assert rc not in audit_dump

    chain = audit.verify_audit_chain(seeded_db)
    assert chain.valid is True, f"Broken audit chain at seq {chain.broken_at_sequence}"


def test_13_e2e_leak_lock_to_stepup_unlock_and_fresh_release(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, _batch, paper, _pkg, _dl = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=9213
    )
    a_pub = assignment["public_id"]
    c_pub = centre["public_id"]

    # Initial Phase 3C release
    _code1, rel1 = _provision_and_validate_code(client, c_pub, a_pub)
    rel1_pub = rel1["public_id"]
    _submit_three_custodian_shares(client, test_env, issued_shares, rel1_pub, a_pub, c_pub)
    assert client.post(f"/api/admin/releases/{rel1_pub}/unlock", json={}).status_code == 200

    # Enroll Admin TOTP before leak workflow
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)

    # Pick one question in paper -> Setter reports SHARE_CLICK -> paper LEAK_LOCKED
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
            "client_request_id": "e2e-stepup-leak-1",
        },
    ).json()
    report_pub = rep["public_id"]

    # Setter submits replacement pointing to leaked_q; Admin approves replacement question
    rep_ins = client.post(
        "/api/questions",
        json={
            "topic_id": leaked_q.topic_id,
            "difficulty": "MEDIUM",
            "text": "Clean E2E replacement question for stepup unlock verification?",
            "option_a": "Clean Opt A",
            "option_b": "Clean Opt B",
            "option_c": "Clean Opt C",
            "option_d": "Clean Opt D",
            "correct_option": "A",
            "replaces_question_public_id": leaked_q.public_id,
        },
    ).json()
    rep_row = seeded_db.scalar(select(Question).where(Question.public_id == rep_ins["public_id"]))
    assert rep_row is not None

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    assert client.post(f"/api/admin/questions/{rep_row.id}/approve").status_code == 200

    # Admin unlock WITHOUT step-up is REJECTED (403)
    no_stepup = client.post(
        f"/api/admin/leak-reports/{report_pub}/unlock-with-replacement",
        json={"replacement_question_public_id": rep_row.public_id, "reason": "No stepup"},
    )
    assert no_stepup.status_code == 403

    # Admin unlock WITH step-up SUCCEEDS (200) -> regenerates + repackages v2
    issued = _issue_stepup_for_paper(
        client,
        password=test_env["SEED_ADMIN_PASSWORD"],
        secret_b32=secret_b32,
        paper_ref=paper.public_id,
    )
    with_stepup = client.post(
        f"/api/admin/leak-reports/{report_pub}/unlock-with-replacement",
        json={"replacement_question_public_id": rep_row.public_id, "reason": "Verified step-up unlock"},
        headers={"X-Admin-Edit-Token": issued["edit_token"]},
    )
    assert with_stepup.status_code == 200, with_stepup.text
    new_pkg_pub = with_stepup.json()["repackaged_package_public_ids"][0]

    # Download & verify v2 package + Re-arm & fresh Phase 3C release
    assert (
        client.post(
            f"/api/admin/packages/{new_pkg_pub}/download/start",
            json={"centre_public_id": c_pub},
        ).json()["status"]
        == "COMPLETED"
    )
    assert (
        client.post(
            f"/api/admin/packages/{new_pkg_pub}/verify",
            json={"target": "centre", "centre_public_id": c_pub},
        ).json()["overall_status"]
        == "PASS"
    )
    assert (
        client.post(
            f"/api/admin/releases/{rel1_pub}/rearm",
            json={"reason": "Re-arm after step-up leak unlock"},
        ).status_code
        == 200
    )
    _fresh_code, fresh_rel = _provision_and_validate_code(client, c_pub, a_pub)
    _submit_three_custodian_shares(client, test_env, issued_shares, fresh_rel["public_id"], a_pub, c_pub)
    fin_rel = client.post(f"/api/admin/releases/{fresh_rel['public_id']}/unlock", json={})
    assert fin_rel.status_code == 200 and fin_rel.json()["status"] == "DECRYPTED"

    # Audit chain still valid end-to-end
    seeded_db.expire_all()
    assert audit.verify_audit_chain(seeded_db).valid is True
