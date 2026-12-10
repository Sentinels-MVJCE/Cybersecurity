# Examination Operations Manual

## 1. Central Online Preparation (Phases 1–3B)
1. **Question Bank & Fairness Calibration:** Setters create/select approved topics and submit MCQs (checked for duplicates via normalized SHA-256). Admins review and approve questions; optional numeric `difficulty_value` columns allow post-exam calibration without schema migrations.
   - *Model fairness caveat:* Phase 2 batch logistic scoring computes expected-score spread across abilities `{-1, 0, +1}` relative to provisional configured `EASY/MEDIUM/HARD` numeric weights; this represents model-internal balance, not empirical psychometric proof.
2. **Centre, Session & Packaging:** Create `ExamCentre`, schedule `ExamSession` + `CentreExamAssignment` (`SCHEDULED`), generate SEP3B encrypted + Ed25519-signed package, download to centre store, verify integrity, and confirm `READY_FOR_OFFLINE_EXAM`. Provision sealed `AnswerKeyPackage` (`SEALED`) and candidate roster with one-time passcodes.

## 2. Offline Exam Execution (Phases 3C–3D)
1. **Release Unlock:** Admin validates Base32 centre code (`V1-...`), 3 of 5 Key Custodians submit their Shamir shares in-memory, and Admin executes `/unlock` to decrypt the paper strictly in RAM (`released_paper_store`).
2. **Delivery & Crash Recovery:** Candidates authenticate with seat passcode + enrolled workstation token, receive deterministic per-candidate shuffled questions one at a time, and autosave idempotently by monotonic revision.
   - If the centre host restarts mid-exam (`startup` runs `recover_interrupted_releases`), all in-memory plaintext is lost and active releases transition to `FAILED` (`INTERRUPTED`). Re-arm the release, issue a fresh authorization code, and collect 3 fresh Shamir shares; all previously saved candidate answers resume intact.

## 3. Post-Exam Sync & Central Scoring (Phase 4 Stage 4-1)
1. **Export:** At the offline centre, click **Export Signed Sync Bundle** (`POST /api/admin/cbt/sync/export`) to seal candidate answers, variants, submissions, and the full offline hash-chained `AuditLog` slice into AES-256-GCM + Ed25519.
2. **Central Import (`POST /api/admin/cbt/sync/import`):** Import the bundle into the central database (via `storage_path` or `bundle_json`). Central verifies signature, ciphertext hash, AAD binding, per-record SHA-256 hashes, counts, roster/question membership, and offline audit hash continuity before atomic DB restore.
   - Finalized submissions are never overwritten; conflicting/inverted revisions are preserved with both versions in `sync_conflicts` (`SYNC_CONFLICT`).
   - Offline audit entries are stored in `imported_audit_logs` separately from the central `audit_logs` hash chain.
3. **Post-Exam Scoring:** Once `now > end_utc`, 3 of 5 custodians submit shares to `POST /api/admin/cbt/answer-key/{assignment}/shares` and trigger `/unlock` to score synced answers in memory.
4. **Leak Investigation Caveat:** Candidate-to-variant matching via `variant-mapping` provides investigative correlation only, not standalone proof of attribution.
