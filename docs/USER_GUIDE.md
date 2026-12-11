# User Guide — CYPHER PAPER

This guide documents role-based workflows across **Admin / Custodian**, **Setter**, and **Candidate** portals, alongside the complete examination paper lifecycle and compromise recovery flow.

---

## 1. End-to-End Examination Paper Lifecycle

```mermaid
flowchart LR
    Draft["1. Setter Authors MCQ (DRAFT / PENDING)"] --> Approve["2. Admin Reviews & Approves (APPROVED)"]
    Approve --> BatchGen["3. Batch Engine + Fairness + Independent Validator"]
    BatchGen --> Assign["4. ExamCentre + ExamSession + Snapshot Assignment"]
    Assign --> Pack["5. Seal SEP3B v1.0 Package (AES-256-GCM + Ed25519)"]
    Pack --> Verify["6. Resumable Centre Download & Verification (READY_FOR_OFFLINE_EXAM)"]
    Verify --> Release["7. Base32 Auth Code + 3-of-5 Shamir RAM Unlock (DECRYPTED)"]
    Release --> CBT["8. Candidate Offline CBT Delivery + Autosave + Submit"]
    CBT --> Sync["9. Signed SyncBundle Export/Import + Post-Exam 3-of-5 Scoring"]
```

---

## 2. Admin & Custodian Workflows (`/admin/*`)

Admins hold unified administration and trustee responsibilities (`/admin` console):

1. **Question & Setter Governance (`/admin/questions`, `/admin/manage`):**
   - Create/activate/deactivate Setter accounts (`SETTER`) and govern curated examination topics.
   - Review `PENDING` submissions, verify uniqueness, approve (`APPROVED`) or reject (`REJECTED`) with feedback, and adjust optional IRT difficulty values (`difficulty_value`).
   - *(Note: Direct paper edits or unlocks require enrolling RFC 6238 TOTP under Admin Step-Up and supplying password + 6-digit OTP to mint a 10-minute `X-Admin-Edit-Token`.)*
2. **Batch Paper Generation (`/admin/papers`):**
   - Create or select a `GenerationConfig` (`total_questions`, `num_papers`, topic quotas, `max_per_setter`, logistic fairness target spread).
   - Launch batch generation; pre-flight checks fail loudly before running if constraints cannot be met. Inspect fairness metrics and independent validator verification results per paper.
3. **Centres, Assignments & `SEP3B` Packaging (`/admin/centres`, `/admin/assignments`, `/admin/packages`):**
   - Register exam centres (immutable uppercase `centre_code`) and enroll seat workstations (`CentreDevice` -> one-time `DEV1_...` token).
   - Create a DST-aware `ExamSession`, bind papers to centres (`CentreExamAssignment`), generate encrypted `.sep3b` packages, start/resume verified centre downloads, verify Ed25519 signatures, and confirm offline readiness.
4. **Secure Centre Key Release (`/admin/secure-release` & `/admin/release`):**
   - Provision a single-use Base32 `V1-...` centre authorization code and candidate roster (`ExamCandidate` passcodes + optional sealed `AnswerKeyPackage`).
   - On exam day: validate the Base32 code, have **3 distinct registered Admin Custodians** log in sequentially to submit their Shamir shares (`SSS1:...`), and click **Unlock / Decrypt in Memory** (`DECRYPTED`).
5. **Live Monitoring, Post-Exam Sync & Scoring (`/admin/cbt-monitor`):**
   - Monitor active candidates, grant audited time extensions, trigger AES-256-GCM answer backups, export signed `SyncBundle` archives from the centre, import/verify into Central DB, review `sync_conflicts`, and unlock sealed answer keys (`now > end_utc`) with 3-of-5 custodian shares.
