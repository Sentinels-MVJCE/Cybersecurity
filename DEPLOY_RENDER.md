# ExamShield – Render Docker Deployment Guide

This guide deploys **ExamShield** as a single combined Docker **Render Web Service** (FastAPI API + built Vite/React SPA) backed by SQLite WAL and encrypted local artifact storage on a Render Persistent Disk.

---

## 1. Connect Repository & Configure Render Web Service

1. Push branch `deploy/render-demo` (or your target branch) to GitHub.
2. In the Render Dashboard, click **New +** -> **Web Service**.
3. Connect the GitHub repository (`Sentinels-MVJCE/Cybersecurity`) and select the deployment branch.
4. Set **Language / Runtime** to **Docker** (uses the root `Dockerfile` and `.dockerignore`).
5. Set **Root Directory** to repository root (blank / `.`).
6. Choose a **paid instance plan (Starter or higher)** — free instances cannot attach a Persistent Disk.
7. Set **Scaling** to **Manual -> 1 Instance (strictly single-instance, zero autoscaling)**.

> **Why single instance and `--workers 1` are mandatory:**
> ExamShield stores Phase 3C Shamir share-collection sessions (`InMemoryShareVault`), decrypted paper handles (`InMemoryReleasedPaperStore`), the single-writer batch generation `ThreadPoolExecutor`, the `violation-rescan-worker` daemon thread, and question-pool invalidation state inside one Python process, alongside a single-host SQLite WAL database. Multiple instances or multiple Uvicorn workers would split cryptographic memory state and contend on SQLite writes.

---

## 2. Attach Persistent Disk (`/var/data`)

In the Render service settings under **Disks**, attach a Persistent Disk:
- **Name:** `examshield-data`
- **Mount Path:** `/var/data`
- **Size:** `2 GB` (or larger depending on encrypted package and evidence retention needs)

> **CRITICAL RENDER PLATFORM CONSTRAINT:**
> Render's attached persistent disk (`/var/data`) is **NOT accessible** during:
> - Docker image `build` steps
> - Render **Pre-Deploy Commands**
> - Render **One-Off Jobs**
>
> Only the live **running Web Service container** mounts `/var/data`. Therefore:
> - Database schema migrations (`alembic upgrade head`) run automatically at container startup in `CMD` right before Uvicorn starts.
> - First-time database seeding (`scripts/seed.py`) **must** be executed manually once from the **running service's Shell** tab in the Render Dashboard.

---

## 3. Health Check

Set **Health Check Path** in Render -> **Settings**:
- **`/api/health`** (returns HTTP `200` with `{"status":"ok"}`)

---

## 4. Environment Variables (Names Only)

Configure these environment variables in Render -> **Environment** (generate strong unique secrets; **never** reuse `.env.example` placeholders):

### Required Secrets (Backend fails fast or signing fails if missing)
- `JWT_SECRET_KEY` — high-entropy random string (`>= 32` characters recommended; signs session JWTs and derives HKDF keys for TOTP-at-rest and Evidence Vault encryption)
- `CENTRE_AUTH_HMAC_KEY` — distinct high-entropy random secret (`>= 32` characters; keys Phase 3C Base32 centre authorization verifiers)
- `PACKAGE_SIGNING_KEY_ID` — signing key identifier (e.g. `prod-ed25519-2026-01`, `>= 4` chars)
- `PACKAGE_SIGNING_PRIVATE_KEY_B64` — base64-encoded 32-byte raw Ed25519 private key

### Required Seed Passwords (Needed for initial `seed.py` run; keep strong & rotate if desired)
- `SEED_ADMIN_USERNAME`, `SEED_ADMIN_PASSWORD`
- `SEED_ADMIN2_USERNAME`, `SEED_ADMIN2_PASSWORD`
- `SEED_ADMIN3_USERNAME`, `SEED_ADMIN3_PASSWORD`
- `SEED_ADMIN4_USERNAME`, `SEED_ADMIN4_PASSWORD`
- `SEED_ADMIN5_USERNAME`, `SEED_ADMIN5_PASSWORD`
- `SEED_SETTER1_USERNAME`, `SEED_SETTER1_PASSWORD`
- `SEED_SETTER2_USERNAME`, `SEED_SETTER2_PASSWORD`

