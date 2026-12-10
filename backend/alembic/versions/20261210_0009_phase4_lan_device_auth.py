"""Phase 4 Stage 4-2: Centre-bound LAN device enrolment and candidate session device binding."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0009_phase4_lan_device_auth"
down_revision = "0008_phase4_central_sync"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "centre_devices",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("centre_id", sa.Integer(), nullable=False),
        sa.Column("device_label", sa.String(length=120), nullable=False),
        sa.Column("token_prefix", sa.String(length=16), nullable=False),
        sa.Column("token_hmac", sa.String(length=64), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("1")),
        sa.Column("registered_by", sa.Integer(), nullable=False),
        sa.Column("revoked_by", sa.Integer(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoke_reason", sa.String(length=500), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["centre_id"], ["exam_centres.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["registered_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
        sa.UniqueConstraint("token_hmac"),
    )
    op.create_index("ix_centre_devices_public_id", "centre_devices", ["public_id"], unique=True)
    op.create_index("ix_centre_devices_centre_id", "centre_devices", ["centre_id"], unique=False)
    op.create_index("ix_centre_devices_is_active", "centre_devices", ["is_active"], unique=False)

    with op.batch_alter_table("candidate_sessions") as batch_op:
        batch_op.add_column(sa.Column("device_id", sa.Integer(), nullable=True))
        batch_op.create_index("ix_candidate_sessions_device_id", ["device_id"], unique=False)
        batch_op.create_foreign_key(
            "fk_candidate_sessions_device_id",
            "centre_devices",
            ["device_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("candidate_sessions") as batch_op:
        batch_op.drop_constraint("fk_candidate_sessions_device_id", type_="foreignkey")
        batch_op.drop_index("ix_candidate_sessions_device_id")
        batch_op.drop_column("device_id")

    op.drop_index("ix_centre_devices_is_active", table_name="centre_devices")
    op.drop_index("ix_centre_devices_centre_id", table_name="centre_devices")
    op.drop_index("ix_centre_devices_public_id", table_name="centre_devices")
    op.drop_table("centre_devices")
