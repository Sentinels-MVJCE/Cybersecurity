"""Phase 3D mandatory verification tests covering Section 5 items 1-12."""

from __future__ import annotations

import json
import threading
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text

from app.core.config import get_settings
from app.core.db import reset_db_globals
from app.models import (
    AnswerKeyPackage,
    AnswerKeyReleaseStatus,
    CandidateAnswer,
    CandidateSession,
    CandidateStatus,
    CandidateSubmission,
    CandidateVariant,
    EncryptedAnswerBackup,
    ExamCandidate,
    ExamSession,
    Paper,
    SyncBundleRecord,
)
from app.models.entities import utc_now
from app.security import audit
from app.services import backup_sync_service, cbt_service, release_service
from app.services.release_memory import (
    released_paper_store,
    wipe_all_in_memory_release_state,
)
from app.services.storage_service import get_backup_store, get_sync_store
from tests.conftest import BACKEND_DIR, login_client
from tests.test_phase3c_secure_release import (
    _provision_and_validate_code,
    _setup_open_window_assignment,
    _submit_three_custodian_shares,
)


def _setup_released_exam_with_candidates(
    client,
    seeded_db,
    issued_shares,
    test_env,
    *,
    seed: int = 801,
    roll_passcodes: list[tuple[str, str]] | None = None,
):
    centre, assignment, batch, paper, pkg, dl = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=seed
    )
    a_pub = assignment["public_id"]
    c_pub = centre["public_id"]

    # Provision separate sealed answer key alongside SEP3B package
    ak_resp = client.post(
        "/api/admin/cbt/answer-key/provision",
        json={"assignment_public_id": a_pub},
    )
    assert ak_resp.status_code == 201, ak_resp.text

    # Phase 3C unlock into memory
    _raw_code, rel = _provision_and_validate_code(client, c_pub, a_pub)
    rel_pub = rel["public_id"]
    _submit_three_custodian_shares(client, test_env, issued_shares, rel_pub, a_pub, c_pub)
    unlock = client.post(f"/api/admin/releases/{rel_pub}/unlock", json={})
    assert unlock.status_code == 200 and unlock.json()["status"] == "DECRYPTED"

    # Provision candidates
    roster_items = [
        {"roll_number": r, "full_name": f"Candidate {r}", "passcode": p}
        for r, p in (roll_passcodes or [("CAND-01", "Pin1234!"), ("CAND-02", "Pin5678!")])
    ]
    r_resp = client.post(
        "/api/admin/cbt/roster",
        json={
            "assignment_public_id": a_pub,
            "centre_public_id": c_pub,
            "candidates": roster_items,
        },
    )
    assert r_resp.status_code == 201, r_resp.text
    return centre, assignment, batch, paper, pkg, rel_pub, r_resp.json()


def _candidate_login(client, assignment_pub: str, centre_code: str, roll: str, passcode: str, fp: str = "pc-1"):
    return client.post(
        "/api/cbt/login",
        json={
            "assignment_public_id": assignment_pub,
            "centre_code": centre_code,
            "roll_number": roll,
            "passcode": passcode,
        },
        headers={"X-Client-Fingerprint": fp},
    )


# --- 1 & 2. Distinct variants, deterministic persistence, and exact option reverse-mapping ---


