"""Phase 4 Stage 4-1: Central sync import metadata, conflict review table, and separate imported audit log store.

Revision ID: 0008_phase4_central_sync
Revises: 0007_phase3d_offline_cbt
Create Date: 2026-12-10
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0008_phase4_central_sync"
down_revision: Union[str, Sequence[str], None] = "0007_phase3d_offline_cbt"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("candidate_variants", sa.Column("imported_from_bundle_uuid", sa.String(length=36), nullable=True))
    op.add_column("candidate_variants", sa.Column("imported_at", sa.DateTime(), nullable=True))

    op.add_column("candidate_answers", sa.Column("imported_from_bundle_uuid", sa.String(length=36), nullable=True))
    op.add_column("candidate_answers", sa.Column("imported_at", sa.DateTime(), nullable=True))

    op.add_column("candidate_submissions", sa.Column("imported_from_bundle_uuid", sa.String(length=36), nullable=True))
    op.add_column("candidate_submissions", sa.Column("imported_at", sa.DateTime(), nullable=True))

    op.add_column("sync_bundles", sa.Column("source_created_at", sa.DateTime(), nullable=True))
    op.add_column(
        "sync_bundles", sa.Column("conflicts_count", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column(
        "sync_bundles", sa.Column("imported_audit_count", sa.Integer(), server_default="0", nullable=False)
    )

    op.create_table(
        "sync_conflicts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("bundle_uuid", sa.String(length=36), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column("conflict_type", sa.String(length=64), nullable=False),
        sa.Column("question_ref", sa.String(length=64), nullable=True),
        sa.Column("existing_version_json", sa.Text(), nullable=False),
        sa.Column("incoming_version_json", sa.Text(), nullable=False),
        sa.Column("resolution_status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["assignment_id"], ["centre_exam_assignments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["candidate_id"], ["exam_candidates.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id", name="uq_sync_conflicts_public_id"),
    )
    op.create_index("ix_sync_conflicts_public_id", "sync_conflicts", ["public_id"], unique=True)
    op.create_index("ix_sync_conflicts_bundle_uuid", "sync_conflicts", ["bundle_uuid"], unique=False)
    op.create_index("ix_sync_conflicts_assignment_id", "sync_conflicts", ["assignment_id"], unique=False)
    op.create_index("ix_sync_conflicts_candidate_id", "sync_conflicts", ["candidate_id"], unique=False)
    op.create_index("ix_sync_conflicts_conflict_type", "sync_conflicts", ["conflict_type"], unique=False)
    op.create_index(
        "ix_sync_conflicts_resolution_status", "sync_conflicts", ["resolution_status"], unique=False
    )

    op.create_table(
        "imported_audit_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("bundle_uuid", sa.String(length=36), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("centre_id", sa.Integer(), nullable=False),
        sa.Column("source_sequence", sa.Integer(), nullable=False),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("actor_username", sa.String(length=64), nullable=False),
        sa.Column("target_type", sa.String(length=64), nullable=False),
        sa.Column("target_ref", sa.String(length=128), nullable=False),
        sa.Column("details_json", sa.Text(), nullable=False),
        sa.Column("prev_hash", sa.String(length=64), nullable=False),
        sa.Column("event_hash", sa.String(length=64), nullable=False),
        sa.Column("source_created_at", sa.DateTime(), nullable=False),
        sa.Column("imported_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["assignment_id"], ["centre_exam_assignments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["centre_id"], ["exam_centres.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("bundle_uuid", "source_sequence", name="uq_imported_audit_bundle_seq"),
        sa.UniqueConstraint("public_id", name="uq_imported_audit_logs_public_id"),
    )
    op.create_index("ix_imported_audit_logs_public_id", "imported_audit_logs", ["public_id"], unique=True)
    op.create_index("ix_imported_audit_logs_bundle_uuid", "imported_audit_logs", ["bundle_uuid"], unique=False)
    op.create_index(
        "ix_imported_audit_logs_assignment_id", "imported_audit_logs", ["assignment_id"], unique=False
    )
    op.create_index("ix_imported_audit_logs_centre_id", "imported_audit_logs", ["centre_id"], unique=False)
    op.create_index("ix_imported_audit_logs_event_type", "imported_audit_logs", ["event_type"], unique=False)


def downgrade() -> None:
    for ix in [
        "ix_imported_audit_logs_event_type",
        "ix_imported_audit_logs_centre_id",
        "ix_imported_audit_logs_assignment_id",
        "ix_imported_audit_logs_bundle_uuid",
        "ix_imported_audit_logs_public_id",
    ]:
        op.drop_index(ix, table_name="imported_audit_logs")
    op.drop_table("imported_audit_logs")

    for ix in [
        "ix_sync_conflicts_resolution_status",
        "ix_sync_conflicts_conflict_type",
        "ix_sync_conflicts_candidate_id",
        "ix_sync_conflicts_assignment_id",
        "ix_sync_conflicts_bundle_uuid",
        "ix_sync_conflicts_public_id",
    ]:
        op.drop_index(ix, table_name="sync_conflicts")
    op.drop_table("sync_conflicts")

    op.drop_column("sync_bundles", "imported_audit_count")
    op.drop_column("sync_bundles", "conflicts_count")
    op.drop_column("sync_bundles", "source_created_at")
    op.drop_column("candidate_submissions", "imported_at")
    op.drop_column("candidate_submissions", "imported_from_bundle_uuid")
    op.drop_column("candidate_answers", "imported_at")
    op.drop_column("candidate_answers", "imported_from_bundle_uuid")
    op.drop_column("candidate_variants", "imported_at")
    op.drop_column("candidate_variants", "imported_from_bundle_uuid")
