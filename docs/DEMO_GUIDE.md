# Hackathon Demonstration Guide — CYPHER PAPER

This script presents an end-to-end live walkthrough of **CYPHER PAPER** for technical reviewers and hackathon judges using **dynamically generated per-run credentials** (no hardcoded production passwords).

> **Operational Security:** Never hardcode credentials, `.env` secrets, or custodian shares into screenshots, slides, or git commits. Rotate or reset the ephemeral database after public demos.

---

## 1. Prepare a Clean Local Demo Environment

Run from `backend/` after completing [Installation](INSTALLATION.md) (env secrets present in `.env`):

```powershell
cd backend
.\.venv\Scripts\python.exe scripts\demo_seed.py --reset
```

`demo_seed.py --reset`:
- Resets SQLite and runs Alembic migrations to `head` (`0017_alert_acknowledgements`).
- Seeds **5 Admin/Custodian accounts**, **2 Setters**, **20 approved questions**, **1 Batch**, **Centre `DEMO-CTR-01`**, **Verified `SEP3B` package (`READY_FOR_OFFLINE_EXAM`)**, **Enrolled Seat `DEMO-SEAT-01`**, **Base32 `V1-...` auth code**, and **Candidates `DEMO-001` & `DEMO-002`**.
- Generates fresh random passwords, passcodes, workstation token, and Shamir shares (`SSS1:...`), printing them **once** in your terminal session. Keep that terminal visible for the walkthrough steps below.

Start the combined FastAPI + React server (1 worker):

```powershell
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`.

---

## 2. Live Judge Walkthrough (`7–10 Minutes`)

### Act 1 — Custody Split, TOTP Step-Up & Package Readiness (`/admin`)

1. Sign in at `/login` as the primary generated Admin account.
2. Point out the unified **Admin / Trustee** sidebar (`/admin/centres`, `/admin/packages`, `/admin/audit`): zero internal integer DB IDs are leaked on API responses; centres use immutable codes (`DEMO-CTR-01`) and workstations require `CentreDevice` enrolment (`DEMO-SEAT-01`).
3. Navigate to `/admin/packages` and inspect the `.sep3b` v1.0 container verification checks (`Ed25519` manifest signature, `SHA-256` chunk verification, 8-field AAD binding, `READY_FOR_OFFLINE_EXAM`).

### Act 2 — Base32 Authorization + Shamir 3-of-5 In-Memory Release (`/admin/secure-release`)

1. Enter the generated `V1-...` centre authorization code from `demo_seed.py` output (`Validate Auth Code`).
2. Demonstrate that a single Admin **cannot** unlock the paper alone.
3. Have **3 of the 5 custodian accounts** sign in sequentially and submit their `SSS1:<index>:<hex>` shares from `.custodian_shares.json` / seed console output into process RAM.
4. Click **Unlock / Decrypt in Memory** (`DECRYPTED`) — decrypting the paper strictly inside process RAM while keeping disk files encrypted.

### Act 3 — Zero-Answer-Key Offline CBT Delivery (`/cbt/login` -> `/cbt/exam`)

1. Open `/cbt/login` in a private/secondary browser window and sign in as `DEMO-001` using the generated passcode (and `DEMO-SEAT-01` device token if prompted).
2. Answer several questions to demonstrate:
   - Shuffled per-candidate question order and `A–D` option permutation.
   - Single-question API responses containing **zero correct answer flags** (verify in browser DevTools Network tab!).
   - Monotonic revision autosave (`rev #1 -> rev #2`).
3. Submit the exam to display the irreversible receipt (`SUB-...`) — or pause before submit to demo containment in Act 4.

### Act 4 — Leak-Response Lock, Forensics & Quarantine Recovery (`/setter` -> `/admin`)

1. *(Tripwire Containment)* Sign in as a Setter (or Admin) on a question bank view and trigger **Share** (or use **Lock paper** in Paper Details) -> inspect immediate transition to `LEAK_LOCKED`, CBT returning `423 Locked`, in-memory handle wipe, and automatic `AuditLog` hash-chain entry (`LEAK_REPORTED`, `PAPER_LOCKED`, `PACKAGES_REVOKED`).
2. *(Investigation)* Open `/admin/investigations`: paste modified wording or a swapped-option prompt into **Leak Detection** to inspect NFKC exact-match hashes, `difflib` near-match indicators, explicit `4! = 24` variant correlation disclaimer, provenance breakdown, and AES-256-GCM evidence upload.
3. *(Quarantine & Recovery)* Confirm compromise (using Admin **TOTP Step-Up** `X-Admin-Edit-Token`) -> open `/admin/recovery-cases` -> dispatch replacement request to Setter -> submit replacement as Setter -> approve as Admin -> regenerate `Paper v2`, package fresh `SEP3B`, and complete fresh 3-of-5 release.

### Act 5 — Post-Exam Sync, Scoring & Audit Verification (`/admin/cbt-monitor`, `/admin/audit`)

1. In `/admin/cbt-monitor`, export a signed + encrypted `SyncBundle`, inspect/import it into Central DB verification (`imported_audit_logs`, `sync_conflicts`), and show answer-key 3-of-5 scoring gating (`end_utc` check).
2. Open `/admin/audit` to confirm unbroken SHA-256 hash chain verification across every action performed during the demo.