def test_1_and_2_variants_unique_per_candidate_persistent_and_answer_mapping_exact(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, _batch, paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client,
            seeded_db,
            issued_shares,
            test_env,
            seed=801,
            roll_passcodes=[("CAND-A", "PassA111"), ("CAND-B", "PassB222")],
        )
    )
    a_pub = assignment["public_id"]
    c_code = centre["centre_code"]

    # Candidate A logs in & reads Q0..Q3
    login_a = _candidate_login(client, a_pub, c_code, "CAND-A", "PassA111", fp="pc-a")
    assert login_a.status_code == 200, login_a.text
    q0_a = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-a"}).json()
    q1_a = client.get("/api/cbt/questions/1", headers={"X-Client-Fingerprint": "pc-a"}).json()

    # Record option texts & choose Q0's correct option via shuffled UI slot index
    orig_questions = {
        str(q["question_ref"]): q for q in json.loads(paper.paper_content_json or "[]")
    }
    target_orig = orig_questions[q0_a["question_ref"]]
    expected_correct_letter = target_orig["correct_option"]
    expected_correct_text = target_orig[f"option_{expected_correct_letter.lower()}"]
    chosen_slot = next(
        opt["slot_index"] for opt in q0_a["options"] if opt["text"] == expected_correct_text
    )
    save_a = client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0_a["question_ref"],
            "selected_slot_index": chosen_slot,
            "revision": 1,
            "client_request_id": "req-map-1",
        },
        headers={"X-Client-Fingerprint": "pc-a"},
    )
    assert save_a.status_code == 200, save_a.text

    # Refresh / reconnect Candidate A gets identical variant & saved slot
    login_a2 = _candidate_login(client, a_pub, c_code, "CAND-A", "PassA111", fp="pc-a2")
    assert login_a2.status_code == 200
    q0_a_again = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-a2"}).json()
    assert q0_a_again["question_ref"] == q0_a["question_ref"]
    assert q0_a_again["options"] == q0_a["options"]
    assert q0_a_again["selected_slot_index"] == chosen_slot

    # Verify DB stored the true ORIGINAL option letter ("A".."D")
    db_ans = seeded_db.scalar(
        select(CandidateAnswer).where(CandidateAnswer.question_ref == q0_a["question_ref"])
    )
    assert db_ans is not None
    assert db_ans.selected_original_option == expected_correct_letter

    # Candidate B logs in and gets distinct permutation (question or option order differs)
    _candidate_login(client, a_pub, c_code, "CAND-B", "PassB222", fp="pc-b")
    q0_b = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-b"}).json()
    q1_b = client.get("/api/cbt/questions/1", headers={"X-Client-Fingerprint": "pc-b"}).json()
    assert (
        [q0_a["question_ref"], q1_a["question_ref"]] != [q0_b["question_ref"], q1_b["question_ref"]]
        or q0_a["options"] != q0_b["options"]
    )

    # Admin inspects Candidate A variant mapping -> audited & displays caveat
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    cand_a_db = seeded_db.scalar(select(ExamCandidate).where(ExamCandidate.roll_number == "CAND-A"))
    assert cand_a_db is not None
    vmap = client.get(f"/api/admin/cbt/candidates/{cand_a_db.public_id}/variant-mapping")
    assert vmap.status_code == 200
    assert "not constitute" in vmap.json()["investigative_notice"].lower()


# --- 3 & 4. Candidate auth, lockout, session replacement, IDOR, zero leaks in candidate API ---


