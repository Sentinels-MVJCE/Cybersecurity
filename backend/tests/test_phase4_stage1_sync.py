"""Phase 4 Stage 4-1 verification: two-DB offline-to-central synchronization, validation, audit isolation, and conflict handling."""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
from datetime import timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings, get_signing_settings
from app.core.db import reset_db_globals
from app.main import create_app
from app.models import (
    AuditLog,
    CandidateAnswer,
    CandidateStatus,
    CandidateSubmission,
    CandidateVariant,
    ExamCandidate,
    ImportedAuditLog,
    SyncBundleRecord,
    SyncConflictRecord,
)
from app.models.entities import utc_now
from app.security import audit, auth_code, envelope, signing
from app.services import backup_sync_service
from app.services.package_container import canonical_json_bytes
from app.services.release_memory import wipe_all_in_memory_release_state
from tests.conftest import BACKEND_DIR, login_client
from tests.test_phase3c_secure_release import (
    _provision_and_validate_code,
    _setup_open_window_assignment,
    _submit_three_custodian_shares,
)
from tests.test_phase3d_offline_cbt import (
    _candidate_login,
    _setup_released_exam_with_candidates,
)


def _migrate_sqlite_db(db_path: Path) -> None:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    command.upgrade(cfg, "head")


def _open_session(db_path: Path):
    engine = create_engine(
        f"sqlite:///{db_path}", connect_args={"check_same_thread": False}
    )
    return engine, sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def _tamper_reencrypt_and_resign(
    raw_bundle_bytes: bytes,
    *,
    settings,
    signing_cfg,
    mutate_payload_fn,
    tamper_manifest_fn=None,
) -> bytes:
    """Decrypt payload cleanly, apply a test mutation, and re-encrypt/re-sign to test deep validation checks."""
    doc = json.loads(raw_bundle_bytes.decode("utf-8"))
    manifest_obj = dict(doc["manifest"])
    aad_bytes = canonical_json_bytes(
        {
            "assignment_public_id": manifest_obj["assignment_public_id"],
            "bundle_uuid": manifest_obj["bundle_uuid"],
            "centre_public_id": manifest_obj["centre_public_id"],
            "purpose": "post_exam_sync",
        }
    )
    base_secret = auth_code.resolve_auth_hmac_key(
        configured_key=settings.centre_auth_hmac_key,
        jwt_secret_key=settings.jwt_secret_key,
    )
    pt = envelope.unwrap_blob_with_hkdf_key(
        base_secret=base_secret,
        wrapped_dek_b64=manifest_obj["wrapped_dek_b64"],
        wrap_nonce_b64=manifest_obj["wrap_nonce_b64"],
        payload_nonce_b64=manifest_obj["payload_nonce_b64"],
        ciphertext_b64=doc["ciphertext_b64"],
        aad_bytes=aad_bytes,
        hkdf_info=backup_sync_service.SYNC_HKDF_INFO,
    )
    payload = json.loads(bytes(pt).decode("utf-8"))
    mutate_payload_fn(payload, manifest_obj)

    new_aad_bytes = canonical_json_bytes(
        {
            "assignment_public_id": manifest_obj["assignment_public_id"],
            "bundle_uuid": manifest_obj["bundle_uuid"],
            "centre_public_id": manifest_obj["centre_public_id"],
            "purpose": "post_exam_sync",
        }
    )
    sealed = envelope.seal_blob_with_hkdf_key(
        base_secret=base_secret,
        plaintext_bytes=canonical_json_bytes(payload),
        aad_bytes=new_aad_bytes,
        hkdf_info=backup_sync_service.SYNC_HKDF_INFO,
        recipient_key_ref=manifest_obj["recipient_key_ref"],
    )
    manifest_obj["ciphertext_sha256"] = hashlib.sha256(
        sealed.ciphertext_b64.encode("ascii")
    ).hexdigest()
    manifest_obj["wrapped_dek_b64"] = sealed.wrapped_dek_b64
    manifest_obj["wrap_nonce_b64"] = sealed.wrap_nonce_b64
    manifest_obj["payload_nonce_b64"] = sealed.payload_nonce_b64
    if tamper_manifest_fn is not None:
        tamper_manifest_fn(manifest_obj)

    sig_bytes = signing.sign_manifest_bytes(
        canonical_json_bytes(manifest_obj), private_key_b64=signing_cfg.private_key_b64
    )
    out = {
        "manifest": manifest_obj,
        "signature_b64": base64.b64encode(sig_bytes).decode("ascii"),
        "ciphertext_b64": sealed.ciphertext_b64,
    }
    return canonical_json_bytes(out)


