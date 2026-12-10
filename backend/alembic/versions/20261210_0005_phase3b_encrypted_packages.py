"""Phase 3B: Signing keys, encrypted exam packages, downloads, verifications, and offline readiness.

Revision ID: 0005_phase3b_encrypted_packages
Revises: 0004_phase3a1_centres_assignments
Create Date: 2026-12-10
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0005_phase3b_encrypted_packages"
down_revision: Union[str, Sequence[str], None] = "0004_phase3a1_centres_assignments"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "signing_keys",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("key_id", sa.String(length=64), nullable=False),
        sa.Column("algorithm", sa.String(length=32), nullable=False),
        sa.Column("public_key_b64", sa.String(length=128), nullable=False),
        sa.Column("public_key_sha256", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("retired_at", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("key_id", name="uq_signing_keys_key_id"),
    )
    op.create_index("ix_signing_keys_key_id", "signing_keys", ["key_id"], unique=True)
    op.create_index("ix_signing_keys_is_active", "signing_keys", ["is_active"], unique=False)

    op.create_table(
        "exam_packages",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("centre_id", sa.Integer(), nullable=False),
        sa.Column("exam_session_id", sa.Integer(), nullable=False),
        sa.Column("paper_id", sa.Integer(), nullable=False),
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "GENERATING",
                "GENERATED",
                "ACTIVE",
                "FAILED",
                "SUPERSEDED",
                "REVOKED",
                name="package_status",
            ),
            nullable=False,
        ),
        sa.Column("format_version", sa.String(length=16), nullable=False),
        sa.Column("central_storage_path", sa.String(length=255), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("ciphertext_size_bytes", sa.Integer(), nullable=False),
        sa.Column("chunk_size", sa.Integer(), nullable=False),
        sa.Column("file_sha256", sa.String(length=64), nullable=True),
        sa.Column("container_chunk_hashes_json", sa.Text(), nullable=True),
        sa.Column("ciphertext_chunk_hashes_json", sa.Text(), nullable=True),
        sa.Column("content_sha256", sa.String(length=64), nullable=True),
        sa.Column("manifest_json", sa.Text(), nullable=True),
        sa.Column("manifest_sha256", sa.String(length=64), nullable=True),
        sa.Column("manifest_signature_b64", sa.String(length=256), nullable=True),
        sa.Column("signing_key_id", sa.String(length=64), nullable=True),
        sa.Column("recipient_key_ref", sa.String(length=128), nullable=True),
        sa.Column("wrapped_key_ref", sa.String(length=64), nullable=True),
        sa.Column("source_paper_content_hash", sa.String(length=64), nullable=False),
        sa.Column("source_manifest_hash", sa.String(length=64), nullable=False),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("revoke_reason", sa.Text(), nullable=True),
        sa.Column("revoked_by", sa.Integer(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("superseded_by_package_id", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["centre_exam_assignments.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["batch_id"], ["paper_batches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["centre_id"], ["exam_centres.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["exam_session_id"], ["exam_sessions.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["signing_key_id"], ["signing_keys.key_id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["superseded_by_package_id"], ["exam_packages.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "assignment_id", "version", name="uq_exam_package_assignment_version"
        ),
        sa.UniqueConstraint("public_id", name="uq_exam_packages_public_id"),
    )
    op.create_index("ix_exam_packages_public_id", "exam_packages", ["public_id"], unique=True)
    op.create_index(
        "ix_exam_packages_assignment_id", "exam_packages", ["assignment_id"], unique=False
    )
    op.create_index("ix_exam_packages_centre_id", "exam_packages", ["centre_id"], unique=False)
    op.create_index(
        "ix_exam_packages_exam_session_id", "exam_packages", ["exam_session_id"], unique=False
    )
    op.create_index("ix_exam_packages_paper_id", "exam_packages", ["paper_id"], unique=False)
    op.create_index("ix_exam_packages_batch_id", "exam_packages", ["batch_id"], unique=False)
    op.create_index("ix_exam_packages_is_current", "exam_packages", ["is_current"], unique=False)
    op.create_index("ix_exam_packages_status", "exam_packages", ["status"], unique=False)
    op.create_index(
        "ix_uq_current_package_per_assignment",
        "exam_packages",
        ["assignment_id"],
        unique=True,
        sqlite_where=sa.text("is_current = 1"),
        postgresql_where=sa.text("is_current = true"),
    )

    op.create_table(
        "package_downloads",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("package_id", sa.Integer(), nullable=False),
        sa.Column("centre_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "IN_PROGRESS",
                "INCOMPLETE",
                "COMPLETED",
                "FAILED",
                name="package_download_status",
            ),
            nullable=False,
        ),
        sa.Column("etag", sa.String(length=64), nullable=False),
        sa.Column("total_bytes", sa.Integer(), nullable=False),
        sa.Column("bytes_downloaded", sa.Integer(), nullable=False),
        sa.Column("chunk_size", sa.Integer(), nullable=False),
        sa.Column("total_chunks", sa.Integer(), nullable=False),
        sa.Column("verified_chunks", sa.Integer(), nullable=False),
        sa.Column("centre_storage_path", sa.String(length=255), nullable=True),
        sa.Column("temp_storage_path", sa.String(length=255), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("started_by", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["centre_id"], ["exam_centres.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["package_id"], ["exam_packages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["started_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id", name="uq_package_downloads_public_id"),
    )
    op.create_index(
        "ix_package_downloads_public_id", "package_downloads", ["public_id"], unique=True
    )
    op.create_index(
        "ix_package_downloads_package_id", "package_downloads", ["package_id"], unique=False
    )
    op.create_index(
        "ix_package_downloads_centre_id", "package_downloads", ["centre_id"], unique=False
    )
    op.create_index(
        "ix_package_downloads_status", "package_downloads", ["status"], unique=False
    )
    op.create_index(
        "ix_uq_active_download_pkg_centre",
        "package_downloads",
        ["package_id", "centre_id"],
        unique=True,
        sqlite_where=sa.text("status IN ('PENDING', 'IN_PROGRESS', 'INCOMPLETE')"),
        postgresql_where=sa.text("status IN ('PENDING', 'IN_PROGRESS', 'INCOMPLETE')"),
    )

    op.create_table(
        "package_verifications",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("package_id", sa.Integer(), nullable=False),
        sa.Column(
            "mode",
            sa.Enum("ONLINE", "OFFLINE_CHECK", name="verification_mode"),
            nullable=False,
        ),
        sa.Column(
            "overall_status",
            sa.Enum("PASS", "FAIL", name="verification_outcome"),
            nullable=False,
        ),
        sa.Column("checks_json", sa.Text(), nullable=False),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("target_path", sa.String(length=255), nullable=True),
        sa.Column("verified_by", sa.Integer(), nullable=False),
        sa.Column("verified_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["package_id"], ["exam_packages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["verified_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id", name="uq_package_verifications_public_id"),
    )
    op.create_index(
        "ix_package_verifications_public_id",
        "package_verifications",
        ["public_id"],
        unique=True,
    )
    op.create_index(
        "ix_package_verifications_package_id",
        "package_verifications",
        ["package_id"],
        unique=False,
    )
    op.create_index(
        "ix_package_verifications_overall_status",
        "package_verifications",
        ["overall_status"],
        unique=False,
    )

    op.create_table(
        "package_readiness_checks",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("package_id", sa.Integer(), nullable=True),
        sa.Column("verification_id", sa.Integer(), nullable=True),
        sa.Column(
            "status",
            sa.Enum("READY_FOR_OFFLINE_EXAM", "NOT_READY", name="readiness_status"),
            nullable=False,
        ),
        sa.Column("is_valid", sa.Boolean(), nullable=False),
        sa.Column("invalidation_reason", sa.Text(), nullable=True),
        sa.Column("checks_json", sa.Text(), nullable=False),
        sa.Column("checked_by", sa.Integer(), nullable=False),
        sa.Column("checked_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["centre_exam_assignments.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["checked_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["package_id"], ["exam_packages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["verification_id"], ["package_verifications.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id", name="uq_package_readiness_checks_public_id"),
    )
    op.create_index(
        "ix_package_readiness_checks_public_id",
        "package_readiness_checks",
        ["public_id"],
        unique=True,
    )
    op.create_index(
        "ix_package_readiness_checks_assignment_id",
        "package_readiness_checks",
        ["assignment_id"],
        unique=False,
    )
    op.create_index(
        "ix_package_readiness_checks_package_id",
        "package_readiness_checks",
        ["package_id"],
        unique=False,
    )
    op.create_index(
        "ix_package_readiness_checks_status",
        "package_readiness_checks",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_package_readiness_checks_is_valid",
        "package_readiness_checks",
        ["is_valid"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_package_readiness_checks_is_valid", table_name="package_readiness_checks")
    op.drop_index("ix_package_readiness_checks_status", table_name="package_readiness_checks")
    op.drop_index("ix_package_readiness_checks_package_id", table_name="package_readiness_checks")
    op.drop_index("ix_package_readiness_checks_assignment_id", table_name="package_readiness_checks")
    op.drop_index("ix_package_readiness_checks_public_id", table_name="package_readiness_checks")
    op.drop_table("package_readiness_checks")

    op.drop_index("ix_package_verifications_overall_status", table_name="package_verifications")
    op.drop_index("ix_package_verifications_package_id", table_name="package_verifications")
    op.drop_index("ix_package_verifications_public_id", table_name="package_verifications")
    op.drop_table("package_verifications")

    op.drop_index("ix_uq_active_download_pkg_centre", table_name="package_downloads")
    op.drop_index("ix_package_downloads_status", table_name="package_downloads")
    op.drop_index("ix_package_downloads_centre_id", table_name="package_downloads")
    op.drop_index("ix_package_downloads_package_id", table_name="package_downloads")
    op.drop_index("ix_package_downloads_public_id", table_name="package_downloads")
    op.drop_table("package_downloads")

    op.drop_index("ix_uq_current_package_per_assignment", table_name="exam_packages")
    op.drop_index("ix_exam_packages_status", table_name="exam_packages")
    op.drop_index("ix_exam_packages_is_current", table_name="exam_packages")
    op.drop_index("ix_exam_packages_batch_id", table_name="exam_packages")
    op.drop_index("ix_exam_packages_paper_id", table_name="exam_packages")
    op.drop_index("ix_exam_packages_exam_session_id", table_name="exam_packages")
    op.drop_index("ix_exam_packages_centre_id", table_name="exam_packages")
    op.drop_index("ix_exam_packages_assignment_id", table_name="exam_packages")
    op.drop_index("ix_exam_packages_public_id", table_name="exam_packages")
    op.drop_table("exam_packages")

    op.drop_index("ix_signing_keys_is_active", table_name="signing_keys")
    op.drop_index("ix_signing_keys_key_id", table_name="signing_keys")
    op.drop_table("signing_keys")