def test_3_and_4_candidate_auth_lockout_idor_rbac_and_response_schema_leak_check(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, _batch, paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=802
        )
    )
    a_pub = assignment["public_id"]
    c_code = centre["centre_code"]

    # Candidate 02 logs in on fp-1, then logs in again on fp-2 -> fp-1 session invalidated!
    client.cookies.clear()
    login1 = _candidate_login(client, a_pub, c_code, "CAND-02", "Pin5678!", fp="fp-1")
    assert login1.status_code == 200
    cookie1 = client.cookies.get("candidate_session")
    assert cookie1

    client.cookies.clear()
    login2 = _candidate_login(client, a_pub, c_code, "CAND-02", "Pin5678!", fp="fp-2")
    assert login2.status_code == 200
    cookie2 = client.cookies.get("candidate_session")
    assert cookie2 and cookie2 != cookie1

    # Old cookie1 rejected (401)
    client.cookies.set("candidate_session", cookie1)
    assert client.get("/api/cbt/me", headers={"X-Client-Fingerprint": "fp-1"}).status_code == 401

    # Cookie2 with wrong client fingerprint rejected (401)
    client.cookies.set("candidate_session", cookie2)
    assert client.get("/api/cbt/me", headers={"X-Client-Fingerprint": "fp-attacker"}).status_code == 401

    # Valid session works, cannot reach any admin routes (even if cookie present without admin JWT!)
    me_resp = client.get("/api/cbt/me", headers={"X-Client-Fingerprint": "fp-2"})
    assert me_resp.status_code == 200
    q_resp = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "fp-2"})
    assert q_resp.status_code == 200

    # Cross-candidate IDOR / mismatched question_ref rejected
    r_bad_qref = client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": "non-existent-other-candidate-ref",
            "selected_slot_index": 0,
            "revision": 1,
            "client_request_id": "idor-req-1",
        },
        headers={"X-Client-Fingerprint": "fp-2"},
    )
    assert r_bad_qref.status_code == 422

    # Candidate cannot read admin endpoints (log out admin first so only candidate cookie is present)
    client.post("/api/auth/logout")
    assert client.get(f"/api/admin/cbt/assignments/{a_pub}/candidates").status_code == 401
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    assert client.get(f"/api/admin/cbt/assignments/{a_pub}/candidates").status_code == 403

    # Wrong credentials -> 403, lockout at 4th -> 429
    client.cookies.clear()
    for _ in range(4):
        r = _candidate_login(client, a_pub, c_code, "CAND-01", "WrongPin!", fp="pc-bad")
        assert r.status_code in (403, 429)
    r_locked = _candidate_login(client, a_pub, c_code, "CAND-01", "Pin1234!", fp="pc-bad")
    assert r_locked.status_code == 429

    # Schema assertion: candidate API payloads never contain secrets, seeds, answer keys, or peer candidates
    var_row = seeded_db.scalar(select(CandidateVariant))
    assert var_row is not None
    combined_cand_json = json.dumps([me_resp.json(), q_resp.json()])
    for forbidden in [
        "correct_option",
        "seed_hex",
        var_row.seed_hex,
        "wrapped_dek",
        "CAND-01",
        "Pin5678!",
    ]:
        assert forbidden not in combined_cand_json


# --- 5 & 6. Autosave idempotency, stale revision rejection, final submission & deadline ---


def test_5_and_6_autosave_idempotency_revisions_submission_and_deadline(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, _batch, _paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=803
        )
    )
    a_pub = assignment["public_id"]
    c_code = centre["centre_code"]

    _candidate_login(client, a_pub, c_code, "CAND-01", "Pin1234!", fp="pc1")
    q0 = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc1"}).json()

    # Save revision 1
    r1 = client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0["question_ref"],
            "selected_slot_index": 1,
            "revision": 1,
            "client_request_id": "req-dup-1",
        },
        headers={"X-Client-Fingerprint": "pc1"},
    )
    assert r1.status_code == 200 and r1.json()["idempotent_replay"] is False

    # Replay exact same client_request_id -> idempotent replay True
    r1_dup = client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0["question_ref"],
            "selected_slot_index": 1,
            "revision": 1,
            "client_request_id": "req-dup-1",
        },
        headers={"X-Client-Fingerprint": "pc1"},
    )
    assert r1_dup.status_code == 200 and r1_dup.json()["idempotent_replay"] is True

    # Stale revision <= 1 with a new client_request_id -> rejected 409
    r_stale = client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0["question_ref"],
            "selected_slot_index": 2,
            "revision": 1,
            "client_request_id": "req-stale-1",
        },
        headers={"X-Client-Fingerprint": "pc1"},
    )
    assert r_stale.status_code == 409

    # Revision 2 succeeds and triggers interval backup (conftest BACKUP_SAVE_INTERVAL=2!)
    r2 = client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0["question_ref"],
            "selected_slot_index": 3,
            "revision": 2,
            "client_request_id": "req-rev-2",
        },
        headers={"X-Client-Fingerprint": "pc1"},
    )
    assert r2.status_code == 200 and r2.json()["revision"] == 2
    assert seeded_db.scalar(select(EncryptedAnswerBackup)) is not None

    # Final submit irreversible & idempotent
    sub1 = client.post(
        "/api/cbt/submit",
        json={"client_request_id": "sub-req-1"},
        headers={"X-Client-Fingerprint": "pc1"},
    )
    assert sub1.status_code == 200 and sub1.json()["idempotent_replay"] is False

    sub2 = client.post(
        "/api/cbt/submit",
        json={"client_request_id": "sub-req-2"},
        headers={"X-Client-Fingerprint": "pc1"},
    )
    assert sub2.status_code == 200 and sub2.json()["idempotent_replay"] is True
    assert sub2.json()["receipt_code"] == sub1.json()["receipt_code"]

    # Post-submit autosave blocked (409)
    r_after = client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0["question_ref"],
            "selected_slot_index": 0,
            "revision": 3,
            "client_request_id": "req-after-sub",
        },
        headers={"X-Client-Fingerprint": "pc1"},
    )
    assert r_after.status_code == 409

    # Candidate 02 expired deadline blocked (409)
    _candidate_login(client, a_pub, c_code, "CAND-02", "Pin5678!", fp="pc2")
    q0_c2 = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc2"}).json()
    c2_db = seeded_db.scalar(select(ExamCandidate).where(ExamCandidate.roll_number == "CAND-02"))
    assert c2_db is not None
    c2_db.deadline_at = utc_now() - timedelta(minutes=5)
    seeded_db.commit()
    r_exp = client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0_c2["question_ref"],
            "selected_slot_index": 0,
            "revision": 1,
            "client_request_id": "req-expired",
        },
        headers={"X-Client-Fingerprint": "pc2"},
    )
    assert r_exp.status_code == 409


