"""Supplier business profile and Stage 4 dashboard schemas."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator

from app.core.validation import reject_nul_chars
from app.schemas.auth import normalize_optional_str
from app.schemas.buyer import MonthlyOrderTrendPoint, OrderStatusBucket


class SupplierProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    full_name: str
    email: str
    company_name: str
    business_type: str | None = None
    registration_number: str | None = None
    tax_id: str | None = None
    description: str | None = None
    phone: str | None = None
    contact_email: str | None = None
    website: str | None = None
    address: str | None = None
    city: str | None = None
    country: str | None = None
    verification_status: str
    created_at: datetime
    updated_at: datetime


class SupplierProfileUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(default=None, min_length=2, max_length=150)
    company_name: str | None = Field(default=None, min_length=2, max_length=200)
    business_type: str | None = Field(default=None, max_length=80)
    registration_number: str | None = Field(default=None, max_length=100)
    tax_id: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=2000)
    phone: str | None = Field(default=None, max_length=40)
    contact_email: EmailStr | None = None
    website: str | None = Field(default=None, max_length=255)
    address: str | None = Field(default=None, max_length=1000)
    city: str | None = Field(default=None, max_length=100)
    country: str | None = Field(default=None, max_length=100)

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

    @field_validator("contact_email", mode="before")
    @classmethod
    def coerce_empty_contact_email_to_none(cls, value: object) -> object:
        if value is None:
            return None
        if isinstance(value, str):
            reject_nul_chars(value)
            cleaned = value.strip()
            return cleaned if cleaned else None
        return value

    @field_validator("contact_email")
    @classmethod
    def normalize_contact_email(cls, value: EmailStr | None) -> str | None:
        if value is None:
            return None
        return str(value).strip().lower()

    @field_validator(
        "business_type",
        "registration_number",
        "tax_id",
        "description",
        "phone",
        "website",
        "address",
        "city",
        "country",
    )
    @classmethod
    def strip_optional(cls, value: str | None) -> str | None:
        return normalize_optional_str(value)

    @model_validator(mode="after")
    def reject_explicit_null_on_required_fields(self) -> "SupplierProfileUpdateRequest":
        for field_name in ("full_name", "company_name"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"Field '{field_name}' cannot be null.")
        return self


class SupplierDashboardProductItem(BaseModel):
    id: UUID
    name: str
    sku: str | None = None
    is_active: bool
    is_admin_suspended: bool
    base_price_pkr: Decimal
    available_quantity: int
    reserved_quantity: int
    low_stock_threshold: int
    is_low_stock: bool


class SupplierDashboardRFQItem(BaseModel):
    id: UUID
    rfq_number: str
    buyer_company_name: str
    product_name_snapshot: str
    requested_quantity: int
    unit_of_measure_snapshot: str
    delivery_city: str | None = None
    status: str
    has_submitted_quotation: bool
    created_at: datetime


class SupplierDashboardQuotationItem(BaseModel):
    id: UUID
    quotation_number: str
    rfq_id: UUID
    rfq_number: str
    buyer_company_name: str
    product_name_snapshot: str
    quoted_quantity: int
    total_price_pkr: Decimal
    delivery_lead_time_days: int
    status: str
    created_at: datetime


class SupplierDashboardOrderItem(BaseModel):
    id: UUID
    order_number: str
    buyer_company_name: str
    product_name_snapshot: str
    ordered_quantity: int
    unit_of_measure_snapshot: str
    total_price_pkr: Decimal
    status: str
    carrier_name: str | None = None
    tracking_number: str | None = None
    created_at: datetime
    updated_at: datetime


class SupplierDashboardMetrics(BaseModel):
    profile_completion_percent: int
    verification_status: str
    registered_buyers_count: int
    total_listed_products: int
    pending_quotations: int
    total_received_orders: int
    # Stage 4 expanded KPIs
    active_listings_count: int = 0
    available_inventory_units: int = 0
    reserved_inventory_units: int = 0
    low_stock_products_count: int = 0
    rfqs_received_count: int = 0
    pending_rfqs_count: int = 0
    quotations_submitted_count: int = 0
    quotations_accepted_count: int = 0
    orders_requiring_action: int = 0
    delivered_orders: int = 0
    cancelled_orders: int = 0
    confirmed_order_value_pkr: Decimal = Decimal("0.00")


class SupplierDashboardResponse(BaseModel):
    user_id: UUID
    full_name: str
    email: str
    role: str
    profile: SupplierProfileResponse
    metrics: SupplierDashboardMetrics
    recent_products: list[SupplierDashboardProductItem] = Field(default_factory=list)
    low_stock_alerts: list[SupplierDashboardProductItem] = Field(default_factory=list)
    rfq_opportunities: list[SupplierDashboardRFQItem] = Field(default_factory=list)
    recent_quotations: list[SupplierDashboardQuotationItem] = Field(default_factory=list)
    recent_orders: list[SupplierDashboardOrderItem] = Field(default_factory=list)
    order_status_distribution: list[OrderStatusBucket] = Field(default_factory=list)
    monthly_order_trends: list[MonthlyOrderTrendPoint] = Field(default_factory=list)
