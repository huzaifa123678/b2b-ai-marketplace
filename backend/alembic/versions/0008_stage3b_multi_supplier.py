"""Stage 3B Fix Round 1/2/3: Multi-supplier RFQ eligibility and per-supplier pending / per-RFQ accepted quotation indexes.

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
- Before dropping `rfq_invited_suppliers` during downgrade, preserve any non-primary supplier
  invitations in `rfq_invited_suppliers_0008_archive` (only created when non-primary rows exist,
  so empty/single-supplier rollbacks leave zero extra tables). On subsequent `0007 -> 0008`
  upgrade, restore preserved invitations (for still-existing RFQs and suppliers) alongside
  primary and quoted suppliers, then drop the temporary archive table cleanly.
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

    # 1) Backfill each RFQ's primary supplier as explicitly eligible.
    #    gen_random_uuid() is built into PostgreSQL 13+ (no extension required).
    op.execute(
        """
        INSERT INTO rfq_invited_suppliers (id, rfq_id, supplier_id, created_at, updated_at)
        SELECT gen_random_uuid(), id, supplier_id, created_at, updated_at
        FROM rfqs
        ON CONFLICT (rfq_id, supplier_id) DO NOTHING;
        """
    )

    # 2) Backfill any supplier that already has quotation history on an RFQ (defense-in-depth).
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

    # 3) Restore any non-primary invitations archived during a prior 0008 -> 0007 downgrade,
    #    then remove the temporary archive table so the 0008 schema remains drift-free.
    op.execute(
        """
        DO $$
        BEGIN
            IF to_regclass('public.rfq_invited_suppliers_0008_archive') IS NOT NULL THEN
                INSERT INTO rfq_invited_suppliers (id, rfq_id, supplier_id, created_at, updated_at)
                SELECT a.id, a.rfq_id, a.supplier_id, a.created_at, a.updated_at
                FROM rfq_invited_suppliers_0008_archive a
                WHERE EXISTS (SELECT 1 FROM rfqs r WHERE r.id = a.rfq_id)
                  AND EXISTS (SELECT 1 FROM supplier_profiles sp WHERE sp.id = a.supplier_id)
                ON CONFLICT (rfq_id, supplier_id) DO NOTHING;

                DROP TABLE rfq_invited_suppliers_0008_archive;
            END IF;
        END $$;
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

    # 1) Preserve non-primary supplier invitations across 0008 -> 0007 -> 0008 round-trips
    #    without attaching FKs that would block deeper downgrades (e.g., downgrade base).
    #    The archive table is created only when non-primary invitation rows exist.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1
                FROM rfq_invited_suppliers ris
                JOIN rfqs r ON r.id = ris.rfq_id
                WHERE ris.supplier_id <> r.supplier_id
            ) THEN
                CREATE TABLE IF NOT EXISTS rfq_invited_suppliers_0008_archive (
                    id UUID NOT NULL,
                    rfq_id UUID NOT NULL,
                    supplier_id UUID NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL,
                    PRIMARY KEY (rfq_id, supplier_id)
                );

                INSERT INTO rfq_invited_suppliers_0008_archive (
                    id, rfq_id, supplier_id, created_at, updated_at
                )
                SELECT ris.id, ris.rfq_id, ris.supplier_id, ris.created_at, ris.updated_at
                FROM rfq_invited_suppliers ris
                JOIN rfqs r ON r.id = ris.rfq_id
                WHERE ris.supplier_id <> r.supplier_id
                ON CONFLICT (rfq_id, supplier_id) DO NOTHING;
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
