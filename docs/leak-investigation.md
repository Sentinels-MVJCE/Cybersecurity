# ExamShield Leak Detection and Investigation (`TASK 5`)

## Purpose and Scope
The **Leak Detection and Investigation** subsystem gives **ADMIN** users structured tools to analyze suspected leaked material, trace question provenance, preserve encrypted evidence, and manage incident workflows cleanly—**without automating accusations, punishment, account suspension, or paper unlocking**.

- **Authority:** `ADMIN` only (no extra Security Officer role or login). Setters and candidates receive HTTP `403` / `401` on all `/api/admin/investigations/*` endpoints and alerts.
- **Authoritative Lock Separation:** The investigation module **never** locks or unlocks examination papers. Marking a case `FALSE_ALARM` or `RESOLVED` only closes the investigation workflow; unlocking a `LEAK_LOCKED` paper still strictly requires the existing Share-Tripwire replacement-question approval or false-alarm paper-unlock workflow (with TOTP step-up).

---

## 1. Leak Detection Engine

All matching executes in memory against stored question records and `QuestionVersionFingerprint` entries. **Matching never decrypts sealed exam packages, never touches custodian Shamir shares, never modifies question records, and never exposes answer keys.**

### A. Exact Fingerprint Match (`EXACT_HASH`)
1. Normalize text using Unicode `NFKC`, lowercase, collapse whitespace runs, and trim.
2. Compute SHA-256 of normalized question stem (`normalized_text_sha256`) and optional canonical options payload (`normalized_full_sha256`).
3. New question versions created via Setter submission, Setter edit, Admin step-up paper insert, or Admin step-up paper edit automatically record a `QuestionVersionFingerprint` (`version_number = 1, 2, ...`).
4. **Legacy Versions:** Question versions created before Task 5 have no fingerprint row. The engine reports `version_fingerprint_status = "NOT AVAILABLE"` (`version_number = null`) and **never fabricates historical fingerprints**.

### B. Near Match (`NEAR_CHAR`, `NEAR_TOKEN_SET`, `NEAR_OPTION`)
- **Punctuation Stripping:** Punctuation is stripped **only** during near-match comparison so exact hashes remain faithful to punctuation differences.
- **Methods (`difflib.SequenceMatcher` + token-set overlap):**
  - `NEAR_CHAR`: Normalized character-sequence similarity (`[0, 1]`).
  - `NEAR_TOKEN_SET`: Token-set Jaccard / Dice-style overlap + token sequence comparison to catch reordered sentences or clause swaps.
  - `NEAR_OPTION`: Greedy best-pair option text comparison when 1–4 options are supplied, identifying stems where options were lightly edited.
- **Threshold:** Controlled by `LEAK_NEAR_MATCH_THRESHOLD` (default `0.65`). A similarity score is an investigative indicator only, never proof.

### C. Candidate-Variant Permutation Match (`VARIANT_PERMUTATION` / `CANDIDATE_VARIANT` indicator)
- **Permutations Only:** Phase 3D candidate variants (`CandidateVariant`) persist **only** shuffled question ID orders (`question_order_json`) and per-question option orders (`option_orders_json`, e.g. `["C","A","D","B"]`). **Wording variants do not exist in this architecture.**
- **Method:** When 4 suspected options are submitted, each option is mapped back to the original question's `A–D` options to infer the displayed permutation order. That order (and optional 1-based `question_position`) is compared against persisted candidate variants for papers containing the matched question.
- **Combinatorial Weakness Warning (`4! = 24`):** Because a 4-option question has only $4! = 24$ permutations, multiple candidates commonly share identical option orders in any centre cohort. Every match explicitly returns `candidate_match_count` vs `candidate_pool_count`, a `4! = 24` warning banner, `indicator_label = "SUSPECTED_SOURCE"` (never `"CONFIRMED_LEAKER"`), and `"Suspected, not proven"`.

---