# --- 7 & 8. Server restart recovery + 3C re-release + OFFLINE_CENTRE LAN run ---


def test_7_and_8_server_restart_recovery_and_offline_lan_mode(
    client, seeded_db, issued_shares, test_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_DEPLOYMENT_MODE", "OFFLINE_CENTRE")
    get_settings.cache_clear()

    centre, assignment, _batch, _paper, _pkg, rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=804
        )
    )
    a_pub = assignment["public_id"]
    c_pub = centre["public_id"]
    c_code = centre["centre_code"]

    _candidate_login(client, a_pub, c_code, "CAND-01", "Pin1234!", fp="pc-lan")
    q0 = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-lan"}).json()
    client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0["question_ref"],
            "selected_slot_index": 2,
            "revision": 1,
            "client_request_id": "lan-req-1",
        },
        headers={"X-Client-Fingerprint": "pc-lan"},
    )

    # Simulate abrupt centre-server crash/restart -> wipe all in-memory handles/shares + recovery
    wipe_all_in_memory_release_state()
    assert release_service.recover_interrupted_releases(seeded_db) == 1

    # Candidate question fetch temporarily fails cleanly until admins execute fresh 3C re-release
    assert client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-lan"}).status_code == 409

    # Admins re-arm and re-release via Phase 3C in OFFLINE_CENTRE mode
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    assert client.post(
        f"/api/admin/releases/{rel_pub}/rearm",
        json={"reason": "Centre host rebooted during offline exam"},
    ).status_code == 200
    _raw_new, rel_new = _provision_and_validate_code(client, c_pub, a_pub)
    _submit_three_custodian_shares(client, test_env, issued_shares, rel_new["public_id"], a_pub, c_pub)
    assert client.post(f"/api/admin/releases/{rel_new['public_id']}/unlock", json={}).status_code == 200

    # Candidate reconnects seamlessly: same variant & saved answer preserved!
    _candidate_login(client, a_pub, c_code, "CAND-01", "Pin1234!", fp="pc-lan")
    q0_after = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-lan"}).json()
    assert q0_after["question_ref"] == q0["question_ref"]
    assert q0_after["options"] == q0["options"]
    assert q0_after["selected_slot_index"] == 2

    sub = client.post(
        "/api/cbt/submit",
        json={"client_request_id": "lan-sub-1"},
        headers={"X-Client-Fingerprint": "pc-lan"},
    )
    assert sub.status_code == 200 and sub.json()["total_answered"] == 1


# --- 9, 10, 11. Answer-key separation, Post-exam sync export/tamper/import replay, Secret-leak scan ---


