# System Architecture — CYPHER PAPER

This document describes the modular software architecture of **CYPHER PAPER** based on the implemented FastAPI backend (`backend/app/`) and React SPA frontend (`frontend/src/`).

---

## 1. High-Level Architecture

CYPHER PAPER is packaged as a unified single-worker FastAPI service serving both REST endpoints (`/api/*`) and the prebuilt static React Single-Page Application (`frontend/dist/`). In multi-node deployments, an online **Central Authority** prepares banks, batches, assignments, and `SEP3B` packages, while an air-gapped or LAN-isolated **Offline Centre Server** unlocks packages in RAM, runs CBT exams, and exports signed sync bundles back to Central.

```mermaid
flowchart TD
    subgraph ClientLayer["Browser Clients (Local / LAN / HTTPS)"]
        AdminUI["Admin / Custodian Console (React SPA)"]
        SetterUI["Setter Authoring Workspace (React SPA)"]
        CandidateUI["Untrusted Candidate CBT Browser"]
    end

    subgraph SecurityMiddleware["FastAPI Security & Origin Boundary"]
        OriginGuard["LAN Strict Origin Guard + CSP + Cache-Control: no-store"]
        AuthDeps["Auth & RBAC (JWT HttpOnly Cookie / CBT HMAC / X-Admin-Edit-Token / X-Device-Token)"]
    end

    subgraph BackendApp["FastAPI Application (Single Uvicorn Worker)"]
        Routers["Thin API Routers (backend/app/api/*)"]
        Services["Domain Services (backend/app/services/*)"]
        Crypto["Security Primitives (AES-256-GCM, X25519, HKDF, Ed25519, Shamir GF(2^521-1), TOTP)"]
        RAMVault["In-Memory Release & DEK Vault (TTL + Crash Wipe)"]
        Scanner["Background Violation Rescan Thread"]
    end

    subgraph PersistenceLayer["Persistence & Isolated File Stores"]
        SQLiteDB["SQLite DB (WAL Mode, Foreign Keys ON, Hash-Chained AuditLog)"]
        PkgCentral["Central Package Store (PACKAGE_CENTRAL_DIR)"]
        PkgCentre["Centre Package Store (PACKAGE_CENTRE_DIR)"]
        VaultEvidence["Encrypted Evidence Vault (EVIDENCE_STORAGE_DIR)"]
        SyncBackups["Sync Bundles & Answer Backups (SYNC_EXPORT_DIR / BACKUP_STORAGE_DIR)"]
    end

    AdminUI --> OriginGuard
    SetterUI --> OriginGuard
    CandidateUI --> OriginGuard
    OriginGuard --> AuthDeps --> Routers
    Routers --> Services
    Services --> Crypto
    Services --> RAMVault
    Scanner --> Services
    Services --> SQLiteDB
    Services --> PkgCentral
    Services --> PkgCentre
    Services --> VaultEvidence
    Services --> SyncBackups
```

---

## 2. Backend Module Layout (`backend/app/`)

| Layer | Directory | Responsibility |
|---|---|---|
| **API Entry & Middleware** | `backend/app/main.py` | Lifespan recovery (`recover_interrupted_jobs`, `recover_interrupted_releases`), background violation rescan daemon (`VIOLATION_SCAN_INTERVAL_SECONDS`), CORS, `lan_security_headers_and_origin_guard`, `/api/health`, router wiring, and SPA fallback serving `frontend/dist/`. |
| **Thin Routers** | `backend/app/api/` | 16 modular FastAPI routers (`auth`, `topics`, `questions`, `admin`, `centres`, `assignments`, `packages`, `releases`, `cbt`, `cbt_admin`, `leak_reports`, `stepup`, `investigations`, `quarantine`, `recovery`, `violations`) handling HTTP validation and response serialization only. |
| **Core Infrastructure** | `backend/app/core/` | `config.py` (fail-fast Pydantic settings), `db.py` (SQLAlchemy 2.0 engine + SQLite PRAGMAs), `auth.py` (Argon2id + HS256 JWT + cookies), `permissions.py` (unified `ADMIN`/`SETTER` RBAC, `UserSession` binding, CBT token, device token, active-exam host allowlist). |
| **Domain Services** | `backend/app/services/` | Business logic separated from FastAPI: authoring, Phase 1 & 2 paper generation, independent validator, packaging/download/readiness, release state machine, CBT variant/delivery/sync/scoring, step-up attribution, leak lock, investigation, quarantine, recovery, violation scanning. |
| **Cryptography & Audit** | `backend/app/security/` | `shamir.py`, `envelope.py`, `signing.py`, `auth_code.py`, `totp.py`, `audit.py`. |
| **ORM & Migrations** | `backend/app/models/`, `backend/alembic/` | SQLAlchemy 2.0 declarative schema (`entities.py`) and 17 ordered Alembic migrations (`0001`–`0017`). |