## 2. Provenance Separation & Missing Data
Provenance (`GET /api/admin/investigations/provenance/questions/{question_public_id}` and incident detail) strictly separates activities and never merges roles:
- **Creator** (`author_user_id`, `created_via`, acting session, IP, device hint)
- **Last Editor** (latest `EDIT` entry in `question_edit_history`)
- **Approver** (`reviewed_by`, `reviewed_at`)
- **Version History**, **Papers**, **Centre Assignments**, **Packages & Distributions**, **Candidate Recipients** (`CandidateVariant` count/status), **Share-Tripwire Reports**, and **Related Audit Events**.
- Missing attribution on pre-step-up / legacy questions explicitly displays `"NOT AVAILABLE"`.

---

## 3. Share-Tripwire Post-Lock Integration
- A post-commit hook (`investigation_service.create_case_for_leak_report_safe`) creates **at most one** `LeakInvestigationCase` per `LeakReport` (enforced by unique constraint on `leak_report_id`).
- `CANDIDATE_CLICK` reports initialize as `NEEDS_INVESTIGATION`; `SHARE_CLICK` and `ADMIN_MANUAL` initialize as `NEW`.
- **Non-Blocking Guarantee:** Any exception in the post-lock hook logs an `INVESTIGATION_CASE_HOOK_FAILED` admin alert and **never blocks, delays, or rolls back the exam paper lock**.

---

## 4. Investigation Status Workflow & Step-Up
- Valid states: `NEW`, `NEEDS_INVESTIGATION`, `UNDER_INVESTIGATION`, `SUSPECTED_SOURCE_IDENTIFIED`, `INSUFFICIENT_EVIDENCE`, `FALSE_ALARM`, `RESOLVED`.
- Transitions follow the backend state machine and append immutable rows to `leak_investigation_status_history`.
- Written reasons (at least 5 characters) are mandatory for `SUSPECTED_SOURCE_IDENTIFIED`, `INSUFFICIENT_EVIDENCE`, `FALSE_ALARM`, `RESOLVED`, and reopening terminal states back to `UNDER_INVESTIGATION`.
- **Admin TOTP Step-Up (`X-Admin-Edit-Token`):** Required for `FALSE_ALARM`, `SUSPECTED_SOURCE_IDENTIFIED`, and `RESOLVED` using `scope_type="INVESTIGATION"` bound strictly to `target_ref == case_public_id`.

---

## 5. Encrypted Evidence Vault & Log Hygiene
- Allowed types: `SUSPECTED_TEXT`, `SCREENSHOT` (`.png`, `.jpg`/`.jpeg`), `DOCUMENT` (`.pdf`, `.txt`), `EXTERNAL_REFERENCE` (validated `http://`/`https://` string stored as text only—never fetched), `NOTE`.
- File uploads validate allowed extension, magic bytes (`\x89PNG...`, `\xff\xd8\xff`, `%PDF-`, UTF-8 `.txt`), size limit (`EVIDENCE_MAX_BYTES`, default 10 MB), and reject path traversal filenames (`..`, slashes, null bytes).
- Binary files and submitted leaked text (`SUSPECTED_TEXT`) are encrypted at rest with **AES-256-GCM + HKDF-SHA256** (`EVIDENCE_HKDF_INFO`) under random UUID filenames inside `EVIDENCE_STORAGE_DIR` (outside web/static roots) with SHA-256 verification on download.
- Evidence is **append-only** (no edit or delete endpoints) and preserved after `FALSE_ALARM` or `RESOLVED` closure. Admin downloads return `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`.
- **Log Hygiene:** Submitted suspected text, leaked content, uploaded bytes, TOTP secrets, and cryptographic keys are **never** written to `LeakInvestigationMatch`, `AuditLog`, or application logs.

---

## 6. Limits & What Indicators Do NOT Prove
- **Off-System Leaks:** Camera photos, verbal dictation, external messaging apps, and memorized questions bypass all digital option/stem permutations.
- **Combinatorial Collisions:** Matching one candidate's option order proves only that the observed ordering matches 1 of 24 possible permutations shared across roughly $\approx N/24$ examinees.
- **No Automated Guilt:** Human review, corroborating evidence, and institutional procedures remain essential before any conclusion is drawn.
