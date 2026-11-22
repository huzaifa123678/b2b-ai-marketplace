"""Stage 3B Pydantic v2 schemas for Supplier Quotations and Buyer decisions."""

from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

MAX_UNIT_PRICE_PKR = Decimal("999999999.99")
MAX_TOTAL_PRICE_PKR = Decimal("999999999999.99")
TWO_PLACES = Decimal("0.01")


def _reject_nul_chars(value: str) -> None:
    if "\x00" in value:
        raise ValueError("Text fields cannot contain NUL characters.")


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    _reject_nul_chars(value)
    cleaned = value.strip()
    return cleaned or None


class QuotationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quoted_quantity: StrictInt = Field(ge=1, le=10_000_000)
    unit_price_pkr: Decimal
    delivery_lead_time_days: StrictInt = Field(ge=1, le=365)
    valid_until: date | None = Field(default=None)
    supplier_notes: str | None = Field(default=None, max_length=2000)

    @field_validator("supplier_notes", mode="before")
    @classmethod
    def validate_notes(cls, value: str | None) -> str | None:
        if isinstance(value, str):
            return _clean_optional_text(value)
        return value

    @field_validator("unit_price_pkr", mode="before")
    @classmethod
    def reject_float_or_bool_unit_price(cls, value: object) -> object:
        if isinstance(value, (bool, float)):
            raise ValueError("Unit price must be provided with exact decimal precision.")
        return value

    @field_validator("unit_price_pkr")
    @classmethod
    def validate_unit_price(cls, value: Decimal) -> Decimal:
        if not value.is_finite():
            raise ValueError("Unit price must be a valid finite decimal amount.")
        if value <= Decimal("0"):
            raise ValueError("Unit price must be greater than zero.")
        if value > MAX_UNIT_PRICE_PKR:
            raise ValueError("Unit price exceeds the maximum allowed PKR amount.")
        exponent = value.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -2:
            raise ValueError("Unit price supports at most 2 decimal places.")
        return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)

    @field_validator("valid_until")
    @classmethod
    def validate_valid_until(cls, value: date | None) -> date | None:
        if value is None:
            return None
        today = date.today()
        if value < today:
            raise ValueError("Quotation validity date cannot be in the past.")
        if value > today + timedelta(days=365):
            raise ValueError("Quotation validity date cannot exceed 365 days from today.")
        return value

    @model_validator(mode="after")
    def validate_total_bounds(self) -> "QuotationCreateRequest":
        total = (self.unit_price_pkr * Decimal(self.quoted_quantity)).quantize(
            TWO_PLACES, rounding=ROUND_HALF_UP
        )
        if total > MAX_TOTAL_PRICE_PKR:
            raise ValueError("Calculated total quotation amount exceeds the maximum allowed limit.")
        return self


class QuotationDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=1000)

    @field_validator("reason", mode="before")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        if isinstance(value, str):
            return _clean_optional_text(value)
        return value


class QuotationDetailResponse(BaseModel):
    id: UUID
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
    product_name_snapshot: str
    product_sku_snapshot: str | None
    unit_of_measure_snapshot: str
    quoted_quantity: int
    unit_price_pkr: Decimal
    total_price_pkr: Decimal
    currency: str
    delivery_lead_time_days: int
    valid_until: date | None
    supplier_notes: str | None
    status: str
    is_expired: bool
    decision_reason: str | None
    accepted_at: datetime | None
    rejected_at: datetime | None
    is_catalog_backed: bool | None = None
    order_id: UUID | None = None
    order_number: str | None = None
    created_at: datetime
    updated_at: datetime


class PaginatedQuotationResponse(BaseModel):
    items: list[QuotationDetailResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
