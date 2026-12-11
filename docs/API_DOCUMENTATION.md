# API Documentation — CYPHER PAPER

Interactive OpenAPI documentation is automatically served by FastAPI when running locally at `/docs` and `/redoc`.  
All **170 API operations across 153 paths** listed below match the live OpenAPI route table registered in `backend/app/main.py`.

---

## Authentication & Request Headers Summary

- **Staff Auth:** `HttpOnly` JWT cookie set by `POST /api/auth/login` (`ADMIN` or `SETTER`).
- **Admin Step-Up Token:** `X-Admin-Edit-Token` header issued by `POST /api/admin/stepup/issue`.
- **Candidate CBT Auth:** `HttpOnly` HMAC cookie set by `POST /api/cbt/login` + `X-Client-Fingerprint` + optional `X-Device-Token`.
- **Resumable Download Headers:** `Range` / `If-Range` / `ETag` on package transfer endpoints.

---

## 1. Health & Authentication (`5` operations)

| Method | Path | Role | Summary |
|---|---|---|---|
| `GET` | `/api/health` | Public | Health check (`{"status": "ok"}`) |
| `POST` | `/api/auth/login` | Public | Staff login (Argon2id + `HttpOnly` JWT cookie + `UserSession`) |
| `POST` | `/api/auth/logout` | Authenticated | Revoke active `UserSession` and clear cookies |
| `POST` | `/api/auth/change-password` | Authenticated | Rotate password and revoke active sessions / edit tokens |
| `GET` | `/api/me` | Authenticated | Return active authenticated user profile & role |

---

## 2. Topics & Question Authoring (`11` operations)

| Method | Path | Role | Summary |
|---|---|---|---|
| `GET` | `/api/topics` | Setter / Admin | List active examination topics |
| `POST` | `/api/topics` | Setter / Admin | Create a normalized topic during authoring |
| `GET` | `/api/admin/topics` | Admin | List all topics |
| `POST` | `/api/admin/topics` | Admin | Admin create topic |
| `PATCH` | `/api/admin/topics/{topic_id}` | Admin | Admin update topic |
| `POST` | `/api/questions` | Setter / Admin | Submit a new question (with normalized duplicate check) |
| `GET` | `/api/questions/mine` | Setter / Admin | List caller's own submitted questions |
| `GET` | `/api/questions/{public_id}` | Setter / Admin | Get question detail (`public_id`, owner-checked for Setters) |
| `PUT` | `/api/questions/{public_id}` | Setter / Admin | Update editable question (`DRAFT`/`REJECTED`) |
| `POST` | `/api/questions/{public_id}/check-availability` | Setter / Admin | Check eligibility / restricted quarantine notice |
| `GET` | `/api/questions/replacement-requests` | Setter / Admin | List replacement requests assigned to caller |
| `POST` | `/api/questions/replacements` | Setter / Admin | Submit replacement question linked via `replaces_question_id` |

*(Total Topics + Question Authoring: 12 operations)*

---

## 3. Admin Bank, Setters, Generation, Key Release & Audit (`22` operations)

