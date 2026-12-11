# Project Overview — CYPHER PAPER

**Tagline:** *Protecting the integrity of every examination.*  
**Platform:** Secure Examination Paper Management, Protection and Distribution Platform  
**Team:** **SENTINELS** (`Joel`, `Pavan`, `Santosh`, `Sunil`)  
**Repository:** `https://github.com/Sentinels-MVJCE/Cybersecurity`

---

## 1. Problem Context

Conventional examination workflows rely on ad-hoc file sharing, single-administrator trust, shared plaintext storage, and post-hoc manual audits. These gaps create high-impact failure modes:

- **Single-Point Insider Risk:** A single administrator with database or password access can alter papers, inspect questions early, or inject biased items without cryptographic attribution.
- **Uncontrolled Paper Distribution:** Static PDFs or unauthenticated downloads allow examination files to be copied, moved across centres, or decrypted ahead of exam schedules without context binding.
- **Unreliable Offline Delivery:** Exam centres with restricted or unreliable internet connectivity struggle to run tamper-resistant Computer-Based Testing (CBT) without exposing answer keys or full papers to candidate workstations.
- **Slow Incident Containment:** When a suspected leak surfaces, teams often lack fast locking mechanisms, forensic variant tracking, quarantined question blocking, and structured regeneration workflows.

---

## 2. How CYPHER PAPER Addresses This

**CYPHER PAPER** implements an end-to-end, layered examination security lifecycle combining software isolation, applied cryptography, threshold key custody, offline CBT delivery, and incident recovery:

1. **Authenticated Authoring & Unified Custody (`Phase 1`):** Role-separated question creation (`SETTER`) and unified administration/trustee oversight (`ADMIN`) backed by Argon2id hashing, `HttpOnly` JWT sessions, topic governance, normalized SHA-256 duplicate rejection, and canonical SHA-256 paper manifests.
2. **Constrained Fair Batch Generation (`Phase 2`):** Versioned batch generation rules (`GenerationConfig`) enforcing exact topic quotas, per-setter caps (`max_per_setter`), simulated annealing logistic IRT balance, pre-flight feasibility checks, and an independent post-generation validator.
3. **Centre Scheduling & Context-Bound Packaging (`Phase 3A` & `Phase 3B`):** Immutable centre codes (`ExamCentre`), DST-safe `ExamSession` scheduling, snapshot-bound assignments, and deterministic `SEP3B` v1.0 encrypted binary packages (`AES-256-GCM` + `X25519`/`HKDF-SHA256` DEK wrap + `Ed25519` manifest signatures + HTTP Range resumable verified transfers).
4. **Threshold Unlock & In-Memory Delivery (`Phase 3C` & `Phase 3D`):** Single-use RFC 4648 Base32 `V1-...` centre authorization codes paired with strict **3-of-5 Shamir Secret Sharing** (`GF(2^521 - 1)`) reconstruction strictly in process memory, serving single-question per-candidate permuted CBT views without ever transmitting decryption keys or answer keys to browsers.
5. **Offline-to-Central Sync & LAN Hardening (`Phase 4`):** Cryptographically signed/encrypted `SyncBundle` verification & restore into an isolated central database, conflict preservation (`sync_conflicts`), post-exam 3-of-5 answer-key scoring, workstation enrolment (`CentreDevice`), local CA/TLS provisioning, and global origin/CSP guards.
6. **Containment, Step-Up Attribution, Forensics, Quarantine & Recovery:** Share-Tripwire & manual locks (`423 Locked`), RFC 6238 TOTP Admin Step-Up tokens + attribution logs, encrypted AES-256-GCM forensic evidence vault & similarity engine, permanent compromise quarantine (`PERMANENTLY_BLOCKED`), idempotent replacement recovery (`REC-YYYY-NNNN` -> `Paper v(N+1)`), setter-scoped locks, non-blocking setter-limit violation reporting, and non-destructive alert triage.

---

## 3. Core Design Principles

- **Assume Breach & Data-Centric Protection:** Examination content stays encrypted until authorized custodian release, and sensitive decryption happens in wipeable in-memory `bytearray` buffers with answer keys stripped from delivery containers.
- **Separation of Authority:** Setters create/replace items; Admins manage approvals, step-up edits, investigations, and recovery; 3-of-5 Key Custodians are required to unlock exam payloads and sealed answer keys. No single individual or role completes an unlock alone.
- **No Fabricated Proof or Guarantees:** Similarity scores, setter-limit anomalies, and `4! = 24` option permutation overlaps are surfaced strictly as investigative indicators — never as automated guilt declarations — and environmental limits (screenshots, host clock skew, Python memory constraints) are documented transparently.
- **Zero Internet Dependency During Exam Execution:** Once provisioned with the `.sep3b` container, `CentreAuthCode`, candidate roster, and enrolled workstation tokens, an exam centre operates completely offline over local LAN HTTPS.