def test_9_10_11_answer_key_post_exam_unlock_sync_tamper_idempotency_and_secret_scan(
    client, seeded_db, issued_shares, test_env, caplog
) -> None:
    centre, assignment, _batch, paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=805
        )
    )
    a_pub = assignment["public_id"]
    c_code = centre["centre_code"]

    # Candidate completes exam selecting Q0's correct option
    _candidate_login(client, a_pub, c_code, "CAND-01", "Pin1234!", fp="pc-s")
    q0 = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-s"}).json()
    orig_questions = {
        str(q["question_ref"]): q for q in json.loads(paper.paper_content_json or "[]")
    }
    corr_letter = orig_questions[q0["question_ref"]]["correct_option"]
    corr_text = orig_questions[q0["question_ref"]][f"option_{corr_letter.lower()}"]
    slot_idx = next(o["slot_index"] for o in q0["options"] if o["text"] == corr_text)

    client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0["question_ref"],
            "selected_slot_index": slot_idx,
            "revision": 1,
            "client_request_id": "ak-save-1",
        },
        headers={"X-Client-Fingerprint": "pc-s"},
    )
    client.post("/api/cbt/submit", json={"client_request_id": "ak-sub-1"}, headers={"X-Client-Fingerprint": "pc-s"})

    # Check #9: Before exam window ends, custodian share for Answer Key is REJECTED!
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    r_pre = client.post(
        f"/api/admin/cbt/answer-key/{a_pub}/shares",
        json={"share": issued_shares["admin"]},
    )
    assert r_pre.status_code == 409

    # Advance session past end_utc -> fresh 3-of-5 custodian approvals succeed & score = 1/4!
    sess_db = seeded_db.scalar(select(ExamSession).where(ExamSession.public_id == assignment["exam_session"]["public_id"]))
    assert sess_db is not None
    sess_db.end_utc = utc_now() - timedelta(minutes=2)
    seeded_db.commit()

    for uname, pw in [
        (test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"]),
        (test_env["SEED_ADMIN2_USERNAME"], test_env["SEED_ADMIN2_PASSWORD"]),
        (test_env["SEED_ADMIN3_USERNAME"], test_env["SEED_ADMIN3_PASSWORD"]),
    ]:
        login_client(client, uname, pw)
        rs = client.post(
            f"/api/admin/cbt/answer-key/{a_pub}/shares",
            json={"share": issued_shares[uname]},
        )
        assert rs.status_code == 200, rs.text

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    ak_unlock = client.post(f"/api/admin/cbt/answer-key/{a_pub}/unlock")
    assert ak_unlock.status_code == 200, ak_unlock.text
    ak_data = ak_unlock.json()
    assert ak_data["status"] == "DECRYPTED"
    c1_score = next(s for s in ak_data["scores"] if s["roll_number"] == "CAND-01")
    assert c1_score["correct_count"] == 1

    # Check #10: Sync Export -> Import -> Idempotent Replay -> Tamper Rejected
    exp_resp = client.post(
        "/api/admin/cbt/sync/export",
        json={"assignment_public_id": a_pub},
    )
    assert exp_resp.status_code == 201, exp_resp.text
    sync_path = exp_resp.json()["storage_path"]

    imp1 = client.post(
        "/api/admin/cbt/sync/import",
        json={"assignment_public_id": a_pub, "storage_path": sync_path},
    )
    assert imp1.status_code == 200 and imp1.json()["replayed_existing"] is False

    # Replay same bundle -> idempotent True, no duplicates
    imp2 = client.post(
        "/api/admin/cbt/sync/import",
        json={"assignment_public_id": a_pub, "storage_path": sync_path},
    )
    assert imp2.status_code == 200 and imp2.json()["replayed_existing"] is True

    # Tamper ciphertext inside exported sync bundle -> rejected & audited
    settings = get_settings()
    sync_file = get_sync_store(settings).resolve_safe(sync_path)
    doc = json.loads(sync_file.read_text(encoding="utf-8"))
    doc["ciphertext_b64"] = "AAAA" + doc["ciphertext_b64"][4:]
    sync_file.write_text(json.dumps(doc), encoding="utf-8")
    imp_tamper = client.post(
        "/api/admin/cbt/sync/import",
        json={"assignment_public_id": a_pub, "storage_path": sync_path},
    )
    assert imp_tamper.status_code == 409

    # Check #11: Secret-leak scan across backups, sync bundles, logs, DB & API responses
    logs_text = "\n".join(r.getMessage() for r in caplog.records)
    audit_text = json.dumps(client.get("/api/admin/audit-logs?page=1&page_size=100").json())
    raw_token = client.cookies.get("candidate_session") or "Pin1234!"
    first_q_text = next(iter(orig_questions.values()))["text"]

    secrets_to_scan = [
        "Pin1234!",
        "Pin5678!",
        issued_shares["admin"],
        issued_shares["admin2"],
        issued_shares["admin3"],
        test_env["PACKAGE_SIGNING_PRIVATE_KEY_B64"],
        "BEGIN PRIVATE KEY",
        raw_token,
    ]
    for marker in secrets_to_scan:
        assert marker not in logs_text
        assert marker not in audit_text

    # Encrypted backups and sync files on disk must NOT contain plaintext question text or passcodes
    backup_files = list(Path(test_env["BACKUP_STORAGE_DIR"]).rglob("*.json"))
    assert backup_files
    for bf in backup_files:
        raw_bf = bf.read_text(encoding="utf-8")
        assert first_q_text not in raw_bf
        assert "Pin1234!" not in raw_bf
        assert "CAND-01" not in raw_bf

    raw_sync = sync_file.read_text(encoding="utf-8")
    assert first_q_text not in raw_sync
    assert "Pin1234!" not in raw_sync
    assert "CAND-01" not in raw_sync

    # Confirm DB candidate & session rows store no raw passcode or session token
    cand_row = seeded_db.scalar(select(ExamCandidate).where(ExamCandidate.roll_number == "CAND-01"))
    assert cand_row is not None and cand_row.credential_hash != "Pin1234!"
    assert "Pin1234!" not in cand_row.credential_hash

    assert audit.verify_audit_chain(seeded_db).valid


# --- 12. Fresh DB migration & upgrade from Phase 3C database ---


def test_12_fresh_migration_and_phase3c_upgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SKIP_DOTENV", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-only-jwt-secret-key-at-least-32-bytes")

    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))

    fresh_db = tmp_path / "fresh_3d.db"
    fresh_url = f"sqlite:///{fresh_db.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", fresh_url)
    get_settings.cache_clear()
    reset_db_globals()
    alembic_cfg.set_main_option("sqlalchemy.url", fresh_url)
    command.upgrade(alembic_cfg, "head")
    command.downgrade(alembic_cfg, "0006_phase3c_centre_release")
    command.upgrade(alembic_cfg, "head")

    # Upgrade from Phase 3C DB preserves existing 3C signing key rows & creates 3D tables
    p3c_db = tmp_path / "p3c_copy.db"
    p3c_url = f"sqlite:///{p3c_db.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", p3c_url)
    get_settings.cache_clear()
    reset_db_globals()
    alembic_cfg.set_main_option("sqlalchemy.url", p3c_url)
    command.upgrade(alembic_cfg, "0006_phase3c_centre_release")

    eng = create_engine(p3c_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO signing_keys (key_id, algorithm, public_key_b64, public_key_sha256, is_active, created_at) "
                "VALUES ('k-p3c', 'Ed25519', 'pub3c', 'sha3c', 1, '2026-12-10 10:00:00')"
            )
        )
    eng.dispose()

    command.upgrade(alembic_cfg, "head")
    eng2 = create_engine(p3c_url)
    with eng2.connect() as conn:
        rows = conn.execute(text("SELECT key_id FROM signing_keys WHERE key_id = 'k-p3c'")).fetchall()
        assert len(rows) == 1
        tables = {
            r[0]
            for r in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'")).fetchall()
        }
        assert {
            "exam_candidates",
            "candidate_sessions",
            "candidate_variants",
            "candidate_answers",
            "candidate_submissions",
            "encrypted_answer_backups",
            "answer_key_packages",
            "sync_bundles",
        }.issubset(tables)
    eng2.dispose()
    reset_db_globals()
    get_settings.cache_clear()