| Method | Path | Role | Summary |
|---|---|---|---|
| `GET` | `/api/admin/setters` | Admin | List setter accounts |
| `POST` | `/api/admin/setters` | Admin | Create new setter account |
| `PATCH` | `/api/admin/setters/{username}/status` | Admin | Activate or deactivate setter account |
| `GET` | `/api/admin/questions` | Admin | List complete question bank |
| `GET` | `/api/admin/questions/{question_id}` | Admin | Inspect question details and attribution |
| `POST` | `/api/admin/questions/{question_id}/approve` | Admin | Approve pending question |
| `POST` | `/api/admin/questions/{question_id}/reject` | Admin | Reject pending question with reason |
| `PATCH` | `/api/admin/questions/{question_id}/difficulty-value` | Admin | Update IRT numeric difficulty override |
| `GET` | `/api/admin/generation-configs` | Admin | List batch generation configs |
| `POST` | `/api/admin/generation-configs` | Admin | Create validated versioned generation config |
| `GET` | `/api/admin/jobs` | Admin | List background generation jobs |
| `GET` | `/api/admin/jobs/{job_public_id}` | Admin | Poll generation job status & errors |
| `POST` | `/api/admin/jobs/{job_public_id}/cancel` | Admin | Cancel running generation job |
| `POST` | `/api/admin/batches/generate` | Admin | Trigger constrained Phase 2 batch generation |
| `GET` | `/api/admin/batches` | Admin | List generated paper batches |
| `GET` | `/api/admin/batches/{batch_public_id}` | Admin | Get batch fairness & validator summary |
| `GET` | `/api/admin/batch-papers/{paper_public_id}` | Admin | Inspect batch paper composition |
| `POST` | `/api/admin/batch-papers/{paper_public_id}/verify` | Admin | Verify batch paper integrity |
| `GET` | `/api/admin/papers` | Admin | List Phase 1 standalone papers |
| `POST` | `/api/admin/papers/generate` | Admin | Generate single Phase 1 paper |
| `GET` | `/api/admin/papers/{paper_id}` | Admin | Inspect Phase 1 paper detail |
| `POST` | `/api/admin/papers/{paper_id}/verify` | Admin | Verify Phase 1 paper SHA-256 manifest |
| `GET` | `/api/admin/distributions` | Admin | List Phase 1 paper distributions |
| `POST` | `/api/admin/distributions` | Admin | Seal Phase 1 AES-256-GCM distribution |
| `GET` | `/api/admin/key-release/roster` | Admin | List registered 5-slot Shamir custodian roster |
| `GET` | `/api/admin/key-release/sessions` | Admin | List Phase 1 key release sessions |
| `POST` | `/api/admin/key-release/sessions` | Admin | Open Phase 1 key release session |
| `POST` | `/api/admin/key-release/sessions/{session_uid}/contribute` | Admin Custodian | Submit custodian share into Phase 1 release session |
| `POST` | `/api/admin/key-release/sessions/{session_uid}/reconstruct-release` | Admin | Reconstruct master key (3-of-5) and unwrap distribution |
| `GET` | `/api/admin/audit-logs` | Admin | Read SHA-256 hash-chained audit logs & chain verification |

---

## 4. Centres, Enrolled Workstations, Sessions & Assignments (`22` operations)

| Method | Path | Role | Summary |
|---|---|---|---|
| `GET` | `/api/admin/centres` | Admin | List examination centres |
| `POST` | `/api/admin/centres` | Admin | Register new exam centre (uppercase `centre_code`, E.164 phone) |
| `GET` | `/api/admin/centres/{centre_public_id}` | Admin | Get centre detail |
| `PATCH` | `/api/admin/centres/{centre_public_id}` | Admin | Update mutable centre metadata (`centre_code` immutable) |
| `POST` | `/api/admin/centres/{centre_public_id}/activate` | Admin | Activate centre |
| `POST` | `/api/admin/centres/{centre_public_id}/deactivate` | Admin | Deactivate centre (atomic assignment revocation option) |
| `GET` | `/api/admin/centres/{centre_public_id}/devices` | Admin | List enrolled LAN CBT workstations |
| `POST` | `/api/admin/centres/{centre_public_id}/devices` | Admin | Enrol seat workstation and issue one-time `DEV1_...` token |
| `POST` | `/api/admin/centres/{centre_public_id}/devices/{device_public_id}/revoke` | Admin | Revoke workstation and kill active bound sessions |
| `GET` | `/api/admin/exam-sessions` | Admin | List scheduled exam sessions |
| `POST` | `/api/admin/exam-sessions` | Admin | Create exam session with centre/paper assignments |
| `GET` | `/api/admin/exam-sessions/{session_public_id}` | Admin | Get exam session detail |
| `PATCH` | `/api/admin/exam-sessions/{session_public_id}` | Admin | Update exam session schedule (DST-safe UTC check) |
| `POST` | `/api/admin/exam-sessions/{session_public_id}/assignments` | Admin | Add assignments to an exam session |
| `GET` | `/api/admin/assignments/eligible-batches` | Admin | List validated batches ready for centre assignment |
| `GET` | `/api/admin/assignments/eligible-batches/{batch_public_id}/papers` | Admin | List eligible papers within a batch |
| `GET` | `/api/admin/assignments` | Admin | List centre exam assignments |
| `GET` | `/api/admin/assignments/{assignment_public_id}` | Admin | Get assignment detail & snapshot hashes |
| `PATCH` | `/api/admin/assignments/{assignment_public_id}` | Admin | Edit assignment in `DRAFT`/`SCHEDULED` |
| `POST` | `/api/admin/assignments/{assignment_public_id}/transition` | Admin | Transition assignment status |
| `POST` | `/api/admin/assignments/{assignment_public_id}/cancel` | Admin | Cancel non-active assignment |
| `POST` | `/api/admin/assignments/{assignment_public_id}/revoke` | Admin | Revoke assignment with written reason |

