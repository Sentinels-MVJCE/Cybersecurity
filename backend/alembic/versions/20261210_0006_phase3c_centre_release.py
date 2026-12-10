"""Phase 3C: Centre authorization code verifiers, release lifecycle, custodian approvals, and attempt counters.

Revision ID: 0006_phase3c_centre_release
Revises: 0005_phase3b_encrypted_packages
Create Date: 2026-12-10
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0006_phase3c_centre_release"
down_revision: Union[str, Sequence[str], None] = "0005_phase3b_encrypted_packages"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "centre_auth_codes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("centre_id", sa.Integer(), nullable=False),
        sa.Column("exam_session_id", sa.Integer(), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("package_id", sa.Integer(), nullable=False),
        sa.Column("package_version", sa.Integer(), nullable=False),
        sa.Column("format_version", sa.String(length=16), nullable=False),
        sa.Column("verifier_hmac", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.Enum("ACTIVE", "USED", "REVOKED", "EXPIRED", name="auth_code_status"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("used_by", sa.Integer(), nullable=True),
        sa.Column("revoked_by", sa.Integer(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoke_reason", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["assignment_id"], ["centre_exam_assignments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["centre_id"], ["exam_centres.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["exam_session_id"], ["exam_sessions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["package_id"], ["exam_packages.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["used_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id", name="uq_centre_auth_codes_public_id"),
        sa.UniqueConstraint("verifier_hmac", name="uq_centre_auth_codes_verifier_hmac"),
    )
    op.create_index("ix_centre_auth_codes_public_id", "centre_auth_codes", ["public_id"], unique=True)
    op.create_index("ix_centre_auth_codes_centre_id", "centre_auth_codes", ["centre_id"], unique=False)
    op.create_index(
        "ix_centre_auth_codes_exam_session_id", "centre_auth_codes", ["exam_session_id"], unique=False
    )
    op.create_index(
        "ix_centre_auth_codes_assignment_id", "centre_auth_codes", ["assignment_id"], unique=False
    )
    op.create_index("ix_centre_auth_codes_package_id", "centre_auth_codes", ["package_id"], unique=False)
    op.create_index("ix_centre_auth_codes_status", "centre_auth_codes", ["status"], unique=False)
    op.create_index(
        "ix_uq_active_auth_code_assignment",
        "centre_auth_codes",
        ["assignment_id"],
        unique=True,
        sqlite_where=sa.text("status = 'ACTIVE'"),
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )

    op.create_table(
        "assignment_releases",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("centre_id", sa.Integer(), nullable=False),
        sa.Column("exam_session_id", sa.Integer(), nullable=False),
        sa.Column("package_id", sa.Integer(), nullable=True),
        sa.Column("auth_code_id", sa.Integer(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "VERIFYING",
                "AUTHORIZED",
                "DECRYPTED",
                "FAILED",
                "INTERRUPTED",
                "REVOKED",
                "EXPIRED",
                name="release_status",
            ),
            nullable=False,
        ),
        sa.Column("required_threshold", sa.Integer(), nullable=False),
        sa.Column("initiated_by", sa.Integer(), nullable=True),
        sa.Column("initiated_at", sa.DateTime(), nullable=True),
        sa.Column("code_verified_at", sa.DateTime(), nullable=True),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column("authorized_at", sa.DateTime(), nullable=True),
        sa.Column("decrypted_at", sa.DateTime(), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=True),
        sa.Column("verification_checks_json", sa.Text(), nullable=True),
        sa.Column("revocation_check_status", sa.String(length=32), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("revoked_by", sa.Integer(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoke_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["assignment_id"], ["centre_exam_assignments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["auth_code_id"], ["centre_auth_codes.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["centre_id"], ["exam_centres.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["exam_session_id"], ["exam_sessions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["initiated_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["package_id"], ["exam_packages.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("assignment_id", name="uq_assignment_releases_assignment_id"),
        sa.UniqueConstraint("public_id", name="uq_assignment_releases_public_id"),
    )
    op.create_index("ix_assignment_releases_public_id", "assignment_releases", ["public_id"], unique=True)
    op.create_index("ix_assignment_releases_assignment_id", "assignment_releases", ["assignment_id"], unique=True)
    op.create_index("ix_assignment_releases_centre_id", "assignment_releases", ["centre_id"], unique=False)
    op.create_index(
        "ix_assignment_releases_exam_session_id", "assignment_releases", ["exam_session_id"], unique=False
    )
    op.create_index("ix_assignment_releases_package_id", "assignment_releases", ["package_id"], unique=False)
    op.create_index("ix_assignment_releases_status", "assignment_releases", ["status"], unique=False)

    op.create_table(
        "release_custodian_approvals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("release_id", sa.Integer(), nullable=False),
        sa.Column("custodian_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("share_index", sa.Integer(), nullable=False),
        sa.Column("approved_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["custodian_id"], ["key_custodians.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["release_id"], ["assignment_releases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("release_id", "custodian_id", name="uq_release_custodian_approval"),
        sa.UniqueConstraint("release_id", "share_index", name="uq_release_share_index"),
    )
    op.create_index(
        "ix_release_custodian_approvals_release_id",
        "release_custodian_approvals",
        ["release_id"],
        unique=False,
    )

    op.create_table(
        "auth_attempt_counters",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "scope_type",
            sa.Enum("ASSIGNMENT", "USER", "CLIENT_IP", name="attempt_scope_type"),
            nullable=False,
        ),
        sa.Column("scope_key", sa.String(length=128), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("first_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("backoff_until", sa.DateTime(), nullable=True),
        sa.Column("locked_until", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_type", "scope_key", name="uq_auth_attempt_scope"),
    )
    op.create_index("ix_auth_attempt_counters_scope_type", "auth_attempt_counters", ["scope_type"], unique=False)
    op.create_index("ix_auth_attempt_counters_scope_key", "auth_attempt_counters", ["scope_key"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_auth_attempt_counters_scope_key", table_name="auth_attempt_counters")
    op.drop_index("ix_auth_attempt_counters_scope_type", table_name="auth_attempt_counters")
    op.drop_table("auth_attempt_counters")

    op.drop_index("ix_release_custodian_approvals_release_id", table_name="release_custodian_approvals")
    op.drop_table("release_custodian_approvals")

    op.drop_index("ix_assignment_releases_status", table_name="assignment_releases")
    op.drop_index("ix_assignment_releases_package_id", table_name="assignment_releases")
    op.drop_index("ix_assignment_releases_exam_session_id", table_name="assignment_releases")
    op.drop_index("ix_assignment_releases_centre_id", table_name="assignment_releases")
    op.drop_index("ix_assignment_releases_assignment_id", table_name="assignment_releases")
    op.drop_index("ix_assignment_releases_public_id", table_name="assignment_releases")
    op.drop_table("assignment_releases")

    op.drop_index("ix_uq_active_auth_code_assignment", table_name="centre_auth_codes")
    op.drop_index("ix_centre_auth_codes_status", table_name="centre_auth_codes")
    op.drop_index("ix_centre_auth_codes_package_id", table_name="centre_auth_codes")
    op.drop_index("ix_centre_auth_codes_assignment_id", table_name="centre_auth_codes")
    op.drop_index("ix_centre_auth_codes_exam_session_id", table_name="centre_auth_codes")
    op.drop_index("ix_centre_auth_codes_centre_id", table_name="centre_auth_codes")
    op.drop_index("ix_centre_auth_codes_public_id", table_name="centre_auth_codes")
    op.drop_table("centre_auth_codes")
