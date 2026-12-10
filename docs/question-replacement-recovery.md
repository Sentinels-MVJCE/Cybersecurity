# Task 7: Replacement Question & Examination Recovery Workflow

## Overview

When an examination question is confirmed compromised (`QUARANTINED` or `PERMANENTLY_BLOCKED` via `CONFIRM_LEAK` or permanent block escalation), ExamShield automatically opens an idempotent `ExamRecoveryCase` (`REC-YYYY-NNNN`) for every affected examination paper.

Recovery preserves all prior investigation evidence, compromised question history, candidate answers, encrypted answer backups, submissions, and hash-chained audit events while moving cleanly toward a regenerated paper version and a fresh Phase 3C release.

## End-to-End Recovery State Machine

```
RECOVERY_REQUIRED
  ├──► AWAITING_REPLACEMENT (Admin requests replacement from Setter)
  ├──► PENDING_APPROVAL (Setter creates distinct linked replacement question)
  ├──► REPLACEMENT_REJECTED (Admin step-up rejection with written reason)
  ├──► APPROVED_AWAITING_REGENERATION (Admin step-up approval; original -> PERMANENTLY_BLOCKED)
  ├──► REGENERATION_FAILED (Pool shortfall or validation failure; original lock preserved)
  ├──► VALIDATED_AWAITING_PACKAGING (New immutable Paper v(N+1) passes independent validator)
  ├──► READY_FOR_RELEASE (Active-exam policy recorded, prior releases revoked, fresh SEP3B packages issued)
  └──► RECOVERED (Fresh Phase 3C release completes with re-arm + new auth code + 3-of-5 Shamir shares)
```

## Security & Role Separation

- **Setters** view only non-confidential replacement requests assigned to them (`GET /api/questions/replacement-requests`), pre-filling topic, difficulty, `replaces_question_public_id`, and `recovery_case_public_id` via **Create Replacement Question**. Setters cannot see leak investigation evidence, reporters, or confidential audit logs, and cannot approve replacements or unlock exams.
- **Admins** control all approval, rejection, regeneration, packaging, and re-release operations. Sensitive operations (`approve-replacement`, `reject-replacement`, `regenerate`, `package-and-prepare`) require an active **Admin TOTP Step-Up token** (`X-Admin-Edit-Token`, scope `INVESTIGATION`, bound to the admin session and `case_public_id`).
- **Self-Approval Block**: An administrator cannot approve any replacement question they authored (`rep.setter_id == actor.id`).
- **Duplicate / Derivative Blocking**: Submitted replacements are screened against all active and compromised question hashes and NFKC version fingerprints (`409` on exact match, `FLAGGED` on derivative near-match; flagged items cannot be approved until cleared by step-up human review).
- **Immutable Versioning**: `regenerate_and_validate_paper` never edits `affected_paper` in place. It creates a new `Paper` record (`version_number + 1`, `supersedes_paper_id = affected_paper.id`) and runs independent hard-constraint validation before marking `VALIDATED_AWAITING_PACKAGING`.

## Active-Exam Continuity Policies

When preparing fresh packages (`POST /api/admin/recovery-cases/{case_public_id}/package-and-prepare`), Admin explicitly selects an `ActiveExamRecoveryPolicy` with mandatory written justification:

1. `RESTART_REQUIRED`: Deactivates active `CandidateSession` rows (forcing candidates to re-authenticate cleanly after fresh release) and remaps unstarted/variant question slots without deleting any `CandidateAnswer`, `CandidateSubmission`, `EncryptedAnswerBackup`, or `AuditLog`.
2. `RESUME_FROM_CHECKPOINT`: Validates that variant length matches the regenerated paper, preserves active candidate sessions and saved answers, and remaps compromised question slots in `CandidateVariant` to the approved replacement `public_id`.
3. `MANUAL_ADMIN_DECISION`: Records administrative intent and issues fresh packages without altering existing candidate session state until manual intervention.

## Fresh Phase 3C Release Requirement

Issuing fresh Phase 3B encrypted packages leaves the session in `LEAK_LOCKED`. Pre-recovery packages (`SUPERSEDED` / `REVOKED`), auth codes (`REVOKED`), and Phase 3C releases (`REVOKED`, in-memory DEKs and Shamir shares wiped) cannot unlock the exam. Completion requires:

1. Downloading and verifying the fresh v(N+1) SEP3B package at the centre.
2. Explicit Admin release re-arm (`POST /api/admin/releases/{release_public_id}/rearm`).
3. Validating a freshly provisioned Base32 `CentreAuthCode`.
4. Collecting **3 of 5 custodian Shamir shares** for decryption in memory.
5. Unlocking the release (`DECRYPTED`), which invokes `recovery_service.finalize_recovery_on_fresh_release`, unlocks `LEAK_LOCKED -> ACTIVE`, restores non-compromised `LOCKED` sibling questions back to `APPROVED`, marks the old paper `SUPERSEDED`, and closes the case as `RECOVERED`.
