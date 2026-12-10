"""Topic lookup and creation routes (authenticated setters and admins)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.serializers import handle_service_error
from app.core.db import get_db
from app.core.permissions import require_authenticated
from app.models import User
from app.schemas.question import TopicCreateRequest, TopicOut
from app.services import question_service
from app.services.exceptions import ServiceError

router = APIRouter(prefix="/api/topics", tags=["topics"])


@router.get("", response_model=list[TopicOut])
def list_topics(
    _current_user: User = Depends(require_authenticated),
    db: Session = Depends(get_db),
) -> list[TopicOut]:
    topics = question_service.list_active_topics(db)
    return [TopicOut.model_validate(t) for t in topics]


@router.post("", response_model=TopicOut, status_code=status.HTTP_201_CREATED)
def create_topic(
    payload: TopicCreateRequest,
    current_user: User = Depends(require_authenticated),
    db: Session = Depends(get_db),
) -> TopicOut:
    try:
        topic = question_service.create_topic(db, name=payload.name, actor=current_user)
        return TopicOut.model_validate(topic)
    except ServiceError as exc:
        raise handle_service_error(exc) from exc
