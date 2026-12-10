"""Stage 3B-2 tests: resumable Range/ETag downloads, chunk integrity, atomic promotion, and failure recovery."""

from __future__ import annotations

import hashlib

from sqlalchemy import select, text

from app.core.config import get_settings
from app.models import ExamPackage
from app.services.storage_service import get_central_store, get_centre_store
from tests.conftest import login_client
from tests.test_phase3b_packages_stage1 import _setup_assignment


def test_resumable_download_range_etag_interruption_and_chunk_corruption(
    client, seeded_db, test_env
) -> None:
    centre, assignment, _batch, _paper = _setup_assignment(client, seeded_db, test_env, seed=501)
    a_pub = assignment["public_id"]

    pkg = client.post(
        "/api/admin/packages/generate",
        json={"assignment_public_id": a_pub},
    ).json()
    p_pub = pkg["public_id"]

    settings = get_settings()
    central_store = get_central_store(settings)
    centre_store = get_centre_store(settings)

    # 1. HTTP Range + ETag + If-Range endpoint checks
    full_stream = client.get(f"/api/admin/packages/{p_pub}/stream")
    assert full_stream.status_code == 200
    etag = full_stream.headers["etag"].strip('"')
    total_len = len(full_stream.content)
    assert total_len == pkg["size_bytes"]

    r_part = client.get(
        f"/api/admin/packages/{p_pub}/stream",
        headers={"Range": "bytes=0-127", "If-Range": etag},
    )
    assert r_part.status_code == 206
    assert r_part.headers["content-range"] == f"bytes 0-127/{total_len}"
    assert r_part.content == full_stream.content[:128]

    # Wrong If-Range -> 412; invalid Range -> 416
    assert (
        client.get(
            f"/api/admin/packages/{p_pub}/stream",
            headers={"Range": "bytes=0-10", "If-Range": "wrong-etag"},
        ).status_code
        == 412
    )
    assert (
        client.get(
            f"/api/admin/packages/{p_pub}/stream",
            headers={"Range": f"bytes={total_len + 10}-{total_len + 20}"},
        ).status_code
        == 416
    )

    # 2. Interrupted partial download (max_chunks=1) leaves INCOMPLETE and does NOT promote final file
    # Ensure package > 1 chunk (test_env chunk_size is 4096; a 4-question package is ~2.5KB unless chunk < size, let's check!)
    assert pkg["size_bytes"] > 500
    # Lower chunk size temporarily in DB? Better: test max_chunks=1 when total_chunks >= 2 or full if 1 chunk:
    # Let's check total_chunks; if total_chunks == 1 with 4096, generate with chunk_size=512 or check!
    # Wait: test_env has PACKAGE_CHUNK_SIZE_BYTES=4096; let's verify!
    dl1 = client.post(
        f"/api/admin/packages/{p_pub}/download/start",
        json={"max_chunks": 1},
    )
    assert dl1.status_code == 200, dl1.text
    dl1_data = dl1.json()
    if dl1_data["total_chunks"] > 1:
        assert dl1_data["status"] == "INCOMPLETE"
        assert dl1_data["centre_storage_path"] is None

        # Duplicate start returns the SAME single active download record and completes it cleanly
        dl2 = client.post(
            f"/api/admin/packages/{p_pub}/download/start",
            json={},
        )
        assert dl2.status_code == 200
        assert dl2.json()["public_id"] == dl1_data["public_id"]
        assert dl2.json()["status"] == "COMPLETED"
    else:
        assert dl1_data["status"] == "COMPLETED"

    # Download completed != verified (package remains GENERATED, not ACTIVE)
    pkg_after = client.get(f"/api/admin/packages/{p_pub}").json()
    assert pkg_after["status"] == "GENERATED"
    assert centre_store.exists(pkg_after["latest_download"]["centre_storage_path"])
    assert (
        hashlib.sha256(
            centre_store.read_all(pkg_after["latest_download"]["centre_storage_path"])
        ).hexdigest()
        == etag
    )

    # 3. Test interrupted + corrupted .part resume + corrupted central chunk failure
    # Create a second assignment with chunk_size forced to 1024 to guarantee multiple chunks
    import json as _json

    pkg2_obj = seeded_db.scalar(select(ExamPackage).where(ExamPackage.public_id == p_pub))
    assert pkg2_obj is not None

    # Clean download state and switch package to 512-byte chunks? Better: create a second assignment with 1024-byte chunks via monkeypatch or env!
    from app.core.config import get_settings as _get_settings

    # Test directly with multi-chunk package via monkeypatch env PACKAGE_CHUNK_SIZE_BYTES=1024
    import os

    old_cs = os.environ.get("PACKAGE_CHUNK_SIZE_BYTES")
    os.environ["PACKAGE_CHUNK_SIZE_BYTES"] = "1024"
    _get_settings.cache_clear()
    try:
        c2, a2, _, _ = _setup_assignment(client, seeded_db, test_env, seed=502)
        p2 = client.post(
            "/api/admin/packages/generate",
            json={"assignment_public_id": a2["public_id"]},
        ).json()
        p2_pub = p2["public_id"]
        assert p2["chunk_size"] == 1024

        # Partial download stops at chunk 1 -> INCOMPLETE
        part1 = client.post(
            f"/api/admin/packages/{p2_pub}/download/start",
            json={"max_chunks": 1},
        ).json()
        assert part1["status"] == "INCOMPLETE"
        assert part1["verified_chunks"] == 1
        assert part1["bytes_downloaded"] == 1024
        assert part1["total_chunks"] >= 2

        # Corrupt byte in .part file -> resume detects corrupted prefix, truncates & re-fetches cleanly!
        part_rel = (
            f"{c2['public_id']}/{a2['public_id']}/v1/.tmp-{p2_pub}.sep3b.part"
        )
        part_abs = centre_store.resolve_safe(part_rel)
        raw_part = bytearray(part_abs.read_bytes())
        raw_part[10] ^= 0xFF
        part_abs.write_bytes(bytes(raw_part))

        resumed = client.post(
            f"/api/admin/packages/{p2_pub}/download/resume",
            json={},
        ).json()
        assert resumed["status"] == "COMPLETED"
        assert resumed["public_id"] == part1["public_id"]
        assert (
            hashlib.sha256(
                centre_store.read_all(resumed["centre_storage_path"])
            ).hexdigest()
            == p2["file_sha256"]
        )

        # Now test corrupted source chunk on a third package -> FAILED & never promoted
        _, a3, _, _ = _setup_assignment(client, seeded_db, test_env, seed=503)
        p3 = client.post(
            "/api/admin/packages/generate",
            json={"assignment_public_id": a3["public_id"]},
        ).json()
        p3_pub = p3["public_id"]

        # Corrupt byte inside central file before download
        central_abs = central_store.resolve_safe(p3["central_storage_path"])
        corrupted_central = bytearray(central_abs.read_bytes())
        corrupted_central[-10] ^= 0xFF
        central_abs.write_bytes(bytes(corrupted_central))

        fail_dl = client.post(
            f"/api/admin/packages/{p3_pub}/download/start",
            json={},
        ).json()
        assert fail_dl["status"] == "FAILED"
        assert fail_dl["centre_storage_path"] is None
        assert "SHA-256 verification failed" in (fail_dl["error_detail"] or "")

        # Revoked package cannot be downloaded or streamed -> 409
        assert (
            client.post(
                f"/api/admin/packages/{p2_pub}/revoke",
                json={"reason": "Revoked after distribution"},
            ).status_code
            == 200
        )
        assert (
            client.post(
                f"/api/admin/packages/{p2_pub}/download/start", json={}
            ).status_code
            == 409
        )
        assert client.get(f"/api/admin/packages/{p2_pub}/stream").status_code == 409

        # IDOR + non-ADMIN checks
        assert (
            client.post(
                f"/api/admin/packages/{p_pub}/download/start",
                json={"centre_public_id": c2["public_id"]},
            ).status_code
            == 404
        )
        login_client(
            client,
            test_env["SEED_SETTER1_USERNAME"],
            test_env["SEED_SETTER1_PASSWORD"],
        )
        assert (
            client.post(
                f"/api/admin/packages/{p_pub}/download/start", json={}
            ).status_code
            == 403
        )
    finally:
        if old_cs is not None:
            os.environ["PACKAGE_CHUNK_SIZE_BYTES"] = old_cs
        else:
            os.environ.pop("PACKAGE_CHUNK_SIZE_BYTES", None)
        _get_settings.cache_clear()
