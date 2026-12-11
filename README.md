# CYPHER PAPER

**Protecting the integrity of every examination.**  
*Secure Examination Paper Management, Protection and Distribution Platform*

[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](docs/INSTALLATION.md)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?logo=fastapi&logoColor=white)](docs/API_DOCUMENTATION.md)
[![React](https://img.shields.io/badge/React-18.3-61DAFB?logo=react&logoColor=black)](docs/SYSTEM_ARCHITECTURE.md)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.6-3178C6?logo=typescript&logoColor=white)](frontend/tsconfig.json)
[![SQLite](https://img.shields.io/badge/SQLite-WAL%20%2B%20Alembic%2017%20Migrations-003B57?logo=sqlite&logoColor=white)](docs/DATABASE.md)
[![Cryptography](https://img.shields.io/badge/Crypto-AES--256--GCM%20%7C%20X25519%20%7C%20Ed25519%20%7C%20Shamir%203--of--5-1F2937)](docs/ENCRYPTION.md)

Developed by **Team SENTINELS** — **Joel**, **Pavan**, **Santosh**, **Sunil**  
Repository: [github.com/Sentinels-MVJCE/Cybersecurity](https://github.com/Sentinels-MVJCE/Cybersecurity)

---

## Overview

**CYPHER PAPER** is a security-engineered examination lifecycle platform built around an *assume-breach, data-centric* architecture. It secures confidential questions from initial authoring by Question Setters through constrained batch generation, context-bound encrypted packaging, threshold **3-of-5 Shamir Secret Sharing** release, isolated offline LAN Computer-Based Testing (CBT), signed central synchronization, forensic leak investigation, permanent compromise quarantine, and immutable paper recovery.

Rather than relying on trust in a single database administrator or plain PDF distribution, CYPHER PAPER binds cryptographic protection, role separation, secondary TOTP attribution, and tamper-evident hash-chained auditing across every stage of an examination.

---

## Problem Statement

High-stakes examinations frequently suffer from systemic security weaknesses:

- **Single-Administrator Over-Privilege:** A single user or compromised admin password can view plaintext questions, tamper with papers, or bypass change attribution.
- **Unbound Static Distribution:** Copied PDFs or shared archive links can be moved between centres, sessions, or external chats without cryptographic context checks or revocation.
- **Offline Exam Exposure:** Examination halls with unreliable internet connectivity need local CBT delivery without handing full paper payloads or answer keys to candidate browsers.
- **Unstructured Leak Response:** When suspected content surfaces mid-cycle, legacy systems lack rapid lockdown, forensic similarity tracing, permanent question blocking, and non-destructive paper regeneration.

## Our Solution

CYPHER PAPER separates preparation, key custody, decryption, delivery, and recovery into verifiable security boundaries:

| Security Challenge | CYPHER PAPER Control |
|---|---|
| Plaintext storage & single-key risk | **Per-package 256-bit DEKs** encrypted with **AES-256-GCM**, wrapped with **X25519 + HKDF-SHA256**, signed with **Ed25519** (`SEP3B` v1.0), omitting answer keys from delivery containers. |
| Single-admin decryption capability | Master X25519 private key split via **Shamir 3-of-5** over `GF(2^521 - 1)`. Plaintext decryption happens **strictly in process RAM** only after Base32 centre code verification + 3 custodian shares. |
| Admin credential impersonation | Sensitive paper edits, cap changes, investigations, and unlocks require **RFC 6238 TOTP Step-Up** (`X-Admin-Edit-Token`), bound to session + target, with append-only `QuestionEditHistory` and anomaly flags. |
| Candidate terminal leakage | Single-question API delivery with **per-candidate question/option permutations**, Argon2id seat credentials, optional enrolled workstation tokens (`CentreDevice`), and zero answer keys sent to browsers. |
| Suspected leak & paper compromise | Instant transactional **Leak-Response Lock** (`423 Locked`), setter-scoped isolation, encrypted AES-GCM **Evidence Vault** + similarity matching, **PERMANENTLY_BLOCKED** quarantine, and audited `Paper v(N+1)` recovery. |

---

## Key Features

- **Unified Admin/Custodian & Setter Governance:** Role-based access control (`ADMIN` / `SETTER`) stored via Argon2id and `HttpOnly` JWT cookies, with self-service Setter topic creation and normalized SHA-256 duplicate blocking.
- **Constrained Batch Paper Engine:** Versioned `GenerationConfig` enforcing topic quotas, per-setter concentration limits (`max_per_setter`), usage caps, pre-flight feasibility checks, simulated annealing IRT score-spread optimization, and an independent post-generation validator.
- **Centres, DST Scheduling & `SEP3B` v1.0 Packaging:** Immutable `centre_code` registration, IANA timezone-validated `ExamSession` schedules, HTTP `Range` + `ETag` resumable chunked downloads, and 8-field AAD context binding.
- **Secure Centre Key Release:** Versioned RFC 4648 Base32 (`V1-...`) centre authorization codes (HMAC-SHA256 verifiers), brute-force lockouts, 3-of-5 Shamir RAM release, TTL expiration, and clean crash recovery (`/rearm`).
- **Offline LAN CBT & Enrolled Workstations:** Single-question delivery, deterministic option/question shuffling, monotonic revision autosave, irreversible submission receipts (`SUB-...`), AES-256-GCM answer backups, local CA/SAN HTTPS (`gen_local_certs.py`), and `CentreDevice` revocation.
- **Offline-to-Central Sync & Post-Exam Scoring:** All-or-nothing Ed25519 + AES-GCM + per-record SHA-256 bundle verification into a separate Central DB, conflict preservation (`sync_conflicts`), isolated `imported_audit_logs`, and 3-of-5 post-exam `AnswerKeyPackage` unlocking (`now > end_utc`).
- **Containment, Step-Up, Forensics, Quarantine & Recovery:** Share-Tripwire & manual locks, setter-scoped locks, non-blocking setter-limit violation detector (`QP LEAKED (SUSPECTED)`), encrypted forensic evidence vault + NFKC/near-match/4!-variant indicators, permanent compromise blocking, and `REC-YYYY-NNNN` paper regeneration recovery.
- **Tamper-Evident Audit Ledger:** Append-only SHA-256 hash-chained `audit_logs` starting from `GENESIS_HASH`, plus non-destructive alert acknowledgements (`AlertAcknowledgement`).

---

## System Architecture & Workflows

```mermaid
flowchart TD
    subgraph Clients["Clients (Zero-CDN Local / LAN / HTTPS SPA)"]
        SetterUI["Setter Workspace (/setter/*)"]
        AdminUI["Admin & Custodian Console (/admin/*)"]
        CBTUI["Candidate CBT Terminal (/cbt/exam)"]
    end

    subgraph Edge["FastAPI Security Boundary (backend/app/main.py)"]
        Middleware["Strict Origin Check + CSP (default-src 'self') + Cache-Control: no-store"]
        RBAC["Auth & RBAC (HttpOnly JWT / X-Admin-Edit-Token / CBT HMAC + X-Device-Token)"]
    end

    subgraph Core["Single-Worker FastAPI Core (backend/app/)"]
        Routers["16 Domain API Routers (153 Paths / 170 Operations)"]
        Services["Generation, Validation, Packaging, Release, CBT, Sync, Forensics & Recovery Services"]
        Security["AES-256-GCM, X25519+HKDF, Ed25519, Shamir GF(2^521-1), RFC 6238 TOTP, SHA-256 Chain"]
        RAM["In-Memory Release & DEK Vault (TTL + Crash/Leak Wipe)"]
    end

    subgraph Data["SQLite WAL + Isolated Encrypted File Stores"]
        DB["SQLite (63 ORM Tables, 17 Alembic Migrations, Foreign Keys ON)"]
        Files["PACKAGE_CENTRAL_DIR | PACKAGE_CENTRE_DIR | BACKUP | SYNC | EVIDENCE Vault"]
    end

    SetterUI --> Middleware
    AdminUI --> Middleware
    CBTUI --> Middleware
    Middleware --> RBAC --> Routers --> Services
    Services --> Security
    Services --> RAM
    Services --> DB
    Services --> Files
```

### Examination Paper Lifecycle

```mermaid
flowchart LR
    A["Question Bank (SETTER -> APPROVED)"] --> B["Batch Engine + Fairness + Independent Validator"]
    B --> C["Centre Assignment + Snapshots"]
    C --> D["SEP3B v1.0 Sealed Package (AES-GCM + Ed25519)"]
    D --> E["Verified Centre Store (READY_FOR_OFFLINE_EXAM)"]
    E --> F["Base32 Code + 3-of-5 Shamir RAM Unlock"]
    F --> G["Offline CBT Delivery + Autosave + Submit"]
    G --> H["Signed SyncBundle Import + Post-Exam 3-of-5 Scoring"]
```

For full architecture diagrams (Authentication/Step-Up Sequence, Envelope Encryption & `SEP3B` Flow, Custodian Shamir Recovery Sequence, ER Schema, and Replacement Recovery Pipeline), see the [Architecture](docs/SYSTEM_ARCHITECTURE.md), [Encryption](docs/ENCRYPTION.md), [Authentication](docs/AUTHENTICATION.md), [Database](docs/DATABASE.md), and [User Guide](docs/USER_GUIDE.md) documents.

---

## Technology Stack

| Layer | Technologies Verified in Repository |
|---|---|
| **Backend API** | Python `3.12+`, FastAPI (`>=0.115.0`), Uvicorn (`>=0.30.0`), Pydantic v2 (`>=2.9.0`), Pydantic Settings |
| **Database & Migrations** | SQLite 3 (WAL mode, `foreign_keys=ON`), SQLAlchemy 2 (`>=2.0.35`), Alembic (`>=1.13.3`, migrations `0001`–`0017`) |
| **Security & Cryptography** | `cryptography` (`>=43.0.0`: AES-256-GCM, X25519, HKDF-SHA256, Ed25519), `argon2-cffi`, `PyJWT`, Python `hashlib`/`hmac`, custom Shamir Secret Sharing over `GF(2^521 - 1)` |
| **Scheduling & Validation** | `numpy`, `tzdata`, `email-validator`, `phonenumbers` (E.164 normalization) |
| **Frontend SPA** | React `18.3.x`, React Router DOM `6.28.x`, TypeScript `5.6.x`, Vite `6.0.x` (built into static zero-CDN `frontend/dist/`) |
| **Automated Testing** | `pytest` (`>=8.3.0`) + `httpx`, Vitest `2.1.x` + React Testing Library (`@testing-library/react`, `jsdom`) |

---

## Quickstart & Local Setup

> Full instructions including `.env` variable requirements and PowerShell/Linux commands live in [docs/INSTALLATION.md](docs/INSTALLATION.md).

```powershell
# 1. Backend environment & dependencies
cd backend
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt

# 2. Configure .env (copy from .env.example or .env.lan.example and populate random secrets)
#    Fail-fast startup validates JWT_SECRET_KEY, CENTRE_AUTH_HMAC_KEY, signing keys, and storage paths.

# 3. Apply all 17 Alembic migrations
.\.venv\Scripts\alembic.exe upgrade head

# 4. Seed repeatable ephemeral hackathon demo environment (prints one-time credentials)
.\.venv\Scripts\python.exe scripts\demo_seed.py --reset

# 5. Build zero-CDN frontend bundle
cd ..\frontend
npm.cmd install
npm.cmd run build

# 6. Start combined FastAPI + SPA server (strictly 1 worker for RAM release vault consistency)
cd ..\backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
```

Browse to `http://127.0.0.1:8000` (API Swagger UI: `http://127.0.0.1:8000/docs`).

---

## Repository Structure

```text
Cybersecurity/
├── backend/
│   ├── alembic/                  # 17 ordered SQLite schema migrations (0001–0017)
│   ├── app/
│   │   ├── api/                  # 16 thin FastAPI routers (153 paths / 170 operations)
│   │   ├── core/                 # Fail-fast config, SQLite DB engine, Argon2id/JWT/RBAC
│   │   ├── models/               # SQLAlchemy 2.0 schema (63 ORM tables)
│   │   ├── schemas/              # Pydantic v2 contracts
│   │   ├── security/             # AES-GCM/X25519, Ed25519, Shamir, Base32 AuthCode, TOTP, Hash Chain
│   │   └── services/             # Generation, packaging, release RAM vault, CBT, sync, forensics, recovery
│   ├── scripts/                  # seed.py, demo_seed.py, seed_scale.py, gen_local_certs.py, benchmark
│   └── tests/                    # 24 pytest integration & security test suites
├── frontend/
│   ├── src/
│   │   ├── api/                  # Credentialed relative /api client
│   │   ├── components/           # Role-scoped AppShell, ProtectedRoute, security controls
│   │   ├── pages/                # 29 routed UI views (Admin, Setter, Candidate CBT)
│   │   └── tests/                # 13 Vitest + React Testing Library test files
│   └── package.json
├── docs/                         # Core architecture, API, DB, crypto, security, user & demo docs
├── screenshots/                  # Guide & storage location for sanitized demo captures
├── Dockerfile                    # Single-container Node build + Python 3.12 single-worker runtime
├── .dockerignore                 # Excludes DBs, keys, custodian shares, caches, runtime storage
├── DEPLOY_RENDER.md              # Verified Render deployment & proxy caveat reference
├── SECURITY.md                   # Vulnerability disclosure policy & trust scope
├── CONTRIBUTING.md               # Contribution workflow & secret hygiene rules
├── CODE_OF_CONDUCT.md            # Open-source conduct standards
└── CHANGELOG.md                  # Chronological milestone history
```

---

## Testing, Benchmarks & Honest Limitations

- **Automated Verification Suites:** `24` backend pytest suites (`backend/tests/`) and `13` frontend Vitest suites (`frontend/src/tests/`) cover authentication, Shamir reconstruction, Phase 2 batch optimization/validation, `SEP3B` signatures/AAD binding, Phase 3C RAM decryption/crash recovery, Phase 3D offline delivery/autosave, Phase 4 two-DB sync/hardening, Share-Tripwire locks, Admin TOTP step-up, leak investigations, quarantine blocking, recovery regeneration, setter-scoped locks, limit violation checks, and alert triage.
- **Simulated Concurrent CBT Benchmark (`TESTED-SIMULATED`):** Under 16 worker threads against SQLite WAL (`busy_timeout=5000ms`), documented runs in [docs/TEST_AND_BENCHMARK_REPORT.md](docs/TEST_AND_BENCHMARK_REPORT.md) recorded `12.51 req/s` median throughput at 100 candidates (`25` total `SQLITE_BUSY` errors across 3 runs) and `9.86 req/s` median throughput at 200 candidates (`194` `SQLITE_BUSY` errors across 3 runs); a 300-candidate pass was explicitly skipped (`NOT EXECUTED`). PostgreSQL or serialized single-writer `audit_logs` commits are recommended beyond 100 concurrent active CBT writers.
- **Documented Security & Operational Limits:**
  - Software controls cannot observe or stop external photography, printed transcription, memorization, or verbal sharing.
  - Compromise quarantine halts future controlled paper generation and unreleased centre use; it cannot delete already downloaded or externally copied text.
  - Python `bytes` immutability means RAM scrubbing relies on zeroizing mutable `bytearray` buffers cleanly in `finally` blocks rather than hardware enclaves.
  - Offline centre servers enforce schedule windows via host UTC clocks (requiring NTP sync before air-gapping).
  - Reverse-proxy IP handling for rate-limit buckets and single-worker RAM state constraints are detailed in [docs/SECURITY.md](docs/SECURITY.md) and [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

---

## Complete Documentation Index

| Document | Focus |
|---|---|
| [docs/PROJECT_OVERVIEW.md](docs/PROJECT_OVERVIEW.md) | Problem context, core principles, end-to-end scope |
| [docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md) | Layered components, FastAPI/React communication, single-worker design |
| [docs/FEATURES.md](docs/FEATURES.md) | Complete verified feature breakdown across Phases 1–4 & security extensions |
| [docs/SECURITY.md](docs/SECURITY.md) | Trust boundaries, hash-chained audit ledger, rate limits, residual risks |
| [docs/ENCRYPTION.md](docs/ENCRYPTION.md) | AES-256-GCM, X25519+HKDF, Ed25519 `SEP3B` flow, Shamir 3-of-5 RAM custody |
| [docs/AUTHENTICATION.md](docs/AUTHENTICATION.md) | Unified `ADMIN`/`SETTER` RBAC, `HttpOnly` JWT, RFC 6238 Step-Up TOTP, CBT auth |
| [docs/DATABASE.md](docs/DATABASE.md) | Mermaid ER diagram, 63-table catalog, 17 Alembic migrations (`0001`–`0017`) |
| [docs/API_DOCUMENTATION.md](docs/API_DOCUMENTATION.md) | Full reference of all 153 paths / 170 HTTP API operations |
| [docs/INSTALLATION.md](docs/INSTALLATION.md) | Prerequisites, `.env` keys, migrations, seeding, tests, local run |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Single-container Docker / Render deployment, `/var/data`, offline LAN PKI |
| [docs/USER_GUIDE.md](docs/USER_GUIDE.md) | Step-by-step workflows for Admins/Custodians, Setters, Candidates + lifecycle diagrams |
| [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md) | Structured judge demo walkthrough with `demo_seed.py --reset` |
| [screenshots/README.md](screenshots/README.md) | Recommended UI screen captures mapped to application routes |

---

## Contributors — Team SENTINELS

- **Joel**
- **Pavan**
- **Santosh**
- **Sunil**

For vulnerability reporting guidelines, see [SECURITY.md](SECURITY.md). For contribution rules and release history, see [CONTRIBUTING.md](CONTRIBUTING.md), [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), and [CHANGELOG.md](CHANGELOG.md).
