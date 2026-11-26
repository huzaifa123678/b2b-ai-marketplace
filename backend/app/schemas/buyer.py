"""Buyer profile and Stage 4 dashboard schemas."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.validation import reject_nul_chars
from app.schemas.auth import normalize_optional_str


class BuyerProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    full_name: str
    email: str
    company_name: str
    industry: str | None = None
    phone: str | None = None
    website: str | None = None
    tax_id: str | None = None
    address: str | None = None
    city: str | None = None
    country: str | None = None
    procurement_notes: str | None = None
    created_at: datetime
    updated_at: datetime


class BuyerProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    company_name: str | None = Field(default=None, min_length=2, max_length=200)
    industry: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=40)
    website: str | None = Field(default=None, max_length=255)
    tax_id: str | None = Field(default=None, max_length=80)
    address: str | None = Field(default=None, max_length=1000)
    city: str | None = Field(default=None, max_length=100)
    country: str | None = Field(default=None, max_length=100)
    procurement_notes: str | None = Field(default=None, max_length=2000)

    @field_validator("full_name", "company_name")
    @classmethod
    def strip_non_empty(cls, value: str | None) -> str | None:
        if value is None:
            return None
        reject_nul_chars(value)
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Must contain at least 2 non-whitespace characters.")
        return cleaned

    @field_validator("industry", "phone", "website", "tax_id", "address", "city", "country", "procurement_notes")
    @classmethod
    def strip_optional(cls, value: str | None) -> str | None:
        return normalize_optional_str(value)


class OrderStatusBucket(BaseModel):
    status: str
    count: int


class MonthlyOrderTrendPoint(BaseModel):
    month: str
    label: str
    order_count: int
    order_value_pkr: Decimal


class BuyerDashboardRFQItem(BaseModel):
    id: UUID
    rfq_number: str
    product_name_snapshot: str
    requested_quantity: int
    unit_of_measure_snapshot: str
    status: str
    quotation_count: int
    created_at: datetime


class BuyerDashboardQuotationItem(BaseModel):
    id: UUID
    quotation_number: str
    rfq_id: UUID
    rfq_number: str
    supplier_company_name: str
    product_name_snapshot: str
    quoted_quantity: int
    total_price_pkr: Decimal
    delivery_lead_time_days: int
    status: str
    created_at: datetime


class BuyerDashboardOrderItem(BaseModel):
    id: UUID
    order_number: str
    product_name_snapshot: str
    supplier_company_name: str
    ordered_quantity: int
    unit_of_measure_snapshot: str
    total_price_pkr: Decimal
    status: str
    carrier_name: str | None = None
    tracking_number: str | None = None
    created_at: datetime
    updated_at: datetime


class BuyerDashboardMetrics(BaseModel):
    profile_completion_percent: int
    available_suppliers_count: int
    total_placed_orders: int
    pending_orders: int
    completed_orders: int
    received_quotations: int
    # Stage 4 expanded KPIs
    total_rfqs: int = 0
    active_rfqs: int = 0
    orders_in_progress: int = 0
    delivered_orders: int = 0
    cancelled_orders: int = 0
    total_order_value_pkr: Decimal = Decimal("0.00")


class BuyerDashboardResponse(BaseModel):
    user_id: UUID
    full_name: str
    email: str
    role: str
    profile: BuyerProfileResponse
    metrics: BuyerDashboardMetrics
    recent_rfqs: list[BuyerDashboardRFQItem] = Field(default_factory=list)
    recent_quotations: list[BuyerDashboardQuotationItem] = Field(default_factory=list)
    recent_orders: list[BuyerDashboardOrderItem] = Field(default_factory=list)
    order_status_distribution: list[OrderStatusBucket] = Field(default_factory=list)
    monthly_order_trends: list[MonthlyOrderTrendPoint] = Field(default_factory=list)
