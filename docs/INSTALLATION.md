# Installation & Local Development Setup — CYPHER PAPER

This guide walks through setting up, migrating, seeding, testing, and running **CYPHER PAPER** locally on Windows (PowerShell) or Linux/macOS.

---

## 1. Prerequisites

| Component | Verified Requirement | Notes |
|---|---|---|
| **Python** | Python `3.12+` | SQLite 3 bundled; WAL & foreign keys enabled in `backend/app/core/db.py` |
| **Node.js & npm** | Node.js `20+` & `npm` | Verified with Vite `^6.0.3`, TypeScript `~5.6.3`, React `^18.3.1` |
| **Git** | Standard Git client | Never commit `.env`, `*.db`, `certs/`, or `.custodian_shares.json` |

---

## 2. Clone Repository

```bash
git clone https://github.com/Sentinels-MVJCE/Cybersecurity.git
cd Cybersecurity
```

---

## 3. Backend Setup & Dependencies (`backend/`)

### Windows (PowerShell)

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\pip.exe install -r requirements.txt
```

### Linux / macOS

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

---

## 4. Environment Configuration

Copy `.env.example` (standard/central deployment) or `.env.lan.example` (offline centre LAN configuration) to `.env` inside `backend/` or repository root. The backend **fails fast** on startup if required secret variables are missing.

### Critical Environment Variables (Names Only — Generate Strong Random Secrets Locally)

| Variable | Purpose | Requirement |
|---|---|---|
| `DATABASE_URL` | SQLAlchemy DB connection string | Default local SQLite e.g. `sqlite:///./exam_system.db` |
| `JWT_SECRET_KEY` | Signs staff HS256 JWT cookies | Mandatory (`>= 16` chars, use `>= 32` random chars) |
| `JWT_EXPIRE_MINUTES` | JWT lifetime | Default `30` minutes |
| `CENTRE_AUTH_HMAC_KEY` | Keys Base32 auth verifiers, step-up tokens, CBT & device tokens | Mandatory distinct random key |
| `PACKAGE_SIGNING_KEY_ID` | Identifier for active Ed25519 manifest signing key | Mandatory when signing `SEP3B` packages |
| `PACKAGE_SIGNING_PRIVATE_KEY_B64` | Base64 32-byte Ed25519 seed private key | Mandatory (`seed`/signing operations; never stored in SQLite) |
| `PACKAGE_CENTRAL_DIR` | Central `.sep3b` package storage path | Writable runtime path |
| `PACKAGE_CENTRE_DIR` | Downloaded per-centre `.sep3b` store path | Writable runtime path |
| `BACKUP_STORAGE_DIR` | Encrypted CBT answer backups directory | Writable runtime path |
| `SYNC_EXPORT_DIR` | Exported post-exam signed `SyncBundle` directory | Writable runtime path |
| `EVIDENCE_STORAGE_DIR` | AES-256-GCM investigation evidence vault directory | Writable runtime path outside static roots |
| `SEED_ADMIN_PASSWORD` / `SEED_SETTER1_PASSWORD` / `SEED_SETTER2_PASSWORD` / `SEED_ADMIN2..5_PASSWORD` | Initial account credentials used exclusively by `scripts/seed.py` | Required only when running `scripts/seed.py` (`demo_seed.py` generates ephemeral secrets) |

---

## 5. Initialize Database & Run Alembic Migrations

Apply all 17 ordered migrations (`0001` through `0017_alert_acknowledgements`) before starting the API or seeding:

```powershell
cd backend
.\.venv\Scripts\alembic.exe upgrade head
```

Verify current revision:

```powershell
.\.venv\Scripts\alembic.exe current
```

---

## 6. Seed Sample Data (Choose One Mode)

### Option A: Ephemeral Hackathon Demo Environment (Recommended for Quick Demo)

Generates dynamic per-run credentials, 5 custodian Shamir shares, 2 setters, 20 questions, batch, centre, verified `SEP3B` package, enrolled workstation, `V1-...` code, and candidates, printing instructions once to the console:

```powershell
cd backend
.\.venv\Scripts\python.exe scripts\demo_seed.py --reset
```

### Option B: Standard Configurable Seed

Uses `SEED_*` passwords from `.env` cleanly and writes custodian Shamir shares once to gitignored `.custodian_shares.json`:

```powershell
cd backend
.\.venv\Scripts\python.exe scripts\seed.py
```

---

## 7. Frontend Build & Development (`frontend/`)

```powershell
cd frontend
npm.cmd install
npm.cmd run build
```

Building produces `frontend/dist/` containing zero external CDNs. Once built, FastAPI serves the entire UI and REST API together on a single port!

*(Optional hot-reload UI dev mode: run `npm.cmd run dev` inside `frontend/` alongside the Uvicorn backend.)*

---

## 8. Run CYPHER PAPER Combined Server

> **Important:** Always run **one** Uvicorn worker (`--workers 1` or default without `--workers > 1`) so Phase 3C in-memory decrypted paper handles and Shamir shares remain consistent in process RAM.

```powershell
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` in your browser (interactive FastAPI OpenAPI docs: `http://127.0.0.1:8000/docs`).

---

## 9. Running Verification Test Suites

```powershell
# Backend test suite (pytest)
cd backend
.\.venv\Scripts\pytest.exe -v

# Frontend unit/UI suite (Vitest + React Testing Library)
cd ..\frontend
npm.cmd run test

# Production TypeScript + Vite bundle verification
npm.cmd run build
```
