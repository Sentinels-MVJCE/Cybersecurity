"""Database entity definitions."""

from __future__ import annotations

import enum
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum as SAEnum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    text,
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


def new_default_unique_paper_key() -> str:
    """Fallback unique non-secret paper identifier when created outside fingerprint builder."""
    raw = uuid.uuid4().hex.upper()
    return f"PAPER-{raw[:8]}-{raw[8:20]}"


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
    LOCKED = "LOCKED"
    LEAKED = "LEAKED"


class QuestionSecurityStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    SUSPECTED = "SUSPECTED"
    QUARANTINED = "QUARANTINED"
    PERMANENTLY_BLOCKED = "PERMANENTLY_BLOCKED"
    REPLACED = "REPLACED"


class ExamSessionStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    LEAK_LOCKED = "LEAK_LOCKED"
    COMPLETED = "COMPLETED"


class LeakReportSource(str, enum.Enum):
    SHARE_CLICK = "SHARE_CLICK"
    ADMIN_MANUAL = "ADMIN_MANUAL"
    CANDIDATE_CLICK = "CANDIDATE_CLICK"


class LeakReportStatus(str, enum.Enum):
    ACTIVE_LOCK = "ACTIVE_LOCK"
    RESOLVED_REPLACED = "RESOLVED_REPLACED"
    RESOLVED_FALSE_ALARM = "RESOLVED_FALSE_ALARM"


class CreatedVia(str, enum.Enum):
    SETTER = "SETTER"
    ADMIN_STEPUP = "ADMIN_STEPUP"


class QuestionEditAction(str, enum.Enum):
    INSERT = "INSERT"
    EDIT = "EDIT"
    DELETE = "DELETE"


class StepupScopeType(str, enum.Enum):
    PAPER = "PAPER"
    PAPER_CAP = "PAPER_CAP"
    INVESTIGATION = "INVESTIGATION"
    BULK_FALSE_ALARM = "BULK_FALSE_ALARM"


class RecoveryStatus(str, enum.Enum):
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED"
    AWAITING_REPLACEMENT = "AWAITING_REPLACEMENT"
    PENDING_APPROVAL = "PENDING_APPROVAL"
    REPLACEMENT_REJECTED = "REPLACEMENT_REJECTED"
    APPROVED_AWAITING_REGENERATION = "APPROVED_AWAITING_REGENERATION"
    REGENERATION_FAILED = "REGENERATION_FAILED"
    REGENERATED_AWAITING_VALIDATION = "REGENERATED_AWAITING_VALIDATION"
    VALIDATED_AWAITING_PACKAGING = "VALIDATED_AWAITING_PACKAGING"
    READY_FOR_RELEASE = "READY_FOR_RELEASE"
    RECOVERED = "RECOVERED"


class ActiveExamRecoveryPolicy(str, enum.Enum):
    RESTART_REQUIRED = "RESTART_REQUIRED"
    RESUME_FROM_CHECKPOINT = "RESUME_FROM_CHECKPOINT"
    MANUAL_ADMIN_DECISION = "MANUAL_ADMIN_DECISION"


class InvestigationStatus(str, enum.Enum):
    NEW = "NEW"
    NEEDS_INVESTIGATION = "NEEDS_INVESTIGATION"
    UNDER_INVESTIGATION = "UNDER_INVESTIGATION"
    SUSPECTED_SOURCE_IDENTIFIED = "SUSPECTED_SOURCE_IDENTIFIED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    FALSE_ALARM = "FALSE_ALARM"
    RESOLVED = "RESOLVED"


