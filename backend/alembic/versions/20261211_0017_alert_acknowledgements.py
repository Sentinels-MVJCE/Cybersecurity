"""Add alert_acknowledgements table and BULK_FALSE_ALARM stepup scope."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0017_alert_acknowledgements"
down_revision = "0016_setter_limit_violations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("admin_edit_tokens") as batch_op:
        batch_op.alter_column(
            "scope_type",
            existing_type=sa.Enum(
                "PAPER", "PAPER_CAP", "INVESTIGATION", name="stepup_scope_type"
            ),
            type_=sa.Enum(
                "PAPER",
                "PAPER_CAP",
                "INVESTIGATION",
                "BULK_FALSE_ALARM",
                name="stepup_scope_type",
            ),
            existing_nullable=False,
        )

    op.create_table(
        "alert_acknowledgements",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("public_id", sa.String(length=36), nullable=False, unique=True),
        sa.Column(
            "audit_log_id",
            sa.Integer(),
            sa.ForeignKey("audit_logs.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("audit_event_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "acknowledged_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("acknowledged_by_username", sa.String(length=64), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(), nullable=False),
    )
    op.create_index(
        "ix_alert_acknowledgements_public_id",
        "alert_acknowledgements",
        ["public_id"],
        unique=True,
    )
    op.create_index(
        "ix_alert_acknowledgements_audit_event_hash",
        "alert_acknowledgements",
        ["audit_event_hash"],
    )
    op.create_index(
        "ix_alert_acknowledgements_acknowledged_at",
        "alert_acknowledgements",
        ["acknowledged_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_alert_acknowledgements_acknowledged_at", table_name="alert_acknowledgements")
    op.drop_index("ix_alert_acknowledgements_audit_event_hash", table_name="alert_acknowledgements")
    op.drop_index("ix_alert_acknowledgements_public_id", table_name="alert_acknowledgements")
    op.drop_table("alert_acknowledgements")

    op.execute(sa.text("DELETE FROM admin_edit_tokens WHERE scope_type = 'BULK_FALSE_ALARM'"))
    with op.batch_alter_table("admin_edit_tokens") as batch_op:
        batch_op.alter_column(
            "scope_type",
            existing_type=sa.Enum(
                "PAPER",
                "PAPER_CAP",
                "INVESTIGATION",
                "BULK_FALSE_ALARM",
                name="stepup_scope_type",
            ),
            type_=sa.Enum(
                "PAPER", "PAPER_CAP", "INVESTIGATION", name="stepup_scope_type"
            ),
            existing_nullable=False,
        )
