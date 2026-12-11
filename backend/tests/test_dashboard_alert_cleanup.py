"""Tests for non-destructive Dashboard Alert Cleanup, Bulk False-Alarm, and Demo Reset."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.models import (
    AlertAcknowledgement,
    AuditLog,
    LeakInvestigationCase,
    LeakReport,
    LeakReportStatus,
    Paper,
    PaperQuestion,
    Question,
)
from app.security import audit
from app.security.totp import compute_totp_code
from tests.conftest import BACKEND_DIR, login_client
from tests.test_admin_edit_stepup import _enroll_admin_totp
from tests.test_phase3d_offline_cbt import (
    _candidate_login,
    _setup_released_exam_with_candidates,
)

REPO_ROOT = BACKEND_DIR.parent
RESET_SCRIPT = REPO_ROOT / "scripts" / "reset_demo_data.py"


def _make_paper_with_session_and_alerts(client: TestClient, seeded_db, test_env):
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    gen = client.post(
        "/api/admin/papers/generate",
        json={"questions_per_paper": 4, "random_seed": 771},
    )
    assert gen.status_code == 201, gen.text
    paper_pub = gen.json()["public_id"]

    pqs = list(
        seeded_db.scalars(
            select(PaperQuestion)
            .join(Paper, Paper.id == PaperQuestion.paper_id)
            .where(Paper.public_id == paper_pub)
            .order_by(PaperQuestion.position.asc())
        ).all()
    )
    q_pubs = [seeded_db.get(Question, pq.question_id).public_id for pq in pqs]

    # Trigger 2 independent Share reports (same paper, different questions & request IDs)
    r1 = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q_pubs[0],
            "paper_public_id": paper_pub,
            "source": "SHARE_CLICK",
            "client_request_id": "req-clean-1",
            "reason": "Test share click 1",
        },
    )
    assert r1.status_code in (200, 201), r1.text

    r2 = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q_pubs[1],
            "paper_public_id": paper_pub,
            "source": "SHARE_CLICK",
            "client_request_id": "req-clean-2",
            "reason": "Test share click 2",
        },
    )
    assert r2.status_code in (200, 201), r2.text

    return paper_pub, r1.json()["public_id"], r2.json()["public_id"]


def test_1_alerts_filter_grouping_and_non_destructive_acknowledge(
    client: TestClient, seeded_db, test_env
):
    paper_pub, rep1_pub, rep2_pub = _make_paper_with_session_and_alerts(
        client, seeded_db, test_env
    )

    # Counts match total unacknowledged alerts
    counts_before = client.get("/api/admin/security-alerts/counts")
    assert counts_before.status_code == 200
    c_data = counts_before.json()
    assert c_data["unacknowledged_count"] >= 6
    assert c_data["acknowledged_count"] == 0
    assert c_data["total_count"] == c_data["unacknowledged_count"]

    alerts_default = client.get("/api/admin/security-alerts").json()
    assert len(alerts_default) == c_data["unacknowledged_count"]
    assert all(a["acknowledged"] is False for a in alerts_default)

    # Alerts from report 1 share the same incident_key, distinct from report 2
    rep1_alerts = [a for a in alerts_default if a.get("report_public_id") == rep1_pub]
    rep2_alerts = [a for a in alerts_default if a.get("report_public_id") == rep2_pub]
    assert len(rep1_alerts) >= 3  # e.g. PAPER_LOCKED, SETTER_QUESTIONS_LOCKED, LEAK_REPORTED, INVESTIGATION_CASE_OPENED
    assert len(rep2_alerts) >= 3
    rep1_keys = {a["incident_key"] for a in rep1_alerts}
    rep2_keys = {a["incident_key"] for a in rep2_alerts}
    assert len(rep1_keys) == 1
    assert len(rep2_keys) == 1
    assert rep1_keys != rep2_keys
    assert all(a["paper_public_id"] == paper_pub for a in rep1_alerts)

    # Filter by event_type
    locked_only = client.get("/api/admin/security-alerts?event_type=PAPER_LOCKED").json()
    assert locked_only
    assert all(a["event_type"] == "PAPER_LOCKED" for a in locked_only)

    # Snapshot lock & case state before acknowledge
    paper_before = seeded_db.scalar(select(Paper).where(Paper.public_id == paper_pub))
    assert paper_before is not None and paper_before.leak_status == "LEAK_LOCKED"
    cases_before = list(seeded_db.scalars(select(LeakInvestigationCase)).all())
    audit_count_before = len(list(seeded_db.scalars(select(AuditLog)).all()))

    # Acknowledge report 1's incident alerts
    ack_ids = [a["alert_id"] for a in rep1_alerts]
    ack_resp = client.post(
        "/api/admin/security-alerts/acknowledge",
        json={"alert_ids": ack_ids, "note": "Reviewed demo incident 1"},
    )
    assert ack_resp.status_code == 200, ack_resp.text
    assert ack_resp.json()["acknowledged_count"] == len(ack_ids)

    # Idempotent repeat acknowledge returns already_acknowledged without adding duplicates
    ack_repeat = client.post(
        f"/api/admin/security-alerts/{ack_ids[0]}/acknowledge",
        json={"note": "Repeat"},
    )
    assert ack_repeat.status_code == 200
    assert ack_repeat.json()["already_acknowledged_count"] == 1
    assert ack_repeat.json()["acknowledged_count"] == 0

    # Default list now hides acknowledged alerts; Show acknowledged reveals them
    alerts_after_default = client.get("/api/admin/security-alerts").json()
    remaining_ids = {a["alert_id"] for a in alerts_after_default}
    for aid in ack_ids:
        assert aid not in remaining_ids

    alerts_with_ack = client.get(
        "/api/admin/security-alerts?include_acknowledged=true"
    ).json()
    by_id = {a["alert_id"]: a for a in alerts_with_ack}
    for aid in ack_ids:
        assert aid in by_id
        assert by_id[aid]["acknowledged"] is True
        assert by_id[aid]["acknowledged_by"] == test_env["SEED_ADMIN_USERNAME"]
        assert by_id[aid]["acknowledgement_note"] == "Reviewed demo incident 1"

    counts_after = client.get("/api/admin/security-alerts/counts").json()
    assert counts_after["acknowledged_count"] == len(ack_ids)
    assert counts_after["unacknowledged_count"] == (
        c_data["unacknowledged_count"] - len(ack_ids)
    )
    assert counts_after["total_count"] == c_data["total_count"]

    # Locks, cases, and existing audit rows untouched; ALERT_ACKNOWLEDGED added & hash chain valid
    seeded_db.expire_all()
    paper_after = seeded_db.scalar(select(Paper).where(Paper.public_id == paper_pub))
    assert paper_after is not None and paper_after.leak_status == "LEAK_LOCKED"
    cases_after = list(seeded_db.scalars(select(LeakInvestigationCase)).all())
    assert len(cases_after) == len(cases_before)
    audit_after = list(seeded_db.scalars(select(AuditLog)).all())
    assert len(audit_after) == audit_count_before + len(ack_ids)
    assert sum(1 for row in audit_after if row.event_type == "ALERT_ACKNOWLEDGED") == len(
        ack_ids
    )
    assert audit.verify_audit_chain(seeded_db).valid is True


def test_2_rbac_setter_candidate_403_and_idor_blocked(
    client: TestClient, seeded_db, issued_shares, test_env
):
    _, rep1_pub, _ = _make_paper_with_session_and_alerts(client, seeded_db, test_env)
    alerts = client.get("/api/admin/security-alerts").json()
    sample_id = alerts[0]["alert_id"]

    # Anonymous -> 401
    client.post("/api/auth/logout")
    assert client.post(
        "/api/admin/security-alerts/acknowledge",
        json={"alert_ids": [sample_id]},
    ).status_code == 401
    assert client.post(
        "/api/admin/leak-reports/bulk-false-alarm",
        json={"report_public_ids": [rep1_pub], "reason": "No auth attempt"},
    ).status_code == 401

    # Setter -> 403
    login_client(
        client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"]
    )
    assert (
        client.post(
            "/api/admin/security-alerts/acknowledge",
            json={"alert_ids": [sample_id]},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/admin/security-alerts/{sample_id}/acknowledge",
            json={"note": "setter attempt"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/admin/leak-reports/bulk-false-alarm",
            json={"report_public_ids": [rep1_pub], "reason": "Setter unlock attempt"},
        ).status_code
        == 403
    )

    # Candidate -> 403
    centre, assignment, _batch, _paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client,
            seeded_db,
            issued_shares,
            test_env,
            seed=851,
        )
    )
    cand_client = TestClient(client.app)
    cand_login = _candidate_login(
        cand_client,
        assignment["public_id"],
        centre["centre_code"],
        "CAND-01",
        "Pin1234!",
        fp="fp-clean-rbac",
    )
    assert cand_login.status_code == 200, cand_login.text
    assert (
        cand_client.post(
            "/api/admin/security-alerts/acknowledge",
            json={"alert_ids": [sample_id]},
        ).status_code
        == 403
    )
    assert (
        cand_client.post(
            f"/api/admin/security-alerts/{sample_id}/acknowledge",
            json={"note": "cand attempt"},
        ).status_code
        == 403
    )
    assert (
        cand_client.post(
            "/api/admin/leak-reports/bulk-false-alarm",
            json={"report_public_ids": [rep1_pub], "reason": "Candidate unlock attempt"},
        ).status_code
        == 403
    )

    # Admin IDOR / invalid alert hash -> 404
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    bad_ack = client.post(
        "/api/admin/security-alerts/nonexistent-hash-000/acknowledge",
        json={"note": "invalid target"},
    )
    assert bad_ack.status_code == 404


def test_3_bulk_false_alarm_stepup_per_lock_isolation_history_and_audit(
    client: TestClient, seeded_db, test_env
):
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    secret_b32, _ = _enroll_admin_totp(client)

    # Create two separate papers & 2 active locks
    paper_pub1, rep1_pub, rep2_pub = _make_paper_with_session_and_alerts(
        client, seeded_db, test_env
    )
    gen2 = client.post(
        "/api/admin/papers/generate",
        json={"questions_per_paper": 4, "random_seed": 772},
    )
    assert gen2.status_code == 201
    paper_pub2 = gen2.json()["public_id"]
    first_q2 = seeded_db.scalar(
        select(PaperQuestion)
        .join(Paper, Paper.id == PaperQuestion.paper_id)
        .where(Paper.public_id == paper_pub2)
        .order_by(PaperQuestion.position.asc())
        .limit(1)
    )
    q2_pub = seeded_db.get(Question, first_q2.question_id).public_id
    r3 = client.post(
        "/api/leak-reports",
        json={
            "question_public_id": q2_pub,
            "paper_public_id": paper_pub2,
            "source": "ADMIN_MANUAL",
            "client_request_id": "req-clean-3",
            "reason": "Test lock on second paper",
        },
    )
    assert r3.status_code in (200, 201)
    rep3_pub = r3.json()["public_id"]

    # Missing step-up token -> 403
    no_tok = client.post(
        "/api/admin/leak-reports/bulk-false-alarm",
        json={"report_public_ids": [rep1_pub, rep3_pub], "reason": "Test false alarms"},
    )
    assert no_tok.status_code == 403

    # Issue BULK_FALSE_ALARM token
    step_tok = client.post(
        "/api/admin/stepup/issue",
        json={
            "password": test_env["SEED_ADMIN_PASSWORD"],
            "totp_code": compute_totp_code(secret_b32),
            "scope_type": "BULK_FALSE_ALARM",
        },
    )
    assert step_tok.status_code == 200, step_tok.text
    edit_tok = step_tok.json()["edit_token"]

    # Missing written reason (<5 chars) -> 422
    short_reason = client.post(
        "/api/admin/leak-reports/bulk-false-alarm",
        headers={"X-Admin-Edit-Token": edit_tok},
        json={"report_public_ids": [rep1_pub], "reason": "no"},
    )
    assert short_reason.status_code == 422

    # Run bulk false-alarm with 2 valid locks AND 1 nonexistent lock -> partial failure doesn't block valid ones!
    bulk = client.post(
        "/api/admin/leak-reports/bulk-false-alarm",
        headers={"X-Admin-Edit-Token": edit_tok},
        json={
            "report_public_ids": [rep1_pub, "nonexistent-report-999", rep2_pub, rep3_pub],
            "reason": "Confirmed test share triggers during demo setup",
        },
    )
    assert bulk.status_code == 200, bulk.text
    bdata = bulk.json()
    assert bdata["total_requested"] == 4
    assert bdata["succeeded_count"] == 3
    assert bdata["failed_count"] == 1
    by_rep = {item["report_public_id"]: item for item in bdata["results"]}
    assert by_rep[rep1_pub]["ok"] is True
    assert by_rep[rep2_pub]["ok"] is True
    assert by_rep[rep3_pub]["ok"] is True
    assert by_rep["nonexistent-report-999"]["ok"] is False
    assert "not found" in (by_rep["nonexistent-report-999"]["error"] or "").lower()

    # Active lock list is now empty; History endpoint shows all 3 resolved locks
    active_after = client.get("/api/admin/leak-reports?status=ACTIVE_LOCK").json()
    assert active_after == []
    history = client.get("/api/admin/leak-reports?resolved_only=true").json()
    hist_pubs = {h["public_id"] for h in history}
    assert {rep1_pub, rep2_pub, rep3_pub}.issubset(hist_pubs)
    assert all(h["status"] != "ACTIVE_LOCK" for h in history)

    # Each resolved lock got its own LEAK_UNLOCK_FALSE_ALARM audit event, and chain verifies
    seeded_db.expire_all()
    unlock_audits = list(
        seeded_db.scalars(
            select(AuditLog).where(AuditLog.event_type == "LEAK_UNLOCK_FALSE_ALARM")
        ).all()
    )
    audited_targets = {a.target_ref for a in unlock_audits}
    assert {rep1_pub, rep2_pub, rep3_pub}.issubset(audited_targets)
    assert audit.verify_audit_chain(seeded_db).valid is True


def test_4_reset_demo_script_guards_backup_preservation_and_not_over_http(
    tmp_path: Path, test_env
):
    # Not exposed over HTTP API
    app = create_app()
    route_paths = [getattr(r, "path", "") for r in app.routes]
    assert not any("reset_demo" in p or "reset-demo" in p for p in route_paths)

    assert RESET_SCRIPT.is_file()

    # Build a synthetic target SQLite DB and custodian shares sentinel
    target_db = tmp_path / "demo_target.db"
    target_db.write_bytes(b"placeholder-sqlite-before-reset")
    backup_dir = tmp_path / "outside_backups"
    env_base = {
        **os.environ,
        **test_env,
        "DATABASE_URL": f"sqlite:///{target_db.as_posix()}",
    }
    env_base.pop("APP_ENV", None)

    # 1. Refuses without APP_ENV=development
    res_no_env = subprocess.run(
        [sys.executable, str(RESET_SCRIPT), "--i-understand", "--backup-dir", str(backup_dir)],
        env=env_base,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_no_env.returncode != 0
    assert "REFUSED" in res_no_env.stderr
    assert target_db.read_bytes() == b"placeholder-sqlite-before-reset"
    assert not backup_dir.exists()

    # 2. Refuses without --i-understand even when APP_ENV=development
    res_no_flag = subprocess.run(
        [sys.executable, str(RESET_SCRIPT), "--backup-dir", str(backup_dir)],
        env={**env_base, "APP_ENV": "development"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_no_flag.returncode != 0
    assert "REFUSED" in res_no_flag.stderr
    assert target_db.read_bytes() == b"placeholder-sqlite-before-reset"
    assert not backup_dir.exists()

    # 3. Real sqlite DB with dirty data -> succeeds with BOTH guards, backs up outside repo, seeds cleanly
    real_db = tmp_path / "real_reset_test.db"
    real_env = {**env_base, "APP_ENV": "development", "DATABASE_URL": f"sqlite:///{real_db.as_posix()}"}
    import sqlite3

    # Bootstrap real_db once via reset script, then inject dirty test row before running reset
    init_backup_dir = tmp_path / "init_backups"
    res_init = subprocess.run(
        [sys.executable, str(RESET_SCRIPT), "--i-understand", "--backup-dir", str(init_backup_dir)],
        env=real_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_init.returncode == 0, res_init.stderr + res_init.stdout

    con = sqlite3.connect(str(real_db))
    con.execute(
        "INSERT INTO topics (name, normalized_name, is_active, created_at) VALUES ('TempLeakTopic', 'templeaktopic', 1, '2026-12-10 00:00:00')"
    )
    con.commit()
    con.close()

    shares_file = REPO_ROOT / ".custodian_shares.json"
    shares_mtime_before = shares_file.stat().st_mtime_ns if shares_file.exists() else None
    env_file = REPO_ROOT / ".env"
    env_mtime_before = env_file.stat().st_mtime_ns if env_file.exists() else None

    res_ok = subprocess.run(
        [sys.executable, str(RESET_SCRIPT), "--i-understand", "--backup-dir", str(backup_dir)],
        env=real_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_ok.returncode == 0, res_ok.stderr + res_ok.stdout
    assert "TOTP enrollment" in res_ok.stdout
    backups = list(backup_dir.glob("real_reset_test.backup.*.db"))
    assert len(backups) == 1

    # Recreated DB has seed users/questions and dropped the temporary dirty topic
    con2 = sqlite3.connect(str(real_db))
    temp_count = con2.execute(
        "SELECT COUNT(*) FROM topics WHERE name = 'TempLeakTopic'"
    ).fetchone()[0]
    user_count = con2.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    con2.close()
    assert temp_count == 0
    assert user_count == 7  # 5 admins + 2 setters

    if shares_mtime_before is not None:
        assert shares_file.stat().st_mtime_ns == shares_mtime_before
    if env_mtime_before is not None:
        assert env_file.stat().st_mtime_ns == env_mtime_before
