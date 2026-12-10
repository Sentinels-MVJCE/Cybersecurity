"""Phase 4 Stage 4-3 Concurrent Load & Recovery Benchmark (100 / 200 / 300 candidates).

Measures real concurrent HTTP/FastAPI/SQLite-WAL question delivery latency, autosave latency,
submission throughput, SQLite BUSY/lock errors, WAL file size, peak Python traced memory, CPU time,
and centre-server crash-recovery time across a warm-up pass + 3 measured runs per concurrency level.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
from datetime import timedelta
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import sys
import tempfile
import time
import tracemalloc

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import SeedSettings, get_settings
from app.core.db import get_session_factory, reset_db_globals
from app.models import Paper, Topic, User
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


def _total_ram_gb() -> float | None:
    if sys.platform.startswith("win"):
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        mem = MEMORYSTATUSEX()
        mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            return round(mem.ullTotalPhys / (1024**3), 2)
    return None


def _hardware_specs() -> dict[str, object]:
    disk = shutil.disk_usage(BACKEND_DIR)
    return {
        "os": platform.platform(),
        "python": platform.python_version(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "ram_gb": _total_ram_gb(),
        "disk_free_gb": round(disk.free / (1024**3), 2),
    }


def run_single_benchmark(
    num_candidates: int, *, workers: int = 16, measure_recovery: bool = True
) -> dict[str, object]:
    """Execute one full concurrent candidate benchmark run and return measured metrics."""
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
            "BACKUP_SAVE_INTERVAL": "500",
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
            assert paper is not None

        from app.main import create_app

        app = create_app()
        admin_client = TestClient(app)

        def _admin_login(u: str, p: str) -> None:
            r = admin_client.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200

        _admin_login("admin", "bench-admin-password")
        c_pub = admin_client.post(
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
        sess = admin_client.post(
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
        admin_client.post(f"/api/admin/assignments/{a_pub}/transition", json={"target_status": "SCHEDULED"})
        pkg = admin_client.post("/api/admin/packages/generate", json={"assignment_public_id": a_pub}).json()
        admin_client.post(f"/api/admin/packages/{pkg['public_id']}/download/start", json={})
        admin_client.post(f"/api/admin/packages/{pkg['public_id']}/verify", json={"target": "centre"})

        raw_code = admin_client.post(
            "/api/admin/releases/auth-codes",
            json={"assignment_public_id": a_pub, "centre_public_id": c_pub},
        ).json()["raw_authorization_code"]
        rel_pub = admin_client.post(
            "/api/admin/releases/validate-code",
            json={"assignment_public_id": a_pub, "centre_public_id": c_pub, "authorization_code": raw_code},
        ).json()["public_id"]
        for u in ["admin", "admin2", "admin3"]:
            _admin_login(u, "bench-admin-password" if u == "admin" else f"bench-{u}-password")
            admin_client.post(f"/api/admin/releases/{rel_pub}/shares", json={"share": shares[u]})
        _admin_login("admin", "bench-admin-password")
        assert admin_client.post(f"/api/admin/releases/{rel_pub}/unlock", json={}).status_code == 200

        roster = [
            {"roll_number": f"B-{i:04d}", "full_name": f"Candidate {i}", "passcode": f"Pin{i:04d}!"}
            for i in range(1, num_candidates + 1)
        ]
        assert (
            admin_client.post(
                "/api/admin/cbt/roster",
                json={"assignment_public_id": a_pub, "centre_public_id": c_pub, "candidates": roster},
            ).status_code
            == 201
        )

        def _simulate_candidate(idx: int) -> tuple[list[float], list[float], int, int]:
            c_delivery: list[float] = []
            c_save: list[float] = []
            c_errors = 0
            c_busy_or_5xx = 0
            roll = f"B-{idx:04d}"
            fp = f"bench-fp-{idx}"
            tc = TestClient(app)
            try:
                r_in = tc.post(
                    "/api/cbt/login",
                    json={
                        "assignment_public_id": a_pub,
                        "centre_code": "CTR-BENCH",
                        "roll_number": roll,
                        "passcode": f"Pin{idx:04d}!",
                    },
                    headers={"X-Client-Fingerprint": fp},
                )
                if r_in.status_code != 200:
                    return c_delivery, c_save, 1, 1 if r_in.status_code >= 500 else 0

                for q_idx in range(4):
                    td0 = time.perf_counter()
                    rq = tc.get(f"/api/cbt/questions/{q_idx}", headers={"X-Client-Fingerprint": fp})
                    c_delivery.append((time.perf_counter() - td0) * 1000.0)
                    if rq.status_code != 200:
                        c_errors += 1
                        if rq.status_code >= 500:
                            c_busy_or_5xx += 1
                        continue
                    q_ref = rq.json()["question_ref"]

                    ts0 = time.perf_counter()
                    rs = tc.post(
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
                    c_save.append((time.perf_counter() - ts0) * 1000.0)
                    if rs.status_code != 200:
                        c_errors += 1
                        if rs.status_code >= 500:
                            c_busy_or_5xx += 1

                r_sub = tc.post(
                    "/api/cbt/submit",
                    json={"client_request_id": f"{roll}-sub"},
                    headers={"X-Client-Fingerprint": fp},
                )
                if r_sub.status_code != 200:
                    c_errors += 1
                    if r_sub.status_code >= 500:
                        c_busy_or_5xx += 1
            except Exception:
                c_errors += 1
                c_busy_or_5xx += 1
            return c_delivery, c_save, c_errors, c_busy_or_5xx

        tracemalloc.start()
        t_wall0 = time.perf_counter()
        t_cpu0 = time.process_time()

        delivery_ms: list[float] = []
        save_ms: list[float] = []
        errors = 0
        busy_or_5xx = 0

        pool_size = min(workers, num_candidates)
        with ThreadPoolExecutor(max_workers=pool_size) as pool:
            for d_list, s_list, err_c, b_c in pool.map(
                _simulate_candidate, range(1, num_candidates + 1)
            ):
                delivery_ms.extend(d_list)
                save_ms.extend(s_list)
                errors += err_c
                busy_or_5xx += b_c

        wall_sec = time.perf_counter() - t_wall0
        cpu_sec = time.process_time() - t_cpu0
        _cur_mem, peak_mem_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        wal_file = db_path.with_name(db_path.name + "-wal")
        wal_size_bytes = wal_file.stat().st_size if wal_file.exists() else 0

        recovery_ms = 0.0
        if measure_recovery:
            tr0 = time.perf_counter()
            wipe_all_in_memory_release_state()
            with get_session_factory()() as db:
                release_service.recover_interrupted_releases(db)
            _admin_login("admin", "bench-admin-password")
            admin_client.post(
                f"/api/admin/releases/{rel_pub}/rearm",
                json={"reason": "Bench restart recovery"},
            )
            raw_c2 = admin_client.post(
                "/api/admin/releases/auth-codes",
                json={"assignment_public_id": a_pub, "centre_public_id": c_pub},
            ).json()["raw_authorization_code"]
            rel2 = admin_client.post(
                "/api/admin/releases/validate-code",
                json={
                    "assignment_public_id": a_pub,
                    "centre_public_id": c_pub,
                    "authorization_code": raw_c2,
                },
            ).json()["public_id"]
            for u in ["admin", "admin2", "admin3"]:
                _admin_login(u, "bench-admin-password" if u == "admin" else f"bench-{u}-password")
                admin_client.post(f"/api/admin/releases/{rel2}/shares", json={"share": shares[u]})
            _admin_login("admin", "bench-admin-password")
            admin_client.post(f"/api/admin/releases/{rel2}/unlock", json={})
            recovery_ms = (time.perf_counter() - tr0) * 1000.0

        total_reqs = len(delivery_ms) + len(save_ms) + num_candidates * 2
        throughput_rps = round(total_reqs / max(wall_sec, 1e-6), 2)

        wipe_all_in_memory_release_state()
        reset_db_globals()
        get_settings.cache_clear()

        return {
            "candidates": num_candidates,
            "workers": pool_size,
            "total_requests": total_reqs,
            "errors": errors,
            "sqlite_busy_or_5xx": busy_or_5xx,
            "error_rate_pct": round((errors / max(1, total_reqs)) * 100.0, 4),
            "wall_time_sec": round(wall_sec, 3),
            "throughput_req_per_sec": throughput_rps,
            "cpu_time_sec": round(cpu_sec, 3),
            "peak_traced_memory_mib": round(peak_mem_bytes / (1024 * 1024), 2),
            "wal_size_kib": round(wal_size_bytes / 1024.0, 2),
            "question_delivery_latency": _stats_ms(delivery_ms),
            "answer_save_latency": _stats_ms(save_ms),
            "centre_recovery_ms": round(recovery_ms, 2),
        }


def run_benchmark_suite(
    levels: tuple[int, ...] = (100, 200, 300),
    runs_per_level: int = 3,
    workers: int = 16,
    warmup_candidates: int = 20,
) -> dict[str, object]:
    """Run warm-up plus multiple measured concurrent runs per concurrency level and compute median/range."""
    warmup = run_single_benchmark(
        warmup_candidates, workers=min(workers, warmup_candidates), measure_recovery=False
    )
    results_by_level: dict[str, object] = {}

    def _med_range(vals: list[float]) -> dict[str, float]:
        return {
            "median": round(statistics.median(vals), 3),
            "min": round(min(vals), 3),
            "max": round(max(vals), 3),
        }

    for level in levels:
        runs = []
        for idx in range(runs_per_level):
            print(
                f"[benchmark] running concurrency={level} pass={idx + 1}/{runs_per_level}...",
                file=sys.stderr,
                flush=True,
            )
            runs.append(
                run_single_benchmark(
                    level, workers=workers, measure_recovery=(idx == runs_per_level - 1)
                )
            )
        results_by_level[str(level)] = {
            "runs": runs,
            "summary": {
                "wall_time_sec": _med_range([float(r["wall_time_sec"]) for r in runs]),
                "throughput_req_per_sec": _med_range(
                    [float(r["throughput_req_per_sec"]) for r in runs]
                ),
                "delivery_p50_ms": _med_range(
                    [float(r["question_delivery_latency"]["p50_ms"]) for r in runs]  # type: ignore[index]
                ),
                "delivery_p95_ms": _med_range(
                    [float(r["question_delivery_latency"]["p95_ms"]) for r in runs]  # type: ignore[index]
                ),
                "delivery_p99_ms": _med_range(
                    [float(r["question_delivery_latency"]["p99_ms"]) for r in runs]  # type: ignore[index]
                ),
                "save_p50_ms": _med_range(
                    [float(r["answer_save_latency"]["p50_ms"]) for r in runs]  # type: ignore[index]
                ),
                "save_p95_ms": _med_range(
                    [float(r["answer_save_latency"]["p95_ms"]) for r in runs]  # type: ignore[index]
                ),
                "save_p99_ms": _med_range(
                    [float(r["answer_save_latency"]["p99_ms"]) for r in runs]  # type: ignore[index]
                ),
                "peak_traced_memory_mib": _med_range(
                    [float(r["peak_traced_memory_mib"]) for r in runs]
                ),
                "wal_size_kib": _med_range([float(r["wal_size_kib"]) for r in runs]),
                "total_errors": sum(int(r["errors"]) for r in runs),
                "total_sqlite_busy_or_5xx": sum(int(r["sqlite_busy_or_5xx"]) for r in runs),
            },
        }

    return {
        "hardware": _hardware_specs(),
        "warmup": warmup,
        "levels": results_by_level,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--suite", action="store_true", help="Run full 100/200/300 3-run suite")
    parser.add_argument(
        "--levels",
        default="100,200,300",
        help="Comma-separated candidate levels when using --suite",
    )
    parser.add_argument("--candidates", type=int, default=100)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--warmup", type=int, default=20)
    args = parser.parse_args()
    if args.suite:
        parsed_levels = tuple(int(x.strip()) for x in args.levels.split(",") if x.strip())
        print(
            json.dumps(
                run_benchmark_suite(
                    levels=parsed_levels,
                    runs_per_level=args.runs,
                    workers=args.workers,
                    warmup_candidates=args.warmup,
                ),
                indent=2,
            )
        )
    else:
        payload = run_single_benchmark(args.candidates, workers=args.workers)
        payload["hardware"] = _hardware_specs()
        print(json.dumps(payload, indent=2))
