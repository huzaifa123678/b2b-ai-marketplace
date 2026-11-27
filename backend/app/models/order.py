"""Stage 3C & 3D Bulk Order ORM models with immutable commercial snapshots, inventory reservation, and audit tracking."""

from datetime import datetime
from decimal import Decimal
import enum
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class OrderStatus(str, enum.Enum):
    CONFIRMED = "CONFIRMED"
    PROCESSING = "PROCESSING"
    SHIPPED = "SHIPPED"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class ReservationStatus(str, enum.Enum):
    RESERVED = "RESERVED"
    RELEASED = "RELEASED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


class Order(Base, TimestampMixin):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("ordered_quantity >= 1", name="ck_orders_ordered_quantity_positive"),
        CheckConstraint(
            "reserved_quantity >= 0 AND reserved_quantity <= ordered_quantity",
            name="ck_orders_reserved_quantity_bounds",
        ),
        CheckConstraint("unit_price_pkr > 0", name="ck_orders_unit_price_positive"),
        CheckConstraint("total_price_pkr > 0", name="ck_orders_total_price_positive"),
        CheckConstraint("currency = 'PKR'", name="ck_orders_currency_pkr"),
        CheckConstraint(
            "delivery_lead_time_days >= 1 AND delivery_lead_time_days <= 365",
            name="ck_orders_delivery_days_range",
        ),
        CheckConstraint(
            "status IN ('CONFIRMED', 'PROCESSING', 'SHIPPED', 'DELIVERED', 'CANCELLED')",
            name="ck_orders_valid_status",
        ),
        CheckConstraint(
            "reservation_status IN ('RESERVED', 'RELEASED', 'NOT_APPLICABLE')",
            name="ck_orders_valid_reservation_status",
        ),
        CheckConstraint(
            "cancelled_by_role IS NULL OR cancelled_by_role IN ('BUYER', 'SUPPLIER')",
            name="ck_orders_valid_cancelled_by_role",
        ),
        Index(
            "ix_orders_buyer_idempotency_key",
            "buyer_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
        Index("ix_orders_buyer_status_created", "buyer_id", "status", "created_at"),
        Index("ix_orders_supplier_status_created", "supplier_id", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    order_number: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)

    quotation_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("quotations.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False,
        index=True,
    )
    rfq_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("rfqs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    buyer_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("buyer_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    supplier_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("supplier_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    product_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    inventory_record_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("inventory_records.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    # Immutable commercial agreement snapshots copied strictly from the ACCEPTED quotation
    product_name_snapshot: Mapped[str] = mapped_column(String(200), nullable=False)
    product_sku_snapshot: Mapped[str | None] = mapped_column(String(80), nullable=True)
    unit_of_measure_snapshot: Mapped[str] = mapped_column(String(40), nullable=False)

    ordered_quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price_pkr: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total_price_pkr: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3),
        default="PKR",
        server_default="PKR",
        nullable=False,
    )
    delivery_lead_time_days: Mapped[int] = mapped_column(Integer, nullable=False)

    delivery_city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    delivery_address: Mapped[str | None] = mapped_column(String(500), nullable=True)
    buyer_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Atomic inventory reservation tracking
    reserved_quantity: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )
    reservation_status: Mapped[str] = mapped_column(
        String(20),
        default=ReservationStatus.RESERVED.value,
        server_default=ReservationStatus.RESERVED.value,
        nullable=False,
    )
    reserved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reservation_released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Lifecycle, fulfillment tracking & idempotency
    status: Mapped[str] = mapped_column(
        String(20),
        default=OrderStatus.CONFIRMED.value,
        server_default=OrderStatus.CONFIRMED.value,
        nullable=False,
        index=True,
    )
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    processing_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    shipped_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    carrier_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    tracking_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    shipment_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by_role: Mapped[str | None] = mapped_column(String(20), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)

    quotation = relationship("Quotation")
    rfq = relationship("RFQ")
    buyer = relationship("BuyerProfile")
    supplier = relationship("SupplierProfile")
    product = relationship("Product")
    inventory_record = relationship("InventoryRecord")
    status_events = relationship(
        "OrderStatusEvent",
        order_by="OrderStatusEvent.created_at.asc(), OrderStatusEvent.id.asc()",
    )


class OrderStatusEvent(Base):
    """Immutable audit log of every order status transition."""

    __tablename__ = "order_status_events"
    __table_args__ = (
        CheckConstraint(
            "from_status IS NULL OR from_status IN ('CONFIRMED', 'PROCESSING', 'SHIPPED', 'DELIVERED', 'CANCELLED')",
            name="ck_order_status_events_valid_from_status",
        ),
        CheckConstraint(
            "to_status IN ('CONFIRMED', 'PROCESSING', 'SHIPPED', 'DELIVERED', 'CANCELLED')",
            name="ck_order_status_events_valid_to_status",
        ),
        CheckConstraint(
            "actor_role IN ('BUYER', 'SUPPLIER', 'SYSTEM')",
            name="ck_order_status_events_valid_actor_role",
        ),
        Index("ix_order_status_events_order_created", "order_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("orders.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(20), nullable=False)
    actor_user_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    carrier_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    tracking_number: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
