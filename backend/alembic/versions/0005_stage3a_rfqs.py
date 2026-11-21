"""Stage 3A: Create rfqs table for buyer-to-supplier quotation requests.

Revision ID: 0005_stage3a_rfqs
Revises: 0004_stage2_tier_excl
Create Date: 2026-11-22 01:00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0005_stage3a_rfqs"
down_revision: Union[str, None] = "0004_stage2_tier_excl"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "rfqs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rfq_number", sa.String(length=40), nullable=False),
        sa.Column("buyer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("supplier_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("product_name_snapshot", sa.String(length=200), nullable=False),
        sa.Column("product_sku_snapshot", sa.String(length=80), nullable=True),
        sa.Column("unit_of_measure_snapshot", sa.String(length=40), nullable=False),
        sa.Column("requested_quantity", sa.Integer(), nullable=False),
        sa.Column("target_unit_price_pkr", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("currency", sa.String(length=3), server_default="PKR", nullable=False),
        sa.Column("requirements", sa.Text(), nullable=False),
        sa.Column("delivery_city", sa.String(length=100), nullable=True),
        sa.Column("delivery_address", sa.Text(), nullable=True),
        sa.Column("required_delivery_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="OPEN", nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("requested_quantity >= 1", name="ck_rfqs_requested_quantity_positive"),
        sa.CheckConstraint(
            "target_unit_price_pkr IS NULL OR target_unit_price_pkr > 0",
            name="ck_rfqs_target_price_positive",
        ),
        sa.CheckConstraint("currency = 'PKR'", name="ck_rfqs_currency_pkr"),
        sa.CheckConstraint(
            "status IN ('OPEN', 'QUOTED', 'ACCEPTED', 'DECLINED', 'CANCELLED', 'EXPIRED')",
            name="ck_rfqs_valid_status",
        ),
        sa.ForeignKeyConstraint(["buyer_id"], ["buyer_profiles.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["supplier_id"], ["supplier_profiles.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("rfq_number", name="uq_rfqs_rfq_number"),
    )
    op.create_index("ix_rfqs_rfq_number", "rfqs", ["rfq_number"], unique=True)
    op.create_index("ix_rfqs_buyer_id", "rfqs", ["buyer_id"], unique=False)
    op.create_index("ix_rfqs_supplier_id", "rfqs", ["supplier_id"], unique=False)
    op.create_index("ix_rfqs_product_id", "rfqs", ["product_id"], unique=False)
    op.create_index("ix_rfqs_status", "rfqs", ["status"], unique=False)
    op.create_index(
        "ix_rfqs_buyer_status_created",
        "rfqs",
        ["buyer_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_rfqs_supplier_status_created",
        "rfqs",
        ["supplier_id", "status", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_rfqs_supplier_status_created", table_name="rfqs")
    op.drop_index("ix_rfqs_buyer_status_created", table_name="rfqs")
    op.drop_index("ix_rfqs_status", table_name="rfqs")
    op.drop_index("ix_rfqs_product_id", table_name="rfqs")
    op.drop_index("ix_rfqs_supplier_id", table_name="rfqs")
    op.drop_index("ix_rfqs_buyer_id", table_name="rfqs")
    op.drop_index("ix_rfqs_rfq_number", table_name="rfqs")
    op.drop_table("rfqs")
