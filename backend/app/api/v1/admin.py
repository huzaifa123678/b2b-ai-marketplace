"""Administrator dashboard and registered buyers/suppliers directory endpoints."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.db.session import get_db
from app.models import RoleName, User
from app.schemas.admin import (
    AdminBuyerRecord,
    AdminDashboardResponse,
    AdminSupplierRecord,
)
from app.services import admin_service

router = APIRouter(prefix="/admin", tags=["Admin"])


@router.get("/dashboard", response_model=AdminDashboardResponse)
def admin_dashboard(
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> AdminDashboardResponse:
    return admin_service.get_admin_dashboard(db)


@router.get("/buyers", response_model=list[AdminBuyerRecord])
def admin_list_buyers(
    search: str | None = Query(default=None, max_length=100),
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> list[AdminBuyerRecord]:
    return admin_service.list_buyers(db, search=search)


@router.get("/suppliers", response_model=list[AdminSupplierRecord])
def admin_list_suppliers(
    search: str | None = Query(default=None, max_length=100),
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> list[AdminSupplierRecord]:
    return admin_service.list_suppliers(db, search=search)
