"""Stage 3D: Order tracking lifecycle states, shipment details, and immutable status audit log."""

from collections.abc import Sequence
from uuid import uuid4

from alembic import context, op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0010_stage3d_order_tracking"
down_revision: str | None = "0009_stage3c_orders"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ensure_read_committed(conn: sa.Connection) -> None:
    isolation = conn.execute(sa.text("SHOW transaction_isolation")).scalar_one()
    if str(isolation).strip().lower() != "read committed":
        raise RuntimeError(
            "Migration 0010_stage3d_order_tracking requires READ COMMITTED transaction isolation "
            f"(current isolation: {isolation})."
        )


def upgrade() -> None:
    is_offline = context.is_offline_mode()
    conn = None if is_offline else op.get_bind()
    if conn is not None:
        _ensure_read_committed(conn)

    op.add_column("orders", sa.Column("processing_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("orders", sa.Column("shipped_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("orders", sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("orders", sa.Column("carrier_name", sa.String(length=120), nullable=True))
    op.add_column("orders", sa.Column("tracking_number", sa.String(length=120), nullable=True))
    op.add_column("orders", sa.Column("shipment_notes", sa.Text(), nullable=True))

    op.drop_constraint("ck_orders_valid_status", "orders", type_="check")
    op.create_check_constraint(
        "ck_orders_valid_status",
        "orders",
        "status IN ('CONFIRMED', 'PROCESSING', 'SHIPPED', 'DELIVERED', 'CANCELLED')",
    )

    op.create_table(
        "order_status_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("from_status", sa.String(length=20), nullable=True),
        sa.Column("to_status", sa.String(length=20), nullable=False),
        sa.Column("actor_role", sa.String(length=20), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("carrier_name", sa.String(length=120), nullable=True),
        sa.Column("tracking_number", sa.String(length=120), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "from_status IS NULL OR from_status IN ('CONFIRMED', 'PROCESSING', 'SHIPPED', 'DELIVERED', 'CANCELLED')",
            name="ck_order_status_events_valid_from_status",
        ),
        sa.CheckConstraint(
            "to_status IN ('CONFIRMED', 'PROCESSING', 'SHIPPED', 'DELIVERED', 'CANCELLED')",
            name="ck_order_status_events_valid_to_status",
        ),
        sa.CheckConstraint(
            "actor_role IN ('BUYER', 'SUPPLIER', 'SYSTEM')",
            name="ck_order_status_events_valid_actor_role",
        ),
    )
    op.create_index("ix_order_status_events_order_id", "order_status_events", ["order_id"], unique=False)
    op.create_index(
        "ix_order_status_events_order_created",
        "order_status_events",
        ["order_id", "created_at"],
        unique=False,
    )

    # Backfill audit history for pre-existing Stage 3C orders in online mode
    if conn is not None:
        existing_orders = conn.execute(
            sa.text(
                """
                SELECT id, status, confirmed_at, cancelled_at, cancelled_by_role, cancellation_reason
                FROM orders
                """
            )
        ).mappings().all()
        for row in existing_orders:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO order_status_events (
                        id, order_id, from_status, to_status, actor_role, actor_user_id, note, created_at
                    )
                    VALUES (:id, :order_id, NULL, 'CONFIRMED', 'SYSTEM', NULL, :note, :created_at)
                    """
                ),
                {
                    "id": uuid4(),
                    "order_id": row["id"],
                    "note": "Order confirmed (backfilled from Stage 3C).",
                    "created_at": row["confirmed_at"],
                },
            )
            if row["status"] == "CANCELLED":
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO order_status_events (
                            id, order_id, from_status, to_status, actor_role, actor_user_id, note, created_at
                        )
                        VALUES (:id, :order_id, 'CONFIRMED', 'CANCELLED', :actor_role, NULL, :note, :created_at)
                        """
                    ),
                    {
                        "id": uuid4(),
                        "order_id": row["id"],
                        "actor_role": row["cancelled_by_role"] or "SYSTEM",
                        "note": row["cancellation_reason"],
                        "created_at": row["cancelled_at"] or row["confirmed_at"],
                    },
                )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            DO $$
            DECLARE
                iso text;
                non_stage3c_count bigint;
            BEGIN
                iso := lower(trim(current_setting('transaction_isolation')));
                IF iso <> 'read committed' THEN
                    RAISE EXCEPTION
                        'Migration 0010_stage3d_order_tracking requires READ COMMITTED transaction isolation (current isolation: %)',
                        iso;
                END IF;

                LOCK TABLE orders IN SHARE ROW EXCLUSIVE MODE;

                SELECT COUNT(*) INTO non_stage3c_count
                FROM orders
                WHERE status NOT IN ('CONFIRMED', 'CANCELLED');

                IF non_stage3c_count > 0 THEN
                    RAISE EXCEPTION
                        'Cannot downgrade migration 0010_stage3d_order_tracking while orders exist in Stage 3D fulfillment states (PROCESSING/SHIPPED/DELIVERED): % row(s).',
                        non_stage3c_count;
                END IF;
            END $$;
            """
        )
    )

    op.drop_index("ix_order_status_events_order_created", table_name="order_status_events")
    op.drop_index("ix_order_status_events_order_id", table_name="order_status_events")
    op.drop_table("order_status_events")

    op.drop_constraint("ck_orders_valid_status", "orders", type_="check")
    op.create_check_constraint(
        "ck_orders_valid_status",
        "orders",
        "status IN ('CONFIRMED', 'CANCELLED')",
    )

    op.drop_column("orders", "shipment_notes")
    op.drop_column("orders", "tracking_number")
    op.drop_column("orders", "carrier_name")
    op.drop_column("orders", "delivered_at")
    op.drop_column("orders", "shipped_at")
    op.drop_column("orders", "processing_at")
