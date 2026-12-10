"""Database entity definitions."""

from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum as SAEnum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base


class UTCDateTime(TypeDecorator):
    """Store UTC timestamps and always return timezone-aware UTC datetimes."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


def utc_now() -> datetime:
    """Return current UTC datetime truncated to seconds for consistent serialization."""
    return datetime.now(timezone.utc).replace(microsecond=0)


def new_uuid() -> str:
    return str(uuid.uuid4())


class UserRole(str, enum.Enum):
    SETTER = "SETTER"
    ADMIN = "ADMIN"


class Difficulty(str, enum.Enum):
    EASY = "EASY"
    MEDIUM = "MEDIUM"
    HARD = "HARD"


class QuestionStatus(str, enum.Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class DistributionStatus(str, enum.Enum):
    SEALED = "SEALED"
    RELEASED = "RELEASED"
    REVOKED = "REVOKED"


class KeySessionStatus(str, enum.Enum):
    OPEN = "OPEN"
    AUTHORIZED = "AUTHORIZED"
    RELEASED = "RELEASED"
    EXPIRED = "EXPIRED"


class JobStatus(str, enum.Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[UserRole] = mapped_column(
        SAEnum(UserRole, name="user_role"), nullable=False
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    authored_questions: Mapped[list["Question"]] = relationship(
        back_populates="setter",
        foreign_keys="Question.setter_id",
    )
    reviewed_questions: Mapped[list["Question"]] = relationship(
        back_populates="reviewer",
        foreign_keys="Question.reviewed_by",
    )
    key_custodian: Mapped["KeyCustodian | None"] = relationship(
        back_populates="user",
        uselist=False,
    )


class Topic(Base):
    __tablename__ = "topics"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), unique=True, nullable=False)
    normalized_name: Mapped[str] = mapped_column(
        String(120), unique=True, nullable=False, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    questions: Mapped[list["Question"]] = relationship(back_populates="topic")
    creator: Mapped["User | None"] = relationship(foreign_keys=[created_by])


class Question(Base):
    __tablename__ = "questions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    setter_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    topic_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("topics.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    difficulty: Mapped[Difficulty] = mapped_column(
        SAEnum(Difficulty, name="difficulty_level"), nullable=False
    )
    # Optional per-question numeric IRT difficulty override (recalibratable from real exam data)
    difficulty_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    option_a: Mapped[str] = mapped_column(String(500), nullable=False)
    option_b: Mapped[str] = mapped_column(String(500), nullable=False)
    option_c: Mapped[str] = mapped_column(String(500), nullable=False)
    option_d: Mapped[str] = mapped_column(String(500), nullable=False)
    correct_option: Mapped[str] = mapped_column(String(1), nullable=False)
    status: Mapped[QuestionStatus] = mapped_column(
        SAEnum(QuestionStatus, name="question_status"),
        default=QuestionStatus.PENDING,
        nullable=False,
        index=True,
    )
    normalized_hash: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    reviewed_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False
    )

    setter: Mapped["User"] = relationship(
        back_populates="authored_questions",
        foreign_keys=[setter_id],
    )
    reviewer: Mapped["User | None"] = relationship(
        back_populates="reviewed_questions",
        foreign_keys=[reviewed_by],
    )
    topic: Mapped["Topic"] = relationship(back_populates="questions")


class GenerationConfig(Base):
    __tablename__ = "generation_configs"
    __table_args__ = (
        UniqueConstraint("name", "version", name="uq_generation_config_name_version"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    num_papers: Mapped[int] = mapped_column(Integer, nullable=False)
    questions_per_paper: Mapped[int] = mapped_column(Integer, nullable=False)
    topic_quotas_json: Mapped[str] = mapped_column(Text, nullable=False)
    max_per_setter: Mapped[int] = mapped_column(Integer, nullable=False)
    difficulty_map_json: Mapped[str] = mapped_column(Text, nullable=False)
    fairness_target_spread: Mapped[float] = mapped_column(Float, nullable=False)
    max_question_usage: Mapped[int | None] = mapped_column(Integer, nullable=True)
    usage_cap_buffer: Mapped[int] = mapped_column(Integer, default=2, nullable=False)
    max_pairwise_overlap: Mapped[int | None] = mapped_column(Integer, nullable=True)
    overlap_is_hard: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    creator: Mapped["User"] = relationship()


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[JobStatus] = mapped_column(
        SAEnum(JobStatus, name="job_status"),
        default=JobStatus.QUEUED,
        nullable=False,
        index=True,
    )
    progress_done: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    progress_total: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    stage_message: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    creator: Mapped["User"] = relationship()
    batch: Mapped["PaperBatch | None"] = relationship(back_populates="job", uselist=False)


class PaperBatch(Base):
    __tablename__ = "paper_batches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    job_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("jobs.id", ondelete="SET NULL"), unique=True, nullable=True
    )
    config_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("generation_configs.id", ondelete="RESTRICT"), nullable=False
    )
    config_snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    seed: Mapped[int] = mapped_column(Integer, nullable=False)
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(
        String(64), unique=True, nullable=False, index=True
    )
    num_papers: Mapped[int] = mapped_column(Integer, nullable=False)
    questions_per_paper: Mapped[int] = mapped_column(Integer, nullable=False)
    fairness_report_json: Mapped[str] = mapped_column(Text, nullable=False)
    overlap_report_json: Mapped[str] = mapped_column(Text, nullable=False)
    distribution_summary_json: Mapped[str] = mapped_column(Text, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    job: Mapped["Job | None"] = relationship(back_populates="batch")
    config: Mapped["GenerationConfig"] = relationship()
    creator: Mapped["User"] = relationship()
    papers: Mapped[list["Paper"]] = relationship(
        back_populates="batch",
        order_by="Paper.paper_index",
    )


class Paper(Base):
    __tablename__ = "papers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    batch_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("paper_batches.id", ondelete="CASCADE"), nullable=True, index=True
    )
    paper_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    random_seed: Mapped[int] = mapped_column(Integer, nullable=False)
    manifest_json: Mapped[str] = mapped_column(Text, nullable=False)
    fingerprint_sha256: Mapped[str] = mapped_column(String(64), nullable=False)

    # Phase 2 split canonical manifests & full content fingerprint + optional AES-256-GCM sealing
    manifest_content_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    manifest_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    manifest_metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    paper_content_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    paper_content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_encrypted: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    encrypted_ephemeral_pub_b64: Mapped[str | None] = mapped_column(String(128), nullable=True)
    encrypted_wrapped_dek_b64: Mapped[str | None] = mapped_column(Text, nullable=True)
    encrypted_wrap_nonce_b64: Mapped[str | None] = mapped_column(String(64), nullable=True)
    encrypted_payload_b64: Mapped[str | None] = mapped_column(Text, nullable=True)
    encrypted_payload_nonce_b64: Mapped[str | None] = mapped_column(String(64), nullable=True)

    creator: Mapped["User"] = relationship()
    batch: Mapped["PaperBatch | None"] = relationship(back_populates="papers")
    paper_questions: Mapped[list["PaperQuestion"]] = relationship(
        back_populates="paper",
        order_by="PaperQuestion.position",
        cascade="all, delete-orphan",
    )


class PaperQuestion(Base):
    __tablename__ = "paper_questions"
    __table_args__ = (
        UniqueConstraint("paper_id", "position", name="uq_paper_questions_paper_pos"),
    )

    paper_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="CASCADE"), primary_key=True
    )
    question_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="RESTRICT"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)

    paper: Mapped["Paper"] = relationship(back_populates="paper_questions")
    question: Mapped["Question"] = relationship()


class MasterKeyConfig(Base):
    __tablename__ = "master_key_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_key_b64: Mapped[str] = mapped_column(String(128), nullable=False)
    priv_key_check_hmac: Mapped[str] = mapped_column(String(64), nullable=False)
    threshold: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    total_shares: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )


class KeyCustodian(Base):
    __tablename__ = "key_custodians"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    share_index: Mapped[int] = mapped_column(Integer, unique=True, nullable=False)
    share_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="key_custodian")


class ExamCentre(Base):
    __tablename__ = "exam_centres"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    location: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )


class PaperDistribution(Base):
    __tablename__ = "paper_distributions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    distribution_uid: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    paper_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="RESTRICT"), nullable=False
    )
    centre_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_centres.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[DistributionStatus] = mapped_column(
        SAEnum(DistributionStatus, name="distribution_status"),
        default=DistributionStatus.SEALED,
        nullable=False,
    )
    ephemeral_pub_b64: Mapped[str] = mapped_column(String(128), nullable=False)
    wrapped_dek_b64: Mapped[str] = mapped_column(Text, nullable=False)
    wrap_nonce_b64: Mapped[str] = mapped_column(String(64), nullable=False)
    ciphertext_b64: Mapped[str] = mapped_column(Text, nullable=False)
    payload_nonce_b64: Mapped[str] = mapped_column(String(64), nullable=False)
    watermark_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    released_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    released_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    paper: Mapped["Paper"] = relationship()
    centre: Mapped["ExamCentre"] = relationship()
    creator: Mapped["User"] = relationship(foreign_keys=[created_by])
    releaser: Mapped["User | None"] = relationship(foreign_keys=[released_by])


class KeyReleaseSession(Base):
    __tablename__ = "key_release_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_uid: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    distribution_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_distributions.id", ondelete="CASCADE"), nullable=False
    )
    initiated_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[KeySessionStatus] = mapped_column(
        SAEnum(KeySessionStatus, name="key_session_status"),
        default=KeySessionStatus.OPEN,
        nullable=False,
    )
    required_threshold: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    authorized_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    distribution: Mapped["PaperDistribution"] = relationship()
    initiator: Mapped["User"] = relationship(foreign_keys=[initiated_by])
    contributions: Mapped[list["KeyReleaseContribution"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
    )


class KeyReleaseContribution(Base):
    __tablename__ = "key_release_contributions"
    __table_args__ = (
        UniqueConstraint("session_id", "custodian_id", name="uq_session_custodian"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("key_release_sessions.id", ondelete="CASCADE"), nullable=False
    )
    custodian_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("key_custodians.id", ondelete="RESTRICT"), nullable=False
    )
    share_payload: Mapped[str | None] = mapped_column(Text, nullable=True)
    contributed_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    session: Mapped["KeyReleaseSession"] = relationship(back_populates="contributions")
    custodian: Mapped["KeyCustodian"] = relationship()


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    actor_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_username: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    details_json: Mapped[str] = mapped_column(Text, nullable=False)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    event_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
