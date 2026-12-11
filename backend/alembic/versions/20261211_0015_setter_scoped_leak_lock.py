"""Add setter-scoped leak-lock metadata, PAPER LEAKED state, and unique non-secret paper keys."""

from __future__ import annotations

import hashlib

from alembic import op
import sqlalchemy as sa


revision = "0015_setter_scoped_leak_lock"
down_revision = "0014_q_replacement_recovery"
branch_labels = None
depends_on = None

SQLITE_NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def _derive_unique_key(row_id: int, public_id: str | None, fp: str | None, content_hash: str | None) -> str:
    prefix_raw = "".join(ch for ch in (public_id or f"P{row_id}") if ch.isalnum()).upper()
    if len(prefix_raw) < 8:
        prefix_raw += hashlib.sha256(f"{row_id}:{public_id}".encode("utf-8")).hexdigest().upper()
    prefix = prefix_raw[:8]
    digest = (content_hash or fp or "").strip().upper()
    if len(digest) < 12 or any(ch not in "0123456789ABCDEF" for ch in digest[:12]):
        digest = hashlib.sha256(f"{row_id}:{public_id}:{digest}".encode("utf-8")).hexdigest().upper()
    return f"PAPER-{prefix}-{digest[:12]}"


def upgrade() -> None:
    op.add_column("papers", sa.Column("unique_paper_key", sa.String(length=48), nullable=True))
    op.add_column(
        "papers",
        sa.Column(
            "is_paper_leaked",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column("papers", sa.Column("paper_leaked_at", sa.DateTime(), nullable=True))
    op.add_column(
        "papers",
        sa.Column("paper_leaked_by_username", sa.String(length=64), nullable=True),
    )
    op.add_column("papers", sa.Column("paper_leak_reason", sa.Text(), nullable=True))
    op.add_column(
        "papers",
        sa.Column("leaked_question_public_id", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "papers",
        sa.Column("leaked_setter_username", sa.String(length=64), nullable=True),
    )
    op.add_column("papers", sa.Column("leak_source", sa.String(length=32), nullable=True))

    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT id, public_id, fingerprint_sha256, paper_content_hash, leak_status, leak_locked_at, leak_lock_reason "
            "FROM papers ORDER BY id ASC"
        )
    ).fetchall()
    seen_keys: set[str] = set()
    for row in rows:
        row_id = int(row[0])
        key = _derive_unique_key(row_id, row[1], row[2], row[3])
        while key in seen_keys:
            alt = hashlib.sha256(f"{row_id}:{key}".encode("utf-8")).hexdigest().upper()
            key = f"PAPER-{key.split('-')[1]}-{alt[:12]}"
        seen_keys.add(key)

        leak_status = row[4]
        is_leaked = 1 if leak_status in {"LEAK_LOCKED", "REPLACED_UNLOCKED"} else 0
        conn.execute(
            sa.text(
                "UPDATE papers SET unique_paper_key = :k, is_paper_leaked = :il, "
                "paper_leaked_at = :la, paper_leak_reason = :lr WHERE id = :pid"
            ),
            {
                "k": key,
                "il": is_leaked,
                "la": row[5] if is_leaked else None,
                "lr": row[6] if is_leaked else None,
                "pid": row_id,
            },
        )

    with op.batch_alter_table("papers", naming_convention=SQLITE_NAMING_CONVENTION) as batch_op:
        batch_op.alter_column(
            "unique_paper_key",
            existing_type=sa.String(length=48),
            nullable=False,
        )
        batch_op.create_unique_constraint("uq_papers_unique_paper_key", ["unique_paper_key"])
        batch_op.create_index("ix_papers_unique_paper_key", ["unique_paper_key"], unique=True)

    op.add_column("leak_reports", sa.Column("leak_setter_scope", sa.String(length=32), nullable=True))
    op.add_column(
        "leak_reports",
        sa.Column("affected_setter_username", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "leak_reports",
        sa.Column(
            "locked_setter_questions_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "leak_reports",
        sa.Column("locked_paper_public_ids_json", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("leak_reports", "locked_paper_public_ids_json")
    op.drop_column("leak_reports", "locked_setter_questions_count")
    op.drop_column("leak_reports", "affected_setter_username")
    op.drop_column("leak_reports", "leak_setter_scope")

    with op.batch_alter_table("papers", naming_convention=SQLITE_NAMING_CONVENTION) as batch_op:
        batch_op.drop_index("ix_papers_unique_paper_key")
        batch_op.drop_constraint("uq_papers_unique_paper_key", type_="unique")
        batch_op.drop_column("unique_paper_key")
        batch_op.drop_column("leak_source")
        batch_op.drop_column("leaked_setter_username")
        batch_op.drop_column("leaked_question_public_id")
        batch_op.drop_column("paper_leak_reason")
        batch_op.drop_column("paper_leaked_by_username")
        batch_op.drop_column("paper_leaked_at")
        batch_op.drop_column("is_paper_leaked")
