"""Tamper-evident hash-chained security audit log service."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog
from app.models.entities import utc_now
from app.services.fingerprint_service import format_utc_timestamp

GENESIS_HASH = "0" * 64


def compute_audit_event_hash(
    *,
    prev_hash: str,
    event_type: str,
    actor_user_id: int | None,
    actor_username: str,
    target_type: str,
    target_ref: str,
    details_json: str,
    created_at: datetime,
) -> str:
    canonical = json.dumps(
        {
            "prev_hash": prev_hash,
            "event_type": event_type,
            "actor_user_id": actor_user_id,
            "actor_username": actor_username,
            "target_type": target_type,
            "target_ref": target_ref,
            "details_json": details_json,
            "created_at_utc": format_utc_timestamp(created_at),
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def record_audit_event(
    db: Session,
    *,
    event_type: str,
    actor_user_id: int | None,
    actor_username: str,
    target_type: str,
    target_ref: str,
    details: dict | None = None,
    commit: bool = False,
) -> AuditLog:
    """Append a hash-chained audit event linked to the latest log entry."""
    latest_hash = db.scalar(
        select(AuditLog.event_hash).order_by(AuditLog.id.desc()).limit(1)
    )
    prev_hash = latest_hash or GENESIS_HASH
    now = utc_now()
    details_json = json.dumps(
        details or {},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
    event_hash = compute_audit_event_hash(
        prev_hash=prev_hash,
        event_type=event_type,
        actor_user_id=actor_user_id,
        actor_username=actor_username,
        target_type=target_type,
        target_ref=target_ref,
        details_json=details_json,
        created_at=now,
    )
    entry = AuditLog(
        event_type=event_type,
        actor_user_id=actor_user_id,
        actor_username=actor_username,
        target_type=target_type,
        target_ref=target_ref,
        details_json=details_json,
        prev_hash=prev_hash,
        event_hash=event_hash,
        created_at=now,
    )
    db.add(entry)
    if commit:
        db.commit()
    else:
        db.flush()
    return entry


@dataclass(frozen=True)
class AuditChainVerification:
    valid: bool
    total_events: int
    broken_at_sequence: int | None = None


def verify_audit_chain(db: Session) -> AuditChainVerification:
    """Verify hash chaining across all audit log entries in chronological order."""
    entries = list(db.scalars(select(AuditLog).order_by(AuditLog.id.asc())).all())
    expected_prev = GENESIS_HASH
    for idx, entry in enumerate(entries, start=1):
        if entry.prev_hash != expected_prev:
            return AuditChainVerification(
                valid=False,
                total_events=len(entries),
                broken_at_sequence=idx,
            )
        recomputed = compute_audit_event_hash(
            prev_hash=entry.prev_hash,
            event_type=entry.event_type,
            actor_user_id=entry.actor_user_id,
            actor_username=entry.actor_username,
            target_type=entry.target_type,
            target_ref=entry.target_ref,
            details_json=entry.details_json,
            created_at=entry.created_at,
        )
        if recomputed != entry.event_hash:
            return AuditChainVerification(
                valid=False,
                total_events=len(entries),
                broken_at_sequence=idx,
            )
        expected_prev = entry.event_hash

    return AuditChainVerification(valid=True, total_events=len(entries))


@dataclass(frozen=True)
class PaginatedAuditLogs:
    items: list[AuditLog]
    total: int
    page: int
    page_size: int
    total_pages: int
    chain_valid: bool


def list_audit_logs(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 25,
) -> PaginatedAuditLogs:
    total = int(db.scalar(select(func.count()).select_from(AuditLog)) or 0)
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1
    items = list(
        db.scalars(
            select(AuditLog)
            .order_by(AuditLog.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
    )
    chain = verify_audit_chain(db)
    return PaginatedAuditLogs(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        total_pages=total_pages,
        chain_valid=chain.valid,
    )
