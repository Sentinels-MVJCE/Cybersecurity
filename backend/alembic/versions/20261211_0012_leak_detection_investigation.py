"""Leak detection engine, question version fingerprints, investigation cases, encrypted evidence, notes, and status workflow."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0012_leak_investigation"
down_revision = "0011_admin_edit_stepup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("admin_edit_tokens") as batch_op:
        batch_op.alter_column(
            "scope_type",
            existing_type=sa.Enum("PAPER", "PAPER_CAP", name="stepup_scope_type"),
            type_=sa.Enum("PAPER", "PAPER_CAP", "INVESTIGATION", name="stepup_scope_type"),
            existing_nullable=False,
        )
        batch_op.add_column(sa.Column("target_ref", sa.String(length=64), nullable=True))
        batch_op.create_index("ix_admin_edit_tokens_target_ref", ["target_ref"], unique=False)

    op.create_table(
        "question_version_fingerprints",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("question_id", sa.Integer(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("normalized_text_sha256", sa.String(length=64), nullable=False),
        sa.Column("normalized_full_sha256", sa.String(length=64), nullable=False),
        sa.Column("edit_history_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["edit_history_id"], ["question_edit_history.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["question_id"], ["questions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
        sa.UniqueConstraint("question_id", "version_number", name="uq_q_version_fp"),
    )
    op.create_index(
        "ix_question_version_fingerprints_public_id",
        "question_version_fingerprints",
        ["public_id"],
        unique=True,
    )
    op.create_index(
        "ix_question_version_fingerprints_question_id",
        "question_version_fingerprints",
        ["question_id"],
        unique=False,
    )
    op.create_index(
        "ix_question_version_fingerprints_normalized_text_sha256",
        "question_version_fingerprints",
        ["normalized_text_sha256"],
        unique=False,
    )
    op.create_index(
        "ix_question_version_fingerprints_normalized_full_sha256",
        "question_version_fingerprints",
        ["normalized_full_sha256"],
        unique=False,
    )

    op.create_table(
        "leak_investigation_cases",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("case_reference", sa.String(length=32), nullable=False),
        sa.Column("leak_report_id", sa.Integer(), nullable=True),
        sa.Column("primary_question_id", sa.Integer(), nullable=True),
        sa.Column("primary_paper_id", sa.Integer(), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "NEW",
                "NEEDS_INVESTIGATION",
                "UNDER_INVESTIGATION",
                "SUSPECTED_SOURCE_IDENTIFIED",
                "INSUFFICIENT_EVIDENCE",
                "FALSE_ALARM",
                "RESOLVED",
                name="investigation_status",
            ),
            nullable=False,
        ),
        sa.Column("suspected_source", sa.String(length=255), nullable=True),
        sa.Column(
            "confidence",
            sa.Enum("LOW", "MEDIUM", "HIGH", name="investigation_confidence"),
            nullable=True,
        ),
        sa.Column("opened_via", sa.String(length=32), nullable=False),
        sa.Column("opened_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["leak_report_id"], ["leak_reports.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["opened_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["primary_paper_id"], ["papers.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["primary_question_id"], ["questions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("case_reference"),
        sa.UniqueConstraint("leak_report_id"),
        sa.UniqueConstraint("public_id"),
    )
    op.create_index("ix_leak_investigation_cases_public_id", "leak_investigation_cases", ["public_id"], unique=True)
    op.create_index("ix_leak_investigation_cases_case_reference", "leak_investigation_cases", ["case_reference"], unique=True)
    op.create_index("ix_leak_investigation_cases_status", "leak_investigation_cases", ["status"], unique=False)
    op.create_index("ix_leak_investigation_cases_opened_via", "leak_investigation_cases", ["opened_via"], unique=False)
    op.create_index("ix_leak_investigation_cases_primary_question_id", "leak_investigation_cases", ["primary_question_id"], unique=False)
    op.create_index("ix_leak_investigation_cases_primary_paper_id", "leak_investigation_cases", ["primary_paper_id"], unique=False)
    op.create_index("ix_leak_investigation_cases_created_at", "leak_investigation_cases", ["created_at"], unique=False)

    op.create_table(
        "leak_investigation_matches",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("case_id", sa.Integer(), nullable=False),
        sa.Column("question_id", sa.Integer(), nullable=False),
        sa.Column("version_fingerprint_id", sa.Integer(), nullable=True),
        sa.Column("match_method", sa.String(length=32), nullable=False),
        sa.Column("similarity_score", sa.Float(), nullable=False),
        sa.Column("threshold_used", sa.Float(), nullable=False),
        sa.Column("candidate_match_count", sa.Integer(), nullable=True),
        sa.Column("candidate_pool_count", sa.Integer(), nullable=True),
        sa.Column("matched_candidate_refs_json", sa.Text(), nullable=True),
        sa.Column("indicator_label", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["leak_investigation_cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["question_id"], ["questions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["version_fingerprint_id"], ["question_version_fingerprints.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
    )
    op.create_index("ix_leak_investigation_matches_public_id", "leak_investigation_matches", ["public_id"], unique=True)
    op.create_index("ix_leak_investigation_matches_case_id", "leak_investigation_matches", ["case_id"], unique=False)
    op.create_index("ix_leak_investigation_matches_question_id", "leak_investigation_matches", ["question_id"], unique=False)
    op.create_index("ix_leak_investigation_matches_match_method", "leak_investigation_matches", ["match_method"], unique=False)

    op.create_table(
        "leak_investigation_evidence",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("case_id", sa.Integer(), nullable=False),
        sa.Column(
            "evidence_type",
            sa.Enum(
                "SUSPECTED_TEXT",
                "SCREENSHOT",
                "DOCUMENT",
                "EXTERNAL_REFERENCE",
                "NOTE",
                name="evidence_type",
            ),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=True),
        sa.Column("storage_rel_path", sa.String(length=255), nullable=True),
        sa.Column("mime_type", sa.String(length=120), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256_hex", sa.String(length=64), nullable=False),
        sa.Column("external_url", sa.String(length=1000), nullable=True),
        sa.Column("uploaded_by", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["leak_investigation_cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["uploaded_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
    )
    op.create_index("ix_leak_investigation_evidence_public_id", "leak_investigation_evidence", ["public_id"], unique=True)
    op.create_index("ix_leak_investigation_evidence_case_id", "leak_investigation_evidence", ["case_id"], unique=False)

    op.create_table(
        "leak_investigation_notes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("case_id", sa.Integer(), nullable=False),
        sa.Column("note_kind", sa.String(length=32), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "confidence",
            sa.Enum("LOW", "MEDIUM", "HIGH", name="investigation_confidence"),
            nullable=True,
        ),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["author_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["case_id"], ["leak_investigation_cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
    )
    op.create_index("ix_leak_investigation_notes_public_id", "leak_investigation_notes", ["public_id"], unique=True)
    op.create_index("ix_leak_investigation_notes_case_id", "leak_investigation_notes", ["case_id"], unique=False)

    op.create_table(
        "leak_investigation_status_history",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("case_id", sa.Integer(), nullable=False),
        sa.Column(
            "from_status",
            sa.Enum(
                "NEW",
                "NEEDS_INVESTIGATION",
                "UNDER_INVESTIGATION",
                "SUSPECTED_SOURCE_IDENTIFIED",
                "INSUFFICIENT_EVIDENCE",
                "FALSE_ALARM",
                "RESOLVED",
                name="investigation_status",
            ),
            nullable=True,
        ),
        sa.Column(
            "to_status",
            sa.Enum(
                "NEW",
                "NEEDS_INVESTIGATION",
                "UNDER_INVESTIGATION",
                "SUSPECTED_SOURCE_IDENTIFIED",
                "INSUFFICIENT_EVIDENCE",
                "FALSE_ALARM",
                "RESOLVED",
                name="investigation_status",
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("changed_by", sa.Integer(), nullable=True),
        sa.Column("changed_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["leak_investigation_cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["changed_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
    )
    op.create_index(
        "ix_leak_investigation_status_history_public_id",
        "leak_investigation_status_history",
        ["public_id"],
        unique=True,
    )
    op.create_index(
        "ix_leak_investigation_status_history_case_id",
        "leak_investigation_status_history",
        ["case_id"],
        unique=False,
    )

    op.create_table(
        "investigation_rate_counters",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("scope_type", sa.String(length=32), nullable=False),
        sa.Column("scope_key", sa.String(length=128), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("window_started_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_type", "scope_key", name="uq_inv_rate_scope"),
    )


def downgrade() -> None:
    op.drop_table("investigation_rate_counters")
    op.drop_table("leak_investigation_status_history")
    op.drop_table("leak_investigation_notes")
    op.drop_table("leak_investigation_evidence")
    op.drop_table("leak_investigation_matches")
    op.drop_table("leak_investigation_cases")
    op.drop_table("question_version_fingerprints")

    with op.batch_alter_table("admin_edit_tokens") as batch_op:
        batch_op.drop_index("ix_admin_edit_tokens_target_ref")
        batch_op.drop_column("target_ref")
        batch_op.alter_column(
            "scope_type",
            existing_type=sa.Enum("PAPER", "PAPER_CAP", "INVESTIGATION", name="stepup_scope_type"),
            type_=sa.Enum("PAPER", "PAPER_CAP", name="stepup_scope_type"),
            existing_nullable=False,
        )