def test_two_separate_databases_offline_to_central_sync_restores_answers_submissions_and_audit(
    monkeypatch, tmp_path, seeded_db, issued_shares, test_env
) -> None:
    """Prove end-to-end export from offline DB and import into genuinely separate central DB."""
    # Start with Central DB (seeded_db path) via test_env
    central_db_path = Path(test_env["DATABASE_URL"].replace("sqlite:///", ""))
    offline_db_path = tmp_path / "offline_centre.db"
    offline_sync_dir = tmp_path / "offline_sync"
    central_sync_dir = tmp_path / "central_sync"
    offline_sync_dir.mkdir(parents=True, exist_ok=True)
    central_sync_dir.mkdir(parents=True, exist_ok=True)

    # Central prepares assignment, SEP3B package, sealed answer key, and roster
    app_central = create_app()
    with TestClient(app_central) as central_client:
        login_client(central_client, "admin", test_env["SEED_ADMIN_PASSWORD"])
        centre, assignment, _batch, _paper, pkg, _dl = _setup_open_window_assignment(
            central_client, seeded_db, test_env, seed=901
        )
        a_pub = assignment["public_id"]
        c_pub = centre["public_id"]
        c_code = centre["centre_code"]

        ak_resp = central_client.post(
            "/api/admin/cbt/answer-key/provision",
            json={"assignment_public_id": a_pub},
        )
        assert ak_resp.status_code == 201, ak_resp.text

        r_resp = central_client.post(
            "/api/admin/cbt/roster",
            json={
                "assignment_public_id": a_pub,
                "centre_public_id": c_pub,
                "candidates": [
                    {"roll_number": "CENT-01", "full_name": "Alice Offline", "passcode": "Pass111!"},
                    {"roll_number": "CENT-02", "full_name": "Bob Offline", "passcode": "Pass222!"},
                ],
            },
        )
        assert r_resp.status_code == 201, r_resp.text

    # Snapshot Central DB atomically (including any WAL pages) to completely separate Offline DB
    seeded_db.commit()
    reset_db_globals()
    src_conn = sqlite3.connect(str(central_db_path))
    dst_conn = sqlite3.connect(str(offline_db_path))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    # Verify Central DB currently has ZERO variants, answers, submissions, or imported audits
    c_engine, CentralSession = _open_session(central_db_path)
    with CentralSession() as cdb:
        assert cdb.scalars(select(CandidateAnswer)).all() == []
        assert cdb.scalars(select(CandidateSubmission)).all() == []
        assert cdb.scalars(select(CandidateVariant)).all() == []
        assert cdb.scalars(select(ImportedAuditLog)).all() == []
        central_pre_audit_count = len(cdb.scalars(select(AuditLog)).all())

    # Switch active app configuration strictly to OFFLINE DB + OFFLINE SYNC STORE
    wipe_all_in_memory_release_state()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{offline_db_path}")
    monkeypatch.setenv("SYNC_STORE_ROOT", str(offline_sync_dir))
    get_settings.cache_clear()
    reset_db_globals()

    app_offline = create_app()
    with TestClient(app_offline) as off_client:
        login_client(off_client, "admin", test_env["SEED_ADMIN_PASSWORD"])
        _raw_code, rel = _provision_and_validate_code(off_client, c_pub, a_pub)
        rel_pub = rel["public_id"]
        _submit_three_custodian_shares(off_client, test_env, issued_shares, rel_pub, a_pub, c_pub)
        unlock = off_client.post(f"/api/admin/releases/{rel_pub}/unlock", json={})
        assert unlock.status_code == 200 and unlock.json()["status"] == "DECRYPTED"

        # Candidate 1 completes Q0, Q1 (revision 1 then 2), and submits
        assert _candidate_login(off_client, a_pub, c_code, "CENT-01", "Pass111!", fp="lan-1").status_code == 200
        q0 = off_client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "lan-1"}).json()
        q1 = off_client.get("/api/cbt/questions/1", headers={"X-Client-Fingerprint": "lan-1"}).json()
        assert off_client.post(
            "/api/cbt/answers",
            json={
                "question_index": 0,
                "question_ref": q0["question_ref"],
                "selected_slot_index": 0,
                "revision": 1,
                "client_request_id": "off-c1-1",
            },
            headers={"X-Client-Fingerprint": "lan-1"},
        ).status_code == 200
        assert off_client.post(
            "/api/cbt/answers",
            json={
                "question_index": 1,
                "question_ref": q1["question_ref"],
                "selected_slot_index": 1,
                "revision": 1,
                "client_request_id": "off-c1-2",
            },
            headers={"X-Client-Fingerprint": "lan-1"},
        ).status_code == 200
        assert off_client.post(
            "/api/cbt/answers",
            json={
                "question_index": 1,
                "question_ref": q1["question_ref"],
                "selected_slot_index": 2,
                "revision": 2,
                "client_request_id": "off-c1-3",
            },
            headers={"X-Client-Fingerprint": "lan-1"},
        ).status_code == 200
        sub_r = off_client.post(
            "/api/cbt/submit",
            json={"client_request_id": "off-c1-sub"},
            headers={"X-Client-Fingerprint": "lan-1"},
        )
        assert sub_r.status_code == 200, sub_r.text

        # Candidate 2 saves Q0 (remains IN_PROGRESS)
        assert _candidate_login(off_client, a_pub, c_code, "CENT-02", "Pass222!", fp="lan-2").status_code == 200
        q0_c2 = off_client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "lan-2"}).json()
        assert off_client.post(
            "/api/cbt/answers",
            json={
                "question_index": 0,
                "question_ref": q0_c2["question_ref"],
                "selected_slot_index": 3,
                "revision": 1,
                "client_request_id": "off-c2-1",
            },
            headers={"X-Client-Fingerprint": "lan-2"},
        ).status_code == 200

        # Export signed encrypted bundle from offline node & download raw JSON
        exp = off_client.post("/api/admin/cbt/sync/export", json={"assignment_public_id": a_pub})
        assert exp.status_code == 201, exp.text
        exp_data = exp.json()
        bundle_uuid = exp_data["bundle_uuid"]
        dl_bundle = off_client.get(
            f"/api/admin/cbt/sync/{a_pub}/bundles/{exp_data['public_id']}/download"
        )
        assert dl_bundle.status_code == 200
        exported_bundle_json = dl_bundle.text

    # Read ground-truth rows directly from OFFLINE DB
    o_engine, OfflineSession = _open_session(offline_db_path)
    with OfflineSession() as odb:
        offline_answers = {
            (a.candidate.roll_number, a.question_ref): (
                a.selected_original_option,
                a.revision,
                a.last_client_request_id,
            )
            for a in odb.scalars(select(CandidateAnswer)).all()
        }
        offline_audit_count = len(odb.scalars(select(AuditLog)).all())
        assert len(offline_answers) == 3

    # Switch back strictly to CENTRAL DB + CENTRAL SYNC STORE (zero local offline files!)
    wipe_all_in_memory_release_state()
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{central_db_path}")
    monkeypatch.setenv("SYNC_STORE_ROOT", str(central_sync_dir))
    get_settings.cache_clear()
    reset_db_globals()

    app_central_2 = create_app()
    with TestClient(app_central_2) as central_client:
        login_client(central_client, "admin", test_env["SEED_ADMIN_PASSWORD"])
        imp = central_client.post(
            "/api/admin/cbt/sync/import",
            json={"assignment_public_id": a_pub, "bundle_json": exported_bundle_json},
        )
        assert imp.status_code == 200, imp.text
        imp_data = imp.json()
        assert imp_data["bundle_uuid"] == bundle_uuid
        assert imp_data["replayed_existing"] is False
        assert imp_data["conflicts_count"] == 0
        # Exported snapshot captures the 33 audit events prior to appending SYNC_BUNDLE_EXPORTED itself
        expected_imported_audit = offline_audit_count - 1
        assert imp_data["imported_audit_count"] == expected_imported_audit

        # Replay of identical bundle is idempotent no-op
        replay = central_client.post(
            "/api/admin/cbt/sync/import",
            json={"assignment_public_id": a_pub, "bundle_json": exported_bundle_json},
        )
        assert replay.status_code == 200 and replay.json()["replayed_existing"] is True

        # RBAC check: setter cannot import/list sync or conflicts
        setter_client = TestClient(app_central_2)
        login_client(setter_client, "setter1", test_env["SEED_SETTER1_PASSWORD"])
        assert setter_client.post(
            "/api/admin/cbt/sync/import",
            json={"assignment_public_id": a_pub, "bundle_json": exported_bundle_json},
        ).status_code == 403
        assert setter_client.get(f"/api/admin/cbt/sync/{a_pub}/conflicts").status_code == 403

        # Verify conflicts list empty & imported audit endpoint returns verified offline chain
        assert central_client.get(f"/api/admin/cbt/sync/{a_pub}/conflicts").json() == []
        imp_audits = central_client.get(f"/api/admin/cbt/sync/{a_pub}/imported-audit").json()
        assert len(imp_audits) == expected_imported_audit

    # Query CENTRAL DB directly to prove candidate answers, submissions, variants, and audit separation
    with CentralSession() as cdb:
        c_answers = {
            (a.candidate.roll_number, a.question_ref): (
                a.selected_original_option,
                a.revision,
                a.last_client_request_id,
                a.imported_from_bundle_uuid,
            )
            for a in cdb.scalars(select(CandidateAnswer)).all()
        }
        assert len(c_answers) == 3
        for k, exp_vals in offline_answers.items():
            assert c_answers[k][:3] == exp_vals
            assert c_answers[k][3] == bundle_uuid

        subs = cdb.scalars(select(CandidateSubmission)).all()
        assert len(subs) == 1
        assert subs[0].imported_from_bundle_uuid == bundle_uuid

        c1 = cdb.scalar(select(ExamCandidate).where(ExamCandidate.roll_number == "CENT-01"))
        c2 = cdb.scalar(select(ExamCandidate).where(ExamCandidate.roll_number == "CENT-02"))
        assert c1 is not None and c1.status == CandidateStatus.SUBMITTED
        assert c2 is not None and c2.status == CandidateStatus.IN_PROGRESS

        vars_imported = cdb.scalars(select(CandidateVariant)).all()
        assert len(vars_imported) == 2
        assert all(v.seed_hex == "IMPORTED_REDACTED" for v in vars_imported)

        # Offline audit entries kept in imported_audit_logs, NOT merged into central audit_logs
        assert len(cdb.scalars(select(ImportedAuditLog)).all()) == expected_imported_audit
        central_audits_after = list(cdb.scalars(select(AuditLog).order_by(AuditLog.id.asc())).all())
        assert len(central_audits_after) > central_pre_audit_count
        assert central_audits_after[-1].event_type == "SYNC_IMPORTED"
        assert audit.verify_audit_chain(cdb).valid is True

    o_engine.dispose()
    c_engine.dispose()


