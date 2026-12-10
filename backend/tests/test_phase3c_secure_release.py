"""Phase 3C tests covering every mandatory requirement in Section 8."""

from __future__ import annotations

import json
import os
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text

from app.core.config import get_settings
from app.models import (
    AssignmentRelease,
    AuditLog,
    AuthCodeStatus,
    CentreAuthCode,
    ExamCentre,
    ExamPackage,
    ExamSession,
    JobStatus,
    KeyCustodian,
    PackageStatus,
    Paper,
    PaperBatch,
    ReleaseCustodianApproval,
    ReleaseStatus,
    Topic,
    User,
    UserRole,
)
from app.models.entities import utc_now
from app.schemas.batch import GenerationConfigCreateRequest
from app.security import audit, envelope, shamir
from app.services import batch_job_service, release_service
from app.services.package_container import encode_container, parse_container
from app.services.release_memory import (
    released_paper_store,
    share_vault,
    wipe_all_in_memory_release_state,
)
from app.services.storage_service import get_centre_store
from tests.conftest import BACKEND_DIR, login_client


def _setup_open_window_assignment(
    client,
    seeded_db,
    test_env,
    *,
    seed: int = 701,
    start_offset_minutes: int = 10,
    duration_minutes: int = 90,
    early_unlock_minutes: int = 30,
    transition_to_scheduled: bool = True,
):
    admin = seeded_db.scalar(select(User).where(User.username == "admin"))
    assert admin is not None
    topics = list(seeded_db.scalars(select(Topic).order_by(Topic.id.asc())).all())
    cfg = batch_job_service.create_generation_config(
        seeded_db,
        payload=GenerationConfigCreateRequest(
            name=f"Stage3C Config {seed}",
            num_papers=2,
            questions_per_paper=4,
            topic_quotas={topics[0].id: 2, topics[1].id: 2},
            max_per_setter=3,
            difficulty_map={"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0},
            fairness_target_spread=1.0,
        ),
        actor=admin,
    )
    job, batch, _ = batch_job_service.enqueue_batch_generation(
        seeded_db, config_public_id=cfg.public_id, seed=seed, actor=admin, run_sync=True
    )
    assert job is not None and job.status == JobStatus.SUCCESS and batch is not None
    paper = seeded_db.scalar(
        select(Paper).where(Paper.batch_id == batch.id).order_by(Paper.paper_index.asc())
    )
    assert paper is not None

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    c_resp = client.post(
        "/api/admin/centres",
        json={
            "centre_code": f"CTR-P3C-{seed}",
            "name": f"Phase 3C Centre {seed}",
            "address": "101 Vault Street",
            "city": "Bengaluru",
            "state": "Karnataka",
            "country": "India",
            "postal_code": "560001",
            "contact_person": "Centre Chief",
            "contact_email": f"p3c-{seed}@centre.example",
            "contact_phone": "+918040009999",
        },
    )
    assert c_resp.status_code == 201, c_resp.text
    centre = c_resp.json()

    start_dt = utc_now() + timedelta(minutes=start_offset_minutes)
    end_dt = start_dt + timedelta(minutes=duration_minutes)

    s_resp = client.post(
        "/api/admin/exam-sessions",
        json={
            "title": f"Phase 3C Release Exam {seed}",
            "exam_date": start_dt.date().isoformat(),
            "start_utc": start_dt.isoformat(),
            "end_utc": end_dt.isoformat(),
            "timezone": "UTC",
            "duration_minutes": duration_minutes,
            "batch_public_id": batch.public_id,
            "centre_public_id": centre["public_id"],
            "paper_public_ids": [paper.public_id],
            "release_policy": {
                "early_unlock_minutes": early_unlock_minutes,
                "require_dual_custody": True,
            },
        },
    )
    assert s_resp.status_code == 201, s_resp.text
    assignment = s_resp.json()["assignments"][0]
    a_pub = assignment["public_id"]

    if transition_to_scheduled:
        tr = client.post(
            f"/api/admin/assignments/{a_pub}/transition",
            json={"target_status": "SCHEDULED", "reason": "Scheduled for centre exam"},
        )
        assert tr.status_code == 200, tr.text
        assignment = tr.json()

    pkg = client.post(
        "/api/admin/packages/generate",
        json={"assignment_public_id": a_pub, "centre_public_id": centre["public_id"]},
    ).json()
    dl = client.post(
        f"/api/admin/packages/{pkg['public_id']}/download/start",
        json={"centre_public_id": centre["public_id"]},
    ).json()
    assert dl["status"] == "COMPLETED"
    ver = client.post(
        f"/api/admin/packages/{pkg['public_id']}/verify",
        json={"target": "centre", "centre_public_id": centre["public_id"]},
    ).json()
    assert ver["overall_status"] == "PASS"

    return centre, assignment, batch, paper, pkg, dl


def _provision_and_validate_code(client, centre_pub: str, assignment_pub: str) -> tuple[str, dict]:
    prov = client.post(
        "/api/admin/releases/auth-codes",
        json={"assignment_public_id": assignment_pub, "centre_public_id": centre_pub},
    )
    assert prov.status_code == 201, prov.text
    raw_code = prov.json()["raw_authorization_code"]
    assert raw_code.startswith("V1-")

    val = client.post(
        "/api/admin/releases/validate-code",
        json={
            "assignment_public_id": assignment_pub,
            "centre_public_id": centre_pub,
            "authorization_code": raw_code,
        },
    )
    assert val.status_code == 200, val.text
    return raw_code, val.json()


def _submit_three_custodian_shares(
    client,
    test_env,
    issued_shares: dict[str, str],
    release_pub: str,
    assignment_pub: str,
    centre_pub: str,
) -> dict:
    custodians = [
        (test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"]),
        (test_env["SEED_ADMIN2_USERNAME"], test_env["SEED_ADMIN2_PASSWORD"]),
        (test_env["SEED_ADMIN3_USERNAME"], test_env["SEED_ADMIN3_PASSWORD"]),
    ]
    latest = None
    for username, password in custodians:
        login_client(client, username, password)
        r = client.post(
            f"/api/admin/releases/{release_pub}/shares",
            json={
                "share": issued_shares[username],
                "assignment_public_id": assignment_pub,
                "centre_public_id": centre_pub,
            },
        )
        assert r.status_code == 200, r.text
        latest = r.json()
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    assert latest is not None and latest["status"] == "AUTHORIZED"
    return latest


# --- 1. Auth code format, checksum, malformed & cross-target binding ---


def test_1_auth_code_format_checksum_and_target_binding(
    client, seeded_db, test_env
) -> None:
    c1, a1, _b1, _p1, _pkg1, _dl1 = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=701
    )
    c2, a2, _b2, _p2, _pkg2, _dl2 = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=702
    )

    prov1 = client.post(
        "/api/admin/releases/auth-codes",
        json={
            "assignment_public_id": a1["public_id"],
            "centre_public_id": c1["public_id"],
        },
    )
    assert prov1.status_code == 201, prov1.text
    raw1 = prov1.json()["raw_authorization_code"]

    # Bad checksum (flip last character)
    flipped = raw1[:-1] + ("A" if raw1[-1] != "A" else "B")
    r_bad_csum = client.post(
        "/api/admin/releases/validate-code",
        json={
            "assignment_public_id": a1["public_id"],
            "centre_public_id": c1["public_id"],
            "authorization_code": flipped,
        },
    )
    assert r_bad_csum.status_code == 403

    # Malformed code
    r_malformed = client.post(
        "/api/admin/releases/validate-code",
        json={
            "assignment_public_id": a1["public_id"],
            "centre_public_id": c1["public_id"],
            "authorization_code": "V2-NOT-A-VALID-CODE-1234",
        },
    )
    assert r_malformed.status_code == 403

    # Wrong assignment/centre binding with a real code minted for assignment 1
    r_wrong_target = client.post(
        "/api/admin/releases/validate-code",
        json={
            "assignment_public_id": a2["public_id"],
            "centre_public_id": c2["public_id"],
            "authorization_code": raw1,
        },
    )
    assert r_wrong_target.status_code == 403

    # Valid code accepts lowercase / stripped spaces formatting equivalently
    r_ok = client.post(
        "/api/admin/releases/validate-code",
        json={
            "assignment_public_id": a1["public_id"],
            "centre_public_id": c1["public_id"],
            "authorization_code": raw1.lower().replace("-", " "),
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json()["status"] == "PENDING"
    assert r_ok.json()["code_verified_at"] is not None

    # Confirm DB stores only HMAC verifier, never raw code
    code_row = seeded_db.scalar(select(CentreAuthCode))
    assert code_row is not None
    assert code_row.verifier_hmac != raw1
    assert len(code_row.verifier_hmac) == 64


# --- 2. Expired, revoked, replayed codes & brute-force lockout ---


def test_2_expired_revoked_replayed_codes_and_bruteforce_lockout(
    client, seeded_db, test_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    c1, a1, _b1, _p1, _pkg1, _dl1 = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=703
    )

    # Expired code
    prov_exp = client.post(
        "/api/admin/releases/auth-codes",
        json={
            "assignment_public_id": a1["public_id"],
            "centre_public_id": c1["public_id"],
        },
    ).json()
    raw_exp = prov_exp["raw_authorization_code"]
    code_db = seeded_db.scalar(
        select(CentreAuthCode).where(
            CentreAuthCode.public_id == prov_exp["auth_code_record"]["public_id"]
        )
    )
    assert code_db is not None
    code_db.expires_at = utc_now() - timedelta(minutes=5)
    seeded_db.commit()

    r_exp = client.post(
        "/api/admin/releases/validate-code",
        json={
            "assignment_public_id": a1["public_id"],
            "centre_public_id": c1["public_id"],
            "authorization_code": raw_exp,
        },
    )
    assert r_exp.status_code == 403

    # Revoked code
    prov_rev = client.post(
        "/api/admin/releases/auth-codes",
        json={
            "assignment_public_id": a1["public_id"],
            "centre_public_id": c1["public_id"],
        },
    ).json()
    raw_rev = prov_rev["raw_authorization_code"]
    rev_resp = client.post(
        f"/api/admin/releases/auth-codes/{prov_rev['auth_code_record']['public_id']}/revoke",
        json={"reason": "Compromised printout", "centre_public_id": c1["public_id"]},
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()["status"] == "REVOKED"

    # Wait briefly past backoff and send revoked code
    monkeypatch.setenv("AUTH_BACKOFF_BASE_SECONDS", "0")
    get_settings.cache_clear()
    r_rev = client.post(
        "/api/admin/releases/validate-code",
        json={
            "assignment_public_id": a1["public_id"],
            "centre_public_id": c1["public_id"],
            "authorization_code": raw_rev,
        },
    )
    assert r_rev.status_code == 403

    # Test single-use replay protection on clean assignment first (before locking out IP/user)
    c2, a2, _b2, _p2, _pkg2, _dl2 = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=704
    )
    raw2, rel2 = _provision_and_validate_code(client, c2["public_id"], a2["public_id"])
    assert rel2["status"] == "PENDING"
    # Second validation of same code (or any code while pending) fails
    r_replay = client.post(
        "/api/admin/releases/validate-code",
        json={
            "assignment_public_id": a2["public_id"],
            "centre_public_id": c2["public_id"],
            "authorization_code": raw2,
        },
    )
    assert r_replay.status_code in (403, 409)

    # Exceed max attempts (conftest AUTH_MAX_ATTEMPTS=4) -> lockout triggers 429
    for _ in range(3):
        resp = client.post(
            "/api/admin/releases/validate-code",
            json={
                "assignment_public_id": a1["public_id"],
                "centre_public_id": c1["public_id"],
                "authorization_code": "V1-AAAAA-BBBBB-CCCCC-DDDDD",
            },
        )
        if resp.status_code == 429:
            break
    r_locked = client.post(
        "/api/admin/releases/validate-code",
        json={
            "assignment_public_id": a1["public_id"],
            "centre_public_id": c1["public_id"],
            "authorization_code": "V1-AAAAA-BBBBB-CCCCC-DDDDD",
        },
    )
    assert r_locked.status_code == 429


# --- 3. 1 & 2 shares fail; 3 shares reconstruct & pass public-key verification ---


def test_3_and_4_custodian_shares_validation_duplicates_and_threshold(
    client, seeded_db, issued_shares, test_env
) -> None:
    c1, a1, _b1, _p1, _pkg1, _dl1 = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=705
    )
    _raw, rel = _provision_and_validate_code(client, c1["public_id"], a1["public_id"])
    rel_pub = rel["public_id"]

    # Non-custodian admin cannot submit share (403)
    from app.core.auth import hash_password

    non_cust = User(
        username="admin_noncustodian",
        password_hash=hash_password("NonCustodian!2026"),
        role=UserRole.ADMIN,
        is_active=True,
    )
    seeded_db.add(non_cust)
    seeded_db.commit()

    login_client(client, "admin_noncustodian", "NonCustodian!2026")
    r_non_cust = client.post(
        f"/api/admin/releases/{rel_pub}/shares",
        json={"share": issued_shares["admin"]},
    )
    assert r_non_cust.status_code == 403

    # Custodian 1 submits wrong / malformed share
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    r_bad_fmt = client.post(
        f"/api/admin/releases/{rel_pub}/shares",
        json={"share": "SSS1:1:not-hex!!"},
    )
    assert r_bad_fmt.status_code == 422

    # Custodian 1 tries Custodian 2's share (impersonation / mismatch rejected)
    r_impersonate = client.post(
        f"/api/admin/releases/{rel_pub}/shares",
        json={"share": issued_shares[test_env["SEED_ADMIN2_USERNAME"]]},
    )
    assert r_impersonate.status_code == 403

    # Share #1 accepted -> cannot trigger unlock with only 1 share
    r1 = client.post(
        f"/api/admin/releases/{rel_pub}/shares",
        json={"share": issued_shares["admin"]},
    )
    assert r1.status_code == 200 and r1.json()["approvals_collected"] == 1
    assert client.post(f"/api/admin/releases/{rel_pub}/unlock", json={}).status_code == 409

    # Same custodian twice rejected
    r1_dup = client.post(
        f"/api/admin/releases/{rel_pub}/shares",
        json={"share": issued_shares["admin"]},
    )
    assert r1_dup.status_code == 409

    # Share #2 accepted -> cannot trigger unlock with 2 shares
    login_client(client, test_env["SEED_ADMIN2_USERNAME"], test_env["SEED_ADMIN2_PASSWORD"])
    r2 = client.post(
        f"/api/admin/releases/{rel_pub}/shares",
        json={"share": issued_shares["admin2"]},
    )
    assert r2.status_code == 200 and r2.json()["approvals_collected"] == 2
    assert r2.json()["status"] == "PENDING"
    assert client.post(f"/api/admin/releases/{rel_pub}/unlock", json={}).status_code == 409

    # Share #3 accepted -> reaches AUTHORIZED and unlock succeeds
    login_client(client, test_env["SEED_ADMIN3_USERNAME"], test_env["SEED_ADMIN3_PASSWORD"])
    r3 = client.post(
        f"/api/admin/releases/{rel_pub}/shares",
        json={"share": issued_shares["admin3"]},
    )
    assert r3.status_code == 200
    assert r3.json()["approvals_collected"] == 3
    assert r3.json()["status"] == "AUTHORIZED"

    # Confirm ReleaseCustodianApproval DB table has ZERO share payload columns/data
    approvals_rows = seeded_db.scalars(select(ReleaseCustodianApproval)).all()
    assert len(approvals_rows) == 3
    for row in approvals_rows:
        assert not hasattr(row, "share_payload")
        assert not hasattr(row, "share_hash")

    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    unlock = client.post(f"/api/admin/releases/{rel_pub}/unlock", json={})
    assert unlock.status_code == 200, unlock.text
    assert unlock.json()["status"] == "DECRYPTED"


# --- 5. Tampered package / bad signature / hash mismatch / revoked blocks BEFORE key reconstruction ---


@pytest.mark.parametrize("tamper_kind", ["ciphertext_flip", "bad_signature", "manifest_hash_mismatch", "revoked_package"])
def test_5_tampered_or_revoked_package_blocks_decryption_before_key_use(
    client, seeded_db, issued_shares, test_env, monkeypatch: pytest.MonkeyPatch, tamper_kind: str
) -> None:
    c1, a1, _b1, _p1, pkg, dl = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=710 + hash(tamper_kind) % 100
    )
    _raw, rel = _provision_and_validate_code(client, c1["public_id"], a1["public_id"])
    rel_pub = rel["public_id"]
    _submit_three_custodian_shares(
        client, test_env, issued_shares, rel_pub, a1["public_id"], c1["public_id"]
    )

    # Spy on shamir.reconstruct_secret to guarantee it is NEVER called when package fails verification!
    reconstruct_calls = {"count": 0}
    real_reconstruct = shamir.reconstruct_secret

    def _spy_reconstruct(*args, **kwargs):
        reconstruct_calls["count"] += 1
        return real_reconstruct(*args, **kwargs)

    monkeypatch.setattr(shamir, "reconstruct_secret", _spy_reconstruct)

    settings = get_settings()
    centre_file = get_centre_store(settings).resolve_safe(dl["centre_storage_path"])
    parsed = parse_container(centre_file.read_bytes(), max_bytes=settings.package_max_bytes)

    if tamper_kind == "ciphertext_flip":
        ct = bytearray(parsed.ciphertext)
        ct[0] ^= 0xFF
        centre_file.write_bytes(
            encode_container(
                manifest_bytes=parsed.manifest_bytes,
                signature_bytes=parsed.signature_bytes,
                wrapped_key_block_bytes=parsed.wrapped_key_block_bytes,
                payload_nonce=parsed.payload_nonce,
                ciphertext=bytes(ct),
                max_bytes=settings.package_max_bytes,
            )
        )
    elif tamper_kind == "bad_signature":
        sig = bytearray(parsed.signature_bytes)
        sig[-1] ^= 0xFF
        centre_file.write_bytes(
            encode_container(
                manifest_bytes=parsed.manifest_bytes,
                signature_bytes=bytes(sig),
                wrapped_key_block_bytes=parsed.wrapped_key_block_bytes,
                payload_nonce=parsed.payload_nonce,
                ciphertext=parsed.ciphertext,
                max_bytes=settings.package_max_bytes,
            )
        )
    elif tamper_kind == "manifest_hash_mismatch":
        mb = bytearray(parsed.manifest_bytes)
        mb[-2] ^= 0x01
        centre_file.write_bytes(
            encode_container(
                manifest_bytes=bytes(mb),
                signature_bytes=parsed.signature_bytes,
                wrapped_key_block_bytes=parsed.wrapped_key_block_bytes,
                payload_nonce=parsed.payload_nonce,
                ciphertext=parsed.ciphertext,
                max_bytes=settings.package_max_bytes,
            )
        )
    elif tamper_kind == "revoked_package":
        # Simulate central revocation directly on DB record before unlock (note route revocation also aborts release)
        pkg_db = seeded_db.scalar(select(ExamPackage).where(ExamPackage.public_id == pkg["public_id"]))
        assert pkg_db is not None
        pkg_db.status = PackageStatus.REVOKED
        pkg_db.is_current = False
        pkg_db.revoke_reason = "Emergency revocation"
        seeded_db.commit()

    unlock_resp = client.post(f"/api/admin/releases/{rel_pub}/unlock", json={})
    assert unlock_resp.status_code == 409
    assert reconstruct_calls["count"] == 0, "Master key reconstruction must NOT execute on invalid package!"
    assert share_vault.count_shares(rel_pub) == 0