### Persistent Storage & Database Paths
(Already defaulted in `Dockerfile` to `/var/data`, listed here so Render overrides match if customized)
- `DATABASE_URL` (`sqlite:////var/data/exam_system.db`)
- `PACKAGE_CENTRAL_DIR` (`/var/data/storage/central`)
- `PACKAGE_CENTRE_DIR` (`/var/data/storage/centres`)
- `BACKUP_STORAGE_DIR` (`/var/data/storage/backups`)
- `SYNC_EXPORT_DIR` (`/var/data/storage/sync`)
- `EVIDENCE_STORAGE_DIR` (`/var/data/storage/evidence`)

### Public HTTPS, Cookie, Proxy & Origin Security
Configure the following exact public demo values:

```env
APP_DEPLOYMENT_MODE=CENTRAL_ONLINE
CANDIDATE_SHARE_ENABLED=true
LAN_STRICT_ORIGIN_CHECK=true
COOKIE_SECURE=true
COOKIE_SAMESITE=lax
TRUST_PROXY_HEADERS=true
RESTRICT_ADMIN_DURING_EXAM=false
REQUIRE_DEVICE_ENROLMENT=false
DATABASE_URL=sqlite:////var/data/exam_system.db
```

For `CORS_ORIGINS`, enter the exact Render HTTPS service origin **without a trailing slash**:

```env
CORS_ORIGINS=https://<your-service>.onrender.com
```

Why each setting is configured this way for the public Render demo:
- `CANDIDATE_SHARE_ENABLED=true` — required to demonstrate the candidate Share-Tripwire workflow from `/cbt/exam`. Setter and Admin question Share remains available independently regardless of this flag.
- `LAN_STRICT_ORIGIN_CHECK=true` — enforces exact `Origin` matching on state-changing requests (`POST`, `PUT`, `PATCH`, `DELETE`) and candidate logins; `CORS_ORIGINS` **must** match the exact public Render HTTPS origin (or requests will be rejected with `403`).
- `COOKIE_SECURE=true` and `COOKIE_SAMESITE=lax` — required for `httpOnly` session cookies over HTTPS; works natively on Render when FastAPI serves both `frontend/dist` and `/api/*` on the same origin.
- `RESTRICT_ADMIN_DURING_EXAM=false` — necessary for public Render Admin access during an active exam because the host-restriction check evaluates `request.client.host`, which sees Render's internal proxy address rather than the end user's IP.
- `REQUIRE_DEVICE_ENROLMENT=false` — appropriate for the public hackathon demo unless enrolled-device token authentication is intentionally being tested.

#### Proxy IP Limitation (`TRUST_PROXY_HEADERS=true`)
- When `TRUST_PROXY_HEADERS=true`, Admin/Setter authentication sessions, Step-Up rate limits, question edit history attribution, and investigation rate limits resolve the client IP from the leftmost `X-Forwarded-For` entry.
- **Not all client IP detection is proxy-aware:** current Candidate CBT login (`backend/app/api/cbt.py`) and Phase 3C release attempts (`backend/app/api/releases.py`) still read `request.client.host` directly.
- Consequently, failed CBT login or Phase 3C release-code attempts from different visitors behind Render's proxy share the same proxy-IP lockout counter (`5` attempts / `300` seconds). This is a known limitation for the single-origin Render demo.

### Application Security & Policy Tuning
- `JWT_EXPIRE_MINUTES` (`30`)
- `SUSPECTED_POLICY` (`EXCLUDE`)
- `LEAK_SETTER_SCOPE` (`SETTER_IN_AFFECTED_PAPERS`)
- `VIOLATION_SCAN_INTERVAL_SECONDS` (`300`)
- `STEPUP_TOKEN_TTL_SECONDS` (`600`)
- `LEAK_NEAR_MATCH_THRESHOLD` (`0.65`)

---

## 5. Initial Seeding & Shamir Custodian Share Retrieval (Running Service Shell)

Once the first Render deploy passes `/api/health` and is **Live**:

