"""Stage 3C: Create orders table with immutable agreement snapshots and atomic inventory reservation tracking.

Revision ID: 0009_stage3c_orders
Revises: 0008_stage3b_multi_supplier
Create Date: 2026-11-22 16:40:00

Rollback & Restoration Policy (0009 <-> 0008):
- Transaction Isolation Policy: Populated downgrade and archive restoration require
  PostgreSQL `READ COMMITTED` transaction isolation (`current_setting('transaction_isolation') = 'read committed'`).
  Under `REPEATABLE READ` or `SERIALIZABLE`, a transaction snapshot frozen before
  acquiring `ACCESS EXCLUSIVE` table locks could omit concurrently committed orders
  prior to `DROP TABLE orders`. Unsupported isolation levels are refused atomically
  before modifying any data or schema (without changing isolation mid-transaction).
- Downgrade acquires `LOCK TABLE orders, inventory_records IN ACCESS EXCLUSIVE MODE`
  so no concurrent order placement or cancellation can race during rollback.
- Strict aggregate reservation accounting validation runs BEFORE any inventory mutation:
  every `inventory_records.reserved_quantity` must exactly equal the sum of active
  `CONFIRMED + RESERVED` orders for that record, and capacity must not overflow.
  Inconsistent balances abort atomically with `RAISE EXCEPTION` (never clamped).
- When `orders` is populated, all order rows (active, cancelled, external, immutable
  commercial snapshots, quotation links, and idempotency keys) are archived into
  `<current_schema>.orders_0009_archive` before active `RESERVED` stock is restored
  to `inventory_records` and `orders` is dropped. Empty downgrades leave no archive table.
- Re-upgrade (`0008 -> 0009`) validates `READ COMMITTED` BEFORE executing any DDL
  when an archive exists, validates parent integrity and clean baseline inventory
  accounting (`reserved_quantity = 0` across ALL `inventory_records` in the active
  schema, including unrelated records, plus sufficient `available_quantity`),
  re-reserves active `CONFIRMED + RESERVED` stock, restores every archived order row
  with exact IDs/snapshots/idempotency keys, and drops `<current_schema>.orders_0009_archive`.
- Pure SQL/DDL compatible with online execution, offline `--sql` generation, and non-public schemas.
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
    # Enforce READ COMMITTED BEFORE any DDL (such as CREATE TABLE orders acquiring FK locks)
    # whenever an orders_0009_archive exists in the active schema.
    op.execute(
        """
        DO $stage3c_up_iso$
        DECLARE
            v_schema TEXT := current_schema();
            v_archive TEXT := format('%I.orders_0009_archive', v_schema);
        BEGIN
            IF to_regclass(v_archive) IS NOT NULL
               AND current_setting('transaction_isolation') <> 'read committed' THEN
                RAISE EXCEPTION 'Migration 0009_stage3c_orders archive restoration requires READ COMMITTED transaction isolation (current: %).',
                    current_setting('transaction_isolation');
            END IF;
        END
        $stage3c_up_iso$;
        """
    )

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

    # Restore preserved orders and re-apply active reservations if an archive exists in current_schema()
    op.execute(
        """
        DO $stage3c_up$
        DECLARE
            v_schema TEXT := current_schema();
            v_archive TEXT := format('%I.orders_0009_archive', v_schema);
            v_bad_count BIGINT;
        BEGIN
            IF to_regclass(v_archive) IS NOT NULL THEN
                IF current_setting('transaction_isolation') <> 'read committed' THEN
                    RAISE EXCEPTION 'Migration 0009_stage3c_orders archive restoration requires READ COMMITTED transaction isolation (current: %).',
                        current_setting('transaction_isolation');
                END IF;

                EXECUTE format(
                    'LOCK TABLE %I.orders, %I.inventory_records, %s IN ACCESS EXCLUSIVE MODE',
                    v_schema, v_schema, v_archive
                );

                -- Validate ALL inventory_records in the active schema have a clean baseline reserved_quantity = 0
                -- before re-applying archived reservations (catches orphaned balances on unrelated records too).
                EXECUTE format(
                    'SELECT COUNT(*) FROM %I.inventory_records WHERE reserved_quantity <> 0',
                    v_schema
                ) INTO v_bad_count;
                IF v_bad_count > 0 THEN
                    RAISE EXCEPTION 'Cannot restore archived orders in 0009_stage3c_orders: non-zero orphaned reserved_quantity detected in inventory_records.';
                END IF;

                -- Validate archived reservation metadata before mutating inventory
                EXECUTE format($q$
                    SELECT COUNT(*) FROM %s a
                    WHERE (a.status = 'CONFIRMED' AND a.reservation_status = 'RESERVED'
                           AND (a.inventory_record_id IS NULL OR a.reserved_quantity <= 0))
                       OR (a.status = 'CONFIRMED' AND a.reservation_status = 'RELEASED')
                       OR (a.reservation_status = 'NOT_APPLICABLE'
                           AND (a.inventory_record_id IS NOT NULL OR a.reserved_quantity <> 0))
                $q$, v_archive) INTO v_bad_count;
                IF v_bad_count > 0 THEN
                    RAISE EXCEPTION 'Cannot restore archived orders in 0009_stage3c_orders: inconsistent reservation metadata detected.';
                END IF;

                -- Validate archived active reservations have valid inventory records and sufficient available stock
                EXECUTE format($q$
                    WITH active_res AS (
                        SELECT inventory_record_id, SUM(reserved_quantity) AS total_reserved
                        FROM %s
                        WHERE status = 'CONFIRMED'
                          AND reservation_status = 'RESERVED'
                        GROUP BY inventory_record_id
                    )
                    SELECT COUNT(*)
                    FROM active_res ar
                    LEFT JOIN %I.inventory_records ir ON ir.id = ar.inventory_record_id
                    WHERE ir.id IS NULL
                       OR ir.reserved_quantity <> 0
                       OR ir.available_quantity < ar.total_reserved
                       OR ir.reserved_quantity + ar.total_reserved > 100000000
                $q$, v_archive, v_schema) INTO v_bad_count;
                IF v_bad_count > 0 THEN
                    RAISE EXCEPTION 'Cannot restore archived orders in 0009_stage3c_orders: insufficient available stock, non-zero reserved balance, or missing inventory record to re-reserve active orders.';
                END IF;

                -- Re-apply exact active stock reservations before restoring archived order records
                EXECUTE format($q$
                    WITH active_res AS (
                        SELECT inventory_record_id, SUM(reserved_quantity) AS total_reserved
                        FROM %s
                        WHERE status = 'CONFIRMED'
                          AND reservation_status = 'RESERVED'
                        GROUP BY inventory_record_id
                    )
                    UPDATE %I.inventory_records ir
                    SET available_quantity = ir.available_quantity - active_res.total_reserved,
                        reserved_quantity = ir.reserved_quantity + active_res.total_reserved,
                        updated_at = now()
                    FROM active_res
                    WHERE ir.id = active_res.inventory_record_id
                $q$, v_archive, v_schema);

                -- Restore all archived orders with exact IDs, snapshots, status history, and idempotency keys
                EXECUTE format($q$
                    INSERT INTO %I.orders (
                        id, order_number, quotation_id, rfq_id, buyer_id, supplier_id,
                        product_id, inventory_record_id, product_name_snapshot,
                        product_sku_snapshot, unit_of_measure_snapshot, ordered_quantity,
                        unit_price_pkr, total_price_pkr, currency, delivery_lead_time_days,
                        delivery_city, delivery_address, buyer_notes, reserved_quantity,
                        reservation_status, reserved_at, reservation_released_at, status,
                        confirmed_at, cancelled_at, cancelled_by_role, cancellation_reason,
                        idempotency_key, created_at, updated_at
                    )
                    SELECT
                        id, order_number, quotation_id, rfq_id, buyer_id, supplier_id,
                        product_id, inventory_record_id, product_name_snapshot,
                        product_sku_snapshot, unit_of_measure_snapshot, ordered_quantity,
                        unit_price_pkr, total_price_pkr, currency, delivery_lead_time_days,
                        delivery_city, delivery_address, buyer_notes, reserved_quantity,
                        reservation_status, reserved_at, reservation_released_at, status,
                        confirmed_at, cancelled_at, cancelled_by_role, cancellation_reason,
                        idempotency_key, created_at, updated_at
                    FROM %s
                $q$, v_schema, v_archive);

                EXECUTE format('DROP TABLE %s', v_archive);
            ELSE
                -- Fresh upgrade without archive: verify no orphaned reserved balances exist in inventory_records
                EXECUTE format('LOCK TABLE %I.inventory_records IN SHARE MODE', v_schema);
                EXECUTE format(
                    'SELECT COUNT(*) FROM %I.inventory_records WHERE reserved_quantity <> 0',
                    v_schema
                ) INTO v_bad_count;
                IF v_bad_count > 0 THEN
                    RAISE EXCEPTION 'Cannot upgrade to 0009_stage3c_orders: non-zero orphaned reserved_quantity detected in inventory_records.';
                END IF;
            END IF;
        END
        $stage3c_up$;
        """
    )


def downgrade() -> None:
    # Enforce READ COMMITTED before taking locks or establishing any archive snapshot so
    # transactions running under REPEATABLE READ / SERIALIZABLE cannot silently drop
    # concurrently committed orders via a stale snapshot.
    op.execute(
        """
        DO $stage3c_iso$
        BEGIN
            IF current_setting('transaction_isolation') <> 'read committed' THEN
                RAISE EXCEPTION 'Migration 0009_stage3c_orders downgrade requires READ COMMITTED transaction isolation (current: %) so archived snapshots include all committed orders after acquiring table locks.',
                    current_setting('transaction_isolation');
            END IF;
        END
        $stage3c_iso$;
        """
    )

    # Acquire table locks in deterministic global order (orders -> inventory_records)
    # so no concurrent placement/cancellation can race between validation, archiving,
    # stock restoration, and DROP TABLE.
    op.execute("LOCK TABLE orders, inventory_records IN ACCESS EXCLUSIVE MODE;")

    op.execute(
        """
        DO $stage3c_down$
        DECLARE
            v_schema TEXT := current_schema();
            v_archive TEXT := format('%I.orders_0009_archive', v_schema);
            v_bad_count BIGINT;
            v_has_orders BOOLEAN;
        BEGIN
            -- 1. Validate order-level reservation invariants (never silently clamp corrupted data)
            EXECUTE format($q$
                SELECT COUNT(*) FROM %I.orders o
                WHERE (o.status = 'CONFIRMED' AND o.reservation_status = 'RESERVED'
                       AND (o.inventory_record_id IS NULL OR o.reserved_quantity <= 0))
                   OR (o.status = 'CONFIRMED' AND o.reservation_status = 'RELEASED')
                   OR (o.reservation_status = 'NOT_APPLICABLE'
                       AND (o.inventory_record_id IS NOT NULL OR o.reserved_quantity <> 0))
            $q$, v_schema) INTO v_bad_count;
            IF v_bad_count > 0 THEN
                RAISE EXCEPTION 'Cannot downgrade migration 0009_stage3c_orders: inconsistent order reservation metadata detected.';
            END IF;

            -- 2. Validate exact aggregate active reservations against inventory_records.reserved_quantity & capacity
            EXECUTE format($q$
                WITH active_res AS (
                    SELECT inventory_record_id, SUM(reserved_quantity) AS total_reserved
                    FROM %I.orders
                    WHERE status = 'CONFIRMED'
                      AND reservation_status = 'RESERVED'
                    GROUP BY inventory_record_id
                )
                SELECT COUNT(*)
                FROM active_res ar
                FULL OUTER JOIN %I.inventory_records ir ON ir.id = ar.inventory_record_id
                WHERE (ar.inventory_record_id IS NOT NULL AND ir.id IS NULL)
                   OR (ir.id IS NOT NULL AND ir.reserved_quantity <> COALESCE(ar.total_reserved, 0))
                   OR (ir.id IS NOT NULL AND ar.total_reserved IS NOT NULL
                       AND ir.available_quantity + ar.total_reserved > 100000000)
            $q$, v_schema, v_schema) INTO v_bad_count;
            IF v_bad_count > 0 THEN
                RAISE EXCEPTION 'Cannot downgrade migration 0009_stage3c_orders: inventory_records.reserved_quantity does not match aggregate active order reservations.';
            END IF;

            -- 3. Preserve order, status, commercial snapshot, and idempotency history in active-schema archive
            EXECUTE format('SELECT EXISTS (SELECT 1 FROM %I.orders)', v_schema) INTO v_has_orders;
            IF v_has_orders THEN
                IF to_regclass(v_archive) IS NOT NULL THEN
                    RAISE EXCEPTION 'Cannot downgrade migration 0009_stage3c_orders: archive table orders_0009_archive already exists in active schema.';
                END IF;
                EXECUTE format('CREATE TABLE %s AS SELECT * FROM %I.orders', v_archive, v_schema);
            END IF;

            -- 4. Restore exact active reserved quantities back to inventory_records (no silent clamping)
            EXECUTE format($q$
                WITH active_res AS (
                    SELECT inventory_record_id, SUM(reserved_quantity) AS total_reserved
                    FROM %I.orders
                    WHERE status = 'CONFIRMED'
                      AND reservation_status = 'RESERVED'
                    GROUP BY inventory_record_id
                )
                UPDATE %I.inventory_records ir
                SET available_quantity = ir.available_quantity + active_res.total_reserved,
                    reserved_quantity = ir.reserved_quantity - active_res.total_reserved,
                    updated_at = now()
                FROM active_res
                WHERE ir.id = active_res.inventory_record_id
            $q$, v_schema, v_schema);
        END
        $stage3c_down$;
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
