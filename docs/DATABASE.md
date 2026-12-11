# Database Architecture & Schema Reference — CYPHER PAPER

**Engine:** SQLite 3 (WAL mode, `PRAGMA foreign_keys = ON`, `PRAGMA synchronous = NORMAL`, `PRAGMA busy_timeout = 5000`)  
**ORM & Migrations:** SQLAlchemy 2.0 declarative models (`backend/app/models/entities.py`, **63 mapped tables**) managed strictly through Alembic (`backend/alembic/versions/`, **17 ordered migrations** `0001`–`0017`).

---

## 1. Core Entity-Relationship Diagram

```mermaid
erDiagram
    users ||--o{ questions : authors
    topics ||--o{ questions : categorizes
    users ||--o| key_custodians : holds_slot
    users ||--o{ user_sessions : authenticates
    users ||--o| admin_totp_credentials : enrolls_totp

    generation_configs ||--o{ paper_batches : configures
    jobs ||--o{ paper_batches : orchestrates
    paper_batches ||--o{ papers : generates
    papers ||--o{ paper_questions : includes
    questions ||--o{ paper_questions : assigned_to

    exam_centres ||--o{ centre_exam_assignments : hosts
    exam_sessions ||--o{ centre_exam_assignments : schedules
    papers ||--o{ centre_exam_assignments : assigned_paper
    centre_exam_assignments ||--o{ exam_packages : seals_sep3b
    centre_exam_assignments ||--o| assignment_releases : unlocks
    assignment_releases ||--o{ release_custodian_approvals : collects_3of5
    centre_auth_codes ||--o{ assignment_releases : authorizes

    exam_centres ||--o{ centre_devices : enrols
    centre_exam_assignments ||--o{ exam_candidates : registers
    exam_candidates ||--o| candidate_variants : receives_permutation
    exam_candidates ||--o{ candidate_answers : autosaves
    exam_candidates ||--o| candidate_submissions : finalizes

    questions ||--o{ question_version_fingerprints : snapshots
    questions ||--o{ leak_reports : triggers
    leak_reports ||--o| leak_investigation_cases : opens
    leak_investigation_cases ||--o{ leak_investigation_evidence : stores_encrypted
    questions ||--o{ exam_recovery_cases : compromises
    papers ||--o{ setter_limit_violations : flags
    audit_logs ||--o{ alert_acknowledgements : triages
```

---

## 2. Table Catalog by Domain (`63 Tables`)

| Domain | Tables (`__tablename__`) | Purpose |
|---|---|---|
| **Identity, RBAC & Step-Up (`6`)** | `users`, `user_sessions`, `admin_totp_credentials`, `admin_recovery_codes`, `admin_edit_tokens`, `stepup_attempt_counters` | Unified `ADMIN` / `SETTER` accounts, server-revocable JWT sessions, encrypted TOTP credentials, Argon2id recovery codes, paper/investigation-scoped step-up tokens, lockout counters. |
| **Question Bank & Forensics (`4`)** | `topics`, `questions`, `question_edit_history`, `question_version_fingerprints` | Topic governance, MCQ storage with attribution columns, append-only edit history, and NFKC SHA-256 version fingerprints. |
| **Batch Generation (`4`)** | `generation_configs`, `jobs`, `paper_batches`, `papers`, `paper_questions` *(5 tables total)* | Versioned generation configs, background job status/progress, immutable batches, generated/recovered papers, ordered slots. |
| **Phase 1 Key Custody & Audit (`5`)** | `master_key_config`, `key_custodians`, `paper_distributions`, `key_release_sessions`, `key_release_contributions`, `audit_logs` *(6 tables total)* | Public master key metadata, 5 Admin custodian slots, Phase 1 sealed distributions, and SHA-256 hash-chained `audit_logs`. |
| **Centres, Sessions & Assignments (`4`)** | `exam_centres`, `exam_sessions`, `centre_exam_assignments`, `assignment_status_history` | Immutable centre registry, DST-validated schedules, snapshot-bound assignments, and append-only status transitions. |
| **Phase 3B Encrypted Packages (`5`)** | `signing_keys`, `exam_packages`, `package_downloads`, `package_verifications`, `package_readiness_checks` | Ed25519 key registry, `.sep3b` metadata/chunk hashes/manifests, HTTP Range transfer tracking, verification & offline readiness gates. |
| **Phase 3C Secure Release (`4`)** | `centre_auth_codes`, `assignment_releases`, `release_custodian_approvals`, `auth_attempt_counters` | Base32 code HMAC verifiers, release state machine metadata, per-custodian RAM share approvals, and release lockout counters. |
| **Phase 3D Offline CBT (`9`)** | `exam_candidates`, `candidate_sessions`, `candidate_variants`, `candidate_answers`, `candidate_answer_requests`, `candidate_submissions`, `candidate_attempt_counters`, `encrypted_answer_backups`, `centre_devices` | Candidate rosters, fingerprint/device-bound CBT sessions, shuffled question/option permutations, monotonic autosave, encrypted backups, and terminal enrolment. |
| **Phase 4 Central Sync & Scoring (`5`)** | `answer_key_packages`, `answer_key_custodian_approvals`, `sync_bundles`, `sync_conflicts`, `imported_audit_logs` | Post-exam sealed answer keys, 3-of-5 scoring approvals, verified sync bundle ledger, conflict preservation, and isolated offline audit records. |
| **Leak Containment, Quarantine, Recovery & Alerts (`14`)** | `leak_reports`, `system_security_settings`, `leak_investigation_cases`, `leak_investigation_matches`, `leak_investigation_evidence`, `leak_investigation_notes`, `leak_investigation_status_history`, `investigation_rate_counters`, `compromised_question_history`, `compromised_question_affected_papers`, `exam_recovery_cases`, `exam_recovery_history`, `setter_replacement_requests`, `setter_limit_violations`, `alert_acknowledgements` *(15 tables total)* | Share/manual leak reports, security settings, investigation cases + similarity matches + AES-GCM encrypted evidence, quarantine/recovery history (`REC-YYYY-NNNN`), setter replacement tasks, limit violations, and alert triage. |