# --- 6. Early release, out-of-window release, repeat release rejected ---


def test_6_window_policy_and_repeat_release_rejection(
    client, seeded_db, issued_shares, test_env
) -> None:
    # Future session beyond early unlock window (+120m start, early_unlock=10m -> denied)
    c1, a_early, _b1, _p1, _pkg1, _dl1 = _setup_open_window_assignment(
        client,
        seeded_db,
        test_env,
        seed=721,
        start_offset_minutes=120,
        early_unlock_minutes=10,
    )
    prov_e = client.post(
        "/api/admin/releases/auth-codes",
        json={"assignment_public_id": a_early["public_id"], "centre_public_id": c1["public_id"]},
    ).json()
    r_early = client.post(
        "/api/admin/releases/validate-code",
        json={
            "assignment_public_id": a_early["public_id"],
            "centre_public_id": c1["public_id"],
            "authorization_code": prov_e["raw_authorization_code"],
        },
    )
    assert r_early.status_code == 409
    assert "early-unlock" in r_early.json()["detail"].lower()

    # Out-of-window (expired exam session)
    sess_db = seeded_db.scalar(select(ExamSession).where(ExamSession.public_id == a_early["exam_session"]["public_id"]))
    assert sess_db is not None
    sess_db.start_utc = utc_now() - timedelta(hours=3)
    sess_db.end_utc = utc_now() - timedelta(hours=1)
    seeded_db.commit()
    r_late = client.post(
        "/api/admin/releases/validate-code",
        json={
            "assignment_public_id": a_early["public_id"],
            "centre_public_id": c1["public_id"],
            "authorization_code": prov_e["raw_authorization_code"],
        },
    )
    assert r_late.status_code == 409
    assert "closed" in r_late.json()["detail"].lower()

    # Successful release followed by repeat release attempt -> rejected
    c2, a2, _b2, _p2, _pkg2, _dl2 = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=722
    )
    raw2, rel2 = _provision_and_validate_code(client, c2["public_id"], a2["public_id"])
    _submit_three_custodian_shares(
        client, test_env, issued_shares, rel2["public_id"], a2["public_id"], c2["public_id"]
    )
    u1 = client.post(f"/api/admin/releases/{rel2['public_id']}/unlock", json={})
    assert u1.status_code == 200 and u1.json()["status"] == "DECRYPTED"

    # Repeat unlock rejected
    u2 = client.post(f"/api/admin/releases/{rel2['public_id']}/unlock", json={})
    assert u2.status_code == 409

    # Repeat code validation / re-arm while DECRYPTED rejected
    r_rearm_blocked = client.post(
        f"/api/admin/releases/{rel2['public_id']}/rearm",
        json={"reason": "Attempt illegal re-arm"},
    )
    assert r_rearm_blocked.status_code == 409


