"""Stage 3B Fix Round 1: Multi-supplier RFQ eligibility and per-supplier pending / per-RFQ accepted quotation indexes.

Revision ID: 0008_stage3b_multi_supplier
Revises: 0007_stage3b_quotations
Create Date: 2026-11-22 14:15:00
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
