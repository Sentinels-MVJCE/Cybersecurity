"""Add setter_limit_violations table and non-blocking QP LEAKED (SUSPECTED) badge columns on papers."""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0016_setter_limit_violations"
down_revision = "0015_setter_scoped_leak_lock"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "papers",
        sa.Column(
            "has_setter_limit_violation",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "papers",
        sa.Column("setter_limit_violation_badge", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "ix_papers_has_setter_limit_violation",
        "papers",
        ["has_setter_limit_violation"],
    )

    op.create_table(
        "setter_limit_violations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("public_id", sa.String(length=36), nullable=False, unique=True),
        sa.Column(
            "paper_id",
            sa.Integer(),
            sa.ForeignKey("papers.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("paper_public_id", sa.String(length=36), nullable=False),
        sa.Column("paper_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "setter_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("setter_username", sa.String(length=64), nullable=False),
        sa.Column("violation_type", sa.String(length=40), nullable=False),
        sa.Column("question_count", sa.Integer(), nullable=False),
        sa.Column("limit_value", sa.Integer(), nullable=False),
        sa.Column(
            "question_public_ids_json",
            sa.Text(),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("detection_point", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=24), nullable=False, server_default="HIGH"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="OPEN"),
        sa.Column(
            "investigation_case_id",
            sa.Integer(),
            sa.ForeignKey("leak_investigation_cases.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("investigation_case_public_id", sa.String(length=36), nullable=True),
        sa.Column("investigation_case_reference", sa.String(length=32), nullable=True),
        sa.Column("details_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column(
            "resolved_by",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("resolved_by_username", sa.String(length=64), nullable=True),
        sa.Column("resolution_reason", sa.Text(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("detected_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "status IN ('OPEN','ACKNOWLEDGED','FALSE_ALARM','CLEARED')",
            name="ck_setter_limit_violations_status",
        ),
    )
    op.create_index("ix_setter_limit_violations_public_id", "setter_limit_violations", ["public_id"], unique=True)
    op.create_index("ix_setter_limit_violations_paper_id", "setter_limit_violations", ["paper_id"])
    op.create_index("ix_setter_limit_violations_paper_public_id", "setter_limit_violations", ["paper_public_id"])
    op.create_index("ix_setter_limit_violations_setter_id", "setter_limit_violations", ["setter_id"])
    op.create_index("ix_setter_limit_violations_setter_username", "setter_limit_violations", ["setter_username"])
    op.create_index("ix_setter_limit_violations_violation_type", "setter_limit_violations", ["violation_type"])
    op.create_index("ix_setter_limit_violations_status", "setter_limit_violations", ["status"])
    op.create_index("ix_setter_limit_violations_detected_at", "setter_limit_violations", ["detected_at"])
    op.create_index(
        "uq_open_violation_per_paper_setter_ver_type",
        "setter_limit_violations",
        ["paper_id", "setter_username", "paper_version", "violation_type"],
        unique=True,
        sqlite_where=sa.text("status = 'OPEN'"),
    )


def downgrade() -> None:
    op.drop_index("uq_open_violation_per_paper_setter_ver_type", table_name="setter_limit_violations")
    op.drop_index("ix_setter_limit_violations_detected_at", table_name="setter_limit_violations")
    op.drop_index("ix_setter_limit_violations_status", table_name="setter_limit_violations")
    op.drop_index("ix_setter_limit_violations_violation_type", table_name="setter_limit_violations")
    op.drop_index("ix_setter_limit_violations_setter_username", table_name="setter_limit_violations")
    op.drop_index("ix_setter_limit_violations_setter_id", table_name="setter_limit_violations")
    op.drop_index("ix_setter_limit_violations_paper_public_id", table_name="setter_limit_violations")
    op.drop_index("ix_setter_limit_violations_paper_id", table_name="setter_limit_violations")
    op.drop_index("ix_setter_limit_violations_public_id", table_name="setter_limit_violations")
    op.drop_table("setter_limit_violations")

    op.drop_index("ix_papers_has_setter_limit_violation", table_name="papers")
    op.drop_column("papers", "setter_limit_violation_badge")
    op.drop_column("papers", "has_setter_limit_violation")