# --- 7. Interrupted release wipes buffers & re-release requires fresh code + 3 approvals ---


def test_7_interrupted_release_and_explicit_rearm_workflow(
    client, seeded_db, issued_shares, test_env
) -> None:
    c1, a1, _b1, _p1, _pkg1, _dl1 = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=725
    )
    _raw, rel = _provision_and_validate_code(client, c1["public_id"], a1["public_id"])
    rel_pub = rel["public_id"]
    _submit_three_custodian_shares(
        client, test_env, issued_shares, rel_pub, a1["public_id"], c1["public_id"]
    )
    assert client.post(f"/api/admin/releases/{rel_pub}/unlock", json={}).status_code == 200
    assert released_paper_store.get_handle(rel_pub) is not None

    # Simulate process restart losing memory & startup recovery
    wipe_all_in_memory_release_state()
    recovered = release_service.recover_interrupted_releases(seeded_db)
    assert recovered == 1

    st = client.get(f"/api/admin/releases/{rel_pub}").json()
    assert st["status"] == "INTERRUPTED"
    assert st["in_memory_plaintext_active"] is False
    assert st["in_memory_shares_present"] == 0

    # Cannot immediately unlock or submit shares without explicit re-arm
    assert client.post(f"/api/admin/releases/{rel_pub}/unlock", json={}).status_code == 409

    rearm = client.post(
        f"/api/admin/releases/{rel_pub}/rearm",
        json={"reason": "Power failure recovery on centre host"},
    )
    assert rearm.status_code == 200
    assert rearm.json()["status"] == "PENDING"
    assert rearm.json()["approvals_collected"] == 0
    assert rearm.json()["code_verified_at"] is None

    # Re-release completes only with fresh auth code + 3 fresh approvals
    _raw_new, rel_new = _provision_and_validate_code(client, c1["public_id"], a1["public_id"])
    _submit_three_custodian_shares(
        client, test_env, issued_shares, rel_new["public_id"], a1["public_id"], c1["public_id"]
    )
    unlock2 = client.post(f"/api/admin/releases/{rel_new['public_id']}/unlock", json={})
    assert unlock2.status_code == 200 and unlock2.json()["status"] == "DECRYPTED"


