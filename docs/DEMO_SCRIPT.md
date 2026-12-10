# Hackathon Live Demo Script

## 1. Reset & Seed Ephemeral Demo Environment
Run from `backend/` (creates fresh SQLite DB, 5 custodians, 2 setters, 20 questions, batch, centre `DEMO-CTR-01`, signed SEP3B package verified as `READY_FOR_OFFLINE_EXAM`, enrolled workstation `DEMO-SEAT-01`, auth code, and 2 demo candidates; credentials are generated dynamically and printed once):
```powershell
cd backend
.\.venv\Scripts\python.exe scripts\demo_seed.py --reset
```
Start backend serving the locally built SPA (`http://127.0.0.1:8000` or HTTPS LAN via `gen_local_certs.py`):
```powershell
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

## 2. Walkthrough Steps (5–7 Minutes)
1. **Admin Custody & Package Readiness (`/admin/centres`, `/admin/packages`):**
   - Show unified Admin UI, internal-ID-free cards, SEP3B verification checks, and **Enrolled LAN Workstations** on Centre Detail (`DEMO-SEAT-01`, masked prefix only).
2. **Shamir 3-of-5 Secure Release (`/admin/secure-release`):**
   - Enter the generated `V1-...` centre authorization code.
   - Sign in sequentially with 3 custodian accounts (`admin`, `admin2`, `admin3`) from `.custodian_shares.json` or `demo_seed.py` output to submit shares into RAM, then click **Unlock / Decrypt in Memory** (`DECRYPTED`).
3. **Candidate Offline CBT (`/cbt/login` -> `/cbt/exam`):**
   - Sign in as `DEMO-001` with generated passcode and `DEMO-SEAT-01` token (`X-Device-Token`).
   - Show single-question delivery, shuffled options (zero correct-answer data in API JSON), monotonic autosave (`rev #1 -> rev #2`), and final irreversible submission receipt (`SUB-...`).
4. **Post-Exam Signed Sync & Conflict/Audit Verification (`/admin/cbt-monitor`):**
   - Click **Export Signed Sync Bundle**, then **Import & Verify Bundle**, displaying verified offline audit count (`imported_audit_logs`), **Sync Conflicts Review** table, and `audit_logs` hash chain status (`/admin/audit`).
5. **Post-Exam Answer-Key Scoring (`/admin/cbt-monitor`):**
   - Demonstrate pre-end rejection (`now <= end_utc`), and (once window closes) 3-of-5 custodian scoring reveal.
