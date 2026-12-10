"""Phase 3A-1: Expand ExamCentre and add ExamSession, CentreExamAssignment, and AssignmentStatusHistory.

Revision ID: 0004_phase3a1_centres_assignments
Revises: 0003_phase2_batch_engine
Create Date: 2026-12-10
"""

from __future__ import annotations

import uuid
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0004_phase3a1_centres_assignments"
down_revision: Union[str, Sequence[str], None] = "0003_phase2_batch_engine"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()

    # 1. Expand exam_centres safely while preserving existing rows and paper_distributions FKs
    with op.batch_alter_table("exam_centres", schema=None) as batch_op:
        batch_op.add_column(sa.Column("public_id", sa.String(length=36), nullable=True))
        batch_op.add_column(sa.Column("centre_code", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("address", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("city", sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column("state", sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column("country", sa.String(length=100), nullable=True))
        batch_op.add_column(sa.Column("postal_code", sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column("contact_person", sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column("contact_email", sa.String(length=254), nullable=True))
        batch_op.add_column(sa.Column("contact_phone", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("updated_at", sa.DateTime(), nullable=True))
        batch_op.add_column(sa.Column("created_by", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("updated_by", sa.Integer(), nullable=True))

    existing_centres = bind.execute(
        sa.text("SELECT id, code, location, created_at FROM exam_centres")
    ).fetchall()
    for row in existing_centres:
        centre_code = str(row.code).strip().upper()
        loc = str(row.location or "Pending").strip()
        city_val = (loc[:100] if loc else "Pending")
        bind.execute(
            sa.text(
                "UPDATE exam_centres SET "
                "public_id = :pid, "
                "centre_code = :ccode, "
                "address = :addr, "
                "city = :city, "
                "state = :state, "
                "country = :country, "
                "postal_code = :postal, "
                "contact_person = :cperson, "
                "contact_email = :cemail, "
                "contact_phone = :cphone, "
                "updated_at = :uat "
                "WHERE id = :cid"
            ),
            {
                "pid": str(uuid.uuid4()),
                "ccode": centre_code,
                "addr": (loc[:255] if loc else "Pending Street Address"),
                "city": city_val,
                "state": "Unassigned",
                "country": "Unassigned",
                "postal": "000000",
                "cperson": "Centre Coordinator",
                "cemail": f"{centre_code.lower()}@exam-centre.local",
                "cphone": "+910000000000",
                "uat": row.created_at,
                "cid": row.id,
            },
        )

    with op.batch_alter_table("exam_centres", schema=None) as batch_op:
        batch_op.drop_index("ix_exam_centres_code")
        batch_op.drop_column("code")
        batch_op.drop_column("location")
        batch_op.alter_column("public_id", existing_type=sa.String(length=36), nullable=False)
        batch_op.alter_column("centre_code", existing_type=sa.String(length=32), nullable=False)
        batch_op.alter_column("address", existing_type=sa.String(length=255), nullable=False)
        batch_op.alter_column("city", existing_type=sa.String(length=100), nullable=False)
        batch_op.alter_column("state", existing_type=sa.String(length=100), nullable=False)
        batch_op.alter_column("country", existing_type=sa.String(length=100), nullable=False)
        batch_op.alter_column("postal_code", existing_type=sa.String(length=20), nullable=False)
        batch_op.alter_column("contact_person", existing_type=sa.String(length=120), nullable=False)
        batch_op.alter_column("contact_email", existing_type=sa.String(length=254), nullable=False)
        batch_op.alter_column("contact_phone", existing_type=sa.String(length=32), nullable=False)
        batch_op.alter_column("updated_at", existing_type=sa.DateTime(), nullable=False)
        batch_op.create_unique_constraint("uq_exam_centres_public_id", ["public_id"])
        batch_op.create_unique_constraint("uq_exam_centres_centre_code", ["centre_code"])
        batch_op.create_index("ix_exam_centres_public_id", ["public_id"], unique=True)
        batch_op.create_index("ix_exam_centres_centre_code", ["centre_code"], unique=True)
        batch_op.create_index("ix_exam_centres_city", ["city"], unique=False)
        batch_op.create_index("ix_exam_centres_state", ["state"], unique=False)
        batch_op.create_index("ix_exam_centres_country", ["country"], unique=False)
        batch_op.create_index("ix_exam_centres_is_active", ["is_active"], unique=False)
        batch_op.create_foreign_key(
            "fk_exam_centres_created_by_users",
            "users",
            ["created_by"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_exam_centres_updated_by_users",
            "users",
            ["updated_by"],
            ["id"],
            ondelete="SET NULL",
        )

    # 2. ExamSession table
    op.create_table(
        "exam_sessions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("exam_date", sa.Date(), nullable=False),
        sa.Column("start_utc", sa.DateTime(), nullable=False),
        sa.Column("end_utc", sa.DateTime(), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id", name="uq_exam_sessions_public_id"),
    )
    op.create_index("ix_exam_sessions_public_id", "exam_sessions", ["public_id"], unique=True)
    op.create_index("ix_exam_sessions_title", "exam_sessions", ["title"], unique=False)
    op.create_index("ix_exam_sessions_exam_date", "exam_sessions", ["exam_date"], unique=False)
    op.create_index("ix_exam_sessions_start_utc", "exam_sessions", ["start_utc"], unique=False)

    # 3. CentreExamAssignment table
    op.create_table(
        "centre_exam_assignments",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("public_id", sa.String(length=36), nullable=False),
        sa.Column("exam_session_id", sa.Integer(), nullable=False),
        sa.Column("batch_id", sa.Integer(), nullable=False),
        sa.Column("paper_id", sa.Integer(), nullable=False),
        sa.Column("centre_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "DRAFT",
                "SCHEDULED",
                "ACTIVE",
                "COMPLETED",
                "CANCELLED",
                "REVOKED",
                name="assignment_status",
            ),
            nullable=False,
        ),
        sa.Column("release_policy_json", sa.Text(), nullable=True),
        sa.Column("paper_content_hash_snapshot", sa.String(length=64), nullable=False),
        sa.Column("manifest_hash_snapshot", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.Integer(), nullable=True),
        sa.Column("revoked_by", sa.Integer(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoke_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["batch_id"], ["paper_batches.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["centre_id"], ["exam_centres.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["exam_session_id"], ["exam_sessions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["paper_id"], ["papers.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id", name="uq_centre_exam_assignments_public_id"),
    )
    op.create_index(
        "ix_centre_exam_assignments_public_id",
        "centre_exam_assignments",
        ["public_id"],
        unique=True,
    )
    op.create_index(
        "ix_centre_exam_assignments_exam_session_id",
        "centre_exam_assignments",
        ["exam_session_id"],
        unique=False,
    )
    op.create_index(
        "ix_centre_exam_assignments_batch_id",
        "centre_exam_assignments",
        ["batch_id"],
        unique=False,
    )
    op.create_index(
        "ix_centre_exam_assignments_paper_id",
        "centre_exam_assignments",
        ["paper_id"],
        unique=False,
    )
    op.create_index(
        "ix_centre_exam_assignments_centre_id",
        "centre_exam_assignments",
        ["centre_id"],
        unique=False,
    )
    op.create_index(
        "ix_centre_exam_assignments_status",
        "centre_exam_assignments",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_uq_active_assignment_session_paper_centre",
        "centre_exam_assignments",
        ["exam_session_id", "paper_id", "centre_id"],
        unique=True,
        sqlite_where=sa.text("status IN ('DRAFT', 'SCHEDULED', 'ACTIVE')"),
        postgresql_where=sa.text("status IN ('DRAFT', 'SCHEDULED', 'ACTIVE')"),
    )

    # 4. Append-only AssignmentStatusHistory table
    op.create_table(
        "assignment_status_history",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("assignment_id", sa.Integer(), nullable=False),
        sa.Column(
            "from_status",
            sa.Enum(
                "DRAFT",
                "SCHEDULED",
                "ACTIVE",
                "COMPLETED",
                "CANCELLED",
                "REVOKED",
                name="assignment_status",
            ),
            nullable=True,
        ),
        sa.Column(
            "to_status",
            sa.Enum(
                "DRAFT",
                "SCHEDULED",
                "ACTIVE",
                "COMPLETED",
                "CANCELLED",
                "REVOKED",
                name="assignment_status",
            ),
            nullable=False,
        ),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("actor_username", sa.String(length=64), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("changed_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["assignment_id"], ["centre_exam_assignments.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_assignment_status_history_assignment_id",
        "assignment_status_history",
        ["assignment_id"],
        unique=False,
    )


def downgrade() -> None:
    bind = op.get_bind()

    op.drop_index(
        "ix_assignment_status_history_assignment_id",
        table_name="assignment_status_history",
    )
    op.drop_table("assignment_status_history")

    op.drop_index(
        "ix_uq_active_assignment_session_paper_centre",
        table_name="centre_exam_assignments",
    )
    op.drop_index("ix_centre_exam_assignments_status", table_name="centre_exam_assignments")
    op.drop_index("ix_centre_exam_assignments_centre_id", table_name="centre_exam_assignments")
    op.drop_index("ix_centre_exam_assignments_paper_id", table_name="centre_exam_assignments")
    op.drop_index("ix_centre_exam_assignments_batch_id", table_name="centre_exam_assignments")
    op.drop_index(
        "ix_centre_exam_assignments_exam_session_id",
        table_name="centre_exam_assignments",
    )
    op.drop_index(
        "ix_centre_exam_assignments_public_id",
        table_name="centre_exam_assignments",
    )
    op.drop_table("centre_exam_assignments")

    op.drop_index("ix_exam_sessions_start_utc", table_name="exam_sessions")
    op.drop_index("ix_exam_sessions_exam_date", table_name="exam_sessions")
    op.drop_index("ix_exam_sessions_title", table_name="exam_sessions")
    op.drop_index("ix_exam_sessions_public_id", table_name="exam_sessions")
    op.drop_table("exam_sessions")

    with op.batch_alter_table("exam_centres", schema=None) as batch_op:
        batch_op.add_column(sa.Column("code", sa.String(length=32), nullable=True))
        batch_op.add_column(sa.Column("location", sa.String(length=200), nullable=True))

    existing_centres = bind.execute(
        sa.text("SELECT id, centre_code, city FROM exam_centres")
    ).fetchall()
    for row in existing_centres:
        bind.execute(
            sa.text("UPDATE exam_centres SET code = :code, location = :loc WHERE id = :cid"),
            {"code": row.centre_code, "loc": row.city, "cid": row.id},
        )

    with op.batch_alter_table("exam_centres", schema=None) as batch_op:
        batch_op.drop_constraint("fk_exam_centres_updated_by_users", type_="foreignkey")
        batch_op.drop_constraint("fk_exam_centres_created_by_users", type_="foreignkey")
        batch_op.drop_index("ix_exam_centres_is_active")
        batch_op.drop_index("ix_exam_centres_country")
        batch_op.drop_index("ix_exam_centres_state")
        batch_op.drop_index("ix_exam_centres_city")
        batch_op.drop_index("ix_exam_centres_centre_code")
        batch_op.drop_index("ix_exam_centres_public_id")
        batch_op.drop_constraint("uq_exam_centres_centre_code", type_="unique")
        batch_op.drop_constraint("uq_exam_centres_public_id", type_="unique")
        batch_op.drop_column("updated_by")
        batch_op.drop_column("created_by")
        batch_op.drop_column("updated_at")
        batch_op.drop_column("contact_phone")
        batch_op.drop_column("contact_email")
        batch_op.drop_column("contact_person")
        batch_op.drop_column("postal_code")
        batch_op.drop_column("country")
        batch_op.drop_column("state")
        batch_op.drop_column("city")
        batch_op.drop_column("address")
        batch_op.drop_column("centre_code")
        batch_op.drop_column("public_id")
        batch_op.alter_column("code", existing_type=sa.String(length=32), nullable=False)
        batch_op.alter_column("location", existing_type=sa.String(length=200), nullable=False)
        batch_op.create_unique_constraint("uq_exam_centres_code", ["code"])
        batch_op.create_index("ix_exam_centres_code", ["code"], unique=True)
