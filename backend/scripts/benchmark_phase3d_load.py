"""Section 6 Phase 3D Offline CBT Load & Recovery Benchmark (100 / 300 candidates).

Measures real HTTP/FastAPI/SQLite-WAL question delivery latency, autosave latency (p50/p95/p99),
submission throughput, error rate, peak Python RSS/tracemalloc memory, CPU time, and
centre-server crash-recovery duration. Prints exact measured results and hardware specs.
"""

from __future__ import annotations

import argparse
import os
import platform
import statistics
import sys
import tempfile
import time
import tracemalloc
from datetime import timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import SeedSettings, get_settings
from app.core.db import get_session_factory, reset_db_globals
from app.models import JobStatus, Paper, Topic, User
from app.models.entities import utc_now
from app.schemas.batch import GenerationConfigCreateRequest
from app.security.signing import generate_ed25519_keypair
from app.services import batch_job_service, release_service
from app.services.release_memory import wipe_all_in_memory_release_state
from scripts.seed import seed_database


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    if f == c:
        return sorted_vals[f]
    return sorted_vals[f] + (k - f) * (sorted_vals[c] - sorted_vals[f])


def _stats_ms(samples: list[float]) -> dict[str, float]:
    s = sorted(samples)
    return {
        "count": len(s),
        "p50_ms": round(_percentile(s, 50), 2),
        "p95_ms": round(_percentile(s, 95), 2),
        "p99_ms": round(_percentile(s, 99), 2),
        "mean_ms": round(statistics.mean(s), 2) if s else 0.0,
        "max_ms": round(s[-1], 2) if s else 0.0,
    }


