"""Task 6: Compromised question security states, quarantine, affected papers, and append-only history."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0013_compromised_q_blocking"
down_revision = "0012_leak_investigation"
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
    with op.batch_alter_table("questions", naming_convention=SQLITE_NAMING_CONVENTION) as batch_op:
        batch_op.add_column(
            sa.Column(
                "security_status",
                sa.String(length=32),
                nullable=False,
                server_default="ACTIVE",
            )
        )
        batch_op.add_column(sa.Column("quarantined_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("quarantined_by", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("quarantine_reason", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("permanently_blocked_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("permanently_blocked_by", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("permanently_blocked_reason", sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "duplicate_flag_status",
                sa.String(length=32),
                nullable=False,
                server_default="NONE",
            )
        )
        batch_op.add_column(sa.Column("duplicate_flag_details_json", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("duplicate_flag_cleared_by", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("duplicate_flag_cleared_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("duplicate_flag_clear_reason", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("replacement_approval_reason", sa.Text(), nullable=True))
        batch_op.create_foreign_key(
            "fk_questions_quarantined_by",
            "users",
            ["quarantined_by"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_questions_permanently_blocked_by",
            "users",
            ["permanently_blocked_by"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_questions_duplicate_flag_cleared_by",
            "users",
            ["duplicate_flag_cleared_by"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_check_constraint(
            "ck_questions_security_status",
            "security_status IN ('ACTIVE','SUSPECTED','QUARANTINED','PERMANENTLY_BLOCKED','REPLACED')",
        )
        batch_op.create_index("ix_questions_security_status", ["security_status"], unique=False)
        batch_op.create_index(
            "ix_questions_duplicate_flag_status", ["duplicate_flag_status"], unique=False
        )

    # Map existing leak-lock LEAKED questions cleanly to SUSPECTED without altering other locked rows
    op.execute(
        "UPDATE questions SET security_status = 'SUSPECTED' "
        "WHERE status = 'LEAKED' AND security_status = 'ACTIVE'"
    )

    op.create_table(
        "compromised_question_history",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("public_id", sa.String(length=36), nullable=False, unique=True),
        sa.Column(
            "question_id",
            sa.Integer(),
            sa.ForeignKey("questions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("previous_status", sa.String(length=32), nullable=False),
        sa.Column("new_status", sa.String(length=32), nullable=False),
        sa.Column(
            "actor_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("actor_username", sa.String(length=64), nullable=False),
        sa.Column(
            "investigation_id",
            sa.Integer(),
            sa.ForeignKey("leak_investigation_cases.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "paper_id",
            sa.Integer(),
            sa.ForeignKey("papers.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_compromised_question_history_public_id",
        "compromised_question_history",
        ["public_id"],
        unique=True,
    )
    op.create_index(
        "ix_compromised_question_history_question_id",
        "compromised_question_history",
        ["question_id"],
        unique=False,
    )
    op.create_index(
        "ix_compromised_question_history_new_status",
        "compromised_question_history",
        ["new_status"],
        unique=False,
    )
    op.create_index(
        "ix_compromised_question_history_created_at",
        "compromised_question_history",
        ["created_at"],
        unique=False,
    )

    op.create_table(
        "compromised_question_affected_papers",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("public_id", sa.String(length=36), nullable=False, unique=True),
        sa.Column(
            "question_id",
            sa.Integer(),
            sa.ForeignKey("questions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "investigation_id",
            sa.Integer(),
            sa.ForeignKey("leak_investigation_cases.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "paper_id",
            sa.Integer(),
            sa.ForeignKey("papers.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("question_version_number", sa.Integer(), nullable=True),
        sa.Column("paper_state_snapshot", sa.String(length=40), nullable=False),
        sa.Column("package_revoked_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "identified_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("identified_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("question_id", "paper_id", name="uq_compromised_q_affected_paper"),
    )
    op.create_index(
        "ix_compromised_q_affected_papers_public_id",
        "compromised_question_affected_papers",
        ["public_id"],
        unique=True,
    )
    op.create_index(
        "ix_compromised_q_affected_papers_question_id",
        "compromised_question_affected_papers",
        ["question_id"],
        unique=False,
    )
    op.create_index(
        "ix_compromised_q_affected_papers_paper_id",
        "compromised_question_affected_papers",
        ["paper_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("compromised_question_affected_papers")
    op.drop_table("compromised_question_history")
    with op.batch_alter_table("questions", naming_convention=SQLITE_NAMING_CONVENTION) as batch_op:
        batch_op.drop_index("ix_questions_duplicate_flag_status")
        batch_op.drop_index("ix_questions_security_status")
        batch_op.drop_constraint("ck_questions_security_status", type_="check")
        batch_op.drop_constraint("fk_questions_duplicate_flag_cleared_by", type_="foreignkey")
        batch_op.drop_constraint("fk_questions_permanently_blocked_by", type_="foreignkey")
        batch_op.drop_constraint("fk_questions_quarantined_by", type_="foreignkey")
        batch_op.drop_column("replacement_approval_reason")
        batch_op.drop_column("duplicate_flag_clear_reason")
        batch_op.drop_column("duplicate_flag_cleared_at")
        batch_op.drop_column("duplicate_flag_cleared_by")
        batch_op.drop_column("duplicate_flag_details_json")
        batch_op.drop_column("duplicate_flag_status")
        batch_op.drop_column("permanently_blocked_reason")
        batch_op.drop_column("permanently_blocked_by")
        batch_op.drop_column("permanently_blocked_at")
        batch_op.drop_column("quarantine_reason")
        batch_op.drop_column("quarantined_by")
        batch_op.drop_column("quarantined_at")
        batch_op.drop_column("security_status")
