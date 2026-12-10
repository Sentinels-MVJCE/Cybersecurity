# ExamShield Compromised Question Blocking & Quarantine (`TASK 6`)

## 1. Security States and Allowed Transitions

Questions maintain an independent `security_status` (`ACTIVE`, `SUSPECTED`, `QUARANTINED`, `PERMANENTLY_BLOCKED`, `REPLACED`) enforced by a SQL `CHECK` constraint (`ck_questions_security_status`) and a single authoritative backend service (`backend/app/services/quarantine_service.py`).

### State Machine (`ALLOWED_SECURITY_TRANSITIONS`)
- `ACTIVE -> SUSPECTED` (Share-Tripwire leak report or Admin suspicion escalation)
- `ACTIVE -> REPLACED` (ordinary non-compromise supersession)
- `SUSPECTED -> ACTIVE` (Admin clears false alarm with mandatory written reason + step-up)
- `SUSPECTED -> QUARANTINED` (Admin `CONFIRM_LEAK` action)
- `QUARANTINED -> PERMANENTLY_BLOCKED` (Admin `CONFIRM_LEAK` / escalation or approved replacement)
- `QUARANTINED -> ACTIVE` (ONLY explicit Admin "false alarm" clearance with step-up + mandatory written reason)
- `PERMANENTLY_BLOCKED` and `REPLACED` are terminal; compromised questions in `PERMANENTLY_BLOCKED` can **never** return to `ACTIVE`.

Ordinary question update/approval APIs never accept or reset `security_status`.

---

## 2. `SUSPECTED_POLICY` Behavior
- Configured via `SUSPECTED_POLICY` (`EXCLUDE` by default; `ALLOW` optional).
- `EXCLUDE` (default): `SUSPECTED` questions are excluded alongside `QUARANTINED`, `PERMANENTLY_BLOCKED`, and `REPLACED` across all paper-generation paths.
- `ALLOW`: permits `SUSPECTED` questions to remain in the pool until quarantined, while still blocking `QUARANTINED`, `PERMANENTLY_BLOCKED`, `REPLACED`, or any question with an unreviewed derivative duplicate flag.

---

## 3. Admin Confirmation (`CONFIRM_LEAK`) & Permanent Blocking
- Available on investigation cases in `UNDER_INVESTIGATION` or `SUSPECTED_SOURCE_IDENTIFIED` via `POST /api/admin/investigations/cases/{case_public_id}/confirm-leak`.
- Requires **Admin RBAC**, a valid **Admin Step-Up TOTP token (`X-Admin-Edit-Token`)**, a mandatory written reason (`>= 5` chars), and explicit disposition (`QUARANTINED` or `PERMANENTLY_BLOCKED`).
- Similarity matches and candidate-triggered reports **never** quarantine automatically; `CANDIDATE_CLICK` remains `NEEDS_INVESTIGATION` until an Admin investigates and confirms.
- Idempotent on `(case_id, question_id, disposition)`.

---

## 4. Single Eligibility Gate & Generation Exclusion
Every paper-generation and validation path enforces `quarantine_service.is_question_eligible_for_generation`:
1. `paper_generation_service.generate_paper` (Phase 1 selection + pre-persist DB check inside transaction).
2. `batch_job_service._load_eligible_snapshot` (Phase 2 pool snapshot).
3. `batch_generation_service.check_batch_feasibility` and `validate_batch_independently` (decoupled validator & difficulty/topic shortfall reporting).
4. `batch_job_service.execute_batch_job_in_session` pre-persist check (`assert_questions_eligible_before_persist`, ignoring any cache immediately before writing `Paper`/`PaperQuestion`).
5. Pool cache invalidation (`invalidate_question_pool_cache`) fires on every question/security status mutation.

If eligible counts drop below required quotas, generation fails explicitly naming the topic and difficulty breakdown without padding.

---

## 5. Affected-Paper Handling & Package Revocation
When a compromise is confirmed:
- All papers containing any version of the question are recorded in `compromised_question_affected_papers` with their snapshot state (`GENERATED`, `ASSIGNED`, `PACKAGED`, `DOWNLOADED`, `RELEASED`, `LOCKED`, `COMPLETED`) and audited as `AFFECTED_PAPER_IDENTIFIED`.
- **Unreleased packages** (`GENERATING`, `GENERATED`, `ACTIVE` on un-released / non-completed sessions) are revoked via the existing `PackageStatus.REVOKED` path (`invalidate_readiness_checks` + `PACKAGES_REVOKED`).
- **Existing `LEAK_LOCKED` locks, released papers, completed exams, candidate answers, and submission scores are never modified or deleted.**

---

## 6. Replacement Flow, Duplicate Screening & Setter Restriction View
- New/edited/replacement questions are screened by `screen_question_against_blocked`:
  - **Exact fingerprint/normalized-hash match** against a `QUARANTINED` or `PERMANENTLY_BLOCKED` question is rejected (`409`) and audited (`COMPROMISED_QUESTION_GENERATION_REJECTED`).
  - **Near match** above threshold creates the replacement in `PENDING` with `duplicate_flag_status = "FLAGGED"` (never auto-blocking) and raises an Admin `QUESTION_DERIVATIVE_FLAGGED` alert.
- Replacement approval (`/api/admin/compromised-questions/replacements/{pub}/approve`) requires Admin step-up, mandatory written reason, and cannot proceed while `duplicate_flag_status == "FLAGGED"`. On approval, the replacement becomes `APPROVED`/`ACTIVE` and the original compromised question moves to `PERMANENTLY_BLOCKED`. Replacements are never silently injected into released papers.
- Setters attempting generation checks or viewing restricted items see ONLY their `security_status` badge and the safe message:
  > *"This question is unavailable for examination generation due to a security restriction. Contact Admin if you believe this is an error."*

---

## 7. Forensic Preservation, Audit & Limitations
- Questions, `QuestionVersionFingerprint` rows, `LeakInvestigationEvidence` files/hashes, and `CompromisedQuestionHistory` rows are never deleted or edited via any API (`QUESTION_MARKED_SUSPECTED`, `QUESTION_QUARANTINED`, `QUESTION_PERMANENTLY_BLOCKED`, `QUESTION_REPLACEMENT_CREATED`, `QUESTION_REPLACEMENT_APPROVED`, `QUESTION_REPLACEMENT_REJECTED`, `COMPROMISED_QUESTION_GENERATION_REJECTED`, `AFFECTED_PAPER_IDENTIFIED`). Audit entries contain references, actors, states, and reasons—**never** question text, secrets, keys, or Shamir shares.
- **Explicit Limitation:** **Quarantine prevents future controlled paper generation and unreleased centre use only. It cannot recall, remotely delete, or invalidate printed copies, downloads, camera photographs, or external shares that already occurred prior to blocking.**
