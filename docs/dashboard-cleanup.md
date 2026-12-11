# Admin Dashboard Alert Triage, Stuck Lock Resolution & Demo Reset Guide

## 1. Non-Destructive Alert Triage (Immutable Evidence Policy)

ExamShield never deletes or mutates `audit_logs`, `leak_reports`, `leak_investigation_cases`, encrypted evidence, `question_edit_history`, or the audit hash chain (`prev_hash` / `event_hash`).

- Dashboard alert cleanup uses **alert acknowledgements** stored in `alert_acknowledgements` (recording `acknowledged_by`, `acknowledged_at`, and an optional note).
- Acknowledging alerts emits a new hash-chained `ALERT_ACKNOWLEDGED` audit entry and hides those alerts from the default unacknowledged dashboard view without altering any lock or investigation case state.
- Enable **Show acknowledged** or filter by **Event Type** / **Date** on the Admin Dashboard to review historical acknowledged events.
- Sibling events from a single incident (same leak report and paper — e.g. `PAPER_LOCKED`, `SETTER_QUESTIONS_LOCKED`, `LEAK_REPORTED`, `INVESTIGATION_CASE_OPENED`) are grouped into one expandable incident row.

---

## 2. Clearing Stuck Test Locks Properly (No Shortcuts)

When accidental or test Share clicks trigger `LEAK_LOCKED` state, clear them strictly through the audited step-up workflow:

1. **Enroll Admin TOTP First**
   - A `STEPUP_FAILED` alert with `reason_code: TOTP_NOT_ENROLLED` indicates the Admin account has not yet completed RFC 6238 TOTP enrollment.
   - Go to **Setters & Topics / Security Management** (`/admin/manage`) -> **Enroll Admin TOTP**, scan/enter the `otpauth://` secret in an authenticator app, confirm with a valid 6-digit code, and save the 8 one-time recovery codes offline.
2. **Resolve False-Alarm / Test Locks**
   - On `/admin`, expand the **Leak-Response Lock Alert** section.
   - Enter a written reason (`>= 5` characters), e.g., `"Test share click triggered during demo setup"`.
   - Either resolve individually via **Unlock (False Alarm)** or select multiple active locks and use **Bulk False-Alarm Unlock**.
   - Re-enter your Admin password and 6-digit TOTP code (or one-time recovery code) in the step-up prompt.
   - Each lock is resolved independently and emits its own `LEAK_UNLOCK_FALSE_ALARM` audit entry (`one failure never blocks the others`). Resolved locks automatically move into the **History** section.
3. **Regenerate & Fresh Phase 3C Release (If Paper Is Needed Again)**
   - If the paper has centre assignments and is still needed for delivery, confirm updated SEP3B package generation and run a fresh Phase 3C release (new centre authorization code + 3-of-5 custodian shares).

---

## 3. Development-Only Demo Reset (`scripts/reset_demo_data.py`)

For resetting a local hackathon/demo database back to clean seed state before a presentation:

- **Not exposed in the web app:** no API endpoint or UI button can invoke it.
- **Dual guard:** refuses to run unless BOTH `APP_ENV=development` AND `--i-understand` are provided.
- **Automatic off-repo backup:** before deleting the local SQLite database, creates a timestamped SQLite backup outside the repository (default under system temp).
- **Leaves secrets untouched:** `.env` and `.custodian_shares.json` are never modified or overwritten.
- **TOTP re-enrollment notice:** recreating the DB clears `admin_totp_credentials`, `user_sessions`, and `admin_edit_tokens`. An Admin must re-enroll TOTP afterwards before step-up actions.

Example (PowerShell):
```powershell
$env:APP_ENV = "development"
.\backend\.venv\Scripts\python.exe .\scripts\reset_demo_data.py --i-understand
Remove-Item Env:APP_ENV
```