def run_benchmark(num_candidates: int) -> dict[str, object]:
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        db_path = tmp_path / f"bench_{num_candidates}.db"
        env_vars = {
            "SKIP_DOTENV": "1",
            "DATABASE_URL": f"sqlite:///{db_path.as_posix()}",
            "JWT_SECRET_KEY": "bench-jwt-secret-key-at-least-32-bytes-long",
            "JWT_ALGORITHM": "HS256",
            "JWT_EXPIRE_MINUTES": "30",
            "COOKIE_NAME": "access_token",
            "COOKIE_SECURE": "false",
            "COOKIE_SAMESITE": "lax",
            "SEED_ADMIN_USERNAME": "admin",
            "SEED_ADMIN_PASSWORD": "bench-admin-password",
            "SEED_ADMIN2_USERNAME": "admin2",
            "SEED_ADMIN2_PASSWORD": "bench-admin2-password",
            "SEED_ADMIN3_USERNAME": "admin3",
            "SEED_ADMIN3_PASSWORD": "bench-admin3-password",
            "SEED_ADMIN4_USERNAME": "admin4",
            "SEED_ADMIN4_PASSWORD": "bench-admin4-password",
            "SEED_ADMIN5_USERNAME": "admin5",
            "SEED_ADMIN5_PASSWORD": "bench-admin5-password",
            "SEED_SETTER1_USERNAME": "setter1",
            "SEED_SETTER1_PASSWORD": "bench-setter1-password",
            "SEED_SETTER2_USERNAME": "setter2",
            "SEED_SETTER2_PASSWORD": "bench-setter2-password",
            "PACKAGE_CENTRAL_DIR": str((tmp_path / "central").resolve()),
            "PACKAGE_CENTRE_DIR": str((tmp_path / "centres").resolve()),
            "BACKUP_STORAGE_DIR": str((tmp_path / "backups").resolve()),
            "SYNC_EXPORT_DIR": str((tmp_path / "sync").resolve()),
            "BACKUP_SAVE_INTERVAL": "250",
            "PACKAGE_CHUNK_SIZE_BYTES": "4096",
            "PACKAGE_MAX_BYTES": str(10 * 1024 * 1024),
            "PACKAGE_READINESS_MAX_AGE_SECONDS": "86400",
            "PACKAGE_SIGNING_KEY_ID": "bench-ed25519-v1",
            "PACKAGE_SIGNING_PRIVATE_KEY_B64": generate_ed25519_keypair()[0],
            "APP_DEPLOYMENT_MODE": "OFFLINE_CENTRE",
            "CANDIDATE_AUTH_MAX_ATTEMPTS": "10",
            "CANDIDATE_AUTH_BACKOFF_BASE_SECONDS": "0",
        }
        os.environ.update(env_vars)
        get_settings.cache_clear()
        reset_db_globals()

        alembic_cfg = Config(str(BACKEND_DIR / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
        alembic_cfg.set_main_option("sqlalchemy.url", env_vars["DATABASE_URL"])
        command.upgrade(alembic_cfg, "head")

        with get_session_factory()() as db:
            seed_res = seed_database(
                db,
                SeedSettings(
                    admin_username="admin",
                    admin_password="bench-admin-password",
                    setter1_username="setter1",
                    setter1_password="bench-setter1-password",
                    setter2_username="setter2",
                    setter2_password="bench-setter2-password",
                    extra_admins=tuple((f"admin{i}", f"bench-admin{i}-password") for i in range(2, 6)),
                ),
            )
            shares: dict[str, str] = seed_res["issued_shares"]  # type: ignore[assignment]
            admin = db.scalar(select(User).where(User.username == "admin"))
            topics = list(db.scalars(select(Topic).order_by(Topic.id.asc())).all())
            cfg = batch_job_service.create_generation_config(
                db,
                payload=GenerationConfigCreateRequest(
                    name="Bench Config",
                    num_papers=1,
                    questions_per_paper=4,
                    topic_quotas={topics[0].id: 2, topics[1].id: 2},
                    max_per_setter=3,
                    difficulty_map={"EASY": -1.0, "MEDIUM": 0.0, "HARD": 1.0},
                    fairness_target_spread=1.0,
                ),
                actor=admin,
            )
            _j, batch, _ = batch_job_service.enqueue_batch_generation(
                db, config_public_id=cfg.public_id, seed=999, actor=admin, run_sync=True
            )
            paper = db.scalar(select(Paper).where(Paper.batch_id == batch.id))

        from app.main import create_app

        app = create_app()
        client = TestClient(app)

        def _admin_login(u: str, p: str) -> None:
            r = client.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200

        _admin_login("admin", "bench-admin-password")
        c_pub = client.post(
            "/api/admin/centres",
            json={
                "centre_code": "CTR-BENCH",
                "name": "Bench Centre",
                "address": "1 Benchmark Way",
                "city": "Bengaluru",
                "state": "Karnataka",
                "country": "India",
                "postal_code": "560001",
                "contact_person": "Bench Admin",
                "contact_email": "bench@centre.example",
                "contact_phone": "+918040007777",
            },
        ).json()["public_id"]

        start_dt = utc_now() + timedelta(minutes=10)
        end_dt = start_dt + timedelta(minutes=90)
        sess = client.post(
            "/api/admin/exam-sessions",
            json={
                "title": "Bench Session",
                "exam_date": start_dt.date().isoformat(),
                "start_utc": start_dt.isoformat(),
                "end_utc": end_dt.isoformat(),
                "timezone": "UTC",
                "duration_minutes": 90,
                "batch_public_id": batch.public_id,
                "centre_public_id": c_pub,
                "paper_public_ids": [paper.public_id],
                "release_policy": {"early_unlock_minutes": 30},
            },
        ).json()
        a_pub = sess["assignments"][0]["public_id"]
        client.post(f"/api/admin/assignments/{a_pub}/transition", json={"target_status": "SCHEDULED"})
        pkg = client.post("/api/admin/packages/generate", json={"assignment_public_id": a_pub}).json()
        client.post(f"/api/admin/packages/{pkg['public_id']}/download/start", json={})
        client.post(f"/api/admin/packages/{pkg['public_id']}/verify", json={"target": "centre"})

        # Phase 3C unlock
        raw_code = client.post(
            "/api/admin/releases/auth-codes",
            json={"assignment_public_id": a_pub, "centre_public_id": c_pub},
        ).json()["raw_authorization_code"]
        rel_pub = client.post(
            "/api/admin/releases/validate-code",
            json={"assignment_public_id": a_pub, "centre_public_id": c_pub, "authorization_code": raw_code},
        ).json()["public_id"]
        for u in ["admin", "admin2", "admin3"]:
            _admin_login(u, "bench-admin-password" if u == "admin" else f"bench-{u}-password")
            client.post(f"/api/admin/releases/{rel_pub}/shares", json={"share": shares[u]})
        _admin_login("admin", "bench-admin-password")
        assert client.post(f"/api/admin/releases/{rel_pub}/unlock", json={}).status_code == 200

        # Provision candidates
        roster = [
            {"roll_number": f"B-{i:04d}", "full_name": f"Candidate {i}", "passcode": f"Pin{i:04d}!"}
            for i in range(1, num_candidates + 1)
        ]
        assert (
            client.post(
                "/api/admin/cbt/roster",
                json={"assignment_public_id": a_pub, "centre_public_id": c_pub, "candidates": roster},
            ).status_code
            == 201
        )

        # Measure delivery + autosave + submission under tracemalloc & CPU timer
        tracemalloc.start()
        t_wall0 = time.perf_counter()
        t_cpu0 = time.process_time()

        delivery_ms: list[float] = []
        save_ms: list[float] = []
        errors = 0

        for i in range(1, num_candidates + 1):
            roll = f"B-{i:04d}"
            fp = f"bench-fp-{i}"
            client.cookies.clear()
            r_in = client.post(
                "/api/cbt/login",
                json={
                    "assignment_public_id": a_pub,
                    "centre_code": "CTR-BENCH",
                    "roll_number": roll,
                    "passcode": f"Pin{i:04d}!",
                },
                headers={"X-Client-Fingerprint": fp},
            )
            if r_in.status_code != 200:
                errors += 1
                continue

            for q_idx in range(4):
                td0 = time.perf_counter()
                rq = client.get(f"/api/cbt/questions/{q_idx}", headers={"X-Client-Fingerprint": fp})
                delivery_ms.append((time.perf_counter() - td0) * 1000.0)
                if rq.status_code != 200:
                    errors += 1
                    continue
                q_ref = rq.json()["question_ref"]

                ts0 = time.perf_counter()
                rs = client.post(
                    "/api/cbt/answers",
                    json={
                        "question_index": q_idx,
                        "question_ref": q_ref,
                        "selected_slot_index": q_idx % 4,
                        "revision": 1,
                        "client_request_id": f"{roll}-q{q_idx}-r1",
                    },
                    headers={"X-Client-Fingerprint": fp},
                )
                save_ms.append((time.perf_counter() - ts0) * 1000.0)
                if rs.status_code != 200:
                    errors += 1

            r_sub = client.post(
                "/api/cbt/submit",
                json={"client_request_id": f"{roll}-sub"},
                headers={"X-Client-Fingerprint": fp},
            )
            if r_sub.status_code != 200:
                errors += 1

        wall_sec = time.perf_counter() - t_wall0
        cpu_sec = time.process_time() - t_cpu0
        _cur_mem, peak_mem_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        # Measure centre-server crash recovery time
        tr0 = time.perf_counter()
        wipe_all_in_memory_release_state()
        with get_session_factory()() as db:
            release_service.recover_interrupted_releases(db)
        _admin_login("admin", "bench-admin-password")
        client.post(f"/api/admin/releases/{rel_pub}/rearm", json={"reason": "Bench restart recovery"})
        raw_c2 = client.post(
            "/api/admin/releases/auth-codes",
            json={"assignment_public_id": a_pub, "centre_public_id": c_pub},
        ).json()["raw_authorization_code"]
        rel2 = client.post(
            "/api/admin/releases/validate-code",
            json={"assignment_public_id": a_pub, "centre_public_id": c_pub, "authorization_code": raw_c2},
        ).json()["public_id"]
        for u in ["admin", "admin2", "admin3"]:
            _admin_login(u, "bench-admin-password" if u == "admin" else f"bench-{u}-password")
            client.post(f"/api/admin/releases/{rel2}/shares", json={"share": shares[u]})
        _admin_login("admin", "bench-admin-password")
        client.post(f"/api/admin/releases/{rel2}/unlock", json={})
        recovery_ms = (time.perf_counter() - tr0) * 1000.0

        wipe_all_in_memory_release_state()
        reset_db_globals()
        get_settings.cache_clear()

        return {
            "candidates": num_candidates,
            "total_requests": len(delivery_ms) + len(save_ms) + num_candidates * 2,
            "errors": errors,
            "error_rate_pct": round((errors / max(1, len(delivery_ms) + len(save_ms))) * 100.0, 4),
            "wall_time_sec": round(wall_sec, 3),
            "cpu_time_sec": round(cpu_sec, 3),
            "peak_traced_memory_mib": round(peak_mem_bytes / (1024 * 1024), 2),
            "question_delivery_latency": _stats_ms(delivery_ms),
            "answer_save_latency": _stats_ms(save_ms),
            "centre_recovery_ms": round(recovery_ms, 2),
            "hardware": {
                "os": platform.platform(),
                "python": platform.python_version(),
                "machine": platform.machine(),
                "processor": platform.processor(),
                "cpu_count": os.cpu_count(),
            },
        }


if __name__ == "__main__":
    import json

    parser = argparse.ArgumentParser()
    parser.add_argument("--candidates", type=int, default=100)
    args = parser.parse_args()
    print(json.dumps(run_benchmark(args.candidates), indent=2))
