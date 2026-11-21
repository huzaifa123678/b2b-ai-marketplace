"""Quantity-based bulk pricing tier ORM model."""

from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, ForeignKey, Integer, Numeric, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class ProductPricingTier(Base, TimestampMixin):
    __tablename__ = "product_pricing_tiers"
    __table_args__ = (
        UniqueConstraint("product_id", "min_quantity", name="uq_pricing_tiers_product_min_qty"),
        CheckConstraint("min_quantity >= 1", name="ck_pricing_tiers_min_qty_positive"),
        CheckConstraint(
            "max_quantity IS NULL OR max_quantity >= min_quantity",
            name="ck_pricing_tiers_max_gte_min",
        ),
        CheckConstraint("unit_price_pkr > 0", name="ck_pricing_tiers_unit_price_positive"),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    product_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("products.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    min_quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    max_quantity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    unit_price_pkr: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)

    product = relationship("Product", back_populates="pricing_tiers")
