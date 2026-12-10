# SentinelExam — Secure Examination Paper Generation & Leak Detection System

**Phase 1 Prototype** (Authenticated Question Bank, Reproducible Paper Generation, and SHA-256 Digital Fingerprinting).

## Architecture Overview
- `backend/app/core/`: Environment-backed fail-fast config, SQLite/SQLAlchemy engine, Argon2id password hashing, 30-minute JWT `httpOnly` cookie auth, RBAC dependencies.
- `backend/app/models/`: `users`, `topics`, `questions`, `papers`, `paper_questions`.
- `backend/app/services/`:
  - `question_service.py`: Question lifecycle, field validation, normalized SHA-256 duplicate detection.
  - `paper_generation_service.py`: Pure, framework-independent paper generator parameterized by `PaperGenerationConfig` and recorded PRNG seed.
  - `fingerprint_service.py`: Pure, framework-independent canonical JSON manifest & SHA-256 verification.
- `backend/app/api/`: Thin FastAPI routers (`/api/auth/*`, `/api/me`, `/api/topics`, `/api/questions/*`, `/api/admin/*`).
- `backend/app/security/`: Empty stub with `README.md` reserved for Phases 5–8.
- `frontend/src/`: React (Vite) + React Router dark cybersecurity UI (`pages/`, `components/`, `api/`).

## Quick Start

### 1. Configure Environment Variables
Copy `.env.example` to `.env` and fill in strong secrets (`JWT_SECRET_KEY`, `SEED_*_PASSWORD`). The backend fails fast if secrets are missing.

### 2. Backend Setup & Run
```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\alembic upgrade head
.\.venv\Scripts\python scripts\seed.py
.\.venv\Scripts\uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### 3. Frontend Setup & Run
```powershell
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`.
