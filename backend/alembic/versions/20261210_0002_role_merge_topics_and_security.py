"""Merge Trustee role into Admin, add topic metadata, question public_id, and security/audit tables.

Revision ID: 0002_role_merge_topics_and_security
Revises: 0001_initial_schema
Create Date: 2026-12-10
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0002_role_merge_topics_and_security"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _normalize_topic_name(name: str) -> str:
    return " ".join(name.strip().split()).casefold()


def upgrade() -> None:
    bind = op.get_bind()
    now_str = datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%d %H:%M:%S")

    # 1. Safely migrate any legacy TRUSTEE accounts to ADMIN and add users.is_active
    bind.execute(sa.text("UPDATE users SET role = 'ADMIN' WHERE role = 'TRUSTEE'"))
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "is_active",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            )
        )

    # 2. Extend topics without breaking existing topic_id foreign keys
    with op.batch_alter_table("topics", schema=None) as batch_op:
        batch_op.add_column(sa.Column("normalized_name", sa.String(length=120), nullable=True))
        batch_op.add_column(
            sa.Column(
                "is_active",
                sa.Boolean(),
                nullable=False,
                server_default=sa.true(),
            )
        )
        batch_op.add_column(sa.Column("created_by", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("created_at", sa.DateTime(), nullable=True))

    existing_topics = bind.execute(sa.text("SELECT id, name FROM topics")).fetchall()
    for row in existing_topics:
        cleaned = " ".join(str(row.name).strip().split())
        norm = _normalize_topic_name(cleaned)
        bind.execute(
            sa.text(
                "UPDATE topics SET name = :name, normalized_name = :norm, created_at = :ts WHERE id = :tid"
            ),
            {"name": cleaned, "norm": norm, "ts": now_str, "tid": row.id},
        )

    with op.batch_alter_table("topics", schema=None) as batch_op:
        batch_op.alter_column("normalized_name", existing_type=sa.String(length=120), nullable=False)
        batch_op.alter_column("created_at", existing_type=sa.DateTime(), nullable=False)
        batch_op.create_foreign_key(
            "fk_topics_created_by_users",
            "users",
            ["created_by"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_unique_constraint("uq_topics_normalized_name", ["normalized_name"])
        batch_op.create_index("ix_topics_normalized_name", ["normalized_name"], unique=True)

    # 3. Add opaque public_id to questions while preserving existing rows and primary keys
    with op.batch_alter_table("questions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("public_id", sa.String(length=36), nullable=True))

    existing_questions = bind.execute(sa.text("SELECT id FROM questions")).fetchall()
    for row in existing_questions:
        bind.execute(
            sa.text("UPDATE questions SET public_id = :pid WHERE id = :qid"),
            {"pid": str(uuid.uuid4()), "qid": row.id},
        )

    with op.batch_alter_table("questions", schema=None) as batch_op:
        batch_op.alter_column("public_id", existing_type=sa.String(length=36), nullable=False)
        batch_op.create_unique_constraint("uq_questions_public_id", ["public_id"])
        batch_op.create_index("ix_questions_public_id", ["public_id"], unique=True)

    # 4. Create security, centre distribution, Shamir release, and audit log tables
    op.create_table(
        "master_key_config",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_key_b64", sa.String(length=128), nullable=False),
        sa.Column("priv_key_check_hmac", sa.String(length=64), nullable=False),
        sa.Column("threshold", sa.Integer(), nullable=False),
        sa.Column("total_shares", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "key_custodians",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("share_index", sa.Integer(), nullable=False),
        sa.Column("share_hash", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
        sa.UniqueConstraint("share_index"),
        sa.UniqueConstraint("share_hash"),
    )

    op.create_table(
        "exam_centres",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("location", sa.String(length=200), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
    )
    op.create_index("ix_exam_centres_code", "exam_centres", ["code"], unique=True)

    op.create_table(
        "paper_distributions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("distribution_uid", sa.String(length=36), nullable=False),
        sa.Column("paper_id", sa.Integer(), nullable=False),
        sa.Column("centre_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum("SEALED", "RELEASED", "REVOKED", name="distribution_status"),
            nullable=False,
        ),
        sa.Column("ephemeral_pub_b64", sa.String(length=128), nullable=False),
        sa.Column("wrapped_dek_b64", sa.Text(), nullable=False),
        sa.Column("wrap_nonce_b64", sa.String(length=64), nullable=False),
        sa.Column("ciphertext_b64", sa.Text(), nullable=False),
        sa.Column("payload_nonce_b64", sa.String(length=64), nullable=False),
        sa.Column("watermark_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("released_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("released_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["centre_id"], ["exam_centres.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["released_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("distribution_uid"),
    )
    op.create_index(
        "ix_paper_distributions_distribution_uid",
        "paper_distributions",
        ["distribution_uid"],
        unique=True,
    )

    op.create_table(
        "key_release_sessions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_uid", sa.String(length=36), nullable=False),
        sa.Column("distribution_id", sa.Integer(), nullable=False),
        sa.Column("initiated_by", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum("OPEN", "AUTHORIZED", "RELEASED", "EXPIRED", name="key_session_status"),
            nullable=False,
        ),
        sa.Column("required_threshold", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("authorized_at", sa.DateTime(), nullable=True),
        sa.Column("released_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["distribution_id"], ["paper_distributions.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["initiated_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_uid"),
    )
    op.create_index(
        "ix_key_release_sessions_session_uid",
        "key_release_sessions",
        ["session_uid"],
        unique=True,
    )

    op.create_table(
        "key_release_contributions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("custodian_id", sa.Integer(), nullable=False),
        sa.Column("share_payload", sa.Text(), nullable=True),
        sa.Column("contributed_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["custodian_id"], ["key_custodians.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["session_id"], ["key_release_sessions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "custodian_id", name="uq_session_custodian"),
    )

    op.create_table(
        "audit_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("actor_username", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=64), nullable=False),
        sa.Column("target_ref", sa.String(length=128), nullable=False),
        sa.Column("details_json", sa.Text(), nullable=False),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("event_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_audit_logs_event_type", "audit_logs", ["event_type"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_audit_logs_event_type", table_name="audit_logs")
    op.drop_table("audit_logs")
    op.drop_table("key_release_contributions")
    op.drop_index("ix_key_release_sessions_session_uid", table_name="key_release_sessions")
    op.drop_table("key_release_sessions")
    op.drop_index("ix_paper_distributions_distribution_uid", table_name="paper_distributions")
    op.drop_table("paper_distributions")
    op.drop_index("ix_exam_centres_code", table_name="exam_centres")
    op.drop_table("exam_centres")
    op.drop_table("key_custodians")
    op.drop_table("master_key_config")

    with op.batch_alter_table("questions", schema=None) as batch_op:
        batch_op.drop_index("ix_questions_public_id")
        batch_op.drop_constraint("uq_questions_public_id", type_="unique")
        batch_op.drop_column("public_id")

    with op.batch_alter_table("topics", schema=None) as batch_op:
        batch_op.drop_index("ix_topics_normalized_name")
        batch_op.drop_constraint("uq_topics_normalized_name", type_="unique")
        batch_op.drop_constraint("fk_topics_created_by_users", type_="foreignkey")
        batch_op.drop_column("created_at")
        batch_op.drop_column("created_by")
        batch_op.drop_column("is_active")
        batch_op.drop_column("normalized_name")

    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("is_active")
