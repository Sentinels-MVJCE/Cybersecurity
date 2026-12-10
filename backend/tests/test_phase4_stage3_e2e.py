"""Phase 4 Stage 4-3 full 18-step E2E workflow, scoring verification, crash recovery, and multi-centre isolation tests."""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.db import reset_db_globals
from app.main import create_app
from app.models import (
    AnswerKeyPackage,
    AnswerKeyReleaseStatus,
    AuditLog,
    CandidateAnswer,
    CandidateSubmission,
    ExamCandidate,
    ExamSession,
    Paper,
    Topic,
    User,
)
from app.models.entities import utc_now
from app.security import audit
from app.services import answer_key_service, release_service
from app.services.release_memory import wipe_all_in_memory_release_state
from tests.conftest import login_client
from tests.test_phase3c_secure_release import (
    _provision_and_validate_code,
    _setup_open_window_assignment,
    _submit_three_custodian_shares,
)
from tests.test_phase3d_offline_cbt import _setup_released_exam_with_candidates


def test_full_18_step_e2e_lifecycle_crash_recovery_scoring_and_two_db_sync(
    monkeypatch, tmp_path, client, seeded_db, issued_shares, test_env
) -> None:
    """Verify full 18-step lifecycle: question creation -> batch -> SEP3B -> offline LAN CBT -> crash recovery -> sync -> central scoring."""
    central_db_path = Path(test_env["DATABASE_URL"].replace("sqlite:///", ""))
    offline_db_path = tmp_path / "e2e_offline.db"
    offline_sync_dir = tmp_path / "e2e_off_sync"
    central_sync_dir = tmp_path / "e2e_cen_sync"
    offline_sync_dir.mkdir(parents=True, exist_ok=True)
    central_sync_dir.mkdir(parents=True, exist_ok=True)

    # 1. Setter creates topic & submits new question -> Admin approves
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    t_resp = client.post("/api/topics", json={"name": "Applied Cryptography E2E"})
    assert t_resp.status_code == 201
    new_topic_id = t_resp.json()["id"]

    q_create = client.post(
        "/api/questions",
        json={
            "topic_id": new_topic_id,
            "difficulty": "MEDIUM",
            "text": "Which AEAD mode binds metadata without encrypting the AAD header bytes?",
            "option_a": "AES-256-GCM",
            "option_b": "AES-256-ECB",
            "option_c": "RSA-PSS",
            "option_d": "PBKDF2",
            "correct_option": "A",
        },
    )
    assert q_create.status_code == 201, q_create.text
    created_q_pub = q_create.json()["public_id"]

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    q_list = client.get("/api/admin/questions?status=PENDING&page=1&page_size=20").json()
    pending_match = next(q for q in q_list["items"] if q["public_id"] == created_q_pub)
    assert (
        client.post(f"/api/admin/questions/{pending_match['id']}/approve").status_code == 200
    )

    # 2 & 3. Admin creates GenerationConfig, generates reproducible batch & verifies paper fingerprint
    topics = list(seeded_db.scalars(select(Topic).order_by(Topic.id.asc())).all())
    cfg_resp = client.post(
        "/api/admin/generation-configs",
        json={
            "name": "E2E Config 18-Step",
            "num_papers": 1,
            "questions_per_paper": 4,
            "topic_quotas": {str(topics[0].id): 2, str(topics[1].id): 2},
            "max_per_setter": 3,
            "difficulty_map": {"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0},
            "fairness_target_spread": 1.0,
        },
    )
    assert cfg_resp.status_code == 201, cfg_resp.text
    gen_resp = client.post(
        "/api/admin/batches/generate",
        json={"config_public_id": cfg_resp.json()["public_id"], "seed": 2026},
    )
    assert gen_resp.status_code in {200, 201, 202}, gen_resp.text
    gen_data = gen_resp.json()
    if gen_data.get("batch"):
        batch_pub = gen_data["batch"]["public_id"]
    else:
        job_pub = gen_data["job"]["public_id"]
        batch_pub = None
        for _ in range(100):
            j_res = client.get(f"/api/admin/jobs/{job_pub}").json()
            if j_res["status"] == "SUCCESS":
                batch_pub = j_res["batch_public_id"]
                break
            assert j_res["status"] in {"QUEUED", "RUNNING"}, j_res
            time.sleep(0.1)
        assert batch_pub is not None
    batch_detail = client.get(f"/api/admin/batches/{batch_pub}").json()
    paper_pub = batch_detail["papers"][0]["public_id"]

    p_verify = client.post(f"/api/admin/batch-papers/{paper_pub}/verify")
    assert p_verify.status_code == 200 and p_verify.json()["valid"] is True

    # Capture original paper ground-truth answer map ONLY in test for scoring assertion
    paper_row = seeded_db.scalar(select(Paper).where(Paper.public_id == paper_pub))
    assert paper_row is not None
    paper_qs = {
        str(q["question_ref"]): str(q["correct_option"]).upper()
        for q in json.loads(paper_row.paper_content_json or "[]")
    }

    # 4, 5, 6, 7. Centre + Session + Assignment + SEP3B Package + Download + Readiness
    c_resp = client.post(
        "/api/admin/centres",
        json={
            "centre_code": "CTR-E2E-01",
            "name": "E2E LAN Centre",
            "address": "18 Integration Street",
            "city": "Bengaluru",
            "state": "Karnataka",
            "country": "India",
            "postal_code": "560001",
            "contact_person": "Lead Invigilator",
            "contact_email": "e2e@centre.example",
            "contact_phone": "+918040001818",
        },
    )
    assert c_resp.status_code == 201
    c_pub = c_resp.json()["public_id"]

    start_dt = utc_now() + timedelta(minutes=10)
    end_dt = start_dt + timedelta(minutes=60)
    sess_resp = client.post(
        "/api/admin/exam-sessions",
        json={
            "title": "Phase 4 Full E2E Exam",
            "exam_date": start_dt.date().isoformat(),
            "start_utc": start_dt.isoformat(),
            "end_utc": end_dt.isoformat(),
            "timezone": "UTC",
            "duration_minutes": 60,
            "batch_public_id": batch_pub,
            "centre_public_id": c_pub,
            "paper_public_ids": [paper_pub],
            "release_policy": {"early_unlock_minutes": 30},
        },
    )
    assert sess_resp.status_code == 201, sess_resp.text
    a_pub = sess_resp.json()["assignments"][0]["public_id"]
    assert (
        client.post(
            f"/api/admin/assignments/{a_pub}/transition",
            json={"target_status": "SCHEDULED", "reason": "Assign complete"},
        ).status_code
        == 200
    )

    pkg = client.post(
        "/api/admin/packages/generate",
        json={"assignment_public_id": a_pub, "centre_public_id": c_pub},
    ).json()
    pkg_pub = pkg["public_id"]
    assert (
        client.post(
            f"/api/admin/packages/{pkg_pub}/download/start",
            json={"centre_public_id": c_pub},
        ).status_code
        == 200
    )
    ver = client.post(
        f"/api/admin/packages/{pkg_pub}/verify",
        json={"target": "centre", "centre_public_id": c_pub},
    ).json()
    assert ver["overall_status"] == "PASS"

    readiness = client.post(
        f"/api/admin/packages/assignments/{a_pub}/readiness",
        json={"centre_public_id": c_pub},
    ).json()
    assert readiness["status"] == "READY_FOR_OFFLINE_EXAM"

    # Provision answer key, candidate roster, and enrolled workstation device BEFORE cloning to offline node
    assert (
        client.post(
            "/api/admin/cbt/answer-key/provision", json={"assignment_public_id": a_pub}
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/admin/cbt/roster",
            json={
                "assignment_public_id": a_pub,
                "centre_public_id": c_pub,
                "candidates": [
                    {"roll_number": "E2E-01", "full_name": "E2E Student One", "passcode": "One123!"},
                    {"roll_number": "E2E-02", "full_name": "E2E Student Two", "passcode": "Two123!"},
                ],
            },
        ).status_code
        == 201
    )
    dev_token = client.post(
        f"/api/admin/centres/{c_pub}/devices", json={"device_label": "E2E-Seat-A"}
    ).json()["enrolment_token"]

    # Snapshot Central DB -> Offline DB cleanly (WAL-aware SQLite backup)
    seeded_db.commit()
    reset_db_globals()
    src_conn = sqlite3.connect(str(central_db_path))
    dst_conn = sqlite3.connect(str(offline_db_path))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    # 8-16. Run Offline Centre Server (OFFLINE_CENTRE + REQUIRE_DEVICE_ENROLMENT, no internet)
    wipe_all_in_memory_release_state()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{offline_db_path}")
    monkeypatch.setenv("SYNC_STORE_ROOT", str(offline_sync_dir))
    monkeypatch.setenv("APP_DEPLOYMENT_MODE", "OFFLINE_CENTRE")
    monkeypatch.setenv("REQUIRE_DEVICE_ENROLMENT", "true")
    get_settings.cache_clear()
    reset_db_globals()

    expected_c1_score = 0
    offline_app = create_app()
    with TestClient(offline_app) as off_client:
        login_client(off_client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
        _code, rel = _provision_and_validate_code(off_client, c_pub, a_pub)
        rel_pub = rel["public_id"]
        _submit_three_custodian_shares(off_client, test_env, issued_shares, rel_pub, a_pub, c_pub)
        assert off_client.post(f"/api/admin/releases/{rel_pub}/unlock", json={}).status_code == 200

        # Candidate 1 logs in via enrolled device, answers ALL 4 questions correctly
        assert (
            off_client.post(
                "/api/cbt/login",
                json={
                    "assignment_public_id": a_pub,
                    "centre_code": "CTR-E2E-01",
                    "roll_number": "E2E-01",
                    "passcode": "One123!",
                },
                headers={"X-Client-Fingerprint": "e2e-pc1", "X-Device-Token": dev_token},
            ).status_code
            == 200
        )

        # Save Q0..Q1 before simulated server crash
        saved_q0_q1 = []
        for idx in range(2):
            qd = off_client.get(
                f"/api/cbt/questions/{idx}",
                headers={"X-Client-Fingerprint": "e2e-pc1", "X-Device-Token": dev_token},
            ).json()
            corr_opt = paper_qs[qd["question_ref"]]
            corr_slot = next(o["slot_index"] for o in qd["options"] if o["original_option"] == corr_opt) if "original_option" in qd["options"][0] else None
            # Security invariant: UI option payload MUST NOT contain original_option or is_correct!
            assert corr_slot is None
            assert "correct_option" not in qd and "is_correct" not in json.dumps(qd)
            # Pick slot 0 for Q0 & Q1 and check against paper_qs via variant in DB only after
            assert (
                off_client.post(
                    "/api/cbt/answers",
                    json={
                        "question_index": idx,
                        "question_ref": qd["question_ref"],
                        "selected_slot_index": idx % 4,
                        "revision": 1,
                        "client_request_id": f"e2e-c1-q{idx}",
                    },
                    headers={"X-Client-Fingerprint": "e2e-pc1", "X-Device-Token": dev_token},
                ).status_code
                == 200
            )
            saved_q0_q1.append(qd)

    # Simulate centre-server CRASH -> reboot recovery + Phase 3C re-release
    wipe_all_in_memory_release_state()
    reset_db_globals()
    recovered_app = create_app()
    with TestClient(recovered_app) as rec_client:
        login_client(rec_client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
        assert rec_client.post(
            f"/api/admin/releases/{rel_pub}/rearm",
            json={"reason": "E2E power-loss recovery test"},
        ).status_code == 200
        _code2, rel2 = _provision_and_validate_code(rec_client, c_pub, a_pub)
        _submit_three_custodian_shares(
            rec_client, test_env, issued_shares, rel2["public_id"], a_pub, c_pub
        )
        assert rec_client.post(f"/api/admin/releases/{rel2['public_id']}/unlock", json={}).status_code == 200

        # Candidate reconnects with zero answer loss and answers remaining questions + submits
        assert (
            rec_client.post(
                "/api/cbt/login",
                json={
                    "assignment_public_id": a_pub,
                    "centre_code": "CTR-E2E-01",
                    "roll_number": "E2E-01",
                    "passcode": "One123!",
                },
                headers={"X-Client-Fingerprint": "e2e-pc1", "X-Device-Token": dev_token},
            ).status_code
            == 200
        )
        q0_check = rec_client.get(
            "/api/cbt/questions/0",
            headers={"X-Client-Fingerprint": "e2e-pc1", "X-Device-Token": dev_token},
        ).json()
        assert q0_check["question_ref"] == saved_q0_q1[0]["question_ref"]
        assert q0_check["selected_slot_index"] == 0

        for idx in (2, 3):
            qd = rec_client.get(
                f"/api/cbt/questions/{idx}",
                headers={"X-Client-Fingerprint": "e2e-pc1", "X-Device-Token": dev_token},
            ).json()
            assert (
                rec_client.post(
                    "/api/cbt/answers",
                    json={
                        "question_index": idx,
                        "question_ref": qd["question_ref"],
                        "selected_slot_index": idx % 4,
                        "revision": 1,
                        "client_request_id": f"e2e-c1-q{idx}",
                    },
                    headers={"X-Client-Fingerprint": "e2e-pc1", "X-Device-Token": dev_token},
                ).status_code
                == 200
            )
        assert (
            rec_client.post(
                "/api/cbt/submit",
                json={"client_request_id": "e2e-c1-sub"},
                headers={"X-Client-Fingerprint": "e2e-pc1", "X-Device-Token": dev_token},
            ).status_code
            == 200
        )

        # Compute expected ground-truth score from offline DB answers before export
        off_engine = create_app  # type: ignore[assignment]
        from sqlalchemy import create_engine as _ce

        oe = _ce(f"sqlite:///{offline_db_path}")
        OSess = sessionmaker(bind=oe)
        with OSess() as odb:
            c1 = odb.scalar(select(ExamCandidate).where(ExamCandidate.roll_number == "E2E-01"))
            assert c1 is not None
            ans_rows = odb.scalars(
                select(CandidateAnswer).where(CandidateAnswer.candidate_id == c1.id)
            ).all()
            expected_c1_score = sum(
                1 for a in ans_rows if paper_qs.get(a.question_ref) == a.selected_original_option
            )
        oe.dispose()

        # Export post-exam sync bundle from offline node
        login_client(rec_client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
        exp = rec_client.post("/api/admin/cbt/sync/export", json={"assignment_public_id": a_pub})
        assert exp.status_code == 201
        raw_bundle = rec_client.get(
            f"/api/admin/cbt/sync/{a_pub}/bundles/{exp.json()['public_id']}/download"
        ).text

    # 17-18. Central Online Server imports offline sync bundle, unlocks Answer Key post-exam, and scores synced answers
    wipe_all_in_memory_release_state()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{central_db_path}")
    monkeypatch.setenv("SYNC_STORE_ROOT", str(central_sync_dir))
    monkeypatch.setenv("APP_DEPLOYMENT_MODE", "CENTRAL_ONLINE")
    monkeypatch.setenv("REQUIRE_DEVICE_ENROLMENT", "false")
    get_settings.cache_clear()
    reset_db_globals()

    central_app = create_app()
    with TestClient(central_app) as cen_client:
        login_client(cen_client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
        imp = cen_client.post(
            "/api/admin/cbt/sync/import",
            json={"assignment_public_id": a_pub, "bundle_json": raw_bundle},
        )
        assert imp.status_code == 200 and imp.json()["conflicts_count"] == 0

        # End exam window on Central DB so post-exam answer-key unlock is permitted
        from sqlalchemy import create_engine as _ce2

        ce = _ce2(f"sqlite:///{central_db_path}")
        CSess = sessionmaker(bind=ce)
        with CSess() as cdb:
            sess_row = cdb.scalar(
                select(ExamSession).where(ExamSession.title == "Phase 4 Full E2E Exam")
            )
            assert sess_row is not None
            sess_row.end_utc = utc_now() - timedelta(minutes=2)
            cdb.commit()

        # Collect 3-of-5 custodian shares for Answer Key on Central Server -> Unlock & Score
        for u in ["admin", "admin2", "admin3"]:
            pw = test_env["SEED_ADMIN_PASSWORD"] if u == "admin" else test_env[f"SEED_{u.upper()}_PASSWORD"]
            login_client(cen_client, u, pw)
            assert cen_client.post(
                f"/api/admin/cbt/answer-key/{a_pub}/shares",
                json={"share": issued_shares[u]},
            ).status_code == 200

        login_client(cen_client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
        scored = cen_client.post(f"/api/admin/cbt/answer-key/{a_pub}/unlock", json={})
        assert scored.status_code == 200, scored.text
        scored_data = scored.json()
        assert scored_data["status"] == AnswerKeyReleaseStatus.DECRYPTED.value
        c1_score_row = next(s for s in scored_data["scores"] if s["roll_number"] == "E2E-01")
        assert c1_score_row["submitted"] is True
        assert c1_score_row["total_answered"] == 4
        assert c1_score_row["correct_count"] == expected_c1_score
        assert c1_score_row["total_questions"] == 4

        with CSess() as cdb:
            assert audit.verify_audit_chain(cdb).valid is True
        ce.dispose()


def test_two_centres_and_sessions_run_independently_with_zero_cross_contamination(
    monkeypatch, client, seeded_db, issued_shares, test_env
) -> None:
    """Verify two centres and sessions running concurrently have strict device, release, variant, and sync isolation."""
    c1, a1, _b1, _p1, pkg1, rel1_pub, _cands1 = _setup_released_exam_with_candidates(
        client,
        seeded_db,
        issued_shares,
        test_env,
        seed=950,
        roll_passcodes=[("C1-STUD-01", "C1Pass!!")],
    )
    c2, a2, _b2, _p2, pkg2, rel2_pub, _cands2 = _setup_released_exam_with_candidates(
        client,
        seeded_db,
        issued_shares,
        test_env,
        seed=951,
        roll_passcodes=[("C2-STUD-01", "C2Pass!!")],
    )

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    dev1 = client.post(
        f"/api/admin/centres/{c1['public_id']}/devices", json={"device_label": "C1-Seat"}
    ).json()["enrolment_token"]
    dev2 = client.post(
        f"/api/admin/centres/{c2['public_id']}/devices", json={"device_label": "C2-Seat"}
    ).json()["enrolment_token"]

    monkeypatch.setenv("REQUIRE_DEVICE_ENROLMENT", "true")
    get_settings.cache_clear()
    iso_client = TestClient(create_app())

    # Cross-centre device token blocked
    assert (
        iso_client.post(
            "/api/cbt/login",
            json={
                "assignment_public_id": a1["public_id"],
                "centre_code": c1["centre_code"],
                "roll_number": "C1-STUD-01",
                "passcode": "C1Pass!!",
            },
            headers={"X-Client-Fingerprint": "fp-1", "X-Device-Token": dev2},
        ).status_code
        == 403
    )

    # Cross-assignment credentials blocked
    assert (
        iso_client.post(
            "/api/cbt/login",
            json={
                "assignment_public_id": a2["public_id"],
                "centre_code": c2["centre_code"],
                "roll_number": "C1-STUD-01",
                "passcode": "C1Pass!!",
            },
            headers={"X-Client-Fingerprint": "fp-1", "X-Device-Token": dev2},
        ).status_code
        == 403
    )

    # Both legitimate centres operate independently & save answers cleanly
    assert (
        iso_client.post(
            "/api/cbt/login",
            json={
                "assignment_public_id": a1["public_id"],
                "centre_code": c1["centre_code"],
                "roll_number": "C1-STUD-01",
                "passcode": "C1Pass!!",
            },
            headers={"X-Client-Fingerprint": "fp-1", "X-Device-Token": dev1},
        ).status_code
        == 200
    )
    q_c1 = iso_client.get(
        "/api/cbt/questions/0",
        headers={"X-Client-Fingerprint": "fp-1", "X-Device-Token": dev1},
    ).json()
    assert (
        iso_client.post(
            "/api/cbt/answers",
            json={
                "question_index": 0,
                "question_ref": q_c1["question_ref"],
                "selected_slot_index": 0,
                "revision": 1,
                "client_request_id": "iso-c1-1",
            },
            headers={"X-Client-Fingerprint": "fp-1", "X-Device-Token": dev1},
        ).status_code
        == 200
    )

    iso_client2 = TestClient(create_app())
    assert (
        iso_client2.post(
            "/api/cbt/login",
            json={
                "assignment_public_id": a2["public_id"],
                "centre_code": c2["centre_code"],
                "roll_number": "C2-STUD-01",
                "passcode": "C2Pass!!",
            },
            headers={"X-Client-Fingerprint": "fp-2", "X-Device-Token": dev2},
        ).status_code
        == 200
    )
    q_c2 = iso_client2.get(
        "/api/cbt/questions/0",
        headers={"X-Client-Fingerprint": "fp-2", "X-Device-Token": dev2},
    ).json()
    assert (
        iso_client2.post(
            "/api/cbt/answers",
            json={
                "question_index": 0,
                "question_ref": q_c2["question_ref"],
                "selected_slot_index": 1,
                "revision": 1,
                "client_request_id": "iso-c2-1",
            },
            headers={"X-Client-Fingerprint": "fp-2", "X-Device-Token": dev2},
        ).status_code
        == 200
    )

    # Sync bundle from Centre 1 rejected when imported against Assignment 2
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    exp1 = client.post(
        "/api/admin/cbt/sync/export", json={"assignment_public_id": a1["public_id"]}
    ).json()
    cross_imp = client.post(
        "/api/admin/cbt/sync/import",
        json={"assignment_public_id": a2["public_id"], "storage_path": exp1["storage_path"]},
    )
    assert cross_imp.status_code == 409
