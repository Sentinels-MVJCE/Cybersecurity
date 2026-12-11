# Deployment Guide — CYPHER PAPER

CYPHER PAPER supports two primary deployment topologies preserving the exact same single-container/single-worker architecture:

1. **Combined Docker / Render Web Service Deployment** (Public Demo / Central Control Plane)
2. **Offline Centre LAN HTTPS Deployment** (Isolated Examination Hall Delivery)

*(For exact Render operational steps preserved from deployment verification, also consult [DEPLOY_RENDER.md](../DEPLOY_RENDER.md) and [CENTRE_SERVER_SETUP.md](CENTRE_SERVER_SETUP.md).)*

---

## 1. Combined Container Deployment (`Dockerfile` + Render)

The repository root includes a verified multi-stage `Dockerfile` and `.dockerignore` designed to run CYPHER PAPER as **one combined Docker Web Service**:

- **Stage 1 (`Node.js` Build):** Installs `frontend/package*.json` via `npm ci` and compiles `frontend/dist/` (`npm run build`).
- **Stage 2 (`Python 3.12` Runtime):** Installs `backend/requirements.txt`, copies `backend/` and compiled `frontend/dist/` to the exact static path expected by `backend/app/main.py`, excluding `.env`, `.custodian_shares.json`, `*.db`, keys, and local runtime storage via `.dockerignore`.
- **Startup Behavior:**
  1. Creates `/var/data` subdirectories at runtime.
  2. Executes `alembic upgrade head` from `/app/backend` (halting startup if migrations fail).
  3. Starts Uvicorn on `0.0.0.0:$PORT` with **strictly 1 worker** (`--workers 1`).

---

## 2. Persistent Storage Requirements

Attach a single persistent disk mounted at `/var/data` (or equivalent persistent host volume) and point both SQLite and all five file stores onto that volume so encrypted containers, backups, sync exports, and investigation evidence stay consistent with database rows:

```env
DATABASE_URL=sqlite:////var/data/exam_system.db
PACKAGE_CENTRAL_DIR=/var/data/storage/packages/central
PACKAGE_CENTRE_DIR=/var/data/storage/packages/centre
BACKUP_STORAGE_DIR=/var/data/storage/backups
SYNC_EXPORT_DIR=/var/data/storage/sync
EVIDENCE_STORAGE_DIR=/var/data/storage/evidence
```

> **Snapshot Rule:** Always back up `exam_system.db` together with all five storage directories on `/var/data` atomically. Restoring an outdated DB alongside newer encrypted files (or vice versa) breaks hash integrity checks.

---

## 3. Recommended Production / Render Demo Settings

| Variable | Recommended Value | Rationale |
|---|---|---|
| `APP_DEPLOYMENT_MODE` | `CENTRAL_ONLINE` | Enables central preparation & demo flow (set `OFFLINE_CENTRE` on hall servers). |
| `CORS_ORIGINS` | `https://<your-service>.onrender.com` | Exact service origin (no trailing slash) required for `lan_strict_origin_check`. |
| `LAN_STRICT_ORIGIN_CHECK` | `true` | Blocks cross-origin mutation requests globally (`403`). |
| `COOKIE_SECURE` | `true` | Marks JWT, CBT, & device cookies `Secure` over HTTPS. |
| `COOKIE_SAMESITE` | `lax` | Required for standard same-origin React-to-FastAPI cookie sessions. |
| `TRUST_PROXY_HEADERS` | `true` (behind Render proxy) | Lets staff login & Admin Step-Up extract client IP from `X-Forwarded-For`. |
| `RESTRICT_ADMIN_DURING_EXAM` | `false` (public demo) / `true` (LAN) | Must stay `false` behind public cloud proxies where `request.client.host` sees proxy IP; set `true` on local LAN with `ADMIN_ALLOWED_HOSTS`. |
| `REQUIRE_DEVICE_ENROLMENT` | `false` (open demo) / `true` (hardened LAN) | Enables strict pre-enrolled seat `DEV1_...` workstation authentication. |
| `CANDIDATE_SHARE_ENABLED` | `true` (demo) / `false` (strict prod) | Enables/disables candidate-view Share tripwire button on `/cbt/exam`. |

### Critical Operational Warnings

1. **Single Worker Only:** Never configure horizontal auto-scaling or `uvicorn --workers > 1` with SQLite + RAM release vaults. Reconstructed Shamir keys and decrypted exam handles live strictly inside that worker's process memory.
2. **Custodian Share Capture During First Seed:** `backend/scripts/seed.py` writes shares to `.custodian_shares.json` relative to `/app` (ephemeral container disk, not `/var/data`). Capture/distribute shares immediately out-of-band after seeding and delete the ephemeral file.
3. **Reverse-Proxy IP Bucket Caveat:** Behind a reverse proxy, Admin/Setter login and Step-Up read `X-Forwarded-For` when `TRUST_PROXY_HEADERS=true`, whereas CBT login (`cbt.py`) and Phase 3C release checks (`releases.py`) currently read `request.client.host`. Excess failed attempts from multiple public visitors behind one proxy share that proxy IP's lockout counter (`5 attempts / 300s`).

---

## 4. Offline Examination Centre LAN Setup

For air-gapped exam hall deployment:

1. Generate a dedicated local Root CA + SAN server certificate using `backend/scripts/gen_local_certs.py`.
2. Install **only** `ca-cert.pem` into candidate browser/OS trust stores (keep `ca-key.pem` and `server-key.pem` offline on the centre server).
3. Launch Uvicorn with `--ssl-keyfile` and `--ssl-certfile` bound to the exam VLAN (`APP_DEPLOYMENT_MODE=OFFLINE_CENTRE`, `COOKIE_SECURE=true`, `REQUIRE_DEVICE_ENROLMENT=true`, `RESTRICT_ADMIN_DURING_EXAM=true`).
4. Disable outbound internet routing once packages, candidate rosters, and NTP time sync are finalized ([CENTRE_SERVER_SETUP.md](CENTRE_SERVER_SETUP.md)).
