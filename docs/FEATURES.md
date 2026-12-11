# Implemented Features — CYPHER PAPER

All capabilities below reflect code verified in the repository across core examination phases (`0001`–`0009`) and security/recovery workflows (`0010`–`0017`). Detailed technical references remain available in specialized documents linked throughout `docs/`.

---

## 1. Question Authoring, Topics & Bank Governance

- **Unified Role Model (`ADMIN` & `SETTER`):** Merged administrative and trustee key-custody duties into `ADMIN` while keeping sensitive key-release endpoints explicitly gated by registered `KeyCustodian` slots.
- **Self-Service Topic Management:** Setters can select existing lookup topics or create new normalized topics directly during authoring; Admins manage, rename, and govern the complete catalog (`/api/topics`, `/api/admin/topics`).
- **Normalized Duplicate Prevention:** Questions are normalized and hashed via SHA-256 (`compute_question_normalized_hash`) to block duplicate wording, storing immutable version fingerprints (`QuestionVersionFingerprint`) on each save/edit.
- **Per-Question IRT Calibration Override:** Optional `questions.difficulty_value` allows calibration updates via `PATCH /api/admin/questions/{question_id}/difficulty-value` without schema alterations ([phase2-fairness-and-calibration.md](phase2-fairness-and-calibration.md)).

---

## 2. Constrained Batch Paper Generation Engine

- **Versioned Configuration (`GenerationConfig`):** Configurable `total_questions` (default `90`), `num_papers` (default `500`), per-topic quotas, `max_per_setter` (default `6`), usage caps, fairness spread target, and logistic difficulty weights.
- **Pre-Flight Feasibility Gate:** Fails explicitly with the exact violated constraint before running generation if approved topic pools, distinct setter capacity, or batch usage caps are insufficient.
- **Seeded Construction + Fairness Optimization:** Deterministic PRNG paper construction paired with simulated annealing optimization minimizing expected score spread across candidate ability levels `{-1, 0, +1}` *(model-internal balance using provisional mappings)*.
- **Independent Batch Validator:** Separate validation pass certifying every generated paper against every hard constraint, overlap cap, and quarantine eligibility rule before marking a batch valid.

---

## 3. Centres, Sessions, Packaging & Offline Readiness

- **Immutable Centre & DST Scheduling (`ExamCentre`, `ExamSession`, `CentreExamAssignment`):** Enforces immutable uppercase `centre_code`, E.164 phone and email validation, IANA timezone-aware schedule checks, partial unique indexes for non-terminal assignments, and capture of `paper_content_hash_snapshot` + `manifest_hash_snapshot` ([phase3a1-centres-assignments.md](phase3a1-centres-assignments.md)).
- **`SEP3B` v1.0 Encrypted Binary Packages:** Per-package fresh random 256-bit DEK encrypted with AES-256-GCM, DEK wrapped via X25519 + HKDF-SHA256, bound to an 8-field AAD context, and signed with Ed25519 (`PACKAGE_SIGNING_PRIVATE_KEY_B64`). Answer keys are strictly omitted ([phase3b-package-format.md](phase3b-package-format.md)).
- **Resumable Chunked Downloads & Verification:** HTTP `Range` + `ETag` + `If-Range` chunk transfer verified incrementally via SHA-256 and promoted atomically (`os.replace`), followed by explicit signature and manifest verification checks (`READY_FOR_OFFLINE_EXAM`).

---

## 4. Secure Key Release & In-Memory Decryption

- **Versioned Base32 Authorization Codes:** `V1-...` RFC 4648 Base32 codes (minimum 256-bit entropy + 40-bit checksum), persisted server-side strictly as keyed HMAC-SHA256 verifiers bound to `(centre, session, assignment, package_version)`.
- **3-of-5 Shamir Secret Sharing (`GF(2^521 - 1)`):** Reconstructs the master private key solely in RAM from 3 distinct registered `ADMIN` custodians, validates share slots/indices, rejects duplicate custodians/indices, decrypts the `SEP3B` payload into a TTL-bound in-memory release store, and scrubs mutable key buffers in `finally` blocks.
- **Crash Recovery & Explicit Re-Arm:** Server restarts transition active RAM-dependent releases to `FAILED` (`INTERRUPTED`), requiring explicit Admin `/rearm`, fresh authorization code, and 3-of-5 Shamir share collection while retaining all candidate answers.