class InvestigationConfidence(str, enum.Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class EvidenceType(str, enum.Enum):
    SUSPECTED_TEXT = "SUSPECTED_TEXT"
    SCREENSHOT = "SCREENSHOT"
    DOCUMENT = "DOCUMENT"
    EXTERNAL_REFERENCE = "EXTERNAL_REFERENCE"
    NOTE = "NOTE"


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


class AssignmentStatus(str, enum.Enum):
    DRAFT = "DRAFT"
    SCHEDULED = "SCHEDULED"
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    REVOKED = "REVOKED"


class PackageStatus(str, enum.Enum):
    GENERATING = "GENERATING"
    GENERATED = "GENERATED"
    ACTIVE = "ACTIVE"
    FAILED = "FAILED"
    SUPERSEDED = "SUPERSEDED"
    REVOKED = "REVOKED"


class PackageDownloadStatus(str, enum.Enum):
    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    INCOMPLETE = "INCOMPLETE"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class VerificationMode(str, enum.Enum):
    ONLINE = "ONLINE"
    OFFLINE_CHECK = "OFFLINE_CHECK"


class VerificationOutcome(str, enum.Enum):
    PASS = "PASS"
    FAIL = "FAIL"


class ReadinessStatus(str, enum.Enum):
    READY_FOR_OFFLINE_EXAM = "READY_FOR_OFFLINE_EXAM"
    NOT_READY = "NOT_READY"


class AuthCodeStatus(str, enum.Enum):
    ACTIVE = "ACTIVE"
    USED = "USED"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"


class ReleaseStatus(str, enum.Enum):
    PENDING = "PENDING"
    VERIFYING = "VERIFYING"
    AUTHORIZED = "AUTHORIZED"
    DECRYPTED = "DECRYPTED"
    FAILED = "FAILED"
    INTERRUPTED = "INTERRUPTED"
    REVOKED = "REVOKED"
    EXPIRED = "EXPIRED"


class AttemptScopeType(str, enum.Enum):
    ASSIGNMENT = "ASSIGNMENT"
    USER = "USER"
    CLIENT_IP = "CLIENT_IP"


class CandidateStatus(str, enum.Enum):
    NOT_STARTED = "NOT_STARTED"
    IN_PROGRESS = "IN_PROGRESS"
    DISCONNECTED = "DISCONNECTED"
    SUBMITTED = "SUBMITTED"


class AnswerKeyReleaseStatus(str, enum.Enum):
    SEALED = "SEALED"
    PENDING = "PENDING"
    AUTHORIZED = "AUTHORIZED"
    DECRYPTED = "DECRYPTED"
    FAILED = "FAILED"
    REVOKED = "REVOKED"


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
    __table_args__ = (
        CheckConstraint(
            "security_status IN ('ACTIVE','SUSPECTED','QUARANTINED','PERMANENTLY_BLOCKED','REPLACED')",
            name="ck_questions_security_status",
        ),
    )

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
    replaces_question_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    recovery_case_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey(
            "exam_recovery_cases.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_questions_recovery_case_id",
        ),
        nullable=True,
        index=True,
    )
    security_status: Mapped[QuestionSecurityStatus] = mapped_column(
        SAEnum(
            QuestionSecurityStatus,
            name="question_security_status",
            native_enum=False,
        ),
        default=QuestionSecurityStatus.ACTIVE,
        server_default="ACTIVE",
        nullable=False,
        index=True,
    )
    quarantined_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    quarantined_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    quarantine_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    permanently_blocked_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime(), nullable=True
    )
    permanently_blocked_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    permanently_blocked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    duplicate_flag_status: Mapped[str] = mapped_column(
        String(32), default="NONE", server_default="NONE", nullable=False, index=True
    )
    duplicate_flag_details_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    duplicate_flag_cleared_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    duplicate_flag_cleared_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime(), nullable=True
    )
    duplicate_flag_clear_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    replacement_approval_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    author_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    acting_session_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    source_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    device_fingerprint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_via: Mapped[CreatedVia] = mapped_column(
        SAEnum(CreatedVia, name="question_created_via"),
        default=CreatedVia.SETTER,
        nullable=False,
        index=True,
    )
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
    author: Mapped["User | None"] = relationship(
        foreign_keys=[author_user_id],
    )
    topic: Mapped["Topic"] = relationship(back_populates="questions")
    replaces_question: Mapped["Question | None"] = relationship(
        remote_side=[id],
        foreign_keys=[replaces_question_id],
    )
    quarantiner: Mapped["User | None"] = relationship(
        foreign_keys=[quarantined_by],
    )
    permanently_blocker: Mapped["User | None"] = relationship(
        foreign_keys=[permanently_blocked_by],
    )
    duplicate_clearer: Mapped["User | None"] = relationship(
        foreign_keys=[duplicate_flag_cleared_by],
    )
    recovery_case: Mapped["ExamRecoveryCase | None"] = relationship(
        foreign_keys=[recovery_case_id],
    )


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
    unique_paper_key: Mapped[str] = mapped_column(
        String(48),
        unique=True,
        nullable=False,
        index=True,
        default=new_default_unique_paper_key,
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
    leak_status: Mapped[str] = mapped_column(String(32), default="NONE", nullable=False)
    leak_locked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    leak_lock_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_paper_leaked: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0", nullable=False
    )
    paper_leaked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    paper_leaked_by_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    paper_leak_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    leaked_question_public_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    leaked_setter_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    leak_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    version_number: Mapped[int] = mapped_column(
        Integer, default=1, server_default="1", nullable=False
    )
    supersedes_paper_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    recovery_status: Mapped[str] = mapped_column(
        String(32), default="NONE", server_default="NONE", nullable=False, index=True
    )
    has_setter_limit_violation: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="0", nullable=False, index=True
    )
    setter_limit_violation_badge: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )

    creator: Mapped["User"] = relationship()
    supersedes_paper: Mapped["Paper | None"] = relationship(
        remote_side=[id],
        foreign_keys=[supersedes_paper_id],
    )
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
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    centre_code: Mapped[str] = mapped_column(
        String(32), unique=True, nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    address: Mapped[str] = mapped_column(String(255), nullable=False)
    city: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    state: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    country: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    postal_code: Mapped[str] = mapped_column(String(20), nullable=False)
    contact_person: Mapped[str] = mapped_column(String(120), nullable=False)
    contact_email: Mapped[str] = mapped_column(String(254), nullable=False)
    contact_phone: Mapped[str] = mapped_column(String(32), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False
    )
    created_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    creator: Mapped["User | None"] = relationship(foreign_keys=[created_by])
    updater: Mapped["User | None"] = relationship(foreign_keys=[updated_by])
    assignments: Mapped[list["CentreExamAssignment"]] = relationship(
        back_populates="centre"
    )

    @property
    def code(self) -> str:
        """Backward-compatible alias for centre_code."""
        return self.centre_code


class ExamSession(Base):
    __tablename__ = "exam_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    exam_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    start_utc: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, index=True)
    end_utc: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[ExamSessionStatus] = mapped_column(
        SAEnum(ExamSessionStatus, name="exam_session_status"),
        default=ExamSessionStatus.ACTIVE,
        nullable=False,
        index=True,
    )
    leak_locked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    leak_lock_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    updated_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False
    )

    creator: Mapped["User"] = relationship(foreign_keys=[created_by])
    updater: Mapped["User | None"] = relationship(foreign_keys=[updated_by])
    assignments: Mapped[list["CentreExamAssignment"]] = relationship(
        back_populates="exam_session",
        order_by="CentreExamAssignment.id",
    )


