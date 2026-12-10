"""FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import admin, auth, questions, topics
from app.core.config import get_settings


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Fail fast on startup if required secret environment variables are missing.
    get_settings()
    yield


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
    return app


app = create_app()
