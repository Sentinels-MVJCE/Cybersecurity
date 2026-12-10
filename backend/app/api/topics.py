"""Topic lookup routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import require_authenticated
from app.models import Topic, User
from app.schemas.question import TopicOut

router = APIRouter(prefix="/api/topics", tags=["topics"])


@router.get("", response_model=list[TopicOut])
def list_topics(
    _current_user: User = Depends(require_authenticated),
    db: Session = Depends(get_db),
) -> list[TopicOut]:
    topics = db.scalars(select(Topic).order_by(Topic.id.asc())).all()
    return [TopicOut.model_validate(t) for t in topics]
