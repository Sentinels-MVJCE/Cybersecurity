"""Admin management of Setter accounts (create, list, activate, deactivate)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.auth import hash_password
from app.models import User, UserRole
from app.models.entities import utc_now
from app.security.audit import record_audit_event
from app.services.exceptions import DuplicateResourceError, ForbiddenError, NotFoundError


def list_setters(db: Session) -> list[User]:
    """List all setter accounts ordered by username."""
    return list(
        db.scalars(
            select(User)
            .where(User.role == UserRole.SETTER)
            .order_by(User.username.asc())
        ).all()
    )


def create_setter(
    db: Session,
    *,
    username: str,
    password: str,
    actor: User,
) -> User:
    """Create a new active SETTER account."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can create setter accounts")

    cleaned_username = username.strip()
    existing = db.scalar(select(User.id).where(User.username == cleaned_username))
    if existing is not None:
        raise DuplicateResourceError(f"Username '{cleaned_username}' already exists")

    user = User(
        username=cleaned_username,
        password_hash=hash_password(password),
        role=UserRole.SETTER,
        is_active=True,
        created_at=utc_now(),
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise DuplicateResourceError("Username already exists") from exc

    record_audit_event(
        db,
        event_type="SETTER_CREATED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="USER",
        target_ref=user.username,
        details={"role": UserRole.SETTER.value},
    )
    db.commit()
    db.refresh(user)
    return user


def set_setter_active(
    db: Session,
    *,
    username: str,
    is_active: bool,
    actor: User,
) -> User:
    """Activate or deactivate a setter account."""
    if actor.role != UserRole.ADMIN:
        raise ForbiddenError("Only administrators can manage setter accounts")

    user = db.scalar(select(User).where(User.username == username.strip()))
    if user is None:
        raise NotFoundError("Setter account not found")
    if user.role != UserRole.SETTER:
        raise ForbiddenError("Only SETTER accounts can be modified via this endpoint")

    user.is_active = is_active
    record_audit_event(
        db,
        event_type="SETTER_ACTIVATED" if is_active else "SETTER_DEACTIVATED",
        actor_user_id=actor.id,
        actor_username=actor.username,
        target_type="USER",
        target_ref=user.username,
        details={"is_active": is_active},
    )
    db.commit()
    db.refresh(user)
    return user
