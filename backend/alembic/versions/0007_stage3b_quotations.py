"""Stage 3B: Create quotations table with partial unique index for active RFQ offers.

Revision ID: 0007_stage3b_quotations
Revises: 0006_stage3a_rfq_uniq_idx
Create Date: 2026-11-22 02:30:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0007_stage3b_quotations"
down_revision: Union[str, None] = "0006_stage3a_rfq_uniq_idx"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "quotations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("quotation_number", sa.String(length=40), nullable=False),
        sa.Column("rfq_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("buyer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("supplier_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("product_name_snapshot", sa.String(length=200), nullable=False),
        sa.Column("product_sku_snapshot", sa.String(length=80), nullable=True),
        sa.Column("unit_of_measure_snapshot", sa.String(length=40), nullable=False),
        sa.Column("quoted_quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price_pkr", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("total_price_pkr", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default="PKR", nullable=False),
        sa.Column("delivery_lead_time_days", sa.Integer(), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("supplier_notes", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="PENDING", nullable=False),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("quoted_quantity >= 1", name="ck_quotations_quoted_quantity_positive"),
        sa.CheckConstraint("unit_price_pkr > 0", name="ck_quotations_unit_price_positive"),
        sa.CheckConstraint("total_price_pkr > 0", name="ck_quotations_total_price_positive"),
        sa.CheckConstraint("currency = 'PKR'", name="ck_quotations_currency_pkr"),
        sa.CheckConstraint(
            "delivery_lead_time_days >= 1 AND delivery_lead_time_days <= 365",
            name="ck_quotations_delivery_days_range",
        ),
        sa.CheckConstraint(
            "status IN ('PENDING', 'ACCEPTED', 'REJECTED', 'WITHDRAWN', 'EXPIRED')",
            name="ck_quotations_valid_status",
        ),
        sa.ForeignKeyConstraint(["rfq_id"], ["rfqs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["buyer_id"], ["buyer_profiles.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["supplier_id"], ["supplier_profiles.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_quotations_quotation_number", "quotations", ["quotation_number"], unique=True)
    op.create_index("ix_quotations_rfq_id", "quotations", ["rfq_id"], unique=False)
    op.create_index("ix_quotations_buyer_id", "quotations", ["buyer_id"], unique=False)
    op.create_index("ix_quotations_supplier_id", "quotations", ["supplier_id"], unique=False)
    op.create_index("ix_quotations_product_id", "quotations", ["product_id"], unique=False)
    op.create_index("ix_quotations_status", "quotations", ["status"], unique=False)
    op.create_index(
        "ix_quotations_one_active_per_rfq",
        "quotations",
        ["rfq_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('PENDING', 'ACCEPTED')"),
    )
    op.create_index(
        "ix_quotations_buyer_status_created",
        "quotations",
        ["buyer_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_quotations_supplier_status_created",
        "quotations",
        ["supplier_id", "status", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_quotations_supplier_status_created", table_name="quotations")
    op.drop_index("ix_quotations_buyer_status_created", table_name="quotations")
    op.drop_index("ix_quotations_one_active_per_rfq", table_name="quotations")
    op.drop_index("ix_quotations_status", table_name="quotations")
    op.drop_index("ix_quotations_product_id", table_name="quotations")
    op.drop_index("ix_quotations_supplier_id", table_name="quotations")
    op.drop_index("ix_quotations_buyer_id", table_name="quotations")
    op.drop_index("ix_quotations_rfq_id", table_name="quotations")
    op.drop_index("ix_quotations_quotation_number", table_name="quotations")
    op.drop_table("quotations")
