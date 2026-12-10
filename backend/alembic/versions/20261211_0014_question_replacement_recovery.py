"""Task 7: Exam recovery cases, append-only recovery history, setter replacement requests, and paper versioning."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0014_q_replacement_recovery"
down_revision = "0013_compromised_q_blocking"
branch_labels = None
depends_on = None

SQLITE_NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def upgrade() -> None:
    op.create_table(
        "exam_recovery_cases",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("public_id", sa.String(length=36), nullable=False, unique=True),
        sa.Column("case_reference", sa.String(length=32), nullable=False, unique=True),
        sa.Column(
            "investigation_id",
            sa.Integer(),
            sa.ForeignKey("leak_investigation_cases.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "compromised_question_id",
            sa.Integer(),
            sa.ForeignKey("questions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("compromised_question_version", sa.Integer(), nullable=True),
        sa.Column(
            "affected_paper_id",
            sa.Integer(),
            sa.ForeignKey("papers.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("affected_paper_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "regenerated_paper_id",
            sa.Integer(),
            sa.ForeignKey("papers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "approved_replacement_question_id",
            sa.Integer(),
            sa.ForeignKey("questions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "assigned_admin_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "recovery_status",
            sa.String(length=48),
            nullable=False,
            server_default="RECOVERY_REQUIRED",
        ),
        sa.Column(
            "active_exam_policy",
            sa.String(length=40),
            nullable=False,
            server_default="MANUAL_ADMIN_DECISION",
        ),
        sa.Column("policy_reason", sa.Text(), nullable=True),
        sa.Column("validation_report_json", sa.Text(), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("affected_assignments_snapshot_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("package_statuses_snapshot_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column("latest_release_public_id", sa.String(length=36), nullable=True),
        sa.Column("recovery_requested_at", sa.DateTime(), nullable=False),
        sa.Column("regenerated_at", sa.DateTime(), nullable=True),
        sa.Column("packaged_at", sa.DateTime(), nullable=True),
        sa.Column("released_at", sa.DateTime(), nullable=True),
        sa.Column("recovered_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint(
            "investigation_id",
            "compromised_question_id",
            "affected_paper_id",
            name="uq_recovery_case_inv_q_paper",
        ),
    )
    op.create_index("ix_exam_recovery_cases_public_id", "exam_recovery_cases", ["public_id"], unique=True)
    op.create_index("ix_exam_recovery_cases_ref", "exam_recovery_cases", ["case_reference"], unique=True)
    op.create_index("ix_exam_recovery_cases_inv_id", "exam_recovery_cases", ["investigation_id"], unique=False)
    op.create_index("ix_exam_recovery_cases_comp_q_id", "exam_recovery_cases", ["compromised_question_id"], unique=False)
    op.create_index("ix_exam_recovery_cases_aff_p_id", "exam_recovery_cases", ["affected_paper_id"], unique=False)
    op.create_index("ix_exam_recovery_cases_status", "exam_recovery_cases", ["recovery_status"], unique=False)
    op.create_index("ix_exam_recovery_cases_created_at", "exam_recovery_cases", ["created_at"], unique=False)

    op.create_table(
        "exam_recovery_history",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("public_id", sa.String(length=36), nullable=False, unique=True),
        sa.Column(
            "recovery_case_id",
            sa.Integer(),
            sa.ForeignKey("exam_recovery_cases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("from_status", sa.String(length=48), nullable=True),
        sa.Column("to_status", sa.String(length=48), nullable=False),
        sa.Column(
            "actor_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("actor_username", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("details_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_exam_recovery_history_pub_id", "exam_recovery_history", ["public_id"], unique=True)
    op.create_index("ix_exam_recovery_history_case_id", "exam_recovery_history", ["recovery_case_id"], unique=False)
    op.create_index("ix_exam_recovery_history_created", "exam_recovery_history", ["created_at"], unique=False)

    op.create_table(
        "setter_replacement_requests",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("public_id", sa.String(length=36), nullable=False, unique=True),
        sa.Column(
            "recovery_case_id",
            sa.Integer(),
            sa.ForeignKey("exam_recovery_cases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "target_setter_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "compromised_question_id",
            sa.Integer(),
            sa.ForeignKey("questions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "requested_by_admin_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="OPEN"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("fulfilled_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_setter_rep_req_pub_id", "setter_replacement_requests", ["public_id"], unique=True)
    op.create_index("ix_setter_rep_req_case_id", "setter_replacement_requests", ["recovery_case_id"], unique=False)
    op.create_index("ix_setter_rep_req_setter_id", "setter_replacement_requests", ["target_setter_id"], unique=False)
    op.create_index("ix_setter_rep_req_status", "setter_replacement_requests", ["status"], unique=False)

    with op.batch_alter_table("papers", naming_convention=SQLITE_NAMING_CONVENTION) as batch_op:
        batch_op.add_column(
            sa.Column("version_number", sa.Integer(), nullable=False, server_default="1")
        )
        batch_op.add_column(sa.Column("supersedes_paper_id", sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column("recovery_status", sa.String(length=32), nullable=False, server_default="NONE")
        )
        batch_op.create_foreign_key(
            "fk_papers_supersedes_paper_id",
            "papers",
            ["supersedes_paper_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_papers_supersedes_paper_id", ["supersedes_paper_id"], unique=False)
        batch_op.create_index("ix_papers_recovery_status", ["recovery_status"], unique=False)

    with op.batch_alter_table("questions", naming_convention=SQLITE_NAMING_CONVENTION) as batch_op:
        batch_op.add_column(sa.Column("recovery_case_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key(
            "fk_questions_recovery_case_id",
            "exam_recovery_cases",
            ["recovery_case_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_index("ix_questions_recovery_case_id", ["recovery_case_id"], unique=False)


def downgrade() -> None:
    with op.batch_alter_table("questions", naming_convention=SQLITE_NAMING_CONVENTION) as batch_op:
        batch_op.drop_index("ix_questions_recovery_case_id")
        batch_op.drop_constraint("fk_questions_recovery_case_id", type_="foreignkey")
        batch_op.drop_column("recovery_case_id")

    with op.batch_alter_table("papers", naming_convention=SQLITE_NAMING_CONVENTION) as batch_op:
        batch_op.drop_index("ix_papers_recovery_status")
        batch_op.drop_index("ix_papers_supersedes_paper_id")
        batch_op.drop_constraint("fk_papers_supersedes_paper_id", type_="foreignkey")
        batch_op.drop_column("recovery_status")
        batch_op.drop_column("supersedes_paper_id")
        batch_op.drop_column("version_number")

    op.drop_table("setter_replacement_requests")
    op.drop_table("exam_recovery_history")
    op.drop_table("exam_recovery_cases")