---

## 5. Encrypted `SEP3B` Packages & Centre Release (`23` operations)

| Method | Path | Role | Summary |
|---|---|---|---|
| `GET` | `/api/admin/packages` | Admin | List `SEP3B` v1.0 encrypted packages |
| `POST` | `/api/admin/packages/generate` | Admin | Seal paper into `SEP3B` package (`AES-256-GCM` + `X25519` + `Ed25519`) |
| `GET` | `/api/admin/packages/signing-keys` | Admin | List Ed25519 signing public keys & rotation status |
| `GET` | `/api/admin/packages/assignments/{assignment_public_id}/versions` | Admin | List package version history for an assignment |
| `POST` | `/api/admin/packages/assignments/{assignment_public_id}/readiness` | Admin | Run strict offline readiness verification gate |
| `GET` | `/api/admin/packages/{package_public_id}` | Admin | Get package manifest & integrity metadata |
| `GET` | `/api/admin/packages/{package_public_id}/download` | Admin | Inspect download progress & chunk status |
| `POST` | `/api/admin/packages/{package_public_id}/download/start` | Admin | Start chunked verified download to centre store |
| `POST` | `/api/admin/packages/{package_public_id}/download/resume` | Admin | Resume interrupted HTTP Range download |
| `GET` | `/api/admin/packages/{package_public_id}/stream` | Admin | Stream container bytes with `Range`/`ETag` support |
| `POST` | `/api/admin/packages/{package_public_id}/verify` | Admin | Verify Ed25519 signature, SHA-256 hashes, & 8-field AAD |
| `POST` | `/api/admin/packages/{package_public_id}/revoke` | Admin | Revoke compromised/superseded package |
| `GET` | `/api/admin/releases` | Admin | List Phase 3C assignment releases |
| `GET` | `/api/admin/releases/assignments/{assignment_public_id}` | Admin | Get release record for assignment |
| `POST` | `/api/admin/releases/auth-codes` | Admin | Provision Base32 `V1-...` centre authorization code |
| `GET` | `/api/admin/releases/auth-codes` | Admin | List authorization code metadata (verifiers hidden) |
| `POST` | `/api/admin/releases/auth-codes/{code_public_id}/revoke` | Admin | Revoke unused authorization code |
| `POST` | `/api/admin/releases/validate-code` | Admin | Verify Base32 code + binding + expiry (brute-force guarded) |
| `GET` | `/api/admin/releases/{release_public_id}` | Admin | Inspect release status & custodian progress |
| `POST` | `/api/admin/releases/{release_public_id}/shares` | Admin Custodian | Submit Shamir share into in-memory vault (bound to `KeyCustodian`) |
| `POST` | `/api/admin/releases/{release_public_id}/unlock` | Admin | Reconstruct master key in RAM and decrypt paper handle |
| `POST` | `/api/admin/releases/{release_public_id}/rearm` | Admin | Rearm interrupted/failed release for fresh unlock |
| `POST` | `/api/admin/releases/{release_public_id}/revoke` | Admin | Revoke release & wipe in-memory decrypted handle |

