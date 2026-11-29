"""Stage 3B Fix Round 1/2/3/4: Multi-supplier RFQ eligibility and per-supplier pending / per-RFQ accepted quotation indexes.

Revision ID: 0008_stage3b_multi_supplier
Revises: 0007_stage3b_quotations
Create Date: 2026-11-22 14:15:00

Rollback & Restoration Policy (0008 <-> 0007):
- Never delete quotation rows or modify ACCEPTED commercial agreements.
- Executable PostgreSQL integrity check (`DO $$ ... RAISE EXCEPTION`) aborts safely in both
  online and offline (`--sql`) migrations if more than one ACCEPTED quotation exists per RFQ.
- Before restoring 0007's single-active-offer index (`ix_quotations_one_active_per_rfq`),
  deterministically reconcile competing PENDING rows without data loss:
  1. Any PENDING quotation on an RFQ that already has an ACCEPTED quotation is transitioned
     to `WITHDRAWN`.
  2. When multiple PENDING quotations exist for the same RFQ (with no ACCEPTED quotation),
     retain one canonical PENDING offer (preferring the RFQ's primary supplier first, then
     earliest `created_at ASC, id ASC`) and transition extra competing PENDING rows to
     `WITHDRAWN` with an audit `decision_reason`, preserving full quotation history.
- Before dropping `rfq_invited_suppliers` during downgrade, preserve all existing invitation
  rows (primary, quoted invitees, and unquoted invitees with their exact UUIDs and timestamps)
  in `<active_schema>.rfq_invited_suppliers_0008_archive`, resolved strictly against the schema
  owning `rfq_invited_suppliers` via `pg_class`/`pg_namespace` and `format('%I.%I', ...)`
  (only created when invitation rows exist, so empty rollbacks leave zero extra tables and
  tables in other schemas such as `public` are never touched).
- On subsequent `0007 -> 0008` upgrade, restore archived invitations FIRST (preserving exact
  original UUIDs and timestamps for still-existing RFQs and suppliers) and drop the archive
  table immediately, then run fallback primary (`rfqs`) and quotation-derived (`quotations`)
  backfills only for genuinely missing invitations (`ON CONFLICT DO NOTHING`).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0008_stage3b_multi_supplier"
down_revision: Union[str, None] = "0007_stage3b_quotations"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Enforce READ COMMITTED before DDL, locks, archive restoration, or backfills so
    # transactions running under REPEATABLE READ / SERIALIZABLE cannot miss concurrently
    # committed RFQ or quotation writes after acquiring table locks.
    op.execute(
        """
        DO $stage3b_up_iso$
        DECLARE
            iso TEXT;
        BEGIN
            iso := lower(trim(current_setting('transaction_isolation')));
            IF iso <> 'read committed' THEN
                RAISE EXCEPTION
                    'Migration 0008_stage3b_multi_supplier upgrade requires READ COMMITTED transaction isolation (current: %).',
                    iso;
            END IF;
        END
        $stage3b_up_iso$;
        """
    )

    op.create_table(
        "rfq_invited_suppliers",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rfq_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("supplier_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["rfq_id"], ["rfqs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["supplier_id"], ["supplier_profiles.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_rfq_invited_suppliers_rfq_id", "rfq_invited_suppliers", ["rfq_id"], unique=False)
    op.create_index(
        "ix_rfq_invited_suppliers_supplier_id",
        "rfq_invited_suppliers",
        ["supplier_id"],
        unique=False,
    )
    op.create_index(
        "ix_rfq_invited_suppliers_rfq_supplier",
        "rfq_invited_suppliers",
        ["rfq_id", "supplier_id"],
        unique=True,
    )

    # Lock parent and child workflow tables in deterministic hierarchy order before reading
    # archive / rfqs / quotations so concurrent writers serialize cleanly until upgrade commits.
    op.execute("LOCK TABLE rfqs, quotations, rfq_invited_suppliers IN ACCESS EXCLUSIVE MODE;")

    # 1) Restore archived invitations FIRST from the exact schema owning `rfq_invited_suppliers`
    #    so original UUIDs and timestamps are preserved verbatim across 0008 -> 0007 -> 0008
    #    in both public and non-public schemas, then drop the temporary archive table.
    op.execute(
        """
        DO $$
        DECLARE
            target_schema TEXT;
            archive_table TEXT := 'rfq_invited_suppliers_0008_archive';
            archive_reg REGCLASS;
        BEGIN
            SELECT n.nspname
            INTO target_schema
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.oid = to_regclass('rfq_invited_suppliers');

            archive_reg := to_regclass(format('%I.%I', target_schema, archive_table));
            IF archive_reg IS NOT NULL THEN
                EXECUTE format('LOCK TABLE %I.%I IN ACCESS EXCLUSIVE MODE', target_schema, archive_table);

                EXECUTE format(
                    'INSERT INTO %I.rfq_invited_suppliers (id, rfq_id, supplier_id, created_at, updated_at) '
                    'SELECT a.id, a.rfq_id, a.supplier_id, a.created_at, a.updated_at '
                    'FROM %I.%I a '
                    'WHERE EXISTS (SELECT 1 FROM %I.rfqs r WHERE r.id = a.rfq_id) '
                    '  AND EXISTS (SELECT 1 FROM %I.supplier_profiles sp WHERE sp.id = a.supplier_id) '
                    'ON CONFLICT (rfq_id, supplier_id) DO NOTHING',
                    target_schema,
                    target_schema,
                    archive_table,
                    target_schema,
                    target_schema
                );

                EXECUTE format('DROP TABLE %I.%I', target_schema, archive_table);
            END IF;
        END $$;
        """
    )

    # 2) Fallback backfill: register each RFQ's primary supplier only if not already restored.
    #    gen_random_uuid() is built into PostgreSQL 13+ (no extension required).
    op.execute(
        """
        INSERT INTO rfq_invited_suppliers (id, rfq_id, supplier_id, created_at, updated_at)
        SELECT gen_random_uuid(), id, supplier_id, created_at, updated_at
        FROM rfqs
        ON CONFLICT (rfq_id, supplier_id) DO NOTHING;
        """
    )

    # 3) Fallback backfill: register any supplier with quotation history only if missing from archive.
    op.execute(
        """
        INSERT INTO rfq_invited_suppliers (id, rfq_id, supplier_id, created_at, updated_at)
        SELECT
            gen_random_uuid(),
            q.rfq_id,
            q.supplier_id,
            MIN(q.created_at),
            MAX(q.updated_at)
        FROM quotations q
        GROUP BY q.rfq_id, q.supplier_id
        ON CONFLICT (rfq_id, supplier_id) DO NOTHING;
        """
    )

    # Replace single-active-per-RFQ index with:
    # 1) at most one PENDING offer per (rfq_id, supplier_id)
    # 2) at most one ACCEPTED offer per rfq_id
    op.drop_index("ix_quotations_one_active_per_rfq", table_name="quotations")
    op.create_index(
        "ix_quotations_one_pending_per_rfq_supplier",
        "quotations",
        ["rfq_id", "supplier_id"],
        unique=True,
        postgresql_where=sa.text("status = 'PENDING'"),
    )
    op.create_index(
        "ix_quotations_one_accepted_per_rfq",
        "quotations",
        ["rfq_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACCEPTED'"),
    )


def downgrade() -> None:
    # Enforce READ COMMITTED BEFORE taking locks or reading snapshots so transactions
    # under REPEATABLE READ / SERIALIZABLE cannot miss concurrently committed invitations.
    op.execute(
        """
        DO $stage3b_down_iso$
        DECLARE
            iso TEXT;
        BEGIN
            iso := lower(trim(current_setting('transaction_isolation')));
            IF iso <> 'read committed' THEN
                RAISE EXCEPTION
                    'Migration 0008_stage3b_multi_supplier downgrade requires READ COMMITTED transaction isolation (current: %).',
                    iso;
            END IF;
        END
        $stage3b_down_iso$;
        """
    )

    # Acquire write-blocking locks in deterministic hierarchy order (rfqs -> rfq_invited_suppliers -> quotations)
    # BEFORE validating quotations or snapshotting rfq_invited_suppliers into the archive table, and hold
    # them continuously through DROP TABLE rfq_invited_suppliers (resolves GitHub Issue #3).
    op.execute("LOCK TABLE rfqs, rfq_invited_suppliers, quotations IN ACCESS EXCLUSIVE MODE;")

    # Pure SQL integrity guard (executable in both online and offline --sql migrations):
    # abort loudly if multiple ACCEPTED agreements exist for any RFQ.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM quotations
                WHERE status = 'ACCEPTED'
                GROUP BY rfq_id
                HAVING COUNT(*) > 1
            ) THEN
                RAISE EXCEPTION
                    'Cannot safely downgrade migration 0008: multiple ACCEPTED quotations exist for an RFQ. Resolve conflicting accepted agreements manually before downgrading.';
            END IF;
        END $$;
        """
    )

    # 1) Preserve all existing invitation rows (primary, quoted, and unquoted) with their exact
    #    original UUIDs and timestamps inside the exact schema owning `rfq_invited_suppliers`.
    #    Archive table has no FKs so deeper downgrades (e.g., downgrade base) never block,
    #    and is created only when invitation rows exist.
    op.execute(
        """
        DO $$
        DECLARE
            target_schema TEXT;
            archive_table TEXT := 'rfq_invited_suppliers_0008_archive';
            has_rows BOOLEAN;
        BEGIN
            SELECT n.nspname
            INTO target_schema
            FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE c.oid = to_regclass('rfq_invited_suppliers');

            EXECUTE format('SELECT EXISTS (SELECT 1 FROM %I.rfq_invited_suppliers)', target_schema)
            INTO has_rows;

            IF has_rows THEN
                EXECUTE format(
                    'CREATE TABLE IF NOT EXISTS %I.%I ('
                    '  id UUID NOT NULL,'
                    '  rfq_id UUID NOT NULL,'
                    '  supplier_id UUID NOT NULL,'
                    '  created_at TIMESTAMPTZ NOT NULL,'
                    '  updated_at TIMESTAMPTZ NOT NULL,'
                    '  PRIMARY KEY (rfq_id, supplier_id)'
                    ')',
                    target_schema,
                    archive_table
                );

                EXECUTE format(
                    'INSERT INTO %I.%I (id, rfq_id, supplier_id, created_at, updated_at) '
                    'SELECT ris.id, ris.rfq_id, ris.supplier_id, ris.created_at, ris.updated_at '
                    'FROM %I.rfq_invited_suppliers ris '
                    'ON CONFLICT (rfq_id, supplier_id) DO UPDATE SET '
                    '  id = EXCLUDED.id, '
                    '  created_at = EXCLUDED.created_at, '
                    '  updated_at = EXCLUDED.updated_at',
                    target_schema,
                    archive_table,
                    target_schema
                );
            END IF;
        END $$;
        """
    )

    # 2) Transition any stray PENDING quotations on RFQs that already have an ACCEPTED agreement to WITHDRAWN.
    op.execute(
        """
        UPDATE quotations q
        SET status = 'WITHDRAWN',
            decision_reason = COALESCE(
                q.decision_reason,
                'Withdrawn during migration 0008 rollback to single-offer schema.'
            ),
            updated_at = now()
        WHERE q.status = 'PENDING'
          AND EXISTS (
              SELECT 1
              FROM quotations acc
              WHERE acc.rfq_id = q.rfq_id
                AND acc.status = 'ACCEPTED'
          );
        """
    )

    # 3) When an RFQ has multiple competing PENDING quotations, keep one canonical PENDING offer
    #    (primary supplier first, then earliest created_at, id) and archive the others as WITHDRAWN.
    op.execute(
        """
        WITH ranked_pending AS (
            SELECT
                q.id,
                ROW_NUMBER() OVER (
                    PARTITION BY q.rfq_id
                    ORDER BY
                        CASE WHEN q.supplier_id = r.supplier_id THEN 0 ELSE 1 END ASC,
                        q.created_at ASC,
                        q.id ASC
                ) AS rn
            FROM quotations q
            JOIN rfqs r ON r.id = q.rfq_id
            WHERE q.status = 'PENDING'
        )
        UPDATE quotations q
        SET status = 'WITHDRAWN',
            decision_reason = COALESCE(
                q.decision_reason,
                'Withdrawn during migration 0008 rollback to single-offer schema.'
            ),
            updated_at = now()
        FROM ranked_pending rp
        WHERE q.id = rp.id
          AND rp.rn > 1;
        """
    )

    op.drop_index("ix_quotations_one_accepted_per_rfq", table_name="quotations")
    op.drop_index("ix_quotations_one_pending_per_rfq_supplier", table_name="quotations")
    op.create_index(
        "ix_quotations_one_active_per_rfq",
        "quotations",
        ["rfq_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('PENDING', 'ACCEPTED')"),
    )
    op.drop_index("ix_rfq_invited_suppliers_rfq_supplier", table_name="rfq_invited_suppliers")
    op.drop_index("ix_rfq_invited_suppliers_supplier_id", table_name="rfq_invited_suppliers")
    op.drop_index("ix_rfq_invited_suppliers_rfq_id", table_name="rfq_invited_suppliers")
    op.drop_table("rfq_invited_suppliers")