---

## 3. Frontend Architecture (`frontend/src/`)

- **Router (`src/App.tsx`):** Protected route wrappers (`ProtectedRoute`) split between `/setter/*` (`SETTER`), `/admin/*` (`ADMIN`), `/login`, `/cbt/login`, and `/cbt/exam` (29 routed views total).
- **Navigation Shell (`src/components/AppShell.tsx`):** Role-scoped sidebar navigation separating Setter authoring actions from Admin custody, packaging, release, investigation, quarantine, recovery, and audit tools.
- **API Client (`src/api/client.ts`):** Relative same-origin `/api/*` requests with `credentials: "include"`, optional `X-Client-Fingerprint`, `X-Device-Token`, and `X-Admin-Edit-Token` headers.
- **Offline Zero-CDN Guarantee:** Production builds bundle all JavaScript, styles, and fonts locally inside `frontend/dist/` with strict CSP (`default-src 'self'`).

---

## 4. Frontend–Backend Communication Flow

```mermaid
sequenceDiagram
    participant Browser as React SPA (frontend/src)
    participant Guard as FastAPI Origin & Header Guard
    participant API as FastAPI Router + RBAC Dep
    participant Svc as Domain Service / Crypto
    participant Store as SQLite WAL + File Vault

    Browser->>Guard: HTTP Request (/api/... + credentials: include)
    Guard->>Guard: Validate Origin against CORS_ORIGINS on mutations
    Guard->>API: Forward request with cookies & security headers
    API->>API: Verify JWT/CBT cookie, UserSession & optional TOTP/Device token
    API->>Svc: Execute typed service operation
    Svc->>Store: Atomic SQLite transaction + Hash-chained AuditLog append
    Store-->>Svc: Commit / File integrity confirmation
    Svc-->>API: Sanitized response (public_id only, zero answer keys to CBT)
    API-->>Guard: JSON / Stream + Cache-Control: no-store
    Guard-->>Browser: Response with CSP, X-Frame-Options: DENY, nosniff
```

---

## 5. Single-Worker Concurrency & Storage Architecture

- **Why One Uvicorn Worker Is Mandatory:** Phase 3C stores reconstructed master keys, Shamir share vaults, and decrypted exam paper handles strictly inside Python process memory (`backend/app/services/release_memory.py`). Running multiple OS worker processes would fragment or lose unlock state across workers.
- **SQLite Operational Tuning:** `backend/app/core/db.py` sets `PRAGMA foreign_keys = ON`, `PRAGMA journal_mode = WAL`, `PRAGMA synchronous = NORMAL`, and `PRAGMA busy_timeout = 5000` (5 seconds).
- **Database + Filesystem Coupling:** Five file directories (`PACKAGE_CENTRAL_DIR`, `PACKAGE_CENTRE_DIR`, `BACKUP_STORAGE_DIR`, `SYNC_EXPORT_DIR`, `EVIDENCE_STORAGE_DIR`) store encrypted containers, backups, sync payloads, and evidence linked by path and SHA-256 hashes inside SQLite. Backups must capture both the database and these directories atomically.
