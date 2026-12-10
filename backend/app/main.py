"""FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import (
    admin,
    assignments,
    auth,
    cbt,
    cbt_admin,
    centres,
    packages,
    questions,
    releases,
    topics,
)
from app.core.config import get_settings
from app.core.db import get_session_factory
from app.services.batch_job_service import recover_interrupted_jobs
from app.services.release_memory import wipe_all_in_memory_release_state
from app.services.release_service import recover_interrupted_releases


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Fail fast on startup if required secret environment variables are missing.
    get_settings()
    with get_session_factory()() as db:
        recover_interrupted_jobs(db)
        recover_interrupted_releases(db)
    try:
        yield
    finally:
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
        allow_methods=["*"],
        allow_headers=["*"],
    )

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
