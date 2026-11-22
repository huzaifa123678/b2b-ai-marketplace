"""Stage 3A Request for Quotation (RFQ) ORM model."""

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
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class RFQStatus(str, enum.Enum):
    OPEN = "OPEN"
    QUOTED = "QUOTED"
    ACCEPTED = "ACCEPTED"
    DECLINED = "DECLINED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"


class RFQ(Base, TimestampMixin):
    __tablename__ = "rfqs"
    __table_args__ = (
        CheckConstraint("requested_quantity >= 1", name="ck_rfqs_requested_quantity_positive"),
        CheckConstraint(
            "target_unit_price_pkr IS NULL OR target_unit_price_pkr > 0",
            name="ck_rfqs_target_price_positive",
        ),
        CheckConstraint("currency = 'PKR'", name="ck_rfqs_currency_pkr"),
        CheckConstraint(
            "status IN ('OPEN', 'QUOTED', 'ACCEPTED', 'DECLINED', 'CANCELLED', 'EXPIRED')",
            name="ck_rfqs_valid_status",
        ),
        Index("ix_rfqs_buyer_status_created", "buyer_id", "status", "created_at"),
        Index("ix_rfqs_supplier_status_created", "supplier_id", "status", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    rfq_number: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)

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

    # Immutable product snapshots preserved for B2B auditability
    product_name_snapshot: Mapped[str] = mapped_column(String(200), nullable=False)
    product_sku_snapshot: Mapped[str | None] = mapped_column(String(80), nullable=True)
    unit_of_measure_snapshot: Mapped[str] = mapped_column(String(40), nullable=False)

    requested_quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    target_unit_price_pkr: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(
        String(3),
        default="PKR",
        server_default="PKR",
        nullable=False,
    )
    requirements: Mapped[str] = mapped_column(Text, nullable=False)
    delivery_city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    delivery_address: Mapped[str | None] = mapped_column(Text, nullable=True)
    required_delivery_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    status: Mapped[str] = mapped_column(
        String(20),
        default=RFQStatus.OPEN.value,
        server_default=RFQStatus.OPEN.value,
        nullable=False,
        index=True,
    )
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    buyer = relationship("BuyerProfile")
    supplier = relationship("SupplierProfile")
    product = relationship("Product")
    invited_suppliers = relationship(
        "RFQInvitedSupplier",
        back_populates="rfq",
        cascade="all, delete-orphan",
    )


class RFQInvitedSupplier(Base, TimestampMixin):
    """Explicit supplier eligibility mapping allowing multiple suppliers to quote on one RFQ."""

    __tablename__ = "rfq_invited_suppliers"
    __table_args__ = (
        Index(
            "ix_rfq_invited_suppliers_rfq_supplier",
            "rfq_id",
            "supplier_id",
            unique=True,
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    rfq_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("rfqs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    supplier_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("supplier_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    rfq = relationship("RFQ", back_populates="invited_suppliers")
    supplier = relationship("SupplierProfile")