6. **Incident Containment, Investigation, Quarantine & Recovery:**
   - **Alert Triage (`/admin`):** Filter security alerts (`unacknowledged` default), inspect grouped incidents, and acknowledge processed alerts cleanly without deleting evidence.
   - **Leak Lock & Scope (`/admin`):** Click **Lock paper** manually (written reason) or respond to `SHARE_CLICK` locks (`LEAK_LOCKED`). Configure `LEAK_SETTER_SCOPE` (`PAPER_ONLY`, `SETTER_IN_AFFECTED_PAPERS`, `SETTER_ALL_QUESTIONS`).
   - **Leak Investigation (`/admin/investigations`):** Submit suspected text/options for NFKC SHA-256 exact match, `difflib` near match, and `4! = 24` variant correlation indicators; inspect separated provenance; store encrypted files/notes in the AES-256-GCM Evidence Vault; confirm compromises (`CONFIRM_LEAK` via Step-Up TOTP).
   - **Quarantine & Recovery (`/admin/compromised-questions`, `/admin/recovery-cases`):** Review `SUSPECTED` / `QUARANTINED` / `PERMANENTLY_BLOCKED` questions, screen derivative flags, request replacements from Setters, approve clean replacements, regenerate `Paper v(N+1)`, choose an active-exam continuity policy, issue fresh `SEP3B` packages, and complete fresh 3-of-5 release.
   - **Setter-Limit Violations & Audit Chain (`/admin/violations`, `/admin/audit`):** Review non-blocking concentration indicators (`QP LEAKED (SUSPECTED)`) and verify end-to-end SHA-256 `AuditLog` hash chain continuity.

---

## 3. Question Replacement & Examination Recovery Workflow

```mermaid
flowchart TD
    ConfirmLeak["1. Admin Confirms Compromise (Step-Up TOTP -> QUARANTINED / PERMANENTLY_BLOCKED)"] --> AutoCase["2. Auto-Create Idempotent ExamRecoveryCase (REC-YYYY-NNNN)"]
    AutoCase --> ReqRep["3. Admin Dispatches SetterReplacementRequest"]
    ReqRep --> SetterCreate["4. Setter Submits Linked Replacement Question (Duplicate-Screened)"]
    SetterCreate --> AdminReview["5. Admin Step-Up Approves Replacement (Self-Approval Blocked)"]
    AdminReview --> Regen["6. Regenerate Immutable Paper v(N+1) + Independent Validator"]
    Regen --> Package["7. Select Exam Continuity Policy + Issue Fresh SEP3B v(N+1) Packages"]
    Package --> FreshRelease["8. Fresh Release Re-Arm + Base32 Code + 3-of-5 Shamir Unlock -> RECOVERED"]
```

---

## 4. Question Setter Workflows (`/setter/*`)

1. **Manage & Author Questions (`/setter`, `/setter/submit`):**
   - Pick an existing topic or create a new normalized topic inline during authoring.
   - Submit MCQ text, four options (`A-D`), correct answer (`A-D`), and difficulty (`EASY` | `MEDIUM` | `HARD`). Duplicate stems return clear rejection messages without exposing other setters' banks.
   - Edit `DRAFT` or `REJECTED` items (or view restricted quarantine banners when flagged).
2. **Leak Reporting (`Share` Action):**
   - Clicking **Share** reports an idempotent leak lock (`POST /api/leak-reports`) and shares only a decoy reference ID without exposing question text or options.
3. **Replacement Submissions (`/setter/submit` via Replacement Requests):**
   - View assigned non-confidential `SetterReplacementRequest` prompts (without access to evidence vaults or reporter identities) and submit clean linked replacements.
   - Setters **cannot** approve their own replacements or unlock locked papers.

---

## 5. Candidate CBT Terminal Workflows (`/cbt/login` -> `/cbt/exam`)

1. **Authenticate:** Enter `roll_number` and one-time seat passcode (browser sends enrolled `X-Device-Token` and `X-Client-Fingerprint` when enabled).
2. **Take Exam:** Read one deterministically permuted question at a time; navigate safely while selections trigger idempotent monotonic autosaves (`rev #1`, `rev #2`, ...). Answer keys are never sent to the browser.
3. **Submit or Handle Lock:**
   - Click final **Submit Exam** to receive an irreversible submission confirmation receipt (`SUB-...`).
   - If a paper lock occurs mid-session (`423 Locked`), candidate edits pause immediately while all previously saved responses remain preserved in SQLite until Admin recovery & fresh custodian unlock.
