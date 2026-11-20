"""Administrator dashboard and directory schemas."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class AdminBuyerRecord(BaseModel):
    user_id: UUID
    email: str
    full_name: str
    is_active: bool
    company_name: str | None = None
    industry: str | None = None
    phone: str | None = None
    city: str | None = None
    country: str | None = None
    created_at: datetime
    last_login_at: datetime | None = None


class AdminSupplierRecord(BaseModel):
    user_id: UUID
    email: str
    full_name: str
    is_active: bool
    company_name: str | None = None
    business_type: str | None = None
    registration_number: str | None = None
    verification_status: str | None = None
    phone: str | None = None
    city: str | None = None
    country: str | None = None
    created_at: datetime
    last_login_at: datetime | None = None


class AdminMetrics(BaseModel):
    total_users: int
    total_buyers: int
    total_suppliers: int
    total_admins: int
    active_users: int
    pending_supplier_verifications: int


class AdminDashboardResponse(BaseModel):
    metrics: AdminMetrics
    buyers: list[AdminBuyerRecord]
    suppliers: list[AdminSupplierRecord]