*(6 + 4 + 5 + 6 + 4 + 5 + 4 + 9 + 5 + 15 = 63 ORM tables verified from `backend/app/models/entities.py`.)*

---

## 3. Alembic Migration Timeline (`0001`–`0017`)

| Revision File | Scope |
|---|---|
| `20261210_0001_initial_schema.py` | Initial Phase 1 schema (`users`, `topics`, `questions`, `papers`, `audit_logs`, Shamir ceremony tables) |
| `20261210_0002_role_merge_topics_and_security.py` | Unified `ADMIN` role merge, Setter topic creation, security constraints |
| `20261210_0003_phase2_batch_engine.py` | `generation_configs`, async `jobs`, `paper_batches`, difficulty calibration override |
| `20261210_0004_phase3a1_centres_and_assignments.py` | `exam_centres`, `exam_sessions`, `centre_exam_assignments`, status history & partial index |
| `20261210_0005_phase3b_encrypted_packages.py` | `signing_keys`, `exam_packages`, chunked downloads, verification & readiness tables |
| `20261210_0006_phase3c_centre_release.py` | `centre_auth_codes`, `assignment_releases`, approvals, lockout counters |
| `20261210_0007_phase3d_offline_cbt.py` | Candidates, CBT sessions, permutations, answers, submissions, encrypted backups |
| `20261210_0008_phase4_central_sync.py` | `sync_bundles`, `sync_conflicts`, `imported_audit_logs`, `answer_key_packages` |
| `20261210_0009_phase4_lan_device_auth.py` | `centre_devices` LAN terminal registration and CBT session device binding |
| `20261211_0010_leak_response_lock.py` | `leak_reports` and `LEAK_LOCKED` exam blocking |
| `20261211_0011_admin_edit_stepup_attribution.py` | `user_sessions`, TOTP credentials, recovery codes, `admin_edit_tokens`, attribution & history |
| `20261211_0012_leak_detection_investigation.py` | Version fingerprints, investigation cases, matches, encrypted evidence, notes |
| `20261211_0013_compromised_question_blocking.py` | `security_status` (`CHECK`), compromised history & affected-papers tracking |
| `20261211_0014_question_replacement_recovery.py` | `exam_recovery_cases`, recovery history, `setter_replacement_requests`, paper supersession |
| `20261211_0015_setter_scoped_leak_lock.py` | Setter-scoped leak-lock settings and alert/report links |
| `20261211_0016_setter_limit_violations.py` | `setter_limit_violations` non-blocking concentration & proxy violation tracking |
| `20261211_0017_alert_acknowledgements.py` | `alert_acknowledgements` non-destructive dashboard alert triage |
