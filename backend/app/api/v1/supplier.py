"""Supplier dashboard and company profile management endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.db.session import get_db
from app.models import RoleName, User
from app.schemas.supplier import (
    SupplierDashboardResponse,
    SupplierProfileResponse,
    SupplierProfileUpdateRequest,
)
from app.services import profile_service

router = APIRouter(prefix="/supplier", tags=["Supplier"])


@router.get("/dashboard", response_model=SupplierDashboardResponse)
def supplier_dashboard(
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> SupplierDashboardResponse:
    return profile_service.get_supplier_dashboard(db, current_user)


@router.get("/profile", response_model=SupplierProfileResponse)
def get_supplier_profile(
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> SupplierProfileResponse:
    return profile_service.get_own_supplier_profile(db, current_user)


@router.put("/profile", response_model=SupplierProfileResponse)
def update_supplier_profile(
    payload: SupplierProfileUpdateRequest,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> SupplierProfileResponse:
    return profile_service.update_own_supplier_profile(db, current_user, payload)


@router.get("/profiles/{user_id}", response_model=SupplierProfileResponse)
def get_supplier_profile_by_id(
    user_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SupplierProfileResponse:
    """Explicitly enforces cross-user business profile isolation (owner or ADMIN only)."""
    return profile_service.get_supplier_profile_by_user_id(db, user_id, current_user)