def test_sync_validation_rejects_broken_audit_chain_unknown_candidate_and_preserves_atomicity(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, _batch, _paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=902
        )
    )
    a_pub = assignment["public_id"]
    c_code = centre["centre_code"]

    assert _candidate_login(client, a_pub, c_code, "CAND-01", "Pin1234!", fp="pc-1").status_code == 200
    q0 = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-1"}).json()
    assert client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0["question_ref"],
            "selected_slot_index": 0,
            "revision": 1,
            "client_request_id": "req-902-1",
        },
        headers={"X-Client-Fingerprint": "pc-1"},
    ).status_code == 200

    exp = client.post("/api/admin/cbt/sync/export", json={"assignment_public_id": a_pub})
    assert exp.status_code == 201
    dl = client.get(f"/api/admin/cbt/sync/{a_pub}/bundles/{exp.json()['public_id']}/download")
    raw_bytes = dl.content

    settings = get_settings()
    sig_cfg = get_signing_settings()

    # 1. Tamper an audit record hash inside a re-signed bundle -> rejected cleanly
    def _break_audit(payload, manifest):
        payload["audit_records"][-1]["event_hash"] = "f" * 64
        manifest["audit_records_sha256"] = hashlib.sha256(
            canonical_json_bytes(payload["audit_records"])
        ).hexdigest()

    bad_audit_bundle = _tamper_reencrypt_and_resign(
        raw_bytes, settings=settings, signing_cfg=sig_cfg, mutate_payload_fn=_break_audit
    )
    res_bad_audit = client.post(
        "/api/admin/cbt/sync/import",
        json={"assignment_public_id": a_pub, "bundle_json": bad_audit_bundle.decode("utf-8")},
    )
    assert res_bad_audit.status_code == 409
    assert "audit" in res_bad_audit.json()["detail"].lower()

    # 2. Tamper unknown candidate roll number (recompute per-record sha & resign) -> rejected atomically
    def _unknown_cand(payload, manifest):
        rec = dict(payload["records"][0])
        rec.pop("record_sha256", None)
        rec["roll_number"] = "ROGUE-99"
        rec_sha = hashlib.sha256(canonical_json_bytes(rec)).hexdigest()
        rec["record_sha256"] = rec_sha
        payload["records"][0] = rec
        manifest["record_hashes"][0] = rec_sha

    bad_cand_bundle = _tamper_reencrypt_and_resign(
        raw_bytes, settings=settings, signing_cfg=sig_cfg, mutate_payload_fn=_unknown_cand
    )
    res_bad_cand = client.post(
        "/api/admin/cbt/sync/import",
        json={"assignment_public_id": a_pub, "bundle_json": bad_cand_bundle.decode("utf-8")},
    )
    assert res_bad_cand.status_code == 409

    # Ensure zero IMPORT bundles or imported audits were persisted on rejected attempts
    assert seeded_db.scalars(
        select(SyncBundleRecord).where(SyncBundleRecord.direction == "IMPORT")
    ).all() == []
    assert seeded_db.scalars(select(ImportedAuditLog)).all() == []
    rejections = seeded_db.scalars(
        select(AuditLog).where(AuditLog.event_type == "SYNC_REJECTED")
    ).all()
    assert len(rejections) >= 2


