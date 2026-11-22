"""Stage 3C: Create orders table with immutable agreement snapshots and atomic inventory reservation tracking.

Revision ID: 0009_stage3c_orders
Revises: 0008_stage3b_multi_supplier
Create Date: 2026-11-22 16:40:00

Rollback Policy (0009 -> 0008):
- Before dropping `orders`, restore any active `RESERVED` order quantities back to
  `inventory_records.available_quantity` and decrement `inventory_records.reserved_quantity`
  atomically via pure SQL so no reserved stock is orphaned in `inventory_records`.
- Compatible with online execution, offline `--sql` generation, and non-public schemas.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0009_stage3c_orders"
down_revision: Union[str, None] = "0008_stage3b_multi_supplier"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "orders",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_number", sa.String(length=40), nullable=False),
        sa.Column("quotation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("rfq_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("buyer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("supplier_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("inventory_record_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("product_name_snapshot", sa.String(length=200), nullable=False),
        sa.Column("product_sku_snapshot", sa.String(length=80), nullable=True),
        sa.Column("unit_of_measure_snapshot", sa.String(length=40), nullable=False),
        sa.Column("ordered_quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price_pkr", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("total_price_pkr", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), server_default="PKR", nullable=False),
        sa.Column("delivery_lead_time_days", sa.Integer(), nullable=False),
        sa.Column("delivery_city", sa.String(length=100), nullable=True),
        sa.Column("delivery_address", sa.String(length=500), nullable=True),
        sa.Column("buyer_notes", sa.Text(), nullable=True),
        sa.Column("reserved_quantity", sa.Integer(), server_default="0", nullable=False),
        sa.Column("reservation_status", sa.String(length=20), server_default="RESERVED", nullable=False),
        sa.Column("reserved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reservation_released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="CONFIRMED", nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_by_role", sa.String(length=20), nullable=True),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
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
        sa.CheckConstraint("ordered_quantity >= 1", name="ck_orders_ordered_quantity_positive"),
        sa.CheckConstraint(
            "reserved_quantity >= 0 AND reserved_quantity <= ordered_quantity",
            name="ck_orders_reserved_quantity_bounds",
        ),
        sa.CheckConstraint("unit_price_pkr > 0", name="ck_orders_unit_price_positive"),
        sa.CheckConstraint("total_price_pkr > 0", name="ck_orders_total_price_positive"),
        sa.CheckConstraint("currency = 'PKR'", name="ck_orders_currency_pkr"),
        sa.CheckConstraint(
            "delivery_lead_time_days >= 1 AND delivery_lead_time_days <= 365",
            name="ck_orders_delivery_days_range",
        ),
        sa.CheckConstraint("status IN ('CONFIRMED', 'CANCELLED')", name="ck_orders_valid_status"),
        sa.CheckConstraint(
            "reservation_status IN ('RESERVED', 'RELEASED', 'NOT_APPLICABLE')",
            name="ck_orders_valid_reservation_status",
        ),
        sa.CheckConstraint(
            "cancelled_by_role IS NULL OR cancelled_by_role IN ('BUYER', 'SUPPLIER')",
            name="ck_orders_valid_cancelled_by_role",
        ),
        sa.ForeignKeyConstraint(["buyer_id"], ["buyer_profiles.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["inventory_record_id"], ["inventory_records.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["product_id"], ["products.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["quotation_id"], ["quotations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["rfq_id"], ["rfqs.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["supplier_id"], ["supplier_profiles.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_index("ix_orders_order_number", "orders", ["order_number"], unique=True)
    op.create_index("ix_orders_quotation_id", "orders", ["quotation_id"], unique=True)
    op.create_index("ix_orders_rfq_id", "orders", ["rfq_id"], unique=False)
    op.create_index("ix_orders_buyer_id", "orders", ["buyer_id"], unique=False)
    op.create_index("ix_orders_supplier_id", "orders", ["supplier_id"], unique=False)
    op.create_index("ix_orders_product_id", "orders", ["product_id"], unique=False)
    op.create_index("ix_orders_inventory_record_id", "orders", ["inventory_record_id"], unique=False)
    op.create_index("ix_orders_status", "orders", ["status"], unique=False)
    op.create_index(
        "ix_orders_buyer_idempotency_key",
        "orders",
        ["buyer_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_index("ix_orders_buyer_status_created", "orders", ["buyer_id", "status", "created_at"], unique=False)
    op.create_index(
        "ix_orders_supplier_status_created",
        "orders",
        ["supplier_id", "status", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    # Acquire table locks in deterministic global order (orders -> inventory_records)
    # so no concurrent placement/cancellation can race between stock restoration and DROP TABLE.
    op.execute("LOCK TABLE orders, inventory_records IN ACCESS EXCLUSIVE MODE;")

    # Restore any active reserved quantities back to inventory_records before dropping orders
    op.execute(
        """
        WITH active_res AS (
            SELECT inventory_record_id, SUM(reserved_quantity) AS total_reserved
            FROM orders
            WHERE status = 'CONFIRMED'
              AND reservation_status = 'RESERVED'
              AND inventory_record_id IS NOT NULL
              AND reserved_quantity > 0
            GROUP BY inventory_record_id
        )
        UPDATE inventory_records ir
        SET available_quantity = ir.available_quantity + active_res.total_reserved,
            reserved_quantity = GREATEST(0, ir.reserved_quantity - active_res.total_reserved),
            updated_at = now()
        FROM active_res
        WHERE ir.id = active_res.inventory_record_id;
        """
    )

    op.drop_index("ix_orders_supplier_status_created", table_name="orders")
    op.drop_index("ix_orders_buyer_status_created", table_name="orders")
    op.drop_index("ix_orders_buyer_idempotency_key", table_name="orders")
    op.drop_index("ix_orders_status", table_name="orders")
    op.drop_index("ix_orders_inventory_record_id", table_name="orders")
    op.drop_index("ix_orders_product_id", table_name="orders")
    op.drop_index("ix_orders_supplier_id", table_name="orders")
    op.drop_index("ix_orders_buyer_id", table_name="orders")
    op.drop_index("ix_orders_rfq_id", table_name="orders")
    op.drop_index("ix_orders_quotation_id", table_name="orders")
    op.drop_index("ix_orders_order_number", table_name="orders")
    op.drop_table("orders")
