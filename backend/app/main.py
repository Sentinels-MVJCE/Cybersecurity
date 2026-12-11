"""FastAPI application entrypoint."""

from __future__ import annotations

import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import (
    admin,
    assignments,
    auth,
    cbt,
    cbt_admin,
    centres,
    investigations,
    leak_reports,
    packages,
    quarantine,
    questions,
    recovery,
    releases,
    stepup,
    topics,
    violations,
)
from app.core.config import get_settings
from app.core.db import get_session_factory
from app.services.batch_job_service import recover_interrupted_jobs
from app.services.release_memory import wipe_all_in_memory_release_state
from app.services.release_service import recover_interrupted_releases
from app.services.violation_detector_service import run_scheduled_violation_scan_safe


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Fail fast on startup if required secret environment variables are missing.
    settings = get_settings()
    with get_session_factory()() as db:
        recover_interrupted_jobs(db)
        recover_interrupted_releases(db)

    stop_event = threading.Event()
    scanner_thread: threading.Thread | None = None
    interval = int(getattr(settings, "violation_scan_interval_seconds", 300) or 0)
    if interval > 0:

        def _periodic_violation_scan() -> None:
            while not stop_event.wait(timeout=interval):
                run_scheduled_violation_scan_safe()

        scanner_thread = threading.Thread(
            target=_periodic_violation_scan,
            name="violation-rescan-worker",
            daemon=True,
        )
        scanner_thread.start()

    try:
        yield
    finally:
        stop_event.set()
        if scanner_thread is not None:
            scanner_thread.join(timeout=1.5)
        wipe_all_in_memory_release_state()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Secure Examination Paper Generation & Leak Detection System",
        version="0.1.0",
        description="Phase 1 Prototype API",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Content-Type",
            "X-Client-Fingerprint",
            "X-Device-Token",
            "X-Admin-Edit-Token",
            "Range",
            "If-Range",
        ],
    )

    @app.middleware("http")
    async def lan_security_headers_and_origin_guard(request: Request, call_next):
        runtime_settings = get_settings()
        if (
            runtime_settings.lan_strict_origin_check
            and request.method in {"POST", "PUT", "PATCH", "DELETE"}
        ):
            origin = request.headers.get("origin")
            if origin and origin not in runtime_settings.cors_origins:
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "Cross-origin mutation blocked by strict LAN origin policy"},
                )
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-ancestors 'none'",
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health", tags=["health"])
    def health_check() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(topics.router)
    app.include_router(questions.router)
    app.include_router(admin.router)
    app.include_router(centres.router)
    app.include_router(assignments.router)
    app.include_router(packages.router)
    app.include_router(releases.router)
    app.include_router(cbt.router)
    app.include_router(cbt_admin.router)
    app.include_router(leak_reports.router)
    app.include_router(stepup.router)
    app.include_router(stepup.alerts_router)
    app.include_router(investigations.router)
    app.include_router(quarantine.router)
    app.include_router(recovery.router)
    app.include_router(violations.router)

    dist_dir = (Path(__file__).resolve().parents[2] / "frontend" / "dist").resolve()
    index_file = dist_dir / "index.html"
    if index_file.is_file():
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.mount(
                "/assets",
                StaticFiles(directory=str(assets_dir)),
                name="frontend-assets",
            )

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> FileResponse:
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not Found")
            if full_path:
                candidate = (dist_dir / full_path).resolve()
                if candidate.is_relative_to(dist_dir) and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(index_file)

    return app


app = create_app()