def test_sync_conflict_rules_preserve_finalized_submission_resolve_revisions_and_flag_ambiguity(
    client, seeded_db, issued_shares, test_env
) -> None:
    """Verify deterministic revision wins, finalized submission immutability, and conflict review rows."""
    centre, assignment, _batch, _paper, _pkg, _rel_pub, _cands = (
        _setup_released_exam_with_candidates(
            client, seeded_db, issued_shares, test_env, seed=903
        )
    )
    a_pub = assignment["public_id"]
    c_code = centre["centre_code"]

    # CAND-01 answers Q0 and submits (FINALIZED)
    assert _candidate_login(client, a_pub, c_code, "CAND-01", "Pin1234!", fp="pc-1").status_code == 200
    q0_1 = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-1"}).json()
    assert client.post(
        "/api/cbt/answers",
        json={
            "question_index": 0,
            "question_ref": q0_1["question_ref"],
            "selected_slot_index": 0,
            "revision": 1,
            "client_request_id": "c1-rev1",
        },
        headers={"X-Client-Fingerprint": "pc-1"},
    ).status_code == 200
    assert client.post(
        "/api/cbt/submit",
        json={"client_request_id": "c1-sub"},
        headers={"X-Client-Fingerprint": "pc-1"},
    ).status_code == 200

    # CAND-02 answers Q0 (rev 2) & Q1 (rev 2) and stays IN_PROGRESS
    assert _candidate_login(client, a_pub, c_code, "CAND-02", "Pin5678!", fp="pc-2").status_code == 200
    q0_2 = client.get("/api/cbt/questions/0", headers={"X-Client-Fingerprint": "pc-2"}).json()
    q1_2 = client.get("/api/cbt/questions/1", headers={"X-Client-Fingerprint": "pc-2"}).json()
    for idx, qd, slot_idx, cid_prefix in [(0, q0_2, 0, "q0"), (1, q1_2, 1, "q1")]:
        for rev in (1, 2):
            assert client.post(
                "/api/cbt/answers",
                json={
                    "question_index": idx,
                    "question_ref": qd["question_ref"],
                    "selected_slot_index": slot_idx,
                    "revision": rev,
                    "client_request_id": f"{cid_prefix}-r{rev}",
                },
                headers={"X-Client-Fingerprint": "pc-2"},
            ).status_code == 200

    exp = client.post("/api/admin/cbt/sync/export", json={"assignment_public_id": a_pub})
    assert exp.status_code == 201
    raw_bytes = client.get(
        f"/api/admin/cbt/sync/{a_pub}/bundles/{exp.json()['public_id']}/download"
    ).content

    # Capture original values on DB before conflicting import
    cand1 = seeded_db.scalar(select(ExamCandidate).where(ExamCandidate.roll_number == "CAND-01"))
    cand2 = seeded_db.scalar(select(ExamCandidate).where(ExamCandidate.roll_number == "CAND-02"))
    assert cand1 is not None and cand2 is not None
    c1_orig_opt = seeded_db.scalar(
        select(CandidateAnswer.selected_original_option).where(
            CandidateAnswer.candidate_id == cand1.id,
            CandidateAnswer.question_ref == q0_1["question_ref"],
        )
    )
    c2_q0_orig_opt = seeded_db.scalar(
        select(CandidateAnswer.selected_original_option).where(
            CandidateAnswer.candidate_id == cand2.id,
            CandidateAnswer.question_ref == q0_2["question_ref"],
        )
    )
    c2_q1_orig_opt = seeded_db.scalar(
        select(CandidateAnswer.selected_original_option).where(
            CandidateAnswer.candidate_id == cand2.id,
            CandidateAnswer.question_ref == q1_2["question_ref"],
        )
    )
    # Pick distinct valid original options cleanly
    c1_alt_opt = "D" if c1_orig_opt != "D" else "C"
    c2_q0_alt_opt = "D" if c2_q0_orig_opt != "D" else "C"
    c2_q1_alt_opt = "D" if c2_q1_orig_opt != "D" else "C"

    future_ts = (utc_now() + timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    past_ts = (utc_now() - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _mutate_for_conflicts(payload, manifest):
        new_uuid_val = "99999999-8888-4777-8666-555555555555"
        payload["bundle_uuid"] = new_uuid_val
        manifest["bundle_uuid"] = new_uuid_val

        for idx, rec in enumerate(payload["records"]):
            r_clean = dict(rec)
            r_clean.pop("record_sha256", None)
            if r_clean["roll_number"] == "CAND-01":
                # Attempt overwrite of finalized submission answer -> blocked & sent to conflict review
                r_clean["answers"][0]["selected_original_option"] = c1_alt_opt
                r_clean["answers"][0]["revision"] = 9
                r_clean["answers"][0]["saved_at"] = future_ts
            elif r_clean["roll_number"] == "CAND-02":
                for ans in r_clean["answers"]:
                    if ans["question_ref"] == q0_2["question_ref"]:
                        # Higher revision + newer timestamp -> DETERMINISTIC UPDATE
                        ans["selected_original_option"] = c2_q0_alt_opt
                        ans["revision"] = 4
                        ans["saved_at"] = future_ts
                    elif ans["question_ref"] == q1_2["question_ref"]:
                        # Higher revision + OLDER timestamp -> UNRESOLVABLE CONFLICT
                        ans["selected_original_option"] = c2_q1_alt_opt
                        ans["revision"] = 5
                        ans["saved_at"] = past_ts
            rec_sha = hashlib.sha256(canonical_json_bytes(r_clean)).hexdigest()
            r_clean["record_sha256"] = rec_sha
            payload["records"][idx] = r_clean
            manifest["record_hashes"][idx] = rec_sha

    settings = get_settings()
    sig_cfg = get_signing_settings()
    conflict_bundle = _tamper_reencrypt_and_resign(
        raw_bytes,
        settings=settings,
        signing_cfg=sig_cfg,
        mutate_payload_fn=_mutate_for_conflicts,
    )

    imp = client.post(
        "/api/admin/cbt/sync/import",
        json={"assignment_public_id": a_pub, "bundle_json": conflict_bundle.decode("utf-8")},
    )
    assert imp.status_code == 200, imp.text
    imp_data = imp.json()
    assert imp_data["status"] == "IMPORTED_WITH_CONFLICTS"
    assert imp_data["conflicts_count"] == 2

    # 1. Finalized CAND-01 answer MUST NOT be overwritten
    c1_after = seeded_db.scalar(
        select(CandidateAnswer.selected_original_option).where(
            CandidateAnswer.candidate_id == cand1.id,
            CandidateAnswer.question_ref == q0_1["question_ref"],
        )
    )
    assert c1_after == c1_orig_opt

    # 2. CAND-02 Q0 updated cleanly via higher rev + newer timestamp
    c2_q0_after = seeded_db.scalar(
        select(CandidateAnswer).where(
            CandidateAnswer.candidate_id == cand2.id,
            CandidateAnswer.question_ref == q0_2["question_ref"],
        )
    )
    assert c2_q0_after is not None
    assert c2_q0_after.selected_original_option == c2_q0_alt_opt
    assert c2_q0_after.revision == 4

    # 3. CAND-02 Q1 NOT silently overwritten; conflict stored with both versions
    c2_q1_after = seeded_db.scalar(
        select(CandidateAnswer).where(
            CandidateAnswer.candidate_id == cand2.id,
            CandidateAnswer.question_ref == q1_2["question_ref"],
        )
    )
    assert c2_q1_after is not None and c2_q1_after.selected_original_option == c2_q1_orig_opt

    conflicts = client.get(f"/api/admin/cbt/sync/{a_pub}/conflicts").json()
    assert len(conflicts) == 2
    conflict_types = {c["conflict_type"] for c in conflicts}
    assert conflict_types == {"SUBMISSION_ALREADY_FINALIZED", "UNRESOLVABLE_ANSWER_CONFLICT"}
    assert all("existing_version" in c and "incoming_version" in c for c in conflicts)

    # Central audit has SYNC_CONFLICT + SYNC_IMPORTED
    conflict_audits = seeded_db.scalars(
        select(AuditLog).where(AuditLog.event_type == "SYNC_CONFLICT")
    ).all()
    assert len(conflict_audits) >= 1
