# Multi-stage Dockerfile for ExamShield combined Render Web Service
# Builds the Vite/React SPA and serves it together with FastAPI on a single Uvicorn worker.

FROM node:22-bookworm-slim AS frontend-builder

WORKDIR /build/frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run build


FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# ca-certificates for TLS trust; sqlite3 CLI for safe online .backup snapshots on /var/data
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates sqlite3 \
    && rm -rf /var/lib/apt/lists/*

# Keep /app/backend and /app/frontend/dist layout aligned with FastAPI's Path(__file__).parents[2]
WORKDIR /app/backend

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY backend/alembic ./alembic
COPY backend/alembic.ini ./alembic.ini
COPY backend/scripts ./scripts
COPY --from=frontend-builder /build/frontend/dist /app/frontend/dist

# Persistent storage defaults for Render Disk mounted at /var/data (no secrets baked in)
ENV DATABASE_URL="sqlite:////var/data/exam_system.db" \
    PACKAGE_CENTRAL_DIR="/var/data/storage/central" \
    PACKAGE_CENTRE_DIR="/var/data/storage/centres" \
    BACKUP_STORAGE_DIR="/var/data/storage/backups" \
    SYNC_EXPORT_DIR="/var/data/storage/sync" \
    EVIDENCE_STORAGE_DIR="/var/data/storage/evidence" \
    PORT="8000"

EXPOSE 8000

# Create runtime directories on mounted disk, run Alembic migrations (aborting if they fail),
# and launch strictly one Uvicorn worker bound to Render's $PORT.
CMD ["sh", "-ec", "case \"${DATABASE_URL:-}\" in sqlite:///*) db_path=\"${DATABASE_URL#sqlite:///}\"; mkdir -p \"$(dirname \"$db_path\")\" ;; esac; mkdir -p \"${PACKAGE_CENTRAL_DIR}\" \"${PACKAGE_CENTRE_DIR}\" \"${BACKUP_STORAGE_DIR}\" \"${SYNC_EXPORT_DIR}\" \"${EVIDENCE_STORAGE_DIR}\" && alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port \"${PORT:-8000}\" --workers 1"]
