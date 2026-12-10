"""Stage 3B-1 tests: encrypted package generation, Ed25519 signing, AAD binding, versioning, concurrency, revocation, and RBAC."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select, text

from app.core.config import get_settings, get_signing_settings
from app.core.db import get_session_factory
from app.models import (
    AuditLog,
    CentreExamAssignment,
    ExamPackage,
    JobStatus,
    MasterKeyConfig,
    PackageStatus,
    Paper,
    PaperBatch,
    Topic,
    User,
)
from app.schemas.batch import GenerationConfigCreateRequest
from app.security import audit, envelope, shamir, signing
from app.services import batch_job_service, package_service
from app.services.package_container import parse_container
from app.services.storage_service import get_central_store
from tests.conftest import login_client


def _setup_assignment(client, seeded_db, test_env, seed: int = 401) -> tuple[dict, dict, PaperBatch, Paper]:
    admin = seeded_db.scalar(select(User).where(User.username == "admin"))
    assert admin is not None
    topics = list(seeded_db.scalars(select(Topic).order_by(Topic.id.asc())).all())
    cfg = batch_job_service.create_generation_config(
        seeded_db,
        payload=GenerationConfigCreateRequest(
            name=f"Stage3B1 Config {seed}",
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
    c1 = client.post(
        "/api/admin/centres",
        json={
            "centre_code": f"CTR-P3B-{seed}",
            "name": "Phase 3B Test Centre",
            "address": "10 Security Ave",
            "city": "Bengaluru",
            "state": "Karnataka",
            "country": "India",
            "postal_code": "560001",
            "contact_person": "Test Coordinator",
            "contact_email": f"p3b-{seed}@centre.example",
            "contact_phone": "+918040008888",
        },
    ).json()
    sess = client.post(
        "/api/admin/exam-sessions",
        json={
            "title": "Phase 3B Packaging Session",
            "exam_date": "2027-08-01",
            "start_utc": "2027-08-01T03:30:00Z",
            "end_utc": "2027-08-01T05:00:00Z",
            "timezone": "Asia/Kolkata",
            "duration_minutes": 90,
            "batch_public_id": batch.public_id,
            "centre_public_id": c1["public_id"],
            "paper_public_ids": [paper.public_id],
        },
    ).json()
    assignment = sess["assignments"][0]
    return c1, assignment, batch, paper


def test_package_generation_signing_aad_decryption_and_idempotency(
    client, seeded_db, issued_shares, test_env
) -> None:
    centre, assignment, batch, paper = _setup_assignment(client, seeded_db, test_env, seed=401)
    a_pub = assignment["public_id"]

    # 1. Generate package (201)
    gen_resp = client.post(
        "/api/admin/packages/generate",
        json={"assignment_public_id": a_pub, "centre_public_id": centre["public_id"]},
    )
    assert gen_resp.status_code == 201, gen_resp.text
    pkg = gen_resp.json()
    assert pkg["version"] == 1
    assert pkg["is_current"] is True
    assert pkg["status"] == "GENERATED"
    assert pkg["reused_existing"] is False
    assert pkg["format_version"] == "1.0"
    assert pkg["signing_key_id"] == test_env["PACKAGE_SIGNING_KEY_ID"]
    assert pkg["source_paper_content_hash"] == paper.paper_content_hash
    assert pkg["source_manifest_hash"] == paper.manifest_content_hash
    assert "id" not in pkg and "wrapped_dek_b64" not in pkg

    # 2. Parse binary container from central store & verify Ed25519 signature + AAD + stripped plaintext
    settings = get_settings()
    store = get_central_store(settings)
    raw_bytes = store.read_all(pkg["central_storage_path"])
    parsed = parse_container(raw_bytes, max_bytes=settings.package_max_bytes)

    pub_b64 = signing.derive_public_key_b64(test_env["PACKAGE_SIGNING_PRIVATE_KEY_B64"])
    assert signing.verify_manifest_signature(
        parsed.manifest_bytes, parsed.signature_bytes, public_key_b64=pub_b64
    )
    assert parsed.manifest["package_id"] == pkg["public_id"]
    assert parsed.manifest["centre_id"] == centre["public_id"]
    assert parsed.manifest["assignment_id"] == a_pub

    # Verify raw container contains zero plaintext question text, correct_option, or Shamir/signing secrets
    assert b"correct_option" not in raw_bytes
    assert b"SSS1:" not in raw_bytes
    assert test_env["PACKAGE_SIGNING_PRIVATE_KEY_B64"].encode("ascii") not in raw_bytes
    first_q = json.loads(paper.paper_content_json or "[]")[0]
    assert first_q["text"].encode("utf-8") not in raw_bytes

    # Independent cryptographic proof (in test): unwrap DEK via Shamir shares & prove AAD fails on wrong context
    shares = [shamir.parse_share(issued_shares[u]) for u in ("admin", "admin2", "admin3")]
    master_priv = shamir.reconstruct_secret(shares, threshold=3, secret_length=32)
    wkb = parsed.wrapped_key_block
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    import base64

    shared = X25519PrivateKey.from_private_bytes(master_priv).exchange(
        X25519PublicKey.from_public_bytes(base64.b64decode(wkb["ephemeral_pub_b64"]))
    )
    kek = envelope._derive_kek(shared)
    aad_ctx = wkb["aad_context"]
    wrap_aad = envelope.serialize_phase3b_aad(aad_ctx, purpose="dek_wrap")
    dek = AESGCM(kek).decrypt(
        base64.b64decode(wkb["wrap_nonce_b64"]),
        base64.b64decode(wkb["wrapped_dek_b64"]),
        wrap_aad,
    )
    payload_aad = envelope.serialize_phase3b_aad(aad_ctx, purpose="paper_payload")
    decrypted_json = AESGCM(dek).decrypt(
        parsed.payload_nonce, parsed.ciphertext, payload_aad
    ).decode("utf-8")
    decrypted_obj = json.loads(decrypted_json)
    assert "correct_option" not in decrypted_json
    assert len(decrypted_obj["questions"]) == 4

    # Moving ciphertext to another centre AAD context MUST fail GCM authentication
    wrong_ctx = dict(aad_ctx)
    wrong_ctx["centre_id"] = "00000000-0000-0000-0000-000000000999"
    wrong_aad = envelope.serialize_phase3b_aad(wrong_ctx, purpose="paper_payload")
    with pytest.raises(InvalidTag):
        AESGCM(dek).decrypt(parsed.payload_nonce, parsed.ciphertext, wrong_aad)

    # 3. Idempotent re-request returns existing v1 (200)
    idem_resp = client.post(
        "/api/admin/packages/generate",
        json={"assignment_public_id": a_pub},
    )
    assert idem_resp.status_code == 200
    assert idem_resp.json()["public_id"] == pkg["public_id"]
    assert idem_resp.json()["version"] == 1
    assert idem_resp.json()["reused_existing"] is True

    # 4. Explicit authorized regenerate supersedes v1 -> v2
    regen = client.post(
        "/api/admin/packages/generate",
        json={
            "assignment_public_id": a_pub,
            "force_regenerate": True,
            "regenerate_reason": "Rotating container after test policy update",
        },
    )
    assert regen.status_code == 201, regen.text
    v2 = regen.json()
    assert v2["version"] == 2
    assert v2["is_current"] is True
    assert v2["wrapped_key_ref"] != pkg["wrapped_key_ref"]

    versions = client.get(f"/api/admin/packages/assignments/{a_pub}/versions").json()
    assert [v["version"] for v in versions] == [2, 1]
    assert versions[1]["status"] == "SUPERSEDED"
    assert versions[1]["is_current"] is False

    # 5. Revoke v2 requires reason, marks REVOKED + not current
    assert client.post(
        f"/api/admin/packages/{v2['public_id']}/revoke",
        json={"reason": "no"},
    ).status_code == 422
    rev = client.post(
        f"/api/admin/packages/{v2['public_id']}/revoke",
        json={"reason": "Key rotation emergency revoke"},
    )
    assert rev.status_code == 200
    assert rev.json()["status"] == "REVOKED"
    assert rev.json()["is_current"] is False

    # Audit log integrity verified
    chain = audit.verify_audit_chain(seeded_db)
    assert chain.valid is True


def test_snapshot_mismatch_rejection_concurrent_generation_idor_and_audit_rollback(
    client, seeded_db, monkeypatch, test_env
) -> None:
    centre, assignment, _batch, paper = _setup_assignment(client, seeded_db, test_env, seed=402)
    a_pub = assignment["public_id"]

    # 1. IDOR check: mismatched centre_public_id rejected (404)
    wrong_ctr_gen = client.post(
        "/api/admin/packages/generate",
        json={
            "assignment_public_id": a_pub,
            "centre_public_id": "00000000-0000-0000-0000-000000000001",
        },
    )
    assert wrong_ctr_gen.status_code == 404

    # 2. Concurrent generation without in-process lock yields single DB package
    factory = get_session_factory()
    admin_id = seeded_db.scalar(select(User.id).where(User.username == "admin"))
    results: list[tuple[str, bool]] = []
    barrier = threading.Barrier(2)

    def gen_worker() -> None:
        with factory() as s:
            actor = s.get(User, admin_id)
            assert actor is not None
            barrier.wait()
            p, reused = package_service.generate_package_for_assignment(
                s,
                assignment_public_id=a_pub,
                actor=actor,
                acquire_lock=False,
            )
            results.append((p.public_id, reused))

    t1 = threading.Thread(target=gen_worker)
    t2 = threading.Thread(target=gen_worker)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert len(results) == 2
    assert len({r[0] for r in results}) == 1
    assert sorted(r[1] for r in results) == [False, True]
    assert (
        seeded_db.execute(
            text("SELECT COUNT(*) FROM exam_packages")
        ).scalar_one()
        == 1
    )

    # 3. Snapshot mismatch detection rejects generation & emits PACKAGE_GENERATION_FAILED
    seeded_db.execute(
        text("UPDATE papers SET paper_content_hash = :h WHERE id = :pid"),
        {"h": "0" * 64, "pid": paper.id},
    )
    seeded_db.commit()
    mismatch = client.post(
        "/api/admin/packages/generate",
        json={"assignment_public_id": a_pub},
    )
    assert mismatch.status_code == 409
    assert "Snapshot" in mismatch.json()["detail"]

    # 4. Non-ADMIN access denied (setter 403, anonymous 401)
    login_client(client, test_env["SEED_SETTER1_USERNAME"], test_env["SEED_SETTER1_PASSWORD"])
    assert client.get("/api/admin/packages").status_code == 403
    assert client.post(
        "/api/admin/packages/generate", json={"assignment_public_id": a_pub}
    ).status_code == 403
    client.post("/api/auth/logout")
    assert client.get("/api/admin/packages").status_code == 401

    # 5. Audit failure rolls back package generation cleanly
    seeded_db.execute(
        text("UPDATE papers SET paper_content_hash = :h WHERE id = :pid"),
        {"h": paper.paper_content_hash, "pid": paper.id},
    )
    seeded_db.commit()

    def failing_audit(*args, **kwargs):
        raise RuntimeError("Simulated Stage 3B1 audit failure")

    monkeypatch.setattr("app.services.package_service.record_audit_event", failing_audit)
    admin = seeded_db.scalar(select(User).where(User.username == "admin"))
    assert admin is not None
    with pytest.raises(RuntimeError, match="Simulated Stage 3B1 audit failure"):
        package_service.generate_package_for_assignment(
            seeded_db,
            assignment_public_id=a_pub,
            actor=admin,
            force_regenerate=True,
            regenerate_reason="Audit rollback test",
        )
    seeded_db.rollback()
    assert seeded_db.execute(text("SELECT COUNT(*) FROM exam_packages")).scalar_one() == 1