class CentreExamAssignment(Base):
    __tablename__ = "centre_exam_assignments"
    __table_args__ = (
        Index(
            "ix_uq_active_assignment_session_paper_centre",
            "exam_session_id",
            "paper_id",
            "centre_id",
            unique=True,
            sqlite_where=text("status IN ('DRAFT', 'SCHEDULED', 'ACTIVE')"),
            postgresql_where=text("status IN ('DRAFT', 'SCHEDULED', 'ACTIVE')"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    exam_session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_sessions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    batch_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_batches.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    paper_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    centre_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_centres.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    status: Mapped[AssignmentStatus] = mapped_column(
        SAEnum(AssignmentStatus, name="assignment_status"),
        default=AssignmentStatus.DRAFT,
        nullable=False,
        index=True,
    )
    release_policy_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    paper_content_hash_snapshot: Mapped[str] = mapped_column(String(64), nullable=False)
    manifest_hash_snapshot: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    updated_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    revoked_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False
    )

    exam_session: Mapped["ExamSession"] = relationship(back_populates="assignments")
    batch: Mapped["PaperBatch"] = relationship()
    paper: Mapped["Paper"] = relationship()
    centre: Mapped["ExamCentre"] = relationship(back_populates="assignments")
    creator: Mapped["User"] = relationship(foreign_keys=[created_by])
    updater: Mapped["User | None"] = relationship(foreign_keys=[updated_by])
    revoker: Mapped["User | None"] = relationship(foreign_keys=[revoked_by])
    history: Mapped[list["AssignmentStatusHistory"]] = relationship(
        back_populates="assignment",
        order_by="AssignmentStatusHistory.id",
        cascade="all, delete-orphan",
    )


class AssignmentStatusHistory(Base):
    __tablename__ = "assignment_status_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    assignment_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("centre_exam_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_status: Mapped[AssignmentStatus | None] = mapped_column(
        SAEnum(AssignmentStatus, name="assignment_status"),
        nullable=True,
    )
    to_status: Mapped[AssignmentStatus] = mapped_column(
        SAEnum(AssignmentStatus, name="assignment_status"),
        nullable=False,
    )
    actor_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_username: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    changed_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    assignment: Mapped["CentreExamAssignment"] = relationship(back_populates="history")
    actor: Mapped["User | None"] = relationship(foreign_keys=[actor_id])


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


class SigningKey(Base):
    __tablename__ = "signing_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    algorithm: Mapped[str] = mapped_column(String(32), default="Ed25519", nullable=False)
    public_key_b64: Mapped[str] = mapped_column(String(128), nullable=False)
    public_key_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    retired_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class ExamPackage(Base):
    __tablename__ = "exam_packages"
    __table_args__ = (
        UniqueConstraint("assignment_id", "version", name="uq_exam_package_assignment_version"),
        Index(
            "ix_uq_current_package_per_assignment",
            "assignment_id",
            unique=True,
            sqlite_where=text("is_current = 1"),
            postgresql_where=text("is_current = true"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    assignment_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("centre_exam_assignments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    centre_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_centres.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    exam_session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_sessions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    paper_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    batch_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("paper_batches.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    status: Mapped[PackageStatus] = mapped_column(
        SAEnum(PackageStatus, name="package_status"),
        default=PackageStatus.GENERATING,
        nullable=False,
        index=True,
    )
    format_version: Mapped[str] = mapped_column(String(16), default="1.0", nullable=False)
    central_storage_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    ciphertext_size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chunk_size: Mapped[int] = mapped_column(Integer, default=65536, nullable=False)
    file_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    container_chunk_hashes_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    ciphertext_chunk_hashes_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    manifest_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    manifest_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    manifest_signature_b64: Mapped[str | None] = mapped_column(String(256), nullable=True)
    signing_key_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("signing_keys.key_id", ondelete="RESTRICT"), nullable=True
    )
    recipient_key_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    wrapped_key_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_paper_content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_manifest_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    revoked_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    superseded_by_package_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("exam_packages.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False
    )

    assignment: Mapped["CentreExamAssignment"] = relationship()
    centre: Mapped["ExamCentre"] = relationship()
    exam_session: Mapped["ExamSession"] = relationship()
    paper: Mapped["Paper"] = relationship()
    batch: Mapped["PaperBatch"] = relationship()
    signing_key: Mapped["SigningKey | None"] = relationship()
    creator: Mapped["User"] = relationship(foreign_keys=[created_by])
    revoker: Mapped["User | None"] = relationship(foreign_keys=[revoked_by])
    downloads: Mapped[list["PackageDownload"]] = relationship(
        back_populates="package", order_by="PackageDownload.id.desc()"
    )
    verifications: Mapped[list["PackageVerification"]] = relationship(
        back_populates="package", order_by="PackageVerification.id.desc()"
    )


class PackageDownload(Base):
    __tablename__ = "package_downloads"
    __table_args__ = (
        Index(
            "ix_uq_active_download_pkg_centre",
            "package_id",
            "centre_id",
            unique=True,
            sqlite_where=text("status IN ('PENDING', 'IN_PROGRESS', 'INCOMPLETE')"),
            postgresql_where=text("status IN ('PENDING', 'IN_PROGRESS', 'INCOMPLETE')"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    package_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_packages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    centre_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_centres.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    status: Mapped[PackageDownloadStatus] = mapped_column(
        SAEnum(PackageDownloadStatus, name="package_download_status"),
        default=PackageDownloadStatus.PENDING,
        nullable=False,
        index=True,
    )
    etag: Mapped[str] = mapped_column(String(64), nullable=False)
    total_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    bytes_downloaded: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    chunk_size: Mapped[int] = mapped_column(Integer, nullable=False)
    total_chunks: Mapped[int] = mapped_column(Integer, nullable=False)
    verified_chunks: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    centre_storage_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    temp_storage_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    started_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False
    )

    package: Mapped["ExamPackage"] = relationship(back_populates="downloads")
    centre: Mapped["ExamCentre"] = relationship()
    starter: Mapped["User"] = relationship(foreign_keys=[started_by])


class PackageVerification(Base):
    __tablename__ = "package_verifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    package_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_packages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    mode: Mapped[VerificationMode] = mapped_column(
        SAEnum(VerificationMode, name="verification_mode"),
        default=VerificationMode.ONLINE,
        nullable=False,
    )
    overall_status: Mapped[VerificationOutcome] = mapped_column(
        SAEnum(VerificationOutcome, name="verification_outcome"),
        nullable=False,
        index=True,
    )
    checks_json: Mapped[str] = mapped_column(Text, nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    target_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    verified_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    verified_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    package: Mapped["ExamPackage"] = relationship(back_populates="verifications")
    verifier: Mapped["User"] = relationship(foreign_keys=[verified_by])


class PackageReadinessCheck(Base):
    __tablename__ = "package_readiness_checks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    assignment_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("centre_exam_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    package_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("exam_packages.id", ondelete="CASCADE"), nullable=True, index=True
    )
    verification_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("package_verifications.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[ReadinessStatus] = mapped_column(
        SAEnum(ReadinessStatus, name="readiness_status"),
        nullable=False,
        index=True,
    )
    is_valid: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    invalidation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    checks_json: Mapped[str] = mapped_column(Text, nullable=False)
    checked_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    checked_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    assignment: Mapped["CentreExamAssignment"] = relationship()
    package: Mapped["ExamPackage | None"] = relationship()
    verification: Mapped["PackageVerification | None"] = relationship()
    checker: Mapped["User"] = relationship(foreign_keys=[checked_by])


class CentreAuthCode(Base):
    __tablename__ = "centre_auth_codes"
    __table_args__ = (
        Index(
            "ix_uq_active_auth_code_assignment",
            "assignment_id",
            unique=True,
            sqlite_where=text("status = 'ACTIVE'"),
            postgresql_where=text("status = 'ACTIVE'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    centre_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_centres.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    exam_session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_sessions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    assignment_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("centre_exam_assignments.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    package_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_packages.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    package_version: Mapped[int] = mapped_column(Integer, nullable=False)
    format_version: Mapped[str] = mapped_column(String(16), default="V1", nullable=False)
    verifier_hmac: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    status: Mapped[AuthCodeStatus] = mapped_column(
        SAEnum(AuthCodeStatus, name="auth_code_status"),
        default=AuthCodeStatus.ACTIVE,
        nullable=False,
        index=True,
    )
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    created_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    used_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    revoked_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    centre: Mapped["ExamCentre"] = relationship()
    exam_session: Mapped["ExamSession"] = relationship()
    assignment: Mapped["CentreExamAssignment"] = relationship()
    package: Mapped["ExamPackage"] = relationship()
    creator: Mapped["User"] = relationship(foreign_keys=[created_by])
    user_used_by: Mapped["User | None"] = relationship(foreign_keys=[used_by])
    revoker: Mapped["User | None"] = relationship(foreign_keys=[revoked_by])


class AssignmentRelease(Base):
    __tablename__ = "assignment_releases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    assignment_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("centre_exam_assignments.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False,
        index=True,
    )
    centre_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_centres.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    exam_session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_sessions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    package_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("exam_packages.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    auth_code_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("centre_auth_codes.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[ReleaseStatus] = mapped_column(
        SAEnum(ReleaseStatus, name="release_status"),
        default=ReleaseStatus.PENDING,
        nullable=False,
        index=True,
    )
    required_threshold: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    initiated_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    initiated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    code_verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    verified_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    authorized_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    decrypted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    verification_checks_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    revocation_check_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    revoked_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False
    )

    assignment: Mapped["CentreExamAssignment"] = relationship()
    centre: Mapped["ExamCentre"] = relationship()
    exam_session: Mapped["ExamSession"] = relationship()
    package: Mapped["ExamPackage | None"] = relationship()
    auth_code: Mapped["CentreAuthCode | None"] = relationship()
    initiator: Mapped["User | None"] = relationship(foreign_keys=[initiated_by])
    revoker: Mapped["User | None"] = relationship(foreign_keys=[revoked_by])
    approvals: Mapped[list["ReleaseCustodianApproval"]] = relationship(
        back_populates="release",
        order_by="ReleaseCustodianApproval.approved_at.asc()",
        cascade="all, delete-orphan",
    )


class ReleaseCustodianApproval(Base):
    __tablename__ = "release_custodian_approvals"
    __table_args__ = (
        UniqueConstraint("release_id", "custodian_id", name="uq_release_custodian_approval"),
        UniqueConstraint("release_id", "share_index", name="uq_release_share_index"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    release_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("assignment_releases.id", ondelete="CASCADE"), nullable=False, index=True
    )
    custodian_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("key_custodians.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    share_index: Mapped[int] = mapped_column(Integer, nullable=False)
    approved_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    release: Mapped["AssignmentRelease"] = relationship(back_populates="approvals")
    custodian: Mapped["KeyCustodian"] = relationship()
    user: Mapped["User"] = relationship()


class AuthAttemptCounter(Base):
    __tablename__ = "auth_attempt_counters"
    __table_args__ = (
        UniqueConstraint("scope_type", "scope_key", name="uq_auth_attempt_scope"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope_type: Mapped[AttemptScopeType] = mapped_column(
        SAEnum(AttemptScopeType, name="attempt_scope_type"), nullable=False, index=True
    )
    scope_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    first_attempt_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    last_attempt_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    backoff_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class ExamCandidate(Base):
    __tablename__ = "exam_candidates"
    __table_args__ = (
        UniqueConstraint("assignment_id", "roll_number", name="uq_candidate_assignment_roll"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    assignment_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("centre_exam_assignments.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    centre_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_centres.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    roll_number: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(160), nullable=False)
    seat_label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    credential_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[CandidateStatus] = mapped_column(
        SAEnum(CandidateStatus, name="candidate_status"),
        default=CandidateStatus.NOT_STARTED,
        nullable=False,
        index=True,
    )
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    deadline_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    save_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    anomaly_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    time_extension_minutes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    time_extension_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    extended_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False
    )

    assignment: Mapped["CentreExamAssignment"] = relationship()
    centre: Mapped["ExamCentre"] = relationship()
    creator: Mapped["User"] = relationship(foreign_keys=[created_by])
    extender: Mapped["User | None"] = relationship(foreign_keys=[extended_by])
    variant: Mapped["CandidateVariant | None"] = relationship(
        back_populates="candidate", uselist=False, cascade="all, delete-orphan"
    )
    submission: Mapped["CandidateSubmission | None"] = relationship(
        back_populates="candidate", uselist=False
    )


class CandidateSession(Base):
    __tablename__ = "candidate_sessions"
    __table_args__ = (
        Index(
            "ix_uq_active_candidate_session",
            "candidate_id",
            unique=True,
            sqlite_where=text("is_active = 1"),
            postgresql_where=text("is_active = true"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    candidate_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    assignment_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("centre_exam_assignments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    device_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("centre_devices.id", ondelete="SET NULL"), nullable=True, index=True
    )
    session_token_hmac: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    client_fingerprint_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    invalidated_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    invalidated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    candidate: Mapped["ExamCandidate"] = relationship()
    assignment: Mapped["CentreExamAssignment"] = relationship()
    device: Mapped["CentreDevice | None"] = relationship()


class CandidateVariant(Base):
    """Per-candidate deterministic question & option permutation (no plaintext content)."""

    __tablename__ = "candidate_variants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    candidate_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_candidates.id", ondelete="CASCADE"), unique=True, nullable=False, index=True
    )
    assignment_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("centre_exam_assignments.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    package_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_packages.id", ondelete="RESTRICT"), nullable=False
    )
    seed_hex: Mapped[str] = mapped_column(String(64), nullable=False)
    question_order_json: Mapped[str] = mapped_column(Text, nullable=False)
    option_orders_json: Mapped[str] = mapped_column(Text, nullable=False)
    variant_fingerprint_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    imported_from_bundle_uuid: Mapped[str | None] = mapped_column(String(36), nullable=True)
    imported_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    candidate: Mapped["ExamCandidate"] = relationship(back_populates="variant")
    assignment: Mapped["CentreExamAssignment"] = relationship()
    package: Mapped["ExamPackage"] = relationship()


class CandidateAnswer(Base):
    __tablename__ = "candidate_answers"
    __table_args__ = (
        UniqueConstraint("candidate_id", "question_ref", name="uq_candidate_answer_question"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    candidate_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    assignment_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("centre_exam_assignments.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    question_ref: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    selected_original_option: Mapped[str] = mapped_column(String(1), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    last_client_request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    saved_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False
    )
    imported_from_bundle_uuid: Mapped[str | None] = mapped_column(String(36), nullable=True)
    imported_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    candidate: Mapped["ExamCandidate"] = relationship()
    assignment: Mapped["CentreExamAssignment"] = relationship()


class CandidateAnswerRequest(Base):
    __tablename__ = "candidate_answer_requests"
    __table_args__ = (
        UniqueConstraint("candidate_id", "client_request_id", name="uq_candidate_answer_request_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    candidate_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    question_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )


class CandidateSubmission(Base):
    __tablename__ = "candidate_submissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    candidate_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_candidates.id", ondelete="RESTRICT"), unique=True, nullable=False, index=True
    )
    assignment_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("centre_exam_assignments.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    total_answered: Mapped[int] = mapped_column(Integer, nullable=False)
    submission_digest_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    receipt_code: Mapped[str] = mapped_column(String(32), nullable=False)
    client_request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    submitted_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    imported_from_bundle_uuid: Mapped[str | None] = mapped_column(String(36), nullable=True)
    imported_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    candidate: Mapped["ExamCandidate"] = relationship(back_populates="submission")
    assignment: Mapped["CentreExamAssignment"] = relationship()


class CandidateAttemptCounter(Base):
    __tablename__ = "candidate_attempt_counters"
    __table_args__ = (
        UniqueConstraint("scope_type", "scope_key", name="uq_candidate_attempt_scope"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    scope_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    first_attempt_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    last_attempt_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    backoff_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)


class EncryptedAnswerBackup(Base):
    __tablename__ = "encrypted_answer_backups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    assignment_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("centre_exam_assignments.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    centre_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_centres.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    trigger_reason: Mapped[str] = mapped_column(String(32), nullable=False)
    candidate_count: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_path: Mapped[str] = mapped_column(String(255), nullable=False)
    ciphertext_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    wrapped_key_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    created_by_label: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    assignment: Mapped["CentreExamAssignment"] = relationship()
    centre: Mapped["ExamCentre"] = relationship()


class AnswerKeyPackage(Base):
    __tablename__ = "answer_key_packages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    assignment_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("centre_exam_assignments.id", ondelete="RESTRICT"), unique=True, nullable=False, index=True
    )
    centre_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_centres.id", ondelete="RESTRICT"), nullable=False
    )
    exam_session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_sessions.id", ondelete="RESTRICT"), nullable=False
    )
    paper_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="RESTRICT"), nullable=False
    )
    package_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_packages.id", ondelete="RESTRICT"), nullable=False
    )
    package_version: Mapped[int] = mapped_column(Integer, nullable=False)
    ephemeral_pub_b64: Mapped[str] = mapped_column(String(128), nullable=False)
    wrapped_dek_b64: Mapped[str] = mapped_column(Text, nullable=False)
    wrap_nonce_b64: Mapped[str] = mapped_column(String(64), nullable=False)
    ciphertext_b64: Mapped[str] = mapped_column(Text, nullable=False)
    payload_nonce_b64: Mapped[str] = mapped_column(String(64), nullable=False)
    key_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    recipient_key_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    signature_b64: Mapped[str] = mapped_column(String(256), nullable=False)
    signing_key_id: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[AnswerKeyReleaseStatus] = mapped_column(
        SAEnum(AnswerKeyReleaseStatus, name="answer_key_release_status"),
        default=AnswerKeyReleaseStatus.SEALED,
        nullable=False,
        index=True,
    )
    required_threshold: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    authorized_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    decrypted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    score_summary_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    assignment: Mapped["CentreExamAssignment"] = relationship()
    centre: Mapped["ExamCentre"] = relationship()
    exam_session: Mapped["ExamSession"] = relationship()
    paper: Mapped["Paper"] = relationship()
    package: Mapped["ExamPackage"] = relationship()
    creator: Mapped["User"] = relationship(foreign_keys=[created_by])
    approvals: Mapped[list["AnswerKeyCustodianApproval"]] = relationship(
        back_populates="answer_key",
        order_by="AnswerKeyCustodianApproval.approved_at.asc()",
        cascade="all, delete-orphan",
    )


class AnswerKeyCustodianApproval(Base):
    __tablename__ = "answer_key_custodian_approvals"
    __table_args__ = (
        UniqueConstraint("answer_key_id", "custodian_id", name="uq_ak_custodian_approval"),
        UniqueConstraint("answer_key_id", "share_index", name="uq_ak_share_index"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    answer_key_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("answer_key_packages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    custodian_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("key_custodians.id", ondelete="RESTRICT"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    share_index: Mapped[int] = mapped_column(Integer, nullable=False)
    approved_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    answer_key: Mapped["AnswerKeyPackage"] = relationship(back_populates="approvals")
    custodian: Mapped["KeyCustodian"] = relationship()
    user: Mapped["User"] = relationship()


class SyncBundleRecord(Base):
    __tablename__ = "sync_bundles"
    __table_args__ = (
        UniqueConstraint("bundle_uuid", "direction", name="uq_sync_bundle_uuid_direction"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    bundle_uuid: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    assignment_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("centre_exam_assignments.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    centre_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_centres.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    bundle_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    signature_b64: Mapped[str] = mapped_column(String(256), nullable=False)
    signing_key_id: Mapped[str] = mapped_column(String(64), nullable=False)
    record_counts_json: Mapped[str] = mapped_column(Text, nullable=False)
    storage_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_username: Mapped[str] = mapped_column(String(64), nullable=False)
    source_created_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    conflicts_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    imported_audit_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    assignment: Mapped["CentreExamAssignment"] = relationship()
    centre: Mapped["ExamCentre"] = relationship()


class SyncConflictRecord(Base):
    """Unresolvable synchronization conflicts stored with both versions for manual admin review."""

    __tablename__ = "sync_conflicts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    bundle_uuid: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    assignment_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("centre_exam_assignments.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    candidate_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_candidates.id", ondelete="CASCADE"), nullable=False, index=True
    )
    conflict_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    question_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    existing_version_json: Mapped[str] = mapped_column(Text, nullable=False)
    incoming_version_json: Mapped[str] = mapped_column(Text, nullable=False)
    resolution_status: Mapped[str] = mapped_column(
        String(32), default="PENDING_REVIEW", nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    assignment: Mapped["CentreExamAssignment"] = relationship()
    candidate: Mapped["ExamCandidate"] = relationship()


class ImportedAuditLog(Base):
    """Verified offline centre audit events stored separately from central hash chain."""

    __tablename__ = "imported_audit_logs"
    __table_args__ = (
        UniqueConstraint("bundle_uuid", "source_sequence", name="uq_imported_audit_bundle_seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    bundle_uuid: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    assignment_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("centre_exam_assignments.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    centre_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_centres.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    source_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    actor_username: Mapped[str] = mapped_column(String(64), nullable=False)
    target_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    details_json: Mapped[str] = mapped_column(Text, nullable=False)
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    event_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_created_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    assignment: Mapped["CentreExamAssignment"] = relationship()
    centre: Mapped["ExamCentre"] = relationship()


class CentreDevice(Base):
    """Centre-bound enrolled candidate workstation token (HMAC-hashed at rest, revocable)."""

    __tablename__ = "centre_devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    centre_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("exam_centres.id", ondelete="CASCADE"), nullable=False, index=True
    )
    device_label: Mapped[str] = mapped_column(String(120), nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    token_hmac: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    registered_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    revoked_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    centre: Mapped["ExamCentre"] = relationship()
    registrar: Mapped["User"] = relationship(foreign_keys=[registered_by])
    revoker: Mapped["User | None"] = relationship(foreign_keys=[revoked_by])


class LeakReport(Base):
    """Leak-response lock report with idempotency, source attribution, and unlock tracking."""

    __tablename__ = "leak_reports"
    __table_args__ = (
        UniqueConstraint(
            "reporter_key",
            "question_id",
            "paper_ref_key",
            "client_request_id",
            name="uq_leak_report_idempotency",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    reporter_key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    reporter_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reporter_candidate_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("exam_candidates.id", ondelete="SET NULL"), nullable=True
    )
    reporter_username: Mapped[str] = mapped_column(String(64), nullable=False)
    source: Mapped[LeakReportSource] = mapped_column(
        SAEnum(LeakReportSource, name="leak_report_source"),
        nullable=False,
        index=True,
    )
    question_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    paper_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    paper_ref_key: Mapped[str] = mapped_column(String(64), nullable=False)
    session_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("exam_sessions.id", ondelete="SET NULL"), nullable=True
    )
    client_request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    investigation_flag: Mapped[str] = mapped_column(
        String(32), default="STANDARD", nullable=False
    )
    leak_setter_scope: Mapped[str | None] = mapped_column(String(32), nullable=True)
    affected_setter_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    locked_setter_questions_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    locked_paper_public_ids_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[LeakReportStatus] = mapped_column(
        SAEnum(LeakReportStatus, name="leak_report_status"),
        default=LeakReportStatus.ACTIVE_LOCK,
        nullable=False,
        index=True,
    )
    replacement_question_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="SET NULL"), nullable=True
    )
    resolved_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolution_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    reporter_user: Mapped["User | None"] = relationship(foreign_keys=[reporter_user_id])
    reporter_candidate: Mapped["ExamCandidate | None"] = relationship(
        foreign_keys=[reporter_candidate_id]
    )
    question: Mapped["Question"] = relationship(foreign_keys=[question_id])
    paper: Mapped["Paper | None"] = relationship(foreign_keys=[paper_id])
    exam_session: Mapped["ExamSession | None"] = relationship(foreign_keys=[session_id])
    replacement_question: Mapped["Question | None"] = relationship(
        foreign_keys=[replacement_question_id]
    )
    resolver: Mapped["User | None"] = relationship(foreign_keys=[resolved_by])


class UserSession(Base):
    """Server-side tracked login sessions for setters & admins (attribution + anomaly checks)."""

    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[UserRole] = mapped_column(
        SAEnum(UserRole, name="user_role"), nullable=False, index=True
    )
    source_ip: Mapped[str] = mapped_column(String(64), nullable=False)
    device_fingerprint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)

    user: Mapped["User"] = relationship()


class AdminTotpCredential(Base):
    """Encrypted-at-rest TOTP credential (RFC 6238) for ADMIN accounts only."""

    __tablename__ = "admin_totp_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    encrypted_secret_json: Mapped[str] = mapped_column(Text, nullable=False)
    last_used_step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False
    )

    user: Mapped["User"] = relationship()


class AdminRecoveryCode(Base):
    """Argon2id-hashed one-time TOTP recovery codes for ADMIN accounts."""

    __tablename__ = "admin_recovery_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    code_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)

    user: Mapped["User"] = relationship()


class AdminEditToken(Base):
    """Short-lived, session-bound, paper-scoped step-up edit token (stored HMAC-hashed)."""

    __tablename__ = "admin_edit_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    session_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    scope_type: Mapped[StepupScopeType] = mapped_column(
        SAEnum(StepupScopeType, name="stepup_scope_type"),
        default=StepupScopeType.PAPER,
        nullable=False,
    )
    paper_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="CASCADE"), nullable=True, index=True
    )
    target_ref: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    source_ip: Mapped[str] = mapped_column(String(64), nullable=False)
    device_fingerprint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), nullable=False, index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)

    user: Mapped["User"] = relationship()
    paper: Mapped["Paper | None"] = relationship()


class StepupAttemptCounter(Base):
    """Per-account and per-IP failed step-up rate limiting and lockout state."""

    __tablename__ = "stepup_attempt_counters"
    __table_args__ = (
        UniqueConstraint("scope_type", "scope_key", name="uq_stepup_attempt_scope"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False)
    scope_key: Mapped[str] = mapped_column(String(128), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    first_attempt_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False
    )


class QuestionEditHistory(Base):
    """Append-only attribution log for INSERT/EDIT/DELETE (never stores question text or secrets)."""

    __tablename__ = "question_edit_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    question_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    paper_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[QuestionEditAction] = mapped_column(
        SAEnum(QuestionEditAction, name="question_edit_action"), nullable=False
    )
    author_user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    acting_session_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    source_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    device_fingerprint: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_via: Mapped[CreatedVia] = mapped_column(
        SAEnum(CreatedVia, name="question_created_via"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False, index=True
    )

    question: Mapped["Question"] = relationship()
    paper: Mapped["Paper | None"] = relationship()
    author: Mapped["User"] = relationship()


class SystemSecuritySetting(Base):
    """Persisted audited system limits (e.g. runtime PAPER_QUESTION_CAP raised via step-up)."""

    __tablename__ = "system_security_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(255), nullable=False)
    updated_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)

    updater: Mapped["User | None"] = relationship()


class QuestionVersionFingerprint(Base):
    """NFKC normalized SHA-256 hash per newly saved question version (null/missing for legacy saves)."""

    __tablename__ = "question_version_fingerprints"
    __table_args__ = (
        UniqueConstraint("question_id", "version_number", name="uq_q_version_fp"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    question_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    normalized_text_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    normalized_full_sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    edit_history_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("question_edit_history.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utc_now, nullable=False)

    question: Mapped["Question"] = relationship()
    edit_history: Mapped["QuestionEditHistory | None"] = relationship()


class LeakInvestigationCase(Base):
    """Admin-only forensic leak investigation case (never declares guilt or unlocks papers)."""

    __tablename__ = "leak_investigation_cases"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    case_reference: Mapped[str] = mapped_column(
        String(32), unique=True, nullable=False, index=True
    )
    leak_report_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("leak_reports.id", ondelete="RESTRICT"), unique=True, nullable=True
    )
    primary_question_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    primary_paper_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[InvestigationStatus] = mapped_column(
        SAEnum(InvestigationStatus, name="investigation_status"),
        default=InvestigationStatus.NEW,
        nullable=False,
        index=True,
    )
    suspected_source: Mapped[str | None] = mapped_column(String(255), nullable=True)
    confidence: Mapped[InvestigationConfidence | None] = mapped_column(
        SAEnum(InvestigationConfidence, name="investigation_confidence"), nullable=True
    )
    opened_via: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    opened_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False
    )

    leak_report: Mapped["LeakReport | None"] = relationship()
    primary_question: Mapped["Question | None"] = relationship(
        foreign_keys=[primary_question_id]
    )
    primary_paper: Mapped["Paper | None"] = relationship(foreign_keys=[primary_paper_id])
    opener: Mapped["User | None"] = relationship(foreign_keys=[opened_by])


class LeakInvestigationMatch(Base):
    """Detected question & variant indicators (references & scores only; zero question text)."""

    __tablename__ = "leak_investigation_matches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    case_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("leak_investigation_cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    question_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    version_fingerprint_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("question_version_fingerprints.id", ondelete="SET NULL"),
        nullable=True,
    )
    match_method: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    similarity_score: Mapped[float] = mapped_column(Float, nullable=False)
    threshold_used: Mapped[float] = mapped_column(Float, nullable=False)
    candidate_match_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    candidate_pool_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    matched_candidate_refs_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    indicator_label: Mapped[str] = mapped_column(
        String(64), default="SUSPECTED_SOURCE", nullable=False
    )
    created_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    case: Mapped["LeakInvestigationCase"] = relationship()
    question: Mapped["Question"] = relationship()
    version_fingerprint: Mapped["QuestionVersionFingerprint | None"] = relationship()
    creator: Mapped["User"] = relationship()


class LeakInvestigationEvidence(Base):
    """Append-only encrypted/hashed investigation evidence records (never editable or deletable)."""

    __tablename__ = "leak_investigation_evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    case_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("leak_investigation_cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    evidence_type: Mapped[EvidenceType] = mapped_column(
        SAEnum(EvidenceType, name="evidence_type"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    original_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    storage_rel_path: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    sha256_hex: Mapped[str] = mapped_column(String(64), nullable=False)
    external_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    uploaded_by: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    case: Mapped["LeakInvestigationCase"] = relationship()
    uploader: Mapped["User"] = relationship()


class LeakInvestigationNote(Base):
    """Append-only investigator findings, supporting/contradicting notes."""

    __tablename__ = "leak_investigation_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    case_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("leak_investigation_cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    note_kind: Mapped[str] = mapped_column(String(32), default="GENERAL", nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[InvestigationConfidence | None] = mapped_column(
        SAEnum(InvestigationConfidence, name="investigation_confidence"), nullable=True
    )
    author_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    case: Mapped["LeakInvestigationCase"] = relationship()
    author: Mapped["User"] = relationship()


class LeakInvestigationStatusHistory(Base):
    """Append-only state transition ledger for leak investigation cases."""

    __tablename__ = "leak_investigation_status_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    case_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("leak_investigation_cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_status: Mapped[InvestigationStatus | None] = mapped_column(
        SAEnum(InvestigationStatus, name="investigation_status"), nullable=True
    )
    to_status: Mapped[InvestigationStatus] = mapped_column(
        SAEnum(InvestigationStatus, name="investigation_status"), nullable=False
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    changed_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    changed_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    case: Mapped["LeakInvestigationCase"] = relationship()
    actor: Mapped["User | None"] = relationship()


class InvestigationRateCounter(Base):
    """Fixed-window rate limit counter for detection queries and evidence uploads."""

    __tablename__ = "investigation_rate_counters"
    __table_args__ = (
        UniqueConstraint("scope_type", "scope_key", name="uq_inv_rate_scope"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False)
    scope_key: Mapped[str] = mapped_column(String(128), nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    window_started_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )


class CompromisedQuestionHistory(Base):
    """Append-only forensic state transition ledger for compromised questions (zero question text)."""

    __tablename__ = "compromised_question_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    question_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    previous_status: Mapped[str] = mapped_column(String(32), nullable=False)
    new_status: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    actor_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_username: Mapped[str] = mapped_column(String(64), nullable=False)
    investigation_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("leak_investigation_cases.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    paper_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False, index=True
    )

    question: Mapped["Question"] = relationship()
    actor: Mapped["User | None"] = relationship()
    investigation: Mapped["LeakInvestigationCase | None"] = relationship()
    paper: Mapped["Paper | None"] = relationship()


class CompromisedQuestionAffectedPaper(Base):
    """Snapshot link between a confirmed compromised question and each affected exam paper."""

    __tablename__ = "compromised_question_affected_papers"
    __table_args__ = (
        UniqueConstraint("question_id", "paper_id", name="uq_compromised_q_affected_paper"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    question_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    investigation_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("leak_investigation_cases.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    paper_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    question_version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    paper_state_snapshot: Mapped[str] = mapped_column(String(40), nullable=False)
    package_revoked_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    identified_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    identified_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    question: Mapped["Question"] = relationship()
    investigation: Mapped["LeakInvestigationCase | None"] = relationship()
    paper: Mapped["Paper"] = relationship()
    identifier: Mapped["User | None"] = relationship()


class ExamRecoveryCase(Base):
    """End-to-end paper recovery lifecycle after confirmed question compromise."""

    __tablename__ = "exam_recovery_cases"
    __table_args__ = (
        UniqueConstraint(
            "investigation_id",
            "compromised_question_id",
            "affected_paper_id",
            name="uq_recovery_case_inv_q_paper",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    case_reference: Mapped[str] = mapped_column(
        String(32), unique=True, nullable=False, index=True
    )
    investigation_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("leak_investigation_cases.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    compromised_question_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    compromised_question_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    affected_paper_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    affected_paper_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    regenerated_paper_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="SET NULL"), nullable=True, index=True
    )
    approved_replacement_question_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    assigned_admin_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    recovery_status: Mapped[RecoveryStatus] = mapped_column(
        SAEnum(RecoveryStatus, name="recovery_status", native_enum=False),
        default=RecoveryStatus.RECOVERY_REQUIRED,
        nullable=False,
        index=True,
    )
    active_exam_policy: Mapped[ActiveExamRecoveryPolicy] = mapped_column(
        SAEnum(
            ActiveExamRecoveryPolicy,
            name="active_exam_recovery_policy",
            native_enum=False,
        ),
        default=ActiveExamRecoveryPolicy.MANUAL_ADMIN_DECISION,
        nullable=False,
    )
    policy_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    validation_report_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    affected_assignments_snapshot_json: Mapped[str] = mapped_column(
        Text, default="[]", nullable=False
    )
    package_statuses_snapshot_json: Mapped[str] = mapped_column(
        Text, default="[]", nullable=False
    )
    latest_release_public_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    recovery_requested_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    regenerated_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    packaged_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    released_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    recovered_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, onupdate=utc_now, nullable=False
    )

    investigation: Mapped["LeakInvestigationCase | None"] = relationship()
    compromised_question: Mapped["Question"] = relationship(
        foreign_keys=[compromised_question_id]
    )
    approved_replacement: Mapped["Question | None"] = relationship(
        foreign_keys=[approved_replacement_question_id]
    )
    affected_paper: Mapped["Paper"] = relationship(foreign_keys=[affected_paper_id])
    regenerated_paper: Mapped["Paper | None"] = relationship(
        foreign_keys=[regenerated_paper_id]
    )
    assigned_admin: Mapped["User | None"] = relationship(foreign_keys=[assigned_admin_id])


class ExamRecoveryHistory(Base):
    """Append-only recovery state transition ledger (never stores question text or secrets)."""

    __tablename__ = "exam_recovery_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    recovery_case_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("exam_recovery_cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_status: Mapped[str | None] = mapped_column(String(48), nullable=True)
    to_status: Mapped[str] = mapped_column(String(48), nullable=False)
    actor_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_username: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False, index=True
    )

    recovery_case: Mapped["ExamRecoveryCase"] = relationship()
    actor: Mapped["User | None"] = relationship()


class SetterReplacementRequest(Base):
    """Admin-initiated replacement request visible cleanly to target setter without confidential leak context."""

    __tablename__ = "setter_replacement_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    recovery_case_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("exam_recovery_cases.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    target_setter_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    compromised_question_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("questions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    requested_by_admin_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(24), default="OPEN", nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )
    fulfilled_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)

    recovery_case: Mapped["ExamRecoveryCase"] = relationship()
    target_setter: Mapped["User"] = relationship(foreign_keys=[target_setter_id])
    compromised_question: Mapped["Question"] = relationship(
        foreign_keys=[compromised_question_id]
    )
    requested_by_admin: Mapped["User | None"] = relationship(
        foreign_keys=[requested_by_admin_id]
    )


class SetterLimitViolation(Base):
    """Non-blocking report-only record when a paper exceeds per-setter or proxy question thresholds."""

    __tablename__ = "setter_limit_violations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('OPEN','ACKNOWLEDGED','FALSE_ALARM','CLEARED')",
            name="ck_setter_limit_violations_status",
        ),
        Index(
            "uq_open_violation_per_paper_setter_ver_type",
            "paper_id",
            "setter_username",
            "paper_version",
            "violation_type",
            unique=True,
            sqlite_where=text("status = 'OPEN'"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    paper_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("papers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    paper_public_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    paper_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    setter_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    setter_username: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    violation_type: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    question_count: Mapped[int] = mapped_column(Integer, nullable=False)
    limit_value: Mapped[int] = mapped_column(Integer, nullable=False)
    question_public_ids_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    detection_point: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(24), default="HIGH", nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), default="OPEN", server_default="OPEN", nullable=False, index=True
    )
    investigation_case_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("leak_investigation_cases.id", ondelete="SET NULL"), nullable=True
    )
    investigation_case_public_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    investigation_case_reference: Mapped[str | None] = mapped_column(String(32), nullable=True)
    details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    resolved_by: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    resolved_by_username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolution_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    detected_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False
    )

    paper: Mapped["Paper"] = relationship(foreign_keys=[paper_id])
    setter: Mapped["User | None"] = relationship(foreign_keys=[setter_id])
    resolver: Mapped["User | None"] = relationship(foreign_keys=[resolved_by])
    investigation_case: Mapped["LeakInvestigationCase | None"] = relationship(
        foreign_keys=[investigation_case_id]
    )


class AlertAcknowledgement(Base):
    """Non-destructive admin acknowledgement record for immutable audit-based security alerts."""

    __tablename__ = "alert_acknowledgements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(
        String(36), unique=True, nullable=False, index=True, default=new_uuid
    )
    audit_log_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("audit_logs.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    audit_event_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    acknowledged_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    acknowledged_by_username: Mapped[str] = mapped_column(String(64), nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    acknowledged_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utc_now, nullable=False, index=True
    )

    audit_log: Mapped["AuditLog"] = relationship(foreign_keys=[audit_log_id])
    acknowledged_by_user: Mapped["User | None"] = relationship(
        foreign_keys=[acknowledged_by_user_id]
    )
