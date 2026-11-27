"""Step 3 Fix Round 1: Enforce normalized case-insensitive category uniqueness at PostgreSQL schema level.

Revision ID: 0012_step3_category_uniqueness
Revises: 0011_step2_security_hardening
Create Date: 2026-11-28 00:10:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0012_step3_category_uniqueness"
down_revision: str | None = "0011_step2_security_hardening"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _detect_existing_category_conflicts(bind: sa.Connection) -> None:
    """Detect existing normalized duplicate categories before adding unique indexes.

    Never silently deletes, renames, or merges existing records. Raises RuntimeError with
    actionable conflict details if duplicates exist so the transaction rolls back cleanly.
    """
    root_conflicts = bind.execute(
        sa.text(
            "SELECT lower(btrim(name)) AS norm_name, COUNT(*) AS cnt "
            "FROM categories "
            "WHERE parent_id IS NULL "
            "GROUP BY lower(btrim(name)) "
            "HAVING COUNT(*) > 1 "
            "ORDER BY norm_name"
        )
    ).fetchall()

    child_conflicts = bind.execute(
        sa.text(
            "SELECT parent_id, lower(btrim(name)) AS norm_name, COUNT(*) AS cnt "
            "FROM categories "
            "WHERE parent_id IS NOT NULL "
            "GROUP BY parent_id, lower(btrim(name)) "
            "HAVING COUNT(*) > 1 "
            "ORDER BY parent_id, norm_name"
        )
    ).fetchall()

    if root_conflicts or child_conflicts:
        details: list[str] = []
        if root_conflicts:
            roots_str = ", ".join(f"{row.norm_name!r} (count={row.cnt})" for row in root_conflicts)
            details.append(f"duplicate root categories: {roots_str}")
        if child_conflicts:
            children_str = ", ".join(
                f"parent={row.parent_id} name={row.norm_name!r} (count={row.cnt})"
                for row in child_conflicts
            )
            details.append(f"duplicate child categories: {children_str}")
        raise RuntimeError(
            "Cannot apply category uniqueness indexes because conflicting category records already exist: "
            + "; ".join(details)
            + ". Resolve conflicts explicitly before re-running migration 0012_step3_category_uniqueness."
        )


def upgrade() -> None:
    bind = op.get_bind()
    _detect_existing_category_conflicts(bind)

    op.create_index(
        "uq_categories_root_normalized_name",
        "categories",
        [sa.text("lower(btrim(name))")],
        unique=True,
        postgresql_where=sa.text("parent_id IS NULL"),
    )
    op.create_index(
        "uq_categories_child_parent_normalized_name",
        "categories",
        ["parent_id", sa.text("lower(btrim(name))")],
        unique=True,
        postgresql_where=sa.text("parent_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_categories_child_parent_normalized_name", table_name="categories")
    op.drop_index("uq_categories_root_normalized_name", table_name="categories")
