"""Buyer profile and dashboard schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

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
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Must contain at least 2 non-whitespace characters.")
        return cleaned

    @field_validator("industry", "phone", "website", "tax_id", "address", "city", "country", "procurement_notes")
    @classmethod
    def strip_optional(cls, value: str | None) -> str | None:
        return normalize_optional_str(value)


class BuyerDashboardMetrics(BaseModel):
    profile_completion_percent: int
    available_suppliers_count: int
    total_placed_orders: int
    pending_orders: int
    completed_orders: int
    received_quotations: int


class BuyerDashboardResponse(BaseModel):
    user_id: UUID
    full_name: str
    email: str
    role: str
    profile: BuyerProfileResponse
    metrics: BuyerDashboardMetrics
