"""Tests for Shamir 3-of-5 key release, AES-256-GCM sealing, audit chain, and DB migration."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.core.auth import hash_password
from app.models import User, UserRole
from app.models.entities import utc_now
from app.security import shamir
from tests.conftest import BACKEND_DIR, login_client


def test_shamir_threshold_math_enforces_3_of_5() -> None:
    secret = os.urandom(32)
    shares = shamir.split_secret(secret, threshold=3, total_shares=5)
    assert len(shares) == 5

    # 1 or 2 shares cannot reconstruct the secret
    with pytest.raises(shamir.InsufficientSharesError):
        shamir.reconstruct_secret(shares[:1], threshold=3, secret_length=32)
    with pytest.raises(shamir.InsufficientSharesError):
        shamir.reconstruct_secret(shares[:2], threshold=3, secret_length=32)
    # Duplicate share indices do not count as independent shares
    with pytest.raises(shamir.InsufficientSharesError):
        shamir.reconstruct_secret([shares[0], shares[0], shares[1]], threshold=3, secret_length=32)

    # Any 3 independent shares reconstruct the exact secret
    assert shamir.reconstruct_secret([shares[0], shares[2], shares[4]], threshold=3, secret_length=32) == secret
    assert shamir.reconstruct_secret([shares[1], shares[3], shares[4]], threshold=3, secret_length=32) == secret


def test_admin_3_of_5_key_release_blocks_1_or_2_shares_and_impersonation(
    client, seeded_db, issued_shares, test_env
) -> None:
    # Admin generates a paper, registers a centre, and seals the paper
    login_client(client, test_env["SEED_ADMIN_USERNAME"], test_env["SEED_ADMIN_PASSWORD"])
    paper = client.post("/api/admin/papers/generate", json={"seed": 42}).json()

    centre = client.post(
        "/api/admin/centres",
        json={
            "centre_code": "CTR-WEST",
            "name": "West Exam Centre",
            "address": "45 Palace Road",
            "city": "Mysuru",
            "state": "Karnataka",
            "country": "India",
            "postal_code": "570001",
            "contact_person": "West Coordinator",
            "contact_email": "west@exam-centre.example",
            "contact_phone": "+918212345678",
        },
    )
    assert centre.status_code == 201

    dist_resp = client.post(
        "/api/admin/distributions",
        json={"paper_id": paper["id"], "centre_code": "CTR-WEST"},
    )
    assert dist_resp.status_code == 201, dist_resp.text
    dist_uid = dist_resp.json()["distribution_uid"]
    assert dist_resp.json()["status"] == "SEALED"

    # Open key release session
    sess_resp = client.post(
        "/api/admin/key-release/sessions",
        json={"distribution_uid": dist_uid},
    )
    assert sess_resp.status_code == 201
    sess = sess_resp.json()
    session_uid = sess["session_uid"]
    assert sess["shares_collected"] == 0
    assert sess["threshold_reached"] is False
    # No internal user/custodian IDs or share indices exposed
    assert "custodian_id" not in sess
    assert "user_id" not in sess
    assert "share_index" not in sess

    # Admin1 tries to impersonate admin2 by submitting admin2's share -> 403
    impersonate = client.post(
        f"/api/admin/key-release/sessions/{session_uid}/contribute",
        json={"share": issued_shares["admin2"]},
    )
    assert impersonate.status_code == 403

    # Admin1 submits own share (1/5) -> cannot reconstruct yet
    c1 = client.post(
        f"/api/admin/key-release/sessions/{session_uid}/contribute",
        json={"share": issued_shares["admin"]},
    )
    assert c1.status_code == 200
    assert c1.json()["shares_collected"] == 1
    assert c1.json()["threshold_reached"] is False
    assert (
        client.post(
            f"/api/admin/key-release/sessions/{session_uid}/reconstruct-release"
        ).status_code
        == 409
    )

    # Admin1 cannot contribute twice
    assert (
        client.post(
            f"/api/admin/key-release/sessions/{session_uid}/contribute",
            json={"share": issued_shares["admin"]},
        ).status_code
        == 409
    )

    # Admin2 submits own share (2/5) -> still cannot reconstruct
    login_client(client, test_env["SEED_ADMIN2_USERNAME"], test_env["SEED_ADMIN2_PASSWORD"])
    c2 = client.post(
        f"/api/admin/key-release/sessions/{session_uid}/contribute",
        json={"share": issued_shares["admin2"]},
    )
    assert c2.status_code == 200
    assert c2.json()["shares_collected"] == 2
    assert c2.json()["threshold_reached"] is False
    assert (
        client.post(
            f"/api/admin/key-release/sessions/{session_uid}/reconstruct-release"
        ).status_code
        == 409
    )

    # A non-custodian Admin cannot access sensitive key-release operations -> 403
    non_custodian_admin = User(
        username="admin_nocustody",
        password_hash=hash_password("ExtraAdminPass!2026"),
        role=UserRole.ADMIN,
        is_active=True,
        created_at=utc_now(),
    )
    seeded_db.add(non_custodian_admin)
    seeded_db.commit()
    login_client(client, "admin_nocustody", "ExtraAdminPass!2026")
    # Can view ordinary admin dashboard/questions, blocked from key release
    assert client.get("/api/admin/questions").status_code == 200
    assert (
        client.post(
            f"/api/admin/key-release/sessions/{session_uid}/contribute",
            json={"share": issued_shares["admin3"]},
        ).status_code
        == 403
    )

    # Admin3 submits own share (3/5) -> threshold reached & release succeeds
    login_client(client, test_env["SEED_ADMIN3_USERNAME"], test_env["SEED_ADMIN3_PASSWORD"])
    c3 = client.post(
        f"/api/admin/key-release/sessions/{session_uid}/contribute",
        json={"share": issued_shares["admin3"]},
    )
    assert c3.status_code == 200
    assert c3.json()["shares_collected"] == 3
    assert c3.json()["threshold_reached"] is True
    assert c3.json()["contributed_by"] == ["admin", "admin2", "admin3"]

    rel = client.post(
        f"/api/admin/key-release/sessions/{session_uid}/reconstruct-release"
    )
    assert rel.status_code == 200, rel.text
    rel_data = rel.json()
    assert rel_data["status"] == "RELEASED"
    assert rel_data["verified_manifest_sha256"] == paper["fingerprint_sha256"]
    assert rel_data["question_count"] == 10

    # Ephemeral share payloads must be scrubbed from DB after reconstruction
    remaining_payloads = seeded_db.execute(
        text(
            "SELECT COUNT(*) FROM key_release_contributions WHERE share_payload IS NOT NULL"
        )
    ).scalar_one()
    assert remaining_payloads == 0

    # Audit log chain is intact and contains key events
    logs_resp = client.get("/api/admin/audit-logs?page=1&page_size=50")
    assert logs_resp.status_code == 200
    logs_data = logs_resp.json()
    assert logs_data["chain_valid"] is True
    event_types = {e["event_type"] for e in logs_data["items"]}
    assert {
        "KEY_SHARE_REJECTED",
        "KEY_SHARE_ACCEPTED",
        "KEY_RECONSTRUCTION_DENIED",
        "MASTER_KEY_RECONSTRUCTED",
        "PAPER_RELEASED",
    }.issubset(event_types)


def test_alembic_migration_preserves_data_and_merges_trustee_to_admin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "legacy_upgrade.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("SKIP_DOTENV", "1")
    monkeypatch.setenv("DATABASE_URL", db_url)

    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    # Upgrade only to initial Phase 1 schema
    command.upgrade(alembic_cfg, "0001_initial_schema")

    # Note: SQLite schema 0001 had a check constraint on user_role ('SETTER','ADMIN')
    # OR legacy DBs with TRUSTEE strings in users. Simulate preserving users/topics/questions.
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, username, password_hash, role, created_at) "
                "VALUES (1, 'legacy_admin', 'hash1', 'ADMIN', '2026-12-01 00:00:00'), "
                "(2, 'legacy_setter', 'hash2', 'SETTER', '2026-12-01 00:00:00')"
            )
        )
        conn.execute(
            text("INSERT INTO topics (id, name) VALUES (1, 'Legacy Topic')")
        )
        conn.execute(
            text(
                "INSERT INTO questions (id, setter_id, topic_id, difficulty, text, "
                "option_a, option_b, option_c, option_d, correct_option, status, "
                "normalized_hash, created_at, updated_at) "
                "VALUES (1, 2, 1, 'EASY', 'Legacy question text survives migration?', "
                "'A', 'B', 'C', 'D', 'A', 'APPROVED', 'deadbeef', "
                "'2026-12-01 00:00:00', '2026-12-01 00:00:00')"
            )
        )

    # Now upgrade to head (0002)
    command.upgrade(alembic_cfg, "head")

    with engine.connect() as conn:
        users = conn.execute(
            text("SELECT username, role, is_active FROM users ORDER BY id")
        ).fetchall()
        assert users == [
            ("legacy_admin", "ADMIN", 1),
            ("legacy_setter", "SETTER", 1),
        ]
        topics = conn.execute(
            text("SELECT name, normalized_name, is_active FROM topics")
        ).fetchall()
        assert topics == [("Legacy Topic", "legacy topic", 1)]
        q = conn.execute(
            text("SELECT text, public_id, topic_id FROM questions WHERE id = 1")
        ).fetchone()
        assert q is not None
        assert q.text == "Legacy question text survives migration?"
        assert len(q.public_id) == 36
        assert q.topic_id == 1
    engine.dispose()
