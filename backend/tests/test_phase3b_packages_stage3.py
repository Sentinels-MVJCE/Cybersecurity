"""Stage 3B-3 tests: standalone offline verification, readiness, all negative tamper/replay vectors, secret scan, and migrations."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select, text

from app.core.config import get_settings
from app.models import (
    AuditLog,
    ExamPackage,
    PackageReadinessCheck,
    ReadinessStatus,
    User,
)
from app.security import audit, signing
from app.services import package_verifier, readiness_service
from app.services.package_container import encode_container, parse_container
from app.services.storage_service import get_central_store, get_centre_store
from tests.conftest import BACKEND_DIR, login_client
from tests.test_phase3b_packages_stage1 import _setup_assignment


def _generate_download_and_prepare(client, seeded_db, test_env, seed: int = 601):
    centre, assignment, batch, paper = _setup_assignment(
        client, seeded_db, test_env, seed=seed
    )
    a_pub = assignment["public_id"]
    pkg = client.post(
        "/api/admin/packages/generate",
        json={"assignment_public_id": a_pub},
    ).json()
    dl = client.post(
        f"/api/admin/packages/{pkg['public_id']}/download/start",
        json={},
    ).json()
    assert dl["status"] == "COMPLETED"
    settings = get_settings()
    centre_store = get_centre_store(settings)
    centre_file = centre_store.resolve_safe(dl["centre_storage_path"])
    pub_b64 = signing.derive_public_key_b64(test_env["PACKAGE_SIGNING_PRIVATE_KEY_B64"])
    trusted_keys = {test_env["PACKAGE_SIGNING_KEY_ID"]: pub_b64}
    expected = package_verifier.TrustedPackageMetadata(
        expected_centre_id=centre["public_id"],
        expected_centre_code=centre["centre_code"],
        expected_session_id=assignment["exam_session"]["public_id"],
        expected_assignment_id=a_pub,
        expected_paper_id=paper.public_id,
        expected_batch_id=batch.public_id,
        expected_package_id=pkg["public_id"],
        expected_version=pkg["version"],
        expected_format_version=pkg["format_version"],
        expected_manifest_sha256=pkg["manifest_sha256"],
        expected_content_sha256=pkg["content_sha256"],
        expected_recipient_key_ref=pkg["recipient_key_ref"],
        expected_source_paper_content_hash=pkg["source_paper_content_hash"],
        expected_source_manifest_hash=pkg["source_manifest_hash"],
    )
    return centre, assignment, batch, paper, pkg, dl, centre_file, trusted_keys, expected


def test_offline_verifier_has_no_web_or_db_deps_and_readiness_ready(
    client, seeded_db, test_env
) -> None:
    # Prove standalone module imports neither fastapi nor sqlalchemy
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; from app.services import package_verifier; "
                "assert 'fastapi' not in sys.modules; "
                "assert 'sqlalchemy' not in sys.modules"
            ),
        ],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    centre, assignment, _, _, pkg, _, centre_file, trusted_keys, expected = (
        _generate_download_and_prepare(client, seeded_db, test_env, seed=601)
    )
    p_pub = pkg["public_id"]
    a_pub = assignment["public_id"]

    # Standalone offline verify marks check 11 NOT CHECKED and passes 1..10
    offline_res = package_verifier.verify_package_file(
        package_path=centre_file,
        trusted_public_keys=trusted_keys,
        expected=expected,
        online_status=None,
    )
    assert offline_res.overall_status == "PASS"
    checks_map = {c.name: c for c in offline_res.checks}
    assert checks_map["revocation_and_supersession"].status == "NOT CHECKED"
    assert checks_map["manifest_signature"].status == "PASS"

    # Readiness before online verification -> NOT_READY
    pre_rc = client.post(f"/api/admin/packages/assignments/{a_pub}/readiness", json={})
    assert pre_rc.status_code == 200
    assert pre_rc.json()["status"] == "NOT_READY"

    # Online verify -> PASS, promotes package GENERATED -> ACTIVE
    ver = client.post(
        f"/api/admin/packages/{p_pub}/verify",
        json={"target": "centre"},
    )
    assert ver.status_code == 200
    assert ver.json()["overall_status"] == "PASS"
    assert client.get(f"/api/admin/packages/{p_pub}").json()["status"] == "ACTIVE"

    # Readiness after centre download + verification -> READY_FOR_OFFLINE_EXAM (10 PASS checks)
    rc = client.post(f"/api/admin/packages/assignments/{a_pub}/readiness", json={})
    assert rc.status_code == 200
    rc_data = rc.json()
    assert rc_data["status"] == "READY_FOR_OFFLINE_EXAM"
    assert rc_data["is_valid"] is True
    assert len(rc_data["checks"]) == 10
    assert all(c["status"] == "PASS" for c in rc_data["checks"])


def test_negative_flip_byte_in_ciphertext(client, seeded_db, test_env, tmp_path) -> None:
    _, _, _, _, pkg, _, centre_file, trusted_keys, expected = _generate_download_and_prepare(
        client, seeded_db, test_env, seed=602
    )
    tampered = tmp_path / "flip_ct.sep3b"
    raw = bytearray(centre_file.read_bytes())
    raw[-5] ^= 0x01
    tampered.write_bytes(bytes(raw))

    res = package_verifier.verify_package_file(
        package_path=tampered, trusted_public_keys=trusted_keys, expected=expected
    )
    assert res.overall_status == "FAIL"
    assert any(c.name == "content_sha256" and c.status == "FAIL" for c in res.checks)


def test_negative_flip_byte_in_manifest(client, seeded_db, test_env, tmp_path) -> None:
    _, _, _, _, _, _, centre_file, trusted_keys, expected = _generate_download_and_prepare(
        client, seeded_db, test_env, seed=603
    )
    tampered = tmp_path / "flip_manifest.sep3b"
    raw = bytearray(centre_file.read_bytes())
    # Byte 40 is inside the JSON manifest (header is 31 bytes)
    raw[40] ^= 0x01
    tampered.write_bytes(bytes(raw))

    res = package_verifier.verify_package_file(
        package_path=tampered, trusted_public_keys=trusted_keys, expected=expected
    )
    assert res.overall_status == "FAIL"


def test_negative_flip_each_aad_bound_field(client, seeded_db, test_env, tmp_path) -> None:
    _, _, _, _, _, _, centre_file, trusted_keys, expected = _generate_download_and_prepare(
        client, seeded_db, test_env, seed=604
    )
    parsed = parse_container(centre_file.read_bytes())
    aad_fields = (
        "centre_id",
        "session_id",
        "assignment_id",
        "paper_id",
        "paper_batch_id",
        "package_id",
        "package_version",
        "format_version",
    )
    for idx, field in enumerate(aad_fields):
        wkb = json.loads(parsed.wrapped_key_block_bytes.decode("utf-8"))
        wkb["aad_context"][field] = (
            999 if field == "package_version" else "9.9" if field == "format_version" else "tampered-aad-val"
        )
        new_wkb_bytes = json.dumps(
            wkb, sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
        repacked = encode_container(
            manifest_bytes=parsed.manifest_bytes,
            signature_bytes=parsed.signature_bytes,
            wrapped_key_block_bytes=new_wkb_bytes,
            payload_nonce=parsed.payload_nonce,
            ciphertext=parsed.ciphertext,
            max_bytes=10 * 1024 * 1024,
        )
        tpath = tmp_path / f"aad_{idx}_{field}.sep3b"
        tpath.write_bytes(repacked)
        res = package_verifier.verify_package_file(
            package_path=tpath, trusted_public_keys=trusted_keys, expected=expected
        )
        assert res.overall_status == "FAIL", f"AAD tampering for {field} was not rejected"
        assert any(
            c.name == "encryption_metadata_and_aad" and c.status == "FAIL"
            for c in res.checks
        )


def test_negative_flip_byte_in_signature(client, seeded_db, test_env, tmp_path) -> None:
    _, _, _, _, _, _, centre_file, trusted_keys, expected = _generate_download_and_prepare(
        client, seeded_db, test_env, seed=605
    )
    parsed = parse_container(centre_file.read_bytes())
    sig = bytearray(parsed.signature_bytes)
    sig[0] ^= 0x80
    tampered = tmp_path / "flip_sig.sep3b"
    tampered.write_bytes(
        encode_container(
            manifest_bytes=parsed.manifest_bytes,
            signature_bytes=bytes(sig),
            wrapped_key_block_bytes=parsed.wrapped_key_block_bytes,
            payload_nonce=parsed.payload_nonce,
            ciphertext=parsed.ciphertext,
            max_bytes=10 * 1024 * 1024,
        )
    )
    res = package_verifier.verify_package_file(
        package_path=tampered, trusted_public_keys=trusted_keys, expected=expected
    )
    assert res.overall_status == "FAIL"
    assert any(c.name == "manifest_signature" and c.status == "FAIL" for c in res.checks)


def test_negative_truncate_at_multiple_offsets(client, seeded_db, test_env, tmp_path) -> None:
    _, _, _, _, _, _, centre_file, trusted_keys, expected = _generate_download_and_prepare(
        client, seeded_db, test_env, seed=606
    )
    raw = centre_file.read_bytes()
    for offset in (10, 31, 60, len(raw) // 2, len(raw) - 1):
        trunc = tmp_path / f"trunc_{offset}.sep3b"
        trunc.write_bytes(raw[:offset])
        res = package_verifier.verify_package_file(
            package_path=trunc, trusted_public_keys=trusted_keys, expected=expected
        )
        assert res.overall_status == "FAIL"
        assert any(
            c.name == "completeness_and_format" and c.status == "FAIL"
            for c in res.checks
        )


def test_negative_swap_manifests_between_packages(client, seeded_db, test_env, tmp_path) -> None:
    _, _, _, _, _, _, file_a, trusted_keys, exp_a = _generate_download_and_prepare(
        client, seeded_db, test_env, seed=607
    )
    _, _, _, _, _, _, file_b, _, _ = _generate_download_and_prepare(
        client, seeded_db, test_env, seed=608
    )
    pa = parse_container(file_a.read_bytes())
    pb = parse_container(file_b.read_bytes())

    swapped = tmp_path / "swapped_manifest.sep3b"
    swapped.write_bytes(
        encode_container(
            manifest_bytes=pb.manifest_bytes,
            signature_bytes=pb.signature_bytes,
            wrapped_key_block_bytes=pa.wrapped_key_block_bytes,
            payload_nonce=pa.payload_nonce,
            ciphertext=pa.ciphertext,
            max_bytes=10 * 1024 * 1024,
        )
    )
    res = package_verifier.verify_package_file(
        package_path=swapped, trusted_public_keys=trusted_keys, expected=exp_a
    )
    assert res.overall_status == "FAIL"
    assert any(c.name == "content_sha256" and c.status == "FAIL" for c in res.checks)


def test_negative_replay_superseded_wrong_centre_wrong_assignment_and_revoked(
    client, seeded_db, test_env
) -> None:
    centre, assignment, batch, paper, v1, _, v1_file, trusted_keys, exp_v1 = (
        _generate_download_and_prepare(client, seeded_db, test_env, seed=609)
    )
    a_pub = assignment["public_id"]

    # Wrong centre and wrong assignment expectations fail verification
    wrong_ctr_exp = package_verifier.TrustedPackageMetadata(
        **{**exp_v1.__dict__, "expected_centre_code": "CTR-WRONG"}
    )
    res_wrong_ctr = package_verifier.verify_package_file(
        package_path=v1_file, trusted_public_keys=trusted_keys, expected=wrong_ctr_exp
    )
    assert res_wrong_ctr.overall_status == "FAIL"
    assert any(c.name == "centre_identity" and c.status == "FAIL" for c in res_wrong_ctr.checks)

    wrong_assign_exp = package_verifier.TrustedPackageMetadata(
        **{**exp_v1.__dict__, "expected_assignment_id": "00000000-0000-0000-0000-000000000777"}
    )
    res_wrong_assign = package_verifier.verify_package_file(
        package_path=v1_file, trusted_public_keys=trusted_keys, expected=wrong_assign_exp
    )
    assert res_wrong_assign.overall_status == "FAIL"
    assert any(
        c.name == "assignment_identity" and c.status == "FAIL"
        for c in res_wrong_assign.checks
    )

    # Verify v1 & achieve READY_FOR_OFFLINE_EXAM first
    assert client.post(f"/api/admin/packages/{v1['public_id']}/verify", json={}).status_code == 200
    rc_before = client.post(
        f"/api/admin/packages/assignments/{a_pub}/readiness", json={}
    ).json()
    assert rc_before["status"] == "READY_FOR_OFFLINE_EXAM"

    # Regenerate v2 -> supersedes v1 and invalidates v1 readiness automatically
    v2 = client.post(
        "/api/admin/packages/generate",
        json={
            "assignment_public_id": a_pub,
            "force_regenerate": True,
            "regenerate_reason": "Testing supersession & replay rejection",
        },
    ).json()
    rc_v1_invalidated = seeded_db.scalar(
        select(PackageReadinessCheck).where(
            PackageReadinessCheck.public_id == rc_before["public_id"]
        )
    )
    assert rc_v1_invalidated is not None and rc_v1_invalidated.is_valid is False

    # Replay v1 offline against expected v2 -> FAIL
    exp_v2 = package_verifier.TrustedPackageMetadata(
        **{
            **exp_v1.__dict__,
            "expected_package_id": v2["public_id"],
            "expected_version": 2,
            "expected_manifest_sha256": v2["manifest_sha256"],
            "expected_content_sha256": v2["content_sha256"],
        }
    )
    replay_res = package_verifier.verify_package_file(
        package_path=v1_file, trusted_public_keys=trusted_keys, expected=exp_v2
    )
    assert replay_res.overall_status == "FAIL"
    assert any(c.name == "package_version" and c.status == "FAIL" for c in replay_res.checks)

    # Superseded v1 fails online verify and download
    sup_ver = client.post(f"/api/admin/packages/{v1['public_id']}/verify", json={}).json()
    assert sup_ver["overall_status"] == "FAIL"
    assert client.post(f"/api/admin/packages/{v1['public_id']}/download/start", json={}).status_code == 409

    # Download & verify v2, achieve READY, then revoke v2 -> verify/download/readiness all fail & readiness invalidated
    assert client.post(f"/api/admin/packages/{v2['public_id']}/download/start", json={}).status_code == 200
    assert client.post(f"/api/admin/packages/{v2['public_id']}/verify", json={}).status_code == 200
    assert client.post(f"/api/admin/packages/assignments/{a_pub}/readiness", json={}).json()["status"] == "READY_FOR_OFFLINE_EXAM"

    assert client.post(
        f"/api/admin/packages/{v2['public_id']}/revoke",
        json={"reason": "Compromised courier device"},
    ).status_code == 200
    rev_ver = client.post(f"/api/admin/packages/{v2['public_id']}/verify", json={}).json()
    assert rev_ver["overall_status"] == "FAIL"
    assert client.post(f"/api/admin/packages/{v2['public_id']}/download/start", json={}).status_code == 409
    assert client.post(f"/api/admin/packages/assignments/{a_pub}/readiness", json={}).json()["status"] == "NOT_READY"


def test_secret_leak_scan_logs_db_api_and_storage(client, seeded_db, test_env) -> None:
    _, assignment, _, paper, pkg, dl, centre_file, _, _ = _generate_download_and_prepare(
        client, seeded_db, test_env, seed=610
    )
    client.post(f"/api/admin/packages/{pkg['public_id']}/verify", json={})
    client.post(f"/api/admin/packages/assignments/{assignment['public_id']}/readiness", json={})

    settings = get_settings()
    central_file = get_central_store(settings).resolve_safe(pkg["central_storage_path"])

    secret_markers = [
        test_env["PACKAGE_SIGNING_PRIVATE_KEY_B64"],
        test_env["JWT_SECRET_KEY"],
        "SSS1:",
        "correct_option",
    ]
    # Also scan for actual question text from the paper in container files, logs, and package DB/API
    q_texts = [q["text"] for q in json.loads(paper.paper_content_json or "[]")]

    # 1. Storage files (.sep3b)
    for fpath in (central_file, centre_file):
        raw_text = fpath.read_bytes().decode("latin-1")
        for m in secret_markers + q_texts:
            assert m not in raw_text, f"Secret/plaintext '{m}' leaked into {fpath.name}"

    # 2. Audit logs
    logs = list(seeded_db.scalars(select(AuditLog)).all())
    for entry in logs:
        for m in secret_markers + q_texts:
            assert m not in entry.details_json, f"Secret/plaintext '{m}' leaked in audit log"

    # 3. Phase 3B DB records
    pkg_row = seeded_db.scalar(select(ExamPackage).where(ExamPackage.public_id == pkg["public_id"]))
    assert pkg_row is not None
    serialized_db = (
        (pkg_row.manifest_json or "")
        + (pkg_row.error_detail or "")
        + (pkg_row.wrapped_key_ref or "")
    )
    for m in secret_markers + q_texts:
        assert m not in serialized_db

    # 4. API responses
    api_dump = json.dumps(client.get(f"/api/admin/packages/{pkg['public_id']}").json())
    for m in secret_markers + q_texts:
        assert m not in api_dump
    assert "wrapped_dek_b64" not in api_dump


def test_audit_failure_rolls_back_verify_and_readiness(
    client, seeded_db, monkeypatch, test_env
) -> None:
    _, assignment, _, _, pkg, _, _, _, _ = _generate_download_and_prepare(
        client, seeded_db, test_env, seed=611
    )
    p_pub = pkg["public_id"]
    a_pub = assignment["public_id"]

    def boom(*args, **kwargs):
        raise RuntimeError("Audit failure during readiness/verify")

    admin = seeded_db.scalar(select(User).where(User.username == "admin"))
    assert admin is not None

    monkeypatch.setattr("app.services.readiness_service.record_audit_event", boom)
    with pytest.raises(RuntimeError, match="Audit failure"):
        readiness_service.verify_package_online(
            seeded_db, package_public_id=p_pub, actor=admin
        )
    seeded_db.rollback()
    assert seeded_db.execute(text("SELECT COUNT(*) FROM package_verifications")).scalar_one() == 0

    with pytest.raises(RuntimeError, match="Audit failure"):
        readiness_service.evaluate_assignment_readiness(
            seeded_db, assignment_public_id=a_pub, actor=admin
        )
    seeded_db.rollback()
    assert seeded_db.execute(text("SELECT COUNT(*) FROM package_readiness_checks")).scalar_one() == 0


def test_phase3b_migration_on_phase3a_db_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "phase3a_copy.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    monkeypatch.setenv("SKIP_DOTENV", "1")
    monkeypatch.setenv("DATABASE_URL", db_url)

    alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_cfg, "0004_phase3a1_centres_assignments")
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, username, password_hash, role, is_active, created_at) "
                "VALUES (1, 'admin', 'h', 'ADMIN', 1, '2026-12-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO exam_centres (id, public_id, centre_code, name, address, city, state, country, postal_code, "
                "contact_person, contact_email, contact_phone, is_active, created_at, updated_at) "
                "VALUES (5, 'ctr-p3a-uuid', 'CTR-P3A', 'Phase 3A Centre', '1 Road', 'Pune', 'MH', 'India', '411001', "
                "'Coord', 'c@example.com', '+912012345678', 1, '2026-12-01 00:00:00', '2026-12-01 00:00:00')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO exam_sessions (id, public_id, title, exam_date, start_utc, end_utc, timezone, duration_minutes, created_by, created_at, updated_at) "
                "VALUES (7, 'sess-p3a-uuid', 'Phase 3A Exam', '2027-08-01', '2027-08-01 09:00:00', '2027-08-01 10:30:00', 'UTC', 90, 1, '2026-12-01 00:00:00', '2026-12-01 00:00:00')"
            )
        )

    command.upgrade(alembic_cfg, "head")
    with engine.connect() as conn:
        ctr = conn.execute(
            text("SELECT centre_code FROM exam_centres WHERE id = 5")
        ).fetchone()
        assert ctr is not None and ctr.centre_code == "CTR-P3A"
        pkg_tbl = conn.execute(
            text("SELECT name FROM sqlite_master WHERE type='table' AND name='exam_packages'")
        ).fetchone()
        assert pkg_tbl is not None

    command.downgrade(alembic_cfg, "0004_phase3a1_centres_assignments")
    command.upgrade(alembic_cfg, "head")
    engine.dispose()
