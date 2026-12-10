# Installation & Configuration Guide

## Prerequisites
- Python 3.12+ (`backend/.venv`)
- Node.js 20+ & npm (`frontend/`)
- SQLite 3 (bundled with Python; WAL mode and `PRAGMA foreign_keys=ON` enabled in `backend/app/core/db.py`)

## Backend Setup
1. Create a virtual environment in `backend/.venv` and install dependencies (`pip install -r backend/requirements.txt`).
2. Copy `.env.example` (central server) or `.env.lan.example` (offline centre server) to `.env` at the repository root or `backend/.env`.
3. Configure required secret environment variables (application fails fast if missing):
   - `JWT_SECRET_KEY` (minimum 16 characters; use 32+ random characters)
   - `CENTRE_AUTH_HMAC_KEY` (distinct random key for HMAC verifiers, candidate session HMACs, and device token HMACs)
   - `PACKAGE_SIGNING_KEY_ID` and `PACKAGE_SIGNING_PRIVATE_KEY_B64` (Ed25519 signing key)
   - Seed credentials (`SEED_ADMIN_PASSWORD`, `SEED_SETTER1_PASSWORD`, `SEED_SETTER2_PASSWORD`, `SEED_ADMIN2..5_PASSWORD`) for `scripts/seed.py`, OR run `scripts/demo_seed.py --reset` which generates ephemeral credentials at runtime.
4. Apply all Alembic migrations (`0001` through `0009`):
   ```powershell
   cd backend
   .\.venv\Scripts\alembic.exe upgrade head
   ```

## Frontend Build (Local Offline Assets Only)
1. Install packages cleanly: `cd frontend; npm.cmd install`.
2. Build static production assets into `frontend/dist/` (`npm.cmd run build`).
3. FastAPI serves `frontend/dist/` directly with zero external CDN, external font, or third-party analytics URLs.

## Key Runtime Flags
| Variable | Purpose | Default |
|---|---|---|
| `APP_DEPLOYMENT_MODE` | `CENTRAL_ONLINE` or `OFFLINE_CENTRE` | `CENTRAL_ONLINE` |
| `COOKIE_SECURE` | Require HTTPS on session/device cookies | `false` (`true` on LAN TLS) |
| `LAN_STRICT_ORIGIN_CHECK` | Enforce `Origin` allowlist on mutating API calls | `false` (`true` on LAN) |
| `REQUIRE_DEVICE_ENROLMENT` | Require active `CentreDevice` token (`X-Device-Token` / cookie) at `/api/cbt/login` | `false` (`true` on hardened LAN) |
| `RESTRICT_ADMIN_DURING_EXAM` | Restrict `/api/admin/*` during `ACTIVE`/`DECRYPTED` exam windows | `false` |
| `ADMIN_ALLOWED_HOSTS` | Allowed IPs/CIDRs/hostnames for Admin access during active exam | `127.0.0.1,::1,localhost,testclient` |
