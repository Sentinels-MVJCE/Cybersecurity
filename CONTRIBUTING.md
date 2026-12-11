# Contributing to CYPHER PAPER

Thank you for contributing to **CYPHER PAPER** — developed by **Team SENTINELS** (`Joel`, `Pavan`, `Santosh`, `Sunil`).

This guide outlines repository conventions, local testing expectations, and strict security hygiene required for all contributions.

---

## Repository Conventions

1. **Source-of-Truth Discipline:** Preserve existing authentication, RBAC, cryptographic primitives, Alembic migrations (`0001`–`0017`), and hash-chained audit semantics unless explicitly designing an approved extension.
2. **Service Separation:** Keep paper generation, batch scheduling, cryptography (`backend/app/security/`), and forensic verification independent of FastAPI route handlers (`backend/app/api/`).
3. **Opaque Public Identifiers:** Never expose internal database integer primary keys on Setter, Candidate, or Centre-facing API payloads; use opaque UUID4 `public_id` fields.
4. **No Silent Security Relaxation:** Validation errors, pre-flight infeasibility, integrity verification failures, and step-up errors must fail loudly without falling back to unverified paths.

---

## Development Workflow

### 1. Branching

- Never commit directly to `main` or force-push shared branches.
- Create feature or bugfix branches using descriptive prefixes (`feat/<topic>`, `fix/<topic>`, `docs/<topic>`).

### 2. Local Verification Checklist

Before opening a pull request or committing changes, run all three suites locally:

```powershell
# Backend tests (from backend/)
cd backend
.\.venv\Scripts\pytest.exe -v

# Frontend tests (from frontend/)
cd ..\frontend
npm.cmd run test

# Frontend production bundle (from frontend/)
npm.cmd run build
```

For fresh database schema changes, also verify migrations from scratch:

```powershell
cd backend
.\.venv\Scripts\alembic.exe upgrade head
```

---

## Secret & Data Hygiene (Mandatory)

Never stage or commit sensitive files, credentials, or runtime artifacts:

- `.env`, `.env.local`, or custom runtime env files (commit `.env.example` / `.env.lan.example` only)
- `.custodian_shares.json`
- `*.db`, `*.sqlite`, `*.sqlite3`, `*.db-wal`, `*.db-shm`
- `certs/`, `*.pem`, `*.key`, `storage/`
- Uploaded investigation evidence or generated `.sep3b` / sync bundles

Verify with `git status` and `git diff --cached` prior to committing.

---

## Commit Style

Use concise Conventional Commit headers:

- `feat: ...` for new verified capabilities
- `fix: ...` for defect fixes
- `docs: ...` for documentation updates
- `test: ...` for test-only additions
- `refactor: ...` for structural improvements preserving behavior