# --- 8 & 9 & 10. End-to-end in-memory match, zero API leaks, RBAC/IDOR, Offline mode, Secret-leak scan ---


def test_8_9_10_e2e_offline_decryption_idor_rbac_and_secret_leak_scan(
    client, seeded_db, issued_shares, test_env, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    monkeypatch.setenv("APP_DEPLOYMENT_MODE", "OFFLINE_CENTRE")
    get_settings.cache_clear()

    c1, a1, _b1, paper, pkg, _dl1 = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=730
    )
    c2, a2, _b2, _p2, _pkg2, _dl2 = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=731
    )

    # RBAC: setter & unauthenticated blocked on all release routes
    client.post("/api/auth/logout")
    assert client.get("/api/admin/releases").status_code == 401
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    assert client.get("/api/admin/releases").status_code == 403
    assert client.post(
        "/api/admin/releases/auth-codes",
        json={"assignment_public_id": a1["public_id"], "centre_public_id": c1["public_id"]},
    ).status_code == 403

    # Full offline release workflow
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    raw_code, rel = _provision_and_validate_code(client, c1["public_id"], a1["public_id"])
    rel_pub = rel["public_id"]

    # IDOR check: mismatched centre rejected (404)
    assert (
        client.get(
            f"/api/admin/releases/{rel_pub}",
            params={"centre_public_id": c2["public_id"]},
        ).status_code
        == 404
    )

    _submit_three_custodian_shares(
        client, test_env, issued_shares, rel_pub, a1["public_id"], c1["public_id"]
    )
    unlock_resp = client.post(f"/api/admin/releases/{rel_pub}/unlock", json={})
    assert unlock_resp.status_code == 200, unlock_resp.text
    unlock_json = unlock_resp.json()
    assert unlock_json["status"] == "DECRYPTED"
    assert unlock_json["in_memory_plaintext_active"] is True
    assert unlock_json["in_memory_shares_present"] == 0
    assert unlock_json["revocation_check_status"] == "OFFLINE_NOT_CHECKED_ALLOWED"
    chk_map = {c["name"]: c["status"] for c in unlock_json["verification_checks"]}
    assert chk_map["revocation_and_supersession"] == "NOT CHECKED"

    # Verify internal interface handle matches original paper questions (with answer keys excluded)
    handle = release_service.get_released_paper_handle(seeded_db, release_public_id=rel_pub)
    assert handle is not None and handle.is_usable()
    decrypted_payload = handle.read_payload_dict()
    orig_questions = json.loads(paper.paper_content_json or "[]")
    assert len(decrypted_payload["questions"]) == len(orig_questions)
    assert [q["text"] for q in decrypted_payload["questions"]] == [
        q["text"] for q in sorted(orig_questions, key=lambda x: int(x["position"]))
    ]
    assert all("correct_option" not in q for q in decrypted_payload["questions"])

    # Secret-leak scan: confirm zero raw_code, shares, test question plaintext, or private keys exist
    # in API responses, DB rows, logs, or centre package storage
    first_q_text = orig_questions[0]["text"]
    forbidden_markers = [
        raw_code,
        issued_shares["admin"],
        issued_shares["admin2"],
        issued_shares["admin3"],
        "BEGIN PRIVATE KEY",
        test_env["PACKAGE_SIGNING_PRIVATE_KEY_B64"],
        first_q_text,
    ]
    api_dump = json.dumps(
        [
            unlock_json,
            client.get(f"/api/admin/releases/{rel_pub}").json(),
            client.get("/api/admin/releases/auth-codes").json(),
            client.get("/api/admin/audit-logs?page=1&page_size=100").json(),
        ]
    )
    for marker in forbidden_markers:
        assert marker not in api_dump, f"Secret leaked in API response: {marker[:20]}"

    logs_dump = "\n".join(rec.getMessage() for rec in caplog.records)
    for marker in forbidden_markers:
        assert marker not in logs_dump, f"Secret leaked in logs: {marker[:20]}"

    raw_db_text = (
        Path(test_env["DATABASE_URL"].removeprefix("sqlite:///")).read_bytes()
    )
    for marker in forbidden_markers:
        assert marker.encode("utf-8") not in raw_db_text, f"Secret persisted in DB: {marker[:20]}"

    storage_blobs = list(Path(test_env["PACKAGE_CENTRAL_DIR"]).rglob("*.sep3b")) + list(
        Path(test_env["PACKAGE_CENTRE_DIR"]).rglob("*.sep3b")
    )
    assert storage_blobs
    for blob_path in storage_blobs:
        blob = blob_path.read_bytes()
        for marker in forbidden_markers:
            assert marker.encode("utf-8") not in blob, f"Secret leaked in storage {blob_path.name}"

    assert audit.verify_audit_chain(seeded_db).valid


