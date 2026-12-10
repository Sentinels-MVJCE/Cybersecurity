# Phase 1 Architecture — Secure Examination Paper Generation & Leak Detection System

## Overview
Phase 1 establishes the authenticated question-bank workflow, reproducible paper generation, and canonical SHA-256 paper fingerprinting on top of FastAPI, SQLAlchemy 2.x, Alembic, SQLite, and React (Vite).

## Backend Layout
- `backend/app/core/`: Environment-backed configuration (fail-fast on missing secrets), SQLAlchemy engine/session setup, Argon2 + PyJWT authentication, and FastAPI RBAC dependencies.
- `backend/app/models/`: Normalized SQLite schema (`users`, `topics`, `questions`, `papers`, `paper_questions`).
- `backend/app/schemas/`: Pydantic v2 request/response validation contracts.
- `backend/app/services/`:
  - `question_service.py`: Question lifecycle, field validation, and SHA-256 normalized duplicate detection.
  - `paper_generation_service.py`: Pure, FastAPI-independent generator parameterized by `PaperGenerationConfig` and an explicit PRNG seed.
  - `fingerprint_service.py`: Pure, FastAPI-independent canonical JSON manifest builder and SHA-256 verification engine.
- `backend/app/api/`: Thin FastAPI routers translating HTTP requests/cookies to service calls and mapping domain exceptions to HTTP status codes.
- `backend/app/security/`: Empty stub reserved for Phases 5–8 (AES-256-GCM envelope encryption, Shamir 3-of-5 key splitting, watermarking, tamper-evident audit logs).

## Extension Path (Phases 2–8)
- **Phase 2–3**: Scale `topics`, `users`, and `PaperGenerationConfig` (`total_questions=90`, `per_topic_quota=9`, `max_per_setter=6`) without rewriting `paper_generation_service.py`.
- **Phase 4**: Add logistic difficulty/fairness scoring into `PaperGenerationConfig` selection constraints.
- **Phase 5–8**: Implement cryptographic modules inside `backend/app/security/` and hook them into distribution/verification workflows.
