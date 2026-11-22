"""Stage 3B Supplier Quotation ORM model."""

from datetime import date, datetime
from decimal import Decimal
import enum
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class QuotationStatus(str, enum.Enum):
    PENDING = "PENDING"
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    WITHDRAWN = "WITHDRAWN"
    EXPIRED = "EXPIRED"


class Quotation(Base, TimestampMixin):
    __tablename__ = "quotations"
    __table_args__ = (
        CheckConstraint("quoted_quantity >= 1", name="ck_quotations_quoted_quantity_positive"),
        CheckConstraint("unit_price_pkr > 0", name="ck_quotations_unit_price_positive"),
        CheckConstraint("total_price_pkr > 0", name="ck_quotations_total_price_positive"),
        CheckConstraint("currency = 'PKR'", name="ck_quotations_currency_pkr"),
        CheckConstraint(
            "delivery_lead_time_days >= 1 AND delivery_lead_time_days <= 365",
            name="ck_quotations_delivery_days_range",
        ),
        CheckConstraint(
            "status IN ('PENDING', 'ACCEPTED', 'REJECTED', 'WITHDRAWN', 'EXPIRED')",
            name="ck_quotations_valid_status",
        ),
        Index(
            "ix_quotations_one_pending_per_rfq_supplier",
            "rfq_id",
            "supplier_id",
            unique=True,
            postgresql_where=text("status = 'PENDING'"),
        ),
        Index(
            "ix_quotations_one_accepted_per_rfq",
            "rfq_id",
            unique=True,
            postgresql_where=text("status = 'ACCEPTED'"),
        ),
        Index("ix_quotations_buyer_status_created", "buyer_id", "status", "created_at"),
        Index("ix_quotations_supplier_status_created", "supplier_id", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    quotation_number: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)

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

    # Immutable agreement / product snapshots preserved for Stage 3C order creation
    product_name_snapshot: Mapped[str] = mapped_column(String(200), nullable=False)
    product_sku_snapshot: Mapped[str | None] = mapped_column(String(80), nullable=True)
    unit_of_measure_snapshot: Mapped[str] = mapped_column(String(40), nullable=False)

    quoted_quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price_pkr: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    total_price_pkr: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    currency: Mapped[str] = mapped_column(
        String(3),
        default="PKR",
        server_default="PKR",
        nullable=False,
    )
    delivery_lead_time_days: Mapped[int] = mapped_column(Integer, nullable=False)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    supplier_notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(
        String(20),
        default=QuotationStatus.PENDING.value,
        server_default=QuotationStatus.PENDING.value,
        nullable=False,
        index=True,
    )
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    rfq = relationship("RFQ")
    buyer = relationship("BuyerProfile")
    supplier = relationship("SupplierProfile")
    product = relationship("Product")
