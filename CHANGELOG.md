# Changelog

All notable engineering milestones implemented in **CYPHER PAPER** are recorded chronologically below based on repository migrations (`0001`–`0017`) and verified features.

---

## Unreleased / Deployment & Documentation Polish

- Added single-container multi-stage `Dockerfile`, `.dockerignore`, and `DEPLOY_RENDER.md` operational guide on `deploy/render-demo` for public Render deployment with persistent `/var/data` storage.
- Standardized repository branding, technical documentation suite (`docs/`), community standards (`SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`), and `README.md` under **CYPHER PAPER** (Team **SENTINELS**).

---

## Leak Accountability, Containment & Recovery Extensions (`0010`–`0017`)

- **Dashboard Alert Cleanup (`0017_alert_acknowledgements`):** Non-destructive `AlertAcknowledgement` tracking (`ALERT_ACKNOWLEDGED` audit event), grouped incident rows, active vs. history lock separation, and empty-state filtering.
- **Setter-Limit Violation Detector (`0016_setter_limit_violations`):** Non-blocking report-only detector (`SetterLimitViolation`) flagging papers exceeding `max_per_setter` or matching proxy-edit patterns (`QP LEAKED (SUSPECTED)`) plus background rescan thread (`VIOLATION_SCAN_INTERVAL_SECONDS`).
- **Setter-Scoped Leak Lock (`0015_setter_scoped_leak_lock`):** Configurable `LEAK_SETTER_SCOPE` (`PAPER_ONLY`, `SETTER_IN_AFFECTED_PAPERS`, `SETTER_ALL_QUESTIONS`) marking sibling questions `LOCKED`/`SUSPECTED` alongside paper leak-locks without attributing guilt.
- **Question Replacement & Examination Recovery (`0014_question_replacement_recovery`):** Idempotent `ExamRecoveryCase` (`REC-YYYY-NNNN`), `SetterReplacementRequest`, immutable `Paper` v(N+1) regeneration + validation, Active-Exam continuity policies (`RESTART_REQUIRED`, `RESUME_FROM_CHECKPOINT`, `MANUAL_ADMIN_DECISION`), fresh SEP3B packaging, and fresh Phase 3C release re-arm completion.
- **Compromised Question Blocking & Quarantine (`0013_compromised_question_blocking`):** Single-service `security_status` state machine (`ACTIVE`, `SUSPECTED`, `QUARANTINED`, `PERMANENTLY_BLOCKED`, `REPLACED`), `SUSPECTED_POLICY` enforcement across all generators/validators, derivative duplicate screening, and restricted Setter availability notices.
- **Leak Detection & Investigation (`0012_leak_detection_investigation`):** Normalized SHA-256 (`QuestionVersionFingerprint`), `difflib` near-matching (`NEAR_CHAR`, `NEAR_TOKEN_SET`, `NEAR_OPTION`), 4!-permutation variant correlation indicator, provenance tracing, encrypted AES-256-GCM investigation evidence vault, and TOTP step-up gated investigation closure.
- **Admin Edit Step-Up & Attribution (`0011_admin_edit_stepup_attribution`):** Admin-only RFC 6238 TOTP enrollment + Argon2id recovery codes, paper-scoped & session-bound `AdminEditToken`, `QuestionEditHistory` ledger, `PAPER_QUESTION_CAP`, and non-blocking `SUSPICIOUS_EDIT` anomaly flags.
- **Leak-Response Lock / Share-Tripwire (`0010_leak_response_lock`):** Decoy-only question Share button + manual Admin Lock triggering atomic transaction: `LEAK_LOCKED` session (`423` CBT responses preserving saved answers), RAM handle wipe, package revocation, and unlock paths.

---

## Core Examination Pipeline (`0001`–`0009`)

- **Phase 4 — System Integration, LAN Hardening & Central Sync (`0008`–`0009`):** Offline-to-Central signed/encrypted `SyncBundle` verification & restore into an isolated central DB, `SyncConflictRecord` preservation, `ImportedAuditLog` isolation, `AnswerKeyPackage` 3-of-5 post-exam scoring, `CentreDevice` LAN terminal enrollment, local CA/SAN certificate helper (`gen_local_certs.py`), global `LAN_STRICT_ORIGIN_CHECK`, CSP headers, and `RESTRICT_ADMIN_DURING_EXAM`.
- **Phase 3D — Offline CBT Delivery (`0007`):** Deterministic per-candidate question/option shuffling (`CandidateVariant`), single-question delivery (zero answer-key leakage), monotonic autosave + AES-256-GCM answer backups, terminal submission (`SUB-...`), and live Admin CBT monitor.
- **Phase 3C — Centre Release & In-Memory Decryption (`0006`):** Versioned RFC 4648 Base32 `V1-...` centre authorization codes (HMAC-SHA256 verifier storage), brute-force lockout counters, 3-of-5 custodian RAM share collection, in-memory X25519/AES-256-GCM decryption, TTL revocation, and crash recovery.
- **Phase 3B — Encrypted Exam Packages (`0005`):** Deterministic `SEP3B` v1.0 container (per-package 256-bit DEK, 8-field AAD binding, X25519 + HKDF-SHA256 DEK wrap, Ed25519 manifest signatures), HTTP Range resumable verified downloads, and offline readiness verification.
- **Phase 3A-1 — Centres & Exam Assignments (`0004`):** `ExamCentre`, DST-aware `ExamSession`, `CentreExamAssignment` with content/manifest hash snapshots, and append-only `AssignmentStatusHistory`.
- **Phase 2 — Batch Exam Engine (`0003`):** Versioned `GenerationConfig`, async `Job` orchestration, pre-flight feasibility validation, simulated annealing fairness optimizer (logistic IRT provisional mapping), independent batch validator, and cross-paper overlap boundedness.
- **Phase 1 — Foundation & Custody Merge (`0001`–`0002`):** FastAPI + SQLAlchemy 2.0 + Alembic SQLite architecture, Argon2id + 30-min `HttpOnly` JWT auth, Question Bank & SHA-256 paper fingerprinting, unified Admin/Trustee role merge, Setter self-service topic creation, GF($2^{521}-1$) Shamir 3-of-5 key ceremony, AES-256-GCM distribution, and SHA-256 hash-chained `AuditLog`.
