"""Supplier business profile and dashboard schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.schemas.auth import normalize_optional_str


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
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Must contain at least 2 non-whitespace characters.")
        return cleaned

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


class SupplierDashboardMetrics(BaseModel):
    profile_completion_percent: int
    verification_status: str
    registered_buyers_count: int
    total_listed_products: int
    pending_quotations: int
    total_received_orders: int


class SupplierDashboardResponse(BaseModel):
    user_id: UUID
    full_name: str
    email: str
    role: str
    profile: SupplierProfileResponse
    metrics: SupplierDashboardMetrics