# --- 11. Fresh-DB migration & upgrade from Phase 3B DB ---


def test_11_fresh_migration_and_phase3b_upgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.db import reset_db_globals

    monkeypatch.setenv("SKIP_DOTENV", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-only-jwt-secret-key-at-least-32-bytes")

    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))

    # Fresh DB up -> down to 0005 -> up
    fresh_db = tmp_path / "fresh_3c.db"
    fresh_url = f"sqlite:///{fresh_db.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", fresh_url)
    get_settings.cache_clear()
    reset_db_globals()
    alembic_cfg.set_main_option("sqlalchemy.url", fresh_url)
    command.upgrade(alembic_cfg, "head")
    command.downgrade(alembic_cfg, "0005_phase3b_encrypted_packages")
    command.upgrade(alembic_cfg, "head")

    # Phase 3B DB copy upgraded to 0006 preserves existing Phase 3B data
    p3b_db = tmp_path / "p3b_copy.db"
    p3b_url = f"sqlite:///{p3b_db.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", p3b_url)
    get_settings.cache_clear()
    reset_db_globals()
    alembic_cfg.set_main_option("sqlalchemy.url", p3b_url)
    command.upgrade(alembic_cfg, "0005_phase3b_encrypted_packages")
    eng = create_engine(p3b_url)
    with eng.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO signing_keys (key_id, algorithm, public_key_b64, public_key_sha256, is_active, created_at) "
                "VALUES ('k-p3b', 'Ed25519', 'pub', 'sha', 1, '2026-12-10 10:00:00')"
            )
        )
    eng.dispose()

    command.upgrade(alembic_cfg, "head")
    eng2 = create_engine(p3b_url)
    with eng2.connect() as conn:
        rows = conn.execute(text("SELECT key_id FROM signing_keys WHERE key_id = 'k-p3b'")).fetchall()
        assert len(rows) == 1
        tables = {
            r[0]
            for r in conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table'")
            ).fetchall()
        }
        assert {
            "centre_auth_codes",
            "assignment_releases",
            "release_custodian_approvals",
            "auth_attempt_counters",
        }.issubset(tables)
    eng2.dispose()
    reset_db_globals()
    get_settings.cache_clear()


