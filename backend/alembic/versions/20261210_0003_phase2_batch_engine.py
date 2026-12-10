"""Phase 2 batch generation engine: configs, jobs, batches, per-question difficulty override, and split paper manifests.

Revision ID: 0003_phase2_batch_engine
Revises: 0002_role_merge_topics_and_security
Create Date: 2026-12-10
"""

from __future__ import annotations

import uuid
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0003_phase2_batch_engine"
down_revision: Union[str, Sequence[str], None] = "0002_role_merge_topics_and_security"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()

    # 1. Optional per-question numeric difficulty override
    with op.batch_alter_table("questions", schema=None) as batch_op:
        batch_op.add_column(sa.Column("difficulty_value", sa.Float(), nullable=True))

    # 2. Versioned generation configs
    op.create_table(
        "generation_configs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("num_papers", sa.Integer(), nullable=False),
        sa.Column("questions_per_paper", sa.Integer(), nullable=False),
        sa.Column("topic_quotas_json", sa.Text(), nullable=False),
        sa.Column("max_per_setter", sa.Integer(), nullable=False),
        sa.Column("difficulty_map_json", sa.Text(), nullable=False),
        sa.Column("fairness_target_spread", sa.Float(), nullable=False),
        sa.Column("max_question_usage", sa.Integer(), nullable=True),
        sa.Column("usage_cap_buffer", sa.Integer(), nullable=False),
        sa.Column("max_pairwise_overlap", sa.Integer(), nullable=True),
        sa.Column("overlap_is_hard", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", "version", name="uq_generation_config_name_version"),
        sa.UniqueConstraint("public_id"),
    )
    op.create_index(
        "ix_generation_configs_public_id", "generation_configs", ["public_id"], unique=True
    )

    # 3. Background jobs table
    op.create_table(
        "jobs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("type", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "QUEUED", "RUNNING", "SUCCESS", "FAILED", "CANCELLED", name="job_status"
            ),
            nullable=False,
        ),
        sa.Column("progress_done", sa.Integer(), nullable=False),
        sa.Column("progress_total", sa.Integer(), nullable=False),
        sa.Column("stage_message", sa.String(length=255), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
    )
    op.create_index("ix_jobs_public_id", "jobs", ["public_id"], unique=True)
    op.create_index("ix_jobs_status", "jobs", ["status"], unique=False)

    # 4. Paper batches table
    op.create_table(
        "paper_batches",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("config_id", sa.Integer(), nullable=False),
        sa.Column("config_snapshot_json", sa.Text(), nullable=False),
        sa.Column("snapshot_hash", sa.String(length=64), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("algorithm_version", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=False),
        sa.Column("num_papers", sa.Integer(), nullable=False),
        sa.Column("questions_per_paper", sa.Integer(), nullable=False),
        sa.Column("fairness_report_json", sa.Text(), nullable=False),
        sa.Column("overlap_report_json", sa.Text(), nullable=False),
        sa.Column("distribution_summary_json", sa.Text(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["config_id"], ["generation_configs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
        sa.UniqueConstraint("job_id"),
        sa.UniqueConstraint("public_id"),
    )
    op.create_index(
        "ix_paper_batches_idempotency_key",
        "paper_batches",
        ["idempotency_key"],
        unique=True,
    )
    op.create_index(
        "ix_paper_batches_public_id", "paper_batches", ["public_id"], unique=True
    )

    # 5. Extend papers table while preserving existing Phase 1 paper rows
    with op.batch_alter_table("papers", schema=None) as batch_op:
        batch_op.add_column(sa.Column("public_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("batch_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("paper_index", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("manifest_content_json", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column("manifest_content_hash", sa.String(length=64), nullable=True)
        )
        batch_op.add_column(sa.Column("manifest_metadata_json", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("paper_content_json", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column("paper_content_hash", sa.String(length=64), nullable=True)
        )
        batch_op.add_column(
            sa.Column(
                "is_encrypted",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch_op.add_column(
            sa.Column("encrypted_ephemeral_pub_b64", sa.String(length=128), nullable=True)
        )
        batch_op.add_column(sa.Column("encrypted_wrapped_dek_b64", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column("encrypted_wrap_nonce_b64", sa.String(length=64), nullable=True)
        )
        batch_op.add_column(sa.Column("encrypted_payload_b64", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column("encrypted_payload_nonce_b64", sa.String(length=64), nullable=True)
        )

    existing_papers = bind.execute(sa.text("SELECT id FROM papers")).fetchall()
    for row in existing_papers:
        bind.execute(
            sa.text("UPDATE papers SET public_id = :pid WHERE id = :id"),
            {"pid": str(uuid.uuid4()), "id": row.id},
        )

    with op.batch_alter_table("papers", schema=None) as batch_op:
        batch_op.alter_column("public_id", existing_type=sa.String(length=36), nullable=False)
        batch_op.create_unique_constraint("uq_papers_public_id", ["public_id"])
        batch_op.create_index("ix_papers_public_id", ["public_id"], unique=True)
        batch_op.create_index("ix_papers_batch_id", ["batch_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_papers_batch_id_paper_batches",
            "paper_batches",
            ["batch_id"],
            ["id"],
            ondelete="CASCADE",
        )


def downgrade() -> None:
    with op.batch_alter_table("papers", schema=None) as batch_op:
        batch_op.drop_constraint("fk_papers_batch_id_paper_batches", type_="foreignkey")
        batch_op.drop_index("ix_papers_batch_id")
        batch_op.drop_index("ix_papers_public_id")
        batch_op.drop_constraint("uq_papers_public_id", type_="unique")
        batch_op.drop_column("encrypted_payload_nonce_b64")
        batch_op.drop_column("encrypted_payload_b64")
        batch_op.drop_column("encrypted_wrap_nonce_b64")
        batch_op.drop_column("encrypted_wrapped_dek_b64")
        batch_op.drop_column("encrypted_ephemeral_pub_b64")
        batch_op.drop_column("is_encrypted")
        batch_op.drop_column("paper_content_hash")
        batch_op.drop_column("paper_content_json")
        batch_op.drop_column("manifest_metadata_json")
        batch_op.drop_column("manifest_content_hash")
        batch_op.drop_column("manifest_content_json")
        batch_op.drop_column("paper_index")
        batch_op.drop_column("batch_id")
        batch_op.drop_column("public_id")

    op.drop_index("ix_paper_batches_public_id", table_name="paper_batches")
    op.drop_index("ix_paper_batches_idempotency_key", table_name="paper_batches")
    op.drop_table("paper_batches")

    op.drop_index("ix_jobs_status", table_name="jobs")
    op.drop_index("ix_jobs_public_id", table_name="jobs")
    op.drop_table("jobs")

    op.drop_index("ix_generation_configs_public_id", table_name="generation_configs")
    op.drop_table("generation_configs")

    with op.batch_alter_table("questions", schema=None) as batch_op:
        batch_op.drop_column("difficulty_value")
