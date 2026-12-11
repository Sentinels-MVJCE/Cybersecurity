# Setter-Scoped Leak Lock, Replacement, Paper-Leaked Reporting & Unique Paper Keys

## 1. Purpose and Non-Guilt Precaution

When a question leak is reported via Share click (`SHARE_CLICK`, `CANDIDATE_CLICK`) or manual Admin lock (`ADMIN_MANUAL`), ExamShield executes an atomic single-transaction containment lock. Locking additional questions authored by the same setter is strictly an **investigative precaution (`needs investigation`)**, never proof of guilt or confirmation that the setter leaked the question.

## 2. Configurable Setter Lock Scope (`LEAK_SETTER_SCOPE`)

Administrators can configure `LEAK_SETTER_SCOPE` via environment variable or `GET/PUT /api/admin/settings/leak-setter-scope` (`ADMIN` only):

| Mode | Behaviour | Target Questions | Target Papers |
| --- | --- | --- | --- |
| `PAPER_ONLY` | Locks only the papers containing the reported question. | Reported question -> `LEAKED` / `SUSPECTED`; paper siblings -> `LOCKED` (`security_status` preserved `ACTIVE`). | Papers containing the reported question. |
| `SETTER_IN_AFFECTED_PAPERS` *(default)* | Identifies the author of the leaked question and marks all questions authored by that setter inside any affected paper as `LOCKED` and `SUSPECTED` (`needs investigation`). | All questions by that setter in affected papers -> `LOCKED`/`SUSPECTED` (excluded via `SUSPECTED_POLICY=EXCLUDE`). Other setters stay `ACTIVE`. | Papers containing the reported question **plus** any other non-superseded papers that reuse those newly locked setter questions. Other papers remain untouched. |
| `SETTER_ALL_QUESTIONS` | Escalation precaution marking every non-rejected bank question authored by that setter as `LOCKED`/`SUSPECTED`. | Every non-rejected question by that setter across the bank. | Every non-superseded paper containing any question by that setter. |

All locked papers receive:
- `leak_status = "LEAK_LOCKED"`
- `is_paper_leaked = True` (`"PAPER LEAKED"` badge & Admin report via `GET /api/admin/leak-reports/leaked-papers`)
- In-memory release handles wiped (`released_paper_store`, `share_vault`), unreleased packages & active auth codes/releases revoked (`REVOKED`), CBT delivery/autosave/submit return `423 Locked` while preserving saved answers.
- Audit events: `LEAK_REPORTED`, `PAPER_LOCKED`, `SETTER_QUESTIONS_LOCKED` (recording `setter_id`, `setter_username`, `question_refs`, `count`, `paper_ids`, `scope` — never question text or secrets), and `PACKAGES_REVOKED`.
- Exactly **one** Task 5 `LeakInvestigationCase` is created or linked per incident (idempotent; zero duplicates).

## 3. Replacement Rules & Paper Regeneration

- A locked setter may still submit replacement questions (`POST /api/questions` or `POST /api/questions/replacements`), **only** when targeting a question that is locked in an open recovery case (`ExamRecoveryCase.recovery_status != RECOVERED`). Normal non-replacement submissions from a locked setter are rejected (`403`).
- **One active replacement per locked question**: duplicate concurrent `PENDING` or `APPROVED` replacements for the same target question return `409 Conflict`.
- Replacements must match the original question's `topic_id` and `difficulty` (`422`), pass duplicate/derivative screening against compromised items, and require Admin approval with a valid TOTP step-up token (`X-Admin-Edit-Token`). The original compromised question moves permanently to `PERMANENTLY_BLOCKED`.
- Regeneration (`POST /api/admin/recovery-cases/{id}/regenerate`) always creates a **new immutable Paper version** (`version_number + 1`, `supersedes_paper_id`), never mutating the leaked version in place:
  - **`MINIMAL_CHANGE` *(default)***: keeps all unaffected unlocked (`ACTIVE`) questions unchanged and swaps only locked/replaced questions, then runs independent hard-constraint, fairness, and overlap validation.
  - **Automatic fallback**: if `MINIMAL_CHANGE` violates topic quotas, difficulty distribution, setter caps, or fairness/overlap limits, ExamShield automatically falls back to full regeneration (`FULL_FALLBACK`) and records the violated constraint reason in `validation_report.fallback_reason`.
  - **`FULL`**: rebuilds the paper from the eligible active pool while anchoring approved replacements.

## 4. Exam Continuity Policy

- Fresh SEP3B packages and a fresh Phase 3C release (new centre authorization code + 3-of-5 custodian shares) are required before unlocking.
- `LEAK_LOCKED` clears ONLY when the fresh Phase 3C release transitions to `DECRYPTED`; the superseded leaked paper preserves `is_paper_leaked = True` (`PAPER LEAKED` / `SUPERSEDED`).
- **`RESTART_REQUIRED`**: invalidated prior candidate sessions require restart on the new version while preserving all previous candidate answers, revisions, and backups. **Carrying over answers for unchanged questions is `NOT IMPLEMENTED`** to prevent implicit state merging across mutated exam versions.

## 5. Unique Paper Key & Setter Visibility

- Every paper generation/regeneration site derives a unique non-secret identifier (`unique_paper_key`, format `PAPER-<8HEX>-<12HEX>`), linking superseded versions via `supersedes_paper_key`. It contains zero DEKs, master keys, Shamir shares, or answer keys.
- Admins see `unique_paper_key`, contributing setters (`setter_username (count)`), and per-question `setter_username` + `public_id`.
- Setters see only their own `public_id` and `setter_username`, never numeric DB IDs or other setters.
- Candidates, centres, and decoy external Share payloads never expose setter IDs or `unique_paper_key`.