# --- 13. Fail-closed check: audit failure aborts release and wipes state ---


def test_13_audit_failure_fails_closed_and_wipes_memory(
    client, seeded_db, issued_shares, test_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    c1, a1, _b1, _p1, _pkg1, _dl1 = _setup_open_window_assignment(
        client, seeded_db, test_env, seed=740
    )
    _raw, rel = _provision_and_validate_code(client, c1["public_id"], a1["public_id"])
    rel_pub = rel["public_id"]
    _submit_three_custodian_shares(
        client, test_env, issued_shares, rel_pub, a1["public_id"], c1["public_id"]
    )

    def _boom_audit(db, *, event_type: str, **kwargs):
        if event_type == "RELEASE_DECRYPTED":
            raise RuntimeError("Simulated audit log failure")
        from app.security import audit as audit_mod

        return audit_mod.record_audit_event(db, event_type=event_type, **kwargs)

    monkeypatch.setattr(release_service, "record_audit_event", _boom_audit)

    # Triggering unlock raises unhandled audit failure or rolls back cleanly
    with pytest.raises(RuntimeError, match="Simulated audit log failure"):
        client.post(f"/api/admin/releases/{rel_pub}/unlock", json={})

    # Memory must be wiped completely and DB release must NOT be DECRYPTED
    assert released_paper_store.get_handle(rel_pub) is None
    assert share_vault.count_shares(rel_pub) == 0
    seeded_db.expire_all()
    rel_db = seeded_db.scalar(
        select(AssignmentRelease).where(AssignmentRelease.public_id == rel_pub)
    )
    assert rel_db is not None
    assert rel_db.status != ReleaseStatus.DECRYPTED