---

## 6. Candidate CBT, Monitor, Backups & Central Sync (`23` operations)

| Method | Path | Role | Summary |
|---|---|---|---|
| `POST` | `/api/cbt/login` | Candidate | Authenticate candidate seat (`roll_number`, passcode, fingerprint, device) |
| `POST` | `/api/cbt/logout` | Candidate | Terminate active candidate session |
| `GET` | `/api/cbt/me` | Candidate | Fetch remaining timer, progress, and session state |
| `GET` | `/api/cbt/questions/{question_index}` | Candidate | Deliver one shuffled question (zero correct answers) |
| `POST` | `/api/cbt/answers` | Candidate | Idempotent monotonic-revision answer autosave |
| `POST` | `/api/cbt/submit` | Candidate | Finalize irreversible exam submission (`SUB-...` receipt) |
| `GET` | `/api/cbt/share-config` | Authenticated / CBT | Return `CANDIDATE_SHARE_ENABLED` flag |
| `POST` | `/api/admin/cbt/roster` | Admin | Provision candidate roster & hashed passcodes |
| `GET` | `/api/admin/cbt/assignments/{assignment_public_id}/candidates` | Admin | Monitor live candidate progress, saves, & anomalies |
| `POST` | `/api/admin/cbt/candidates/{candidate_public_id}/extend-time` | Admin | Grant audited deadline extension |
| `GET` | `/api/admin/cbt/candidates/{candidate_public_id}/variant-mapping` | Admin | Inspect question/option permutation mapping (`4!=24` notice) |
| `POST` | `/api/admin/cbt/backups` | Admin | Seal AES-256-GCM candidate answer backup |
| `GET` | `/api/admin/cbt/backups/{assignment_public_id}` | Admin | List encrypted backups for assignment |
| `POST` | `/api/admin/cbt/sync/export` | Admin | Export signed + encrypted post-exam `SyncBundle` |
| `POST` | `/api/admin/cbt/sync/import` | Admin | Verify & import bundle into central DB (all-or-nothing) |
| `GET` | `/api/admin/cbt/sync/{assignment_public_id}` | Admin | List imported/exported sync bundles |
| `GET` | `/api/admin/cbt/sync/{assignment_public_id}/bundles/{bundle_public_id}/download` | Admin | Download exported sync bundle artifact |
| `GET` | `/api/admin/cbt/sync/{assignment_public_id}/conflicts` | Admin | Review preserved `sync_conflicts` |
| `GET` | `/api/admin/cbt/sync/{assignment_public_id}/imported-audit` | Admin | Inspect isolated offline audit chain rows |
| `POST` | `/api/admin/cbt/answer-key/provision` | Admin | Seal assignment `AnswerKeyPackage` for central post-exam scoring |
| `GET` | `/api/admin/cbt/answer-key/{assignment_public_id}` | Admin | Inspect sealed answer key status |
| `POST` | `/api/admin/cbt/answer-key/{assignment_public_id}/shares` | Admin Custodian | Submit 3-of-5 Shamir share for post-exam scoring |
| `POST` | `/api/admin/cbt/answer-key/{assignment_public_id}/unlock` | Admin | Unlock answer key (only after `end_utc`) and score candidates |

---

## 7. Leak Containment, Step-Up, Investigations, Quarantine, Recovery & Violations (`51` operations)

