"""Stage 3C Pydantic v2 schemas for Bulk Orders & Atomic Inventory Reservation."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _reject_nul_chars(value: str) -> None:
    if "\x00" in value:
        raise ValueError("Text fields cannot contain NUL characters.")


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    _reject_nul_chars(value)
    cleaned = value.strip()
    return cleaned or None


class OrderCreateRequest(BaseModel):
    """Buyer-supplied delivery metadata ONLY. Prices, quantities, totals, and terms are never accepted from clients."""

    model_config = ConfigDict(extra="forbid")

    delivery_city: str | None = Field(default=None, max_length=100)
    delivery_address: str | None = Field(default=None, max_length=500)
    buyer_notes: str | None = Field(default=None, max_length=1000)

    @field_validator("delivery_city", "delivery_address", "buyer_notes", mode="before")
    @classmethod
    def clean_optional_fields(cls, value: str | None) -> str | None:
        if isinstance(value, str):
            return _clean_optional_text(value)
        return value


class OrderCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=1000)

    @field_validator("reason", mode="before")
    @classmethod
    def clean_reason(cls, value: str | None) -> str | None:
        if isinstance(value, str):
            return _clean_optional_text(value)
        return value


class OrderDetailResponse(BaseModel):
    id: UUID
    order_number: str
    quotation_id: UUID
    quotation_number: str
    rfq_id: UUID
    rfq_number: str
    buyer_id: UUID
    buyer_company_name: str
    buyer_city: str | None
    supplier_id: UUID
    supplier_company_name: str
    supplier_city: str | None
    product_id: UUID
    inventory_record_id: UUID | None
    product_name_snapshot: str
    product_sku_snapshot: str | None
    unit_of_measure_snapshot: str
    ordered_quantity: int
    unit_price_pkr: Decimal
    total_price_pkr: Decimal
    currency: str
    delivery_lead_time_days: int
    delivery_city: str | None
    delivery_address: str | None
    buyer_notes: str | None
    reserved_quantity: int
    reservation_status: str
    reserved_at: datetime | None
    reservation_released_at: datetime | None
    status: str
    confirmed_at: datetime
    cancelled_at: datetime | None
    cancelled_by_role: str | None
    cancellation_reason: str | None
    created_at: datetime
    updated_at: datetime


class PaginatedOrderResponse(BaseModel):
    items: list[OrderDetailResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
