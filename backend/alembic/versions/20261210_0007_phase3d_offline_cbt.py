"""Phase 3D: Offline CBT roster, sessions, candidate variants, answers, submissions, backups, answer keys, and sync bundles.

Revision ID: 0007_phase3d_offline_cbt
Revises: 0006_phase3c_centre_release
Create Date: 2026-12-10
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0007_phase3d_offline_cbt"
down_revision: Union[str, Sequence[str], None] = "0006_phase3c_centre_release"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "exam_candidates",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("centre_id", sa.Integer(), nullable=False),
        sa.Column("roll_number", sa.String(length=64), nullable=False),
        sa.Column("full_name", sa.String(length=160), nullable=False),
        sa.Column("seat_label", sa.String(length=32), nullable=True),
        sa.Column("credential_hash", sa.String(length=255), nullable=False),
        sa.Column(
            "status",
            sa.Enum("NOT_STARTED", "IN_PROGRESS", "DISCONNECTED", "SUBMITTED", name="candidate_status"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("deadline_at", sa.DateTime(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("save_count", sa.Integer(), nullable=False),
        sa.Column("anomaly_count", sa.Integer(), nullable=False),
        sa.Column("time_extension_minutes", sa.Integer(), nullable=False),
        sa.Column("time_extension_reason", sa.Text(), nullable=True),
        sa.Column("extended_by", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["assignment_id"], ["centre_exam_assignments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["centre_id"], ["exam_centres.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["extended_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("assignment_id", "roll_number", name="uq_candidate_assignment_roll"),
        sa.UniqueConstraint("public_id", name="uq_exam_candidates_public_id"),
    )
    op.create_index("ix_exam_candidates_public_id", "exam_candidates", ["public_id"], unique=True)
    op.create_index("ix_exam_candidates_assignment_id", "exam_candidates", ["assignment_id"], unique=False)
    op.create_index("ix_exam_candidates_centre_id", "exam_candidates", ["centre_id"], unique=False)
    op.create_index("ix_exam_candidates_roll_number", "exam_candidates", ["roll_number"], unique=False)
    op.create_index("ix_exam_candidates_status", "exam_candidates", ["status"], unique=False)

    op.create_table(
        "candidate_sessions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("session_token_hmac", sa.String(length=64), nullable=False),
        sa.Column("client_fingerprint_hash", sa.String(length=64), nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("invalidated_reason", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
        sa.Column("invalidated_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["assignment_id"], ["centre_exam_assignments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["candidate_id"], ["exam_candidates.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id", name="uq_candidate_sessions_public_id"),
        sa.UniqueConstraint("session_token_hmac", name="uq_candidate_sessions_token_hmac"),
    )
    op.create_index("ix_candidate_sessions_public_id", "candidate_sessions", ["public_id"], unique=True)
    op.create_index("ix_candidate_sessions_candidate_id", "candidate_sessions", ["candidate_id"], unique=False)
    op.create_index("ix_candidate_sessions_assignment_id", "candidate_sessions", ["assignment_id"], unique=False)
    op.create_index("ix_candidate_sessions_is_active", "candidate_sessions", ["is_active"], unique=False)
    op.create_index(
        "ix_uq_active_candidate_session",
        "candidate_sessions",
        ["candidate_id"],
        unique=True,
        sqlite_where=sa.text("is_active = 1"),
        postgresql_where=sa.text("is_active = true"),
    )

    op.create_table(
        "candidate_variants",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("package_id", sa.Integer(), nullable=False),
        sa.Column("seed_hex", sa.String(length=64), nullable=False),
        sa.Column("question_order_json", sa.Text(), nullable=False),
        sa.Column("option_orders_json", sa.Text(), nullable=False),
        sa.Column("variant_fingerprint_sha256", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["assignment_id"], ["centre_exam_assignments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["candidate_id"], ["exam_candidates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["package_id"], ["exam_packages.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("candidate_id", name="uq_candidate_variants_candidate_id"),
        sa.UniqueConstraint("public_id", name="uq_candidate_variants_public_id"),
    )
    op.create_index("ix_candidate_variants_public_id", "candidate_variants", ["public_id"], unique=True)
    op.create_index("ix_candidate_variants_candidate_id", "candidate_variants", ["candidate_id"], unique=True)
    op.create_index("ix_candidate_variants_assignment_id", "candidate_variants", ["assignment_id"], unique=False)

    op.create_table(
        "candidate_answers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("question_ref", sa.String(length=64), nullable=False),
        sa.Column("selected_original_option", sa.String(length=1), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("last_client_request_id", sa.String(length=64), nullable=False),
        sa.Column("saved_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["assignment_id"], ["centre_exam_assignments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["candidate_id"], ["exam_candidates.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("candidate_id", "question_ref", name="uq_candidate_answer_question"),
        sa.UniqueConstraint("public_id", name="uq_candidate_answers_public_id"),
    )
    op.create_index("ix_candidate_answers_public_id", "candidate_answers", ["public_id"], unique=True)
    op.create_index("ix_candidate_answers_candidate_id", "candidate_answers", ["candidate_id"], unique=False)
    op.create_index("ix_candidate_answers_assignment_id", "candidate_answers", ["assignment_id"], unique=False)
    op.create_index("ix_candidate_answers_question_ref", "candidate_answers", ["question_ref"], unique=False)

    op.create_table(
        "candidate_answer_requests",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column("client_request_id", sa.String(length=64), nullable=False),
        sa.Column("question_ref", sa.String(length=64), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["candidate_id"], ["exam_candidates.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("candidate_id", "client_request_id", name="uq_candidate_answer_request_id"),
    )
    op.create_index(
        "ix_candidate_answer_requests_candidate_id", "candidate_answer_requests", ["candidate_id"], unique=False
    )

    op.create_table(
        "candidate_submissions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("candidate_id", sa.Integer(), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("total_answered", sa.Integer(), nullable=False),
        sa.Column("submission_digest_sha256", sa.String(length=64), nullable=False),
        sa.Column("receipt_code", sa.String(length=32), nullable=False),
        sa.Column("client_request_id", sa.String(length=64), nullable=False),
        sa.Column("submitted_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["assignment_id"], ["centre_exam_assignments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["candidate_id"], ["exam_candidates.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("candidate_id", name="uq_candidate_submissions_candidate_id"),
        sa.UniqueConstraint("public_id", name="uq_candidate_submissions_public_id"),
    )
    op.create_index("ix_candidate_submissions_public_id", "candidate_submissions", ["public_id"], unique=True)
    op.create_index("ix_candidate_submissions_candidate_id", "candidate_submissions", ["candidate_id"], unique=True)
    op.create_index("ix_candidate_submissions_assignment_id", "candidate_submissions", ["assignment_id"], unique=False)

    op.create_table(
        "candidate_attempt_counters",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("scope_type", sa.String(length=32), nullable=False),
        sa.Column("scope_key", sa.String(length=128), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("first_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("backoff_until", sa.DateTime(), nullable=True),
        sa.Column("locked_until", sa.DateTime(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_type", "scope_key", name="uq_candidate_attempt_scope"),
    )
    op.create_index(
        "ix_candidate_attempt_counters_scope_type", "candidate_attempt_counters", ["scope_type"], unique=False
    )
    op.create_index(
        "ix_candidate_attempt_counters_scope_key", "candidate_attempt_counters", ["scope_key"], unique=False
    )

    op.create_table(
        "encrypted_answer_backups",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("centre_id", sa.Integer(), nullable=False),
        sa.Column("trigger_reason", sa.String(length=32), nullable=False),
        sa.Column("candidate_count", sa.Integer(), nullable=False),
        sa.Column("storage_path", sa.String(length=255), nullable=False),
        sa.Column("ciphertext_sha256", sa.String(length=64), nullable=False),
        sa.Column("wrapped_key_ref", sa.String(length=64), nullable=False),
        sa.Column("created_by_label", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["assignment_id"], ["centre_exam_assignments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["centre_id"], ["exam_centres.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id", name="uq_encrypted_answer_backups_public_id"),
    )
    op.create_index(
        "ix_encrypted_answer_backups_public_id", "encrypted_answer_backups", ["public_id"], unique=True
    )
    op.create_index(
        "ix_encrypted_answer_backups_assignment_id", "encrypted_answer_backups", ["assignment_id"], unique=False
    )
    op.create_index(
        "ix_encrypted_answer_backups_centre_id", "encrypted_answer_backups", ["centre_id"], unique=False
    )

    op.create_table(
        "answer_key_packages",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("centre_id", sa.Integer(), nullable=False),
        sa.Column("exam_session_id", sa.Integer(), nullable=False),
        sa.Column("paper_id", sa.Integer(), nullable=False),
        sa.Column("package_id", sa.Integer(), nullable=False),
        sa.Column("package_version", sa.Integer(), nullable=False),
        sa.Column("ephemeral_pub_b64", sa.String(length=128), nullable=False),
        sa.Column("wrapped_dek_b64", sa.Text(), nullable=False),
        sa.Column("wrap_nonce_b64", sa.String(length=64), nullable=False),
        sa.Column("ciphertext_b64", sa.Text(), nullable=False),
        sa.Column("payload_nonce_b64", sa.String(length=64), nullable=False),
        sa.Column("key_sha256", sa.String(length=64), nullable=False),
        sa.Column("recipient_key_ref", sa.String(length=128), nullable=False),
        sa.Column("signature_b64", sa.String(length=256), nullable=False),
        sa.Column("signing_key_id", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "SEALED", "PENDING", "AUTHORIZED", "DECRYPTED", "FAILED", "REVOKED",
                name="answer_key_release_status",
            ),
            nullable=False,
        ),
        sa.Column("required_threshold", sa.Integer(), nullable=False),
        sa.Column("authorized_at", sa.DateTime(), nullable=True),
        sa.Column("decrypted_at", sa.DateTime(), nullable=True),
        sa.Column("score_summary_json", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["assignment_id"], ["centre_exam_assignments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["centre_id"], ["exam_centres.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["exam_session_id"], ["exam_sessions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["package_id"], ["exam_packages.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("assignment_id", name="uq_answer_key_packages_assignment_id"),
        sa.UniqueConstraint("public_id", name="uq_answer_key_packages_public_id"),
    )
    op.create_index("ix_answer_key_packages_public_id", "answer_key_packages", ["public_id"], unique=True)
    op.create_index(
        "ix_answer_key_packages_assignment_id", "answer_key_packages", ["assignment_id"], unique=True
    )
    op.create_index("ix_answer_key_packages_status", "answer_key_packages", ["status"], unique=False)

    op.create_table(
        "answer_key_custodian_approvals",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("answer_key_id", sa.Integer(), nullable=False),
        sa.Column("custodian_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("share_index", sa.Integer(), nullable=False),
        sa.Column("approved_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["answer_key_id"], ["answer_key_packages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["custodian_id"], ["key_custodians.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("answer_key_id", "custodian_id", name="uq_ak_custodian_approval"),
        sa.UniqueConstraint("answer_key_id", "share_index", name="uq_ak_share_index"),
    )
    op.create_index(
        "ix_answer_key_custodian_approvals_answer_key_id",
        "answer_key_custodian_approvals",
        ["answer_key_id"],
        unique=False,
    )

    op.create_table(
        "sync_bundles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("bundle_uuid", sa.String(length=36), nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column("centre_id", sa.Integer(), nullable=False),
        sa.Column("direction", sa.String(length=16), nullable=False),
        sa.Column("bundle_sha256", sa.String(length=64), nullable=False),
        sa.Column("signature_b64", sa.String(length=256), nullable=False),
        sa.Column("signing_key_id", sa.String(length=64), nullable=False),
        sa.Column("record_counts_json", sa.Text(), nullable=False),
        sa.Column("storage_path", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("actor_username", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["assignment_id"], ["centre_exam_assignments.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["centre_id"], ["exam_centres.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("bundle_uuid", "direction", name="uq_sync_bundle_uuid_direction"),
        sa.UniqueConstraint("public_id", name="uq_sync_bundles_public_id"),
    )
    op.create_index("ix_sync_bundles_public_id", "sync_bundles", ["public_id"], unique=True)
    op.create_index("ix_sync_bundles_bundle_uuid", "sync_bundles", ["bundle_uuid"], unique=False)
    op.create_index("ix_sync_bundles_assignment_id", "sync_bundles", ["assignment_id"], unique=False)
    op.create_index("ix_sync_bundles_centre_id", "sync_bundles", ["centre_id"], unique=False)


def downgrade() -> None:
    for tbl, idxs in [
        ("sync_bundles", ["ix_sync_bundles_centre_id", "ix_sync_bundles_assignment_id", "ix_sync_bundles_bundle_uuid", "ix_sync_bundles_public_id"]),
        ("answer_key_custodian_approvals", ["ix_answer_key_custodian_approvals_answer_key_id"]),
        ("answer_key_packages", ["ix_answer_key_packages_status", "ix_answer_key_packages_assignment_id", "ix_answer_key_packages_public_id"]),
        ("encrypted_answer_backups", ["ix_encrypted_answer_backups_centre_id", "ix_encrypted_answer_backups_assignment_id", "ix_encrypted_answer_backups_public_id"]),
        ("candidate_attempt_counters", ["ix_candidate_attempt_counters_scope_key", "ix_candidate_attempt_counters_scope_type"]),
        ("candidate_submissions", ["ix_candidate_submissions_assignment_id", "ix_candidate_submissions_candidate_id", "ix_candidate_submissions_public_id"]),
        ("candidate_answer_requests", ["ix_candidate_answer_requests_candidate_id"]),
        ("candidate_answers", ["ix_candidate_answers_question_ref", "ix_candidate_answers_assignment_id", "ix_candidate_answers_candidate_id", "ix_candidate_answers_public_id"]),
        ("candidate_variants", ["ix_candidate_variants_assignment_id", "ix_candidate_variants_candidate_id", "ix_candidate_variants_public_id"]),
        ("candidate_sessions", ["ix_uq_active_candidate_session", "ix_candidate_sessions_is_active", "ix_candidate_sessions_assignment_id", "ix_candidate_sessions_candidate_id", "ix_candidate_sessions_public_id"]),
        ("exam_candidates", ["ix_exam_candidates_status", "ix_exam_candidates_roll_number", "ix_exam_candidates_centre_id", "ix_exam_candidates_assignment_id", "ix_exam_candidates_public_id"]),
    ]:
        for ix in idxs:
            op.drop_index(ix, table_name=tbl)
        op.drop_table(tbl)