| Subsystem | Operations | Role & Step-Up Notes |
|---|---|---|
| **Leak-Response Lock** | `POST /api/leak-reports`, `POST /api/admin/papers/{paper_id}/lock`, `POST /api/admin/batch-papers/{paper_public_id}/lock`, `GET /api/admin/leak-reports`, `GET /api/admin/leak-reports/leaked-papers`, `POST /api/admin/leak-reports/{report_public_id}/unlock-with-replacement`, `POST /api/admin/leak-reports/{report_public_id}/unlock-false-alarm`, `POST /api/admin/leak-reports/bulk-false-alarm`, `GET/PUT /api/admin/settings/leak-setter-scope` | Unlocks require `ADMIN` + TOTP `X-Admin-Edit-Token`; manual lock stays unblocked for rapid containment. |
| **Admin Step-Up & TOTP** | `GET /api/admin/totp/status`, `POST /api/admin/totp/enroll/start`, `POST /api/admin/totp/enroll/confirm`, `POST /api/admin/stepup/issue`, `POST /api/admin/papers/{paper_ref}/questions`, `PUT /api/admin/papers/{paper_ref}/questions/{question_ref}`, `DELETE /api/admin/papers/{paper_ref}/questions/{question_ref}`, `GET /api/admin/question-edit-history`, `GET/PUT /api/admin/settings/paper-question-cap` | Paper edits & cap updates enforce valid `X-Admin-Edit-Token` bound to session & paper/scope. |
| **Security Alert Triage** | `GET /api/admin/security-alerts`, `GET /api/admin/security-alerts/counts`, `POST /api/admin/security-alerts/{alert_id}/acknowledge`, `POST /api/admin/security-alerts/acknowledge` | Non-destructive triage via `AlertAcknowledgement` (`ALERT_ACKNOWLEDGED`). |
| **Leak Detection & Investigation** | `GET /api/admin/investigations/overview`, `POST /api/admin/investigations/detect`, `GET /api/admin/investigations/provenance/questions/{question_public_id}`, `GET /api/admin/investigations/cases`, `GET /api/admin/investigations/cases/{case_public_id}`, `POST /api/admin/investigations/cases/{case_public_id}/transition`, `POST /api/admin/investigations/cases/{case_public_id}/notes`, `POST /api/admin/investigations/cases/{case_public_id}/evidence`, `GET /api/admin/investigations/cases/{case_public_id}/evidence/{evidence_public_id}/download`, `POST /api/admin/investigations/cases/{case_public_id}/confirm-leak` | `CONFIRM_LEAK` and terminal transitions (`FALSE_ALARM`, `RESOLVED`, `SUSPECTED_SOURCE_IDENTIFIED`) enforce `INVESTIGATION`-scoped `X-Admin-Edit-Token`. |
| **Quarantine & Blocking** | `GET /api/admin/compromised-questions/overview`, `GET /api/admin/compromised-questions`, `GET /api/admin/compromised-questions/{question_public_id}`, `POST /api/admin/compromised-questions/{question_public_id}/permanently-block`, `POST /api/admin/compromised-questions/{question_public_id}/clear-false-alarm`, `POST /api/admin/compromised-questions/replacements/{replacement_public_id}/approve`, `POST /api/admin/compromised-questions/replacements/{replacement_public_id}/reject`, `POST /api/admin/compromised-questions/replacements/{replacement_public_id}/clear-duplicate-flag` | Enforces single-service `security_status` transitions & duplicate screening gates. |
| **Replacement Recovery** | `GET /api/admin/recovery-cases/overview`, `GET /api/admin/recovery-cases`, `GET /api/admin/recovery-cases/{case_public_id}`, `POST /api/admin/recovery-cases/{case_public_id}/request-replacement`, `POST /api/admin/recovery-cases/{case_public_id}/approve-replacement`, `POST /api/admin/recovery-cases/{case_public_id}/reject-replacement`, `POST /api/admin/recovery-cases/{case_public_id}/regenerate`, `POST /api/admin/recovery-cases/{case_public_id}/package-and-prepare` | Requires `ADMIN` + `INVESTIGATION` TOTP step-up token on approvals, rejections, regenerations, & repackaging. |
| **Setter-Limit Violations** | `GET /api/admin/violations`, `GET /api/admin/violations/{violation_public_id}`, `POST /api/admin/violations/scan`, `POST /api/admin/violations/{violation_public_id}/acknowledge`, `POST /api/admin/violations/{violation_public_id}/false-alarm` | Report-only anomaly detector (`QP LEAKED (SUSPECTED)`), never blocks live exams. |