1. Open the Render Dashboard -> your Web Service -> **Shell**.
2. Confirm `/var/data/exam_system.db` is mounted and migrations reached head:
   ```bash
   cd /app/backend
   alembic current
   python scripts/seed.py
   ```
   Although `seed.py` is idempotent for the master-key ceremony (subsequent runs skip initializing a new ceremony if `MasterKeyConfig` already exists), perform this initial seed **only once** and retrieve the generated shares immediately.

> **CRITICAL CUSTODIAN-SHARE RETRIEVAL WARNING:**
> - `seed.py` writes the five plaintext `SSS1:...` custodian shares to **`/app/.custodian_shares.json`**.
> - `/app/.custodian_shares.json` is stored on the **ephemeral container filesystem (`/app`)**, **NOT** on the persistent `/var/data` disk.
> - **Do not restart, redeploy, or otherwise replace the container before retrieving the shares.** If the container is replaced prior to retrieval, the existing `/var/data/exam_system.db` `MasterKeyConfig` cannot regenerate the original plaintext shares, and the shares **cannot** be recovered from their SHA-256 hashes in the database.
> - Never print or paste actual share tokens into deployment logs, GitHub, or shared chat.

3. Immediately after the first successful seed, retrieve `/app/.custodian_shares.json` securely and distribute the five shares out-of-band (one distinct `SSS1:...` share per Admin custodian: `admin`, `admin2`–`admin5`).
4. Verify that **all five custodians** have safely received and recorded their own individual share before deleting the file.
5. Delete the temporary file from the container filesystem and verify removal:
   ```bash
   rm -f /app/.custodian_shares.json
   ls -la /app/.custodian_shares.json
   ```
   Verify `ls` reports `No such file or directory`.

---

## 6. Configure Demo Accounts & Admin TOTP

1. Open `https://<your-service>.onrender.com/login` in your browser.
2. Sign in with your configured `SEED_ADMIN_USERNAME` and `SEED_ADMIN_PASSWORD`.
3. Navigate to **Setters & Topics** (`/admin/manage`) -> **Enroll Admin TOTP**:
   - Scan the `otpauth://` QR / URI in an authenticator app.
   - Confirm with a 6-digit TOTP code.
   - Save the **8 one-time recovery codes** offline.
4. Optionally create additional Setter accounts or custom topics under **Setters & Topics** (`/admin/manage`).

---

## 7. Verify the Live Deployment

1. **Health Check:** `curl -fsS https://<your-service>.onrender.com/api/health` -> `{"status":"ok"}`.
2. **Cookie Security:** Verify in browser DevTools (`Application` -> `Cookies`) after login that `access_token` has `HttpOnly`, `Secure`, and `SameSite=Lax`.
3. **End-to-End Smoke Flow:**
   - Sign in as `setter1` -> submit a question -> verify `PENDING` status.
   - Sign in as `admin` -> approve the question -> generate a paper (`Paper Generator`) -> verify SHA-256 fingerprint (`Inspect & Verify`).
   - Optionally test Phase 3A/3B/3C release using 3 of the distributed `SSS1:...` custodian shares and verify `/admin/audit` reports `AUDIT CHAIN VERIFIED`.

---

## 8. Consistent Backup of SQLite DB and Storage

Because encrypted exam packages, investigation evidence files, and answer backups store relative file paths and SHA-256 digests in SQLite, **you must back up the database and `/var/data/storage` together**.

From the running service **Shell** (or scheduled Render disk snapshot):
```bash
# 1. Create a consistent online SQLite snapshot without interrupting WAL writes
sqlite3 /var/data/exam_system.db ".backup '/tmp/exam_system.backup.db'"

# 2. Bundle the DB snapshot and encrypted storage together
tar -czf /tmp/examshield-backup-$(date -u +%Y%m%dT%H%M%SZ).tar.gz \
  -C /tmp exam_system.backup.db \
  -C /var/data storage

# 3. Transfer the archive off-host, then remove temporary files from /tmp
rm -f /tmp/exam_system.backup.db
```
Also use **Render Dashboard -> Disks -> Snapshots** to take automated or manual volume snapshots before live demonstrations.