---

## 5. Offline CBT Delivery, LAN Hardening & Central Sync

- **Per-Candidate Deterministic Shuffling (`CandidateVariant`):** Unique question order and per-question `A-D` option permutation stored per candidate; `/api/cbt/questions/{index}` delivers one question at a time without answer keys or seeds.
- **Idempotent Monotonic Autosave & Encrypted Backups:** Tracks monotonic revision counters, preserves full history cleanly, supports terminal irreversible submissions (`SUB-...`), and generates AES-256-GCM answer backups.
- **Offline Workstation Enrollment (`CentreDevice`) & Local PKI:** Admin registers seat workstations (`DEV1_...` token stored as HMAC-SHA256), revocable instantaneously; `scripts/gen_local_certs.py` provisions local Root CA + SAN HTTPS certificates ([CENTRE_SERVER_SETUP.md](CENTRE_SERVER_SETUP.md)).
- **Signed Offline-to-Central Sync & Post-Exam Scoring:** Verifies Ed25519 signature, AES-GCM tag, per-record SHA-256 hashes, record counts, roster alignment, and offline `AuditLog` hash continuity before restoring into a separate central DB, quarantining conflicts into `sync_conflicts`, isolating offline audit records in `imported_audit_logs`, and unlocking sealed `AnswerKeyPackage` after `end_utc` with 3-of-5 Shamir shares.

---

## 6. Leak Containment, Step-Up Auth, Forensics, Quarantine & Recovery

- **Leak-Response Lock (`Share` Trigger & Manual Lock):** Decoy-only share trigger (plus mandatory-reason manual paper lock) atomically marks questions `LEAKED`/`LOCKED`, puts sessions into `LEAK_LOCKED` (`423` on CBT calls while preserving saved answers), wipes RAM handles, revokes packages/codes, and opens an investigation case ([leak-response.md](leak-response.md)).
- **Setter-Scoped Leak Lock (`LEAK_SETTER_SCOPE`):** Extends leak-lock containment across the authoring setter's sibling questions according to configurable policy (`PAPER_ONLY`, `SETTER_IN_AFFECTED_PAPERS`, `SETTER_ALL_QUESTIONS`) with non-guilt framing ([setter-scoped-leak-lock.md](setter-scoped-leak-lock.md)).
- **Admin TOTP Step-Up & Attribution:** RFC 6238 TOTP + 8 Argon2id recovery codes for Admins, paper/investigation-scoped HMAC edit tokens bound to `UserSession`, append-only `QuestionEditHistory`, `PAPER_QUESTION_CAP` enforcement, and `SUSPICIOUS_EDIT` anomaly alerts ([admin-edit-stepup.md](admin-edit-stepup.md)).
- **Leak Detection & Investigation Workspace:** Exact NFKC SHA-256 fingerprint match, `difflib` near matching (`NEAR_CHAR`, `NEAR_TOKEN_SET`, `NEAR_OPTION`), `4! = 24` variant correlation indicator, provenance graph, and AES-256-GCM encrypted append-only evidence vault ([leak-investigation.md](leak-investigation.md)).
- **Compromised Question Quarantine:** Strict state machine (`ACTIVE`, `SUSPECTED`, `QUARANTINED`, `PERMANENTLY_BLOCKED`, `REPLACED`) gated across all generators, derivative screening, and restricted Setter explanations ([compromised-questions.md](compromised-questions.md)).
- **Replacement & Examination Recovery (`REC-YYYY-NNNN`):** Setter replacement submission, self-approval block, Admin step-up review, immutable `Paper v(N+1)` regeneration & independent validation, active-exam continuity policy selection, fresh `SEP3B` repackaging, and fresh 3-of-5 Phase 3C release ([question-replacement-recovery.md](question-replacement-recovery.md)).
- **Setter-Limit Violation Detector & Alert Triage:** Report-only background + lifecycle detector flagging excessive per-setter concentration (`QP LEAKED (SUSPECTED)`) without disrupting live exams, plus non-destructive `AlertAcknowledgement` triage ([setter-limit-violation.md](setter-limit-violation.md), [dashboard-cleanup.md](dashboard-cleanup.md)).
