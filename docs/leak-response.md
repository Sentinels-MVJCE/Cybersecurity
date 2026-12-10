# Leak-Response Lock Workflow and Abuse Safeguards

> **Scope notice:** This module is a **leak-response layer**, not an automatic monitoring or surveillance system. Reporting relies on human action (a user clicking **Share** or an Admin issuing a manual **Lock paper** action). Do not rely on it as an automated prevention mechanism.

---

## 1. Triggers

### 1.1 Share Trigger (`SHARE_CLICK` / `CANDIDATE_CLICK`)
- Displayed beside each question in **Setter** (`SetterDashboardPage`) and **Admin** (`QuestionBankPage`) views only.
- **Candidate view policy:** Absent on `CandidateExamPage` when `CANDIDATE_SHARE_ENABLED=false` (the required production default). Can be toggled only via server configuration for controlled hackathon demonstrations.
- **Client flow:**
  1. Clicking **Share** opens an explicit confirmation dialog: `"Sharing a question locks the whole paper"`.
  2. Upon confirmation, the UI submits `POST /api/leak-reports` first with a fresh `client_request_id` (`SHARE_CLICK` for Setter/Admin, or `CANDIDATE_CLICK` if demo mode is enabled).
  3. Only after the server locks the affected paper(s) does the UI invoke the browser Web Share API or fallback channels (WhatsApp `wa.me`, Telegram, Email `mailto:`, or Copy Link).
- **Decoy share payload:** Contains only a neutral decoy message and the question's public reference ID. It **never** includes question text, options, or answers.

### 1.2 Manual Admin Lock (`ADMIN_MANUAL`)
- Admins can lock an affected Phase 1 paper (`POST /api/admin/papers/{paper_id}/lock`) or Phase 2 batch paper (`POST /api/admin/batch-papers/{paper_public_id}/lock`) from Paper Details / Batch Paper Details with a **mandatory written reason** (`>= 5` characters).
- Executes the exact same single-transaction lock routine as a share report.

---

## 2. Server-Side Lock Execution (Single Transaction)

When a valid leak report or manual lock is accepted:
1. **Question status isolation:** The reported question (if specified) is marked `LEAKED`, and every other question belonging to the affected paper(s) is marked `LOCKED`. Other papers and batches that do not share those questions remain unaffected.
2. **Exam session blocking (`423 Locked`):** Any `ExamSession` linked to a locked paper is transitioned to `LEAK_LOCKED`. Candidate CBT delivery, autosave, and final submit endpoints immediately return **HTTP `423`** with a clear lock message, while preserving all already-saved candidate answers in the database.
3. **In-memory wipe:** Any active Phase 3C in-memory released-paper handle and Shamir share vault bound to affected assignments/sessions are immediately wiped.
4. **Package & authorization invalidation:** Non-revoked centre exam packages (`ExamPackage`) for affected papers are revoked via the Phase 3A/3B `REVOKED` path, and pending release records and unused centre authorization codes are invalidated.
5. **Pool exclusion:** Both Phase 1 and Phase 2 paper generators filter strictly for `Question.status == APPROVED`, preventing `LOCKED` and `LEAKED` questions from entering future papers.
6. **Hash-chained audit trail:** Writes `LEAK_REPORTED`, `PAPER_LOCKED`, and `PACKAGES_REVOKED` events containing actor/reporter, source, public question ID, public paper ID, and UTC timestamp—never question text, options, answers, or key material.

---

## 3. Unlock Rules

1. **Replacement Question + Admin Approval (`POST /api/admin/leak-reports/{report_public_id}/unlock-with-replacement`):**
   - The paper remains locked until a **new** validated `APPROVED` question (a distinct record with `replaces_question_id` pointing to the `LEAKED` question) is inserted.
   - Inserting a replacement question as a Setter **does not** unlock the paper by itself.
   - An Admin must explicitly approve the unlock with a written reason (`>= 5` characters).
   - Unlock execution:
     - Replaces the leaked slot in affected Phase 1 / Phase 2 papers with the validated replacement question.
     - Unlocks the remaining non-leaked `LOCKED` questions in that paper back to `APPROVED`, while keeping the `LEAKED` question **permanently blocked (`LEAKED`)**.
     - Regenerates canonical manifests and SHA-256 content hashes, updates `CentreExamAssignment` snapshots, and repackages affected assignments via SEP3B (`force_regenerate=True`, creating a new version `v(N+1)`).
     - Clears `LEAK_LOCKED` on affected sessions, requiring a **fresh Phase 3C release** (new Base32 authorization code + fresh 3-of-5 Shamir custodian shares) before exam delivery can resume.
     - Writes audited unlock/repackage events.

2. **Admin False-Alarm Unlock (`POST /api/admin/leak-reports/{report_public_id}/unlock-false-alarm`):**
   - Separate Admin-only path requiring a mandatory written reason.
   - Restores non-leaked questions to `APPROVED` (unless marked leaked elsewhere, restores cleanly and notes the false-alarm status on the `LeakReport`), clears the session lock, writes an audit event, and still requires a **fresh Phase 3C release** before resuming delivery.

---

## 4. Abuse Safeguards and Plain-Language Limitations

### Safeguards
- **Authenticated reporters only:** Every report requires a valid authenticated session (`ADMIN`, `SETTER`, or an authorized `CANDIDATE` only when `CANDIDATE_SHARE_ENABLED=true`). Anonymous reports are rejected (`401`).
- **Reporter attribution & visibility:** The reporter's username, source (`SHARE_CLICK`, `ADMIN_MANUAL`, `CANDIDATE_CLICK`), target references, and written reason are permanently logged and visible to Admins on the dashboard.
- **Ownership / IDOR protection:** Setters can report only questions they authored (`403` otherwise); candidates (when demo mode is enabled) can report only questions present in their own assigned variant (`403` otherwise).
- **Idempotency:** Reports are deduplicated per `(reporter, question, paper, client_request_id)` so accidental double-clicks return the existing lock record cleanly without creating duplicate events.
- **Rate limiting:** Repeated report calls from a user exceeding `LEAK_REPORT_MAX_PER_WINDOW` within `LEAK_REPORT_WINDOW_SECONDS` return HTTP `429`.
- **Confirmation dialog:** Browser UI requires explicit confirmation (`"Sharing a question locks the whole paper"`) before calling the API.
- **Triage flag for candidate reports:** Any report with `source = CANDIDATE_CLICK` is automatically flagged `NEEDS_INVESTIGATION`—never treated as a confirmed leak.

### Honest Limitations
- **No off-system prevention or observation:** This mechanism cannot observe or stop someone from taking a photograph of a screen, transcribing questions on paper, memorising questions, or sharing content outside the application.
- **Human dependency:** Triggering a lock depends entirely on someone activating the in-app **Share** action or an Admin triggering **Lock paper** manually.
- **Variant attribution is an indicator, not proof:** Per-candidate question/option permutations help investigators narrow which terminal displayed a specific order; they are **investigative indicators only**, never conclusive proof of who leaked an examination paper.
