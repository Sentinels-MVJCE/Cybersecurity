"""Leak-Response Lock: Question LEAKED/LOCKED statuses, replaces_question_id, session/paper lock state, and leak_reports."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0010_leak_response_lock"
down_revision = "0009_phase4_lan_device_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("questions") as batch_op:
        batch_op.alter_column(
            "status",
            existing_type=sa.Enum("PENDING", "APPROVED", "REJECTED", name="question_status"),
            type_=sa.Enum(
                "PENDING", "APPROVED", "REJECTED", "LOCKED", "LEAKED",
                name="question_status",
            ),
            existing_nullable=False,
        )
        batch_op.add_column(sa.Column("replaces_question_id", sa.Integer(), nullable=True))
        batch_op.create_index("ix_questions_replaces_question_id", ["replaces_question_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_questions_replaces_question_id",
            "questions",
            ["replaces_question_id"],
            ["id"],
            ondelete="SET NULL",
        )

    with op.batch_alter_table("papers") as batch_op:
        batch_op.add_column(
            sa.Column("leak_status", sa.String(length=32), nullable=False, server_default="NONE")
        )
        batch_op.add_column(sa.Column("leak_locked_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("leak_lock_reason", sa.Text(), nullable=True))

    with op.batch_alter_table("exam_sessions") as batch_op:
        batch_op.add_column(
            sa.Column(
                "status",
                sa.Enum("ACTIVE", "LEAK_LOCKED", "COMPLETED", name="exam_session_status"),
                nullable=False,
                server_default="ACTIVE",
            )
        )
        batch_op.add_column(sa.Column("leak_locked_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("leak_lock_reason", sa.Text(), nullable=True))
        batch_op.create_index("ix_exam_sessions_status", ["status"], unique=False)

    op.create_table(
        "leak_reports",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("reporter_key", sa.String(length=80), nullable=False),
        sa.Column("reporter_user_id", sa.Integer(), nullable=True),
        sa.Column("reporter_candidate_id", sa.Integer(), nullable=True),
        sa.Column("reporter_username", sa.String(length=64), nullable=False),
        sa.Column(
            "source",
            sa.Enum("SHARE_CLICK", "ADMIN_MANUAL", "CANDIDATE_CLICK", name="leak_report_source"),
            nullable=False,
        ),
        sa.Column("question_id", sa.Integer(), nullable=False),
        sa.Column("paper_id", sa.Integer(), nullable=True),
        sa.Column("paper_ref_key", sa.String(length=64), nullable=False),
        sa.Column("session_id", sa.Integer(), nullable=True),
        sa.Column("client_request_id", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("investigation_flag", sa.String(length=32), nullable=False, server_default="STANDARD"),
        sa.Column(
            "status",
            sa.Enum(
                "ACTIVE_LOCK", "RESOLVED_REPLACED", "RESOLVED_FALSE_ALARM",
                name="leak_report_status",
            ),
            nullable=False,
            server_default="ACTIVE_LOCK",
        ),
        sa.Column("replacement_question_id", sa.Integer(), nullable=True),
        sa.Column("resolved_by", sa.Integer(), nullable=True),
        sa.Column("resolution_reason", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["reporter_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reporter_candidate_id"], ["exam_candidates.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["question_id"], ["questions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["session_id"], ["exam_sessions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["replacement_question_id"], ["questions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["resolved_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
        sa.UniqueConstraint(
            "reporter_key",
            "question_id",
            "paper_ref_key",
            "client_request_id",
            name="uq_leak_report_idempotency",
        ),
    )
    op.create_index("ix_leak_reports_public_id", "leak_reports", ["public_id"], unique=True)
    op.create_index("ix_leak_reports_reporter_key", "leak_reports", ["reporter_key"], unique=False)
    op.create_index("ix_leak_reports_source", "leak_reports", ["source"], unique=False)
    op.create_index("ix_leak_reports_question_id", "leak_reports", ["question_id"], unique=False)
    op.create_index("ix_leak_reports_paper_id", "leak_reports", ["paper_id"], unique=False)
    op.create_index("ix_leak_reports_status", "leak_reports", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_leak_reports_status", table_name="leak_reports")
    op.drop_index("ix_leak_reports_paper_id", table_name="leak_reports")
    op.drop_index("ix_leak_reports_question_id", table_name="leak_reports")
    op.drop_index("ix_leak_reports_source", table_name="leak_reports")
    op.drop_index("ix_leak_reports_reporter_key", table_name="leak_reports")
    op.drop_index("ix_leak_reports_public_id", table_name="leak_reports")
    op.drop_table("leak_reports")

    with op.batch_alter_table("exam_sessions") as batch_op:
        batch_op.drop_index("ix_exam_sessions_status")
        batch_op.drop_column("leak_lock_reason")
        batch_op.drop_column("leak_locked_at")
        batch_op.drop_column("status")

    with op.batch_alter_table("papers") as batch_op:
        batch_op.drop_column("leak_lock_reason")
        batch_op.drop_column("leak_locked_at")
        batch_op.drop_column("leak_status")

    with op.batch_alter_table("questions") as batch_op:
        batch_op.drop_constraint("fk_questions_replaces_question_id", type_="foreignkey")
        batch_op.drop_index("ix_questions_replaces_question_id")
        batch_op.drop_column("replaces_question_id")
        batch_op.alter_column(
            "status",
            existing_type=sa.Enum(
                "PENDING", "APPROVED", "REJECTED", "LOCKED", "LEAKED",
                name="question_status",
            ),
            type_=sa.Enum("PENDING", "APPROVED", "REJECTED", name="question_status"),
            existing_nullable=False,
        )
