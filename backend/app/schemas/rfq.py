"""Stage 3A Pydantic v2 schemas for Request for Quotation (RFQ)."""

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator


def _reject_nul_chars(value: str) -> None:
    if "\x00" in value:
        raise ValueError("Text fields cannot contain NUL characters.")


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    _reject_nul_chars(value)
    cleaned = value.strip()
    return cleaned or None


class RFQCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: UUID
    requested_quantity: StrictInt = Field(ge=1, le=10_000_000)
    target_unit_price_pkr: Decimal | None = Field(default=None)
    requirements: str = Field(min_length=10, max_length=2000)
    delivery_city: str | None = Field(default=None, max_length=100)
    delivery_address: str | None = Field(default=None, max_length=500)
    required_delivery_date: date | None = Field(default=None)
    invited_supplier_ids: list[UUID] | None = Field(default=None, max_length=20)

    @field_validator("target_unit_price_pkr", mode="before")
    @classmethod
    def reject_float_or_bool_target_price(cls, value: object) -> object:
        if isinstance(value, (bool, float)):
            raise ValueError("Target unit price must be provided with exact decimal precision.")
        return value

    @field_validator("requirements")
    @classmethod
    def validate_requirements(cls, value: str) -> str:
        _reject_nul_chars(value)
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("Requirements must be at least 10 characters long.")
        return cleaned

    @field_validator("delivery_city", "delivery_address", mode="before")
    @classmethod
    def strip_optional_fields(cls, value: str | None) -> str | None:
        if isinstance(value, str):
            return _clean_optional_text(value)
        return value

    @field_validator("target_unit_price_pkr")
    @classmethod
    def validate_target_price(cls, value: Decimal | None) -> Decimal | None:
        if value is None:
            return None
        if not value.is_finite():
            raise ValueError("Target unit price must be a valid finite amount.")
        if value <= Decimal("0"):
            raise ValueError("Target unit price must be greater than zero.")
        if value > Decimal("999999999.99"):
            raise ValueError("Target unit price exceeds the maximum allowed amount.")
        exponent = value.as_tuple().exponent
        if isinstance(exponent, int) and exponent < -2:
            raise ValueError("Target unit price supports at most 2 decimal places.")
        return value

    @field_validator("required_delivery_date")
    @classmethod
    def validate_delivery_date(cls, value: date | None) -> date | None:
        if value is not None and value < date.today():
            raise ValueError("Required delivery date cannot be in the past.")
        return value


class RFQStatusActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=1000)

    @field_validator("reason", mode="before")
    @classmethod
    def strip_reason(cls, value: str | None) -> str | None:
        if isinstance(value, str):
            return _clean_optional_text(value)
        return value


class RFQInviteSuppliersRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    supplier_ids: list[UUID] = Field(min_length=1, max_length=20)


class RFQDetailResponse(BaseModel):
    id: UUID
    rfq_number: str
    buyer_id: UUID
    buyer_company_name: str
    buyer_city: str | None
    supplier_id: UUID
    supplier_company_name: str
    supplier_city: str | None
    eligible_supplier_ids: list[UUID] = Field(default_factory=list)
    can_decline: bool | None = None
    has_active_quotation: bool | None = None
    product_id: UUID
    product_name_snapshot: str
    product_sku_snapshot: str | None
    unit_of_measure_snapshot: str
    requested_quantity: int
    target_unit_price_pkr: Decimal | None
    currency: str
    requirements: str
    delivery_city: str | None
    delivery_address: str | None
    required_delivery_date: date | None
    status: str
    status_reason: str | None
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PaginatedRFQResponse(BaseModel):
    items: list[RFQDetailResponse]
    total: int
    page: int
    page_size: int
    total_pages: int
