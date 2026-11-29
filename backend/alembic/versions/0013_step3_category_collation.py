"""Bring both versions of migration 0012 to the same category indexes.

Revision ID: 0013_step3_category_collation
Revises: 0012_step3_category_uniqueness
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0013_step3_category_collation"
down_revision: str | None = "0012_step3_category_uniqueness"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Keep this revision self-contained. PostgreSQL lower() uses the category column's
# database collation. The explicit trim set is the same as the corrected 0012.
TRIM_CHARS = (
    " \t\n\r\v\f\u00a0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)
NAME_KEY = f"lower(btrim(name::text, '{TRIM_CHARS}'::text))"
# pg_get_indexdef() renders the column cast as (name)::text.
CATALOG_NAME_KEY = f"lower(btrim((name)::text, '{TRIM_CHARS}'::text))"
INDEXES = (
    ("uq_categories_root_normalized_name", False, "parent_id IS NULL"),
    ("uq_categories_child_parent_normalized_name", True, "parent_id IS NOT NULL"),
)


def upgrade() -> None:
    if op.get_context().as_sql:
        raise RuntimeError("Migration 0013 requires an online database to verify category indexes and data.")

    bind = op.get_bind()
    isolation = bind.scalar(sa.text("SHOW transaction_isolation"))
    if isolation != "read committed":
        raise RuntimeError(
            f"Migration 0013 requires READ COMMITTED isolation (got {isolation!r})."
        )

    # A regular DROP INDEX requires ACCESS EXCLUSIVE on categories. Take it up
    # front to avoid lock escalation and keep inspection, validation and DDL atomic.
    bind.execute(sa.text("LOCK TABLE categories IN ACCESS EXCLUSIVE MODE"))
    existing = {
        row.index_name: row
        for row in bind.execute(
            sa.text(
                """
                SELECT idx.relname AS index_name,
                       format('%I.%I', ns.nspname, tbl.relname) AS table_name,
                       pg_get_indexdef(i.indexrelid) AS definition,
                       i.indisvalid AS valid,
                       i.indisready AS ready
                FROM pg_index AS i
                JOIN pg_class AS idx ON idx.oid = i.indexrelid
                JOIN pg_class AS tbl ON tbl.oid = i.indrelid
                JOIN pg_namespace AS ns ON ns.oid = tbl.relnamespace
                WHERE i.indrelid = 'categories'::regclass
                """
            )
        )
    }
    replacements = []
    for name, include_parent, predicate in INDEXES:
        row = existing.get(name)
        if row is not None and row.valid and row.ready:
            keys = f"parent_id, {CATALOG_NAME_KEY}" if include_parent else CATALOG_NAME_KEY
            expected = (
                f"CREATE UNIQUE INDEX {name} ON {row.table_name} "
                f"USING btree ({keys}) WHERE ({predicate})"
            )
            if row.definition == expected:
                continue
        replacements.append((name, include_parent, predicate))
    if not replacements:
        return

    conflicts = bind.execute(
        sa.text(
            f"""
            SELECT parent_id, {NAME_KEY} AS name_key, count(*) AS category_count
            FROM categories
            GROUP BY parent_id, {NAME_KEY}
            HAVING count(*) > 1
            ORDER BY parent_id NULLS FIRST, name_key
            LIMIT 10
            """
        )
    ).all()
    if conflicts:
        details = "; ".join(
            f"parent={row.parent_id or 'root'}, name={row.name_key!r}, count={row.category_count}"
            for row in conflicts
        )
        raise RuntimeError(
            "Migration 0013 cannot replace category indexes because conflicting category records "
            f"already exist (up to 10 groups): {details}. Resolve the conflicts explicitly before retrying."
        )

    for name, include_parent, predicate in replacements:
        if name in existing:
            op.drop_index(name, table_name="categories")
        keys = ["parent_id", sa.text(NAME_KEY)] if include_parent else [sa.text(NAME_KEY)]
        op.create_index(name, "categories", keys, unique=True, postgresql_where=sa.text(predicate))


def downgrade() -> None:
    # The corrected 0012 in this repository already expects these exact indexes.
    # Its own downgrade still drops them when reverting to 0011.
    pass
