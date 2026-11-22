"""Stage 3B Fix Round 1: Multi-supplier RFQ eligibility and per-supplier pending / per-RFQ accepted quotation indexes.

Revision ID: 0008_stage3b_multi_supplier
Revises: 0007_stage3b_quotations
Create Date: 2026-11-22 14:15:00

Rollback Policy (0008 -> 0007):
- Never delete quotation rows or modify ACCEPTED commercial agreements.
- Fail safely if more than one ACCEPTED quotation exists for any RFQ.
- Before restoring 0007's single-active-offer index (`ix_quotations_one_active_per_rfq`),
  deterministically reconcile competing PENDING rows without data loss:
  1. Any PENDING quotation on an RFQ that already has an ACCEPTED quotation is transitioned
     to `WITHDRAWN`.
  2. When multiple PENDING quotations exist for the same RFQ (with no ACCEPTED quotation),
     retain one canonical PENDING offer (preferring the RFQ's primary supplier first, then
     earliest `created_at ASC, id ASC`) and transition extra competing PENDING rows to
     `WITHDRAWN` with a clear audit `decision_reason`, preserving full quotation history.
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

    # Backfill existing RFQs so each RFQ's primary supplier is explicitly registered as eligible.
    # gen_random_uuid() is built into PostgreSQL 13+ (no extension required).
    op.execute(
        """
        INSERT INTO rfq_invited_suppliers (id, rfq_id, supplier_id, created_at, updated_at)
        SELECT gen_random_uuid(), id, supplier_id, created_at, updated_at
        FROM rfqs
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
    bind = op.get_bind()

    # Safety guard: never drop or alter ACCEPTED agreements; abort loudly if multiple ACCEPTED exist per RFQ.
    duplicate_accepted_count = bind.execute(
        sa.text(
            """
            SELECT COUNT(*) FROM (
                SELECT rfq_id
                FROM quotations
                WHERE status = 'ACCEPTED'
                GROUP BY rfq_id
                HAVING COUNT(*) > 1
            ) dup
            """
        )
    ).scalar_one()
    if duplicate_accepted_count:
        raise RuntimeError(
            "Cannot safely downgrade migration 0008: multiple ACCEPTED quotations exist for an RFQ. "
            "Resolve conflicting accepted agreements manually before downgrading."
        )

    # 1) Transition any stray PENDING quotations on RFQs that already have an ACCEPTED agreement to WITHDRAWN.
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

    # 2) When an RFQ has multiple competing PENDING quotations, keep one canonical PENDING offer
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
