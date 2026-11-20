"""Administrator dashboard, user directories, and Stage 2 product/category controls."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.db.session import get_db
from app.models import RoleName, User
from app.schemas.admin import (
    AdminBuyerRecord,
    AdminDashboardResponse,
    AdminSupplierRecord,
)
from app.schemas.marketplace import (
    AdminCatalogOverviewResponse,
    AdminProductStatusUpdateRequest,
    CategoryCreateRequest,
    CategoryResponse,
    CategoryUpdateRequest,
    ProductDetailResponse,
)
from app.services import admin_service, marketplace_service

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


# ---------------------------------------------------------------------------
# Stage 2: Admin Product & Category Administration
# ---------------------------------------------------------------------------


@router.get("/products", response_model=AdminCatalogOverviewResponse)
def admin_list_products(
    q: str | None = Query(default=None, max_length=150),
    category_id: UUID | None = Query(default=None),
    supplier_id: UUID | None = Query(default=None),
    status_filter: str = Query(default="all", pattern="^(all|active|inactive)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> AdminCatalogOverviewResponse:
    return marketplace_service.get_admin_catalog_overview(
        db,
        q=q,
        category_id=category_id,
        supplier_id=supplier_id,
        status_filter=status_filter,
        page=page,
        page_size=page_size,
    )


@router.patch("/products/{product_id}/status", response_model=ProductDetailResponse)
def admin_toggle_product_status(
    product_id: UUID,
    payload: AdminProductStatusUpdateRequest,
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> ProductDetailResponse:
    return marketplace_service.admin_update_product_status(
        db,
        product_id,
        is_active=payload.is_active,
    )


@router.get("/categories", response_model=list[CategoryResponse])
def admin_list_categories(
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> list[CategoryResponse]:
    return marketplace_service.list_categories(db, include_inactive=True)


@router.post(
    "/categories",
    response_model=CategoryResponse,
    status_code=status.HTTP_201_CREATED,
)
def admin_create_category(
    payload: CategoryCreateRequest,
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> CategoryResponse:
    return marketplace_service.create_category(db, payload)


@router.put("/categories/{category_id}", response_model=CategoryResponse)
def admin_update_category(
    category_id: UUID,
    payload: CategoryUpdateRequest,
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> CategoryResponse:
    return marketplace_service.update_category(db, category_id, payload)
