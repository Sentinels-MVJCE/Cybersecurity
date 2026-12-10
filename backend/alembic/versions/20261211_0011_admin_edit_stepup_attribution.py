"""Admin paper-edit step-up TOTP, session/token tables, question attribution, edit history, and system limits."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0011_admin_edit_stepup"
down_revision = "0010_leak_response_lock"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("questions") as batch_op:
        batch_op.add_column(sa.Column("author_user_id", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("acting_session_id", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("source_ip", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("device_fingerprint", sa.String(length=255), nullable=True))
        batch_op.add_column(
            sa.Column(
                "created_via",
                sa.Enum("SETTER", "ADMIN_STEPUP", name="question_created_via"),
                nullable=False,
                server_default="SETTER",
            )
        )
        batch_op.create_index("ix_questions_author_user_id", ["author_user_id"], unique=False)
        batch_op.create_index("ix_questions_acting_session_id", ["acting_session_id"], unique=False)
        batch_op.create_index("ix_questions_created_via", ["created_via"], unique=False)
        batch_op.create_foreign_key(
            "fk_questions_author_user_id",
            "users",
            ["author_user_id"],
            ["id"],
            ondelete="SET NULL",
        )

    # Backfill author_user_id for pre-existing questions from setter_id
    op.execute("UPDATE questions SET author_user_id = setter_id WHERE author_user_id IS NULL")

    op.create_table(
        "user_sessions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.Enum("SETTER", "ADMIN", name="user_role"), nullable=False),
        sa.Column("source_ip", sa.String(length=64), nullable=False),
        sa.Column("device_fingerprint", sa.String(length=255), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoke_reason", sa.String(length=255), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
    )
    op.create_index("ix_user_sessions_public_id", "user_sessions", ["public_id"], unique=True)
    op.create_index("ix_user_sessions_user_id", "user_sessions", ["user_id"], unique=False)
    op.create_index("ix_user_sessions_role", "user_sessions", ["role"], unique=False)
    op.create_index("ix_user_sessions_is_active", "user_sessions", ["is_active"], unique=False)

    op.create_table(
        "admin_totp_credentials",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("is_enabled", sa.Boolean(), nullable=False),
        sa.Column("encrypted_secret_json", sa.Text(), nullable=False),
        sa.Column("last_used_step", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
    )

    op.create_table(
        "admin_recovery_codes",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("code_hash", sa.String(length=255), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_admin_recovery_codes_user_id", "admin_recovery_codes", ["user_id"], unique=False)

    op.create_table(
        "admin_edit_tokens",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("session_id", sa.String(length=64), nullable=False),
        sa.Column(
            "scope_type",
            sa.Enum("PAPER", "PAPER_CAP", name="stepup_scope_type"),
            nullable=False,
        ),
        sa.Column("paper_id", sa.Integer(), nullable=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("source_ip", sa.String(length=64), nullable=False),
        sa.Column("device_fingerprint", sa.String(length=255), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoke_reason", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_admin_edit_tokens_public_id", "admin_edit_tokens", ["public_id"], unique=True)
    op.create_index("ix_admin_edit_tokens_user_id", "admin_edit_tokens", ["user_id"], unique=False)
    op.create_index("ix_admin_edit_tokens_session_id", "admin_edit_tokens", ["session_id"], unique=False)
    op.create_index("ix_admin_edit_tokens_paper_id", "admin_edit_tokens", ["paper_id"], unique=False)
    op.create_index("ix_admin_edit_tokens_token_hash", "admin_edit_tokens", ["token_hash"], unique=True)
    op.create_index("ix_admin_edit_tokens_expires_at", "admin_edit_tokens", ["expires_at"], unique=False)

    op.create_table(
        "stepup_attempt_counters",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("scope_type", sa.String(length=32), nullable=False),
        sa.Column("scope_key", sa.String(length=128), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("first_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("locked_until", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_type", "scope_key", name="uq_stepup_attempt_scope"),
    )

    op.create_table(
        "question_edit_history",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("question_id", sa.Integer(), nullable=False),
        sa.Column("paper_id", sa.Integer(), nullable=True),
        sa.Column(
            "action",
            sa.Enum("INSERT", "EDIT", "DELETE", name="question_edit_action"),
            nullable=False,
        ),
        sa.Column("author_user_id", sa.Integer(), nullable=False),
        sa.Column("acting_session_id", sa.String(length=64), nullable=True),
        sa.Column("source_ip", sa.String(length=64), nullable=True),
        sa.Column("device_fingerprint", sa.String(length=255), nullable=True),
        sa.Column(
            "created_via",
            sa.Enum("SETTER", "ADMIN_STEPUP", name="question_created_via"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["author_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["question_id"], ["questions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
    )
    op.create_index("ix_question_edit_history_public_id", "question_edit_history", ["public_id"], unique=True)
    op.create_index("ix_question_edit_history_question_id", "question_edit_history", ["question_id"], unique=False)
    op.create_index("ix_question_edit_history_paper_id", "question_edit_history", ["paper_id"], unique=False)
    op.create_index("ix_question_edit_history_author_user_id", "question_edit_history", ["author_user_id"], unique=False)
    op.create_index("ix_question_edit_history_acting_session_id", "question_edit_history", ["acting_session_id"], unique=False)
    op.create_index("ix_question_edit_history_created_at", "question_edit_history", ["created_at"], unique=False)

    op.create_table(
        "system_security_settings",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", sa.String(length=255), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    op.drop_table("system_security_settings")
    op.drop_table("question_edit_history")
    op.drop_table("stepup_attempt_counters")
    op.drop_table("admin_edit_tokens")
    op.drop_table("admin_recovery_codes")
    op.drop_table("admin_totp_credentials")
    op.drop_table("user_sessions")

    with op.batch_alter_table("questions") as batch_op:
        batch_op.drop_constraint("fk_questions_author_user_id", type_="foreignkey")
        batch_op.drop_index("ix_questions_created_via")
        batch_op.drop_index("ix_questions_acting_session_id")
        batch_op.drop_index("ix_questions_author_user_id")
        batch_op.drop_column("created_via")
        batch_op.drop_column("device_fingerprint")
        batch_op.drop_column("source_ip")
        batch_op.drop_column("acting_session_id")
        batch_op.drop_column("author_user_id")
