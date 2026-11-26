"""Administrator dashboard, user directories, and Stage 2 product/category controls."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from fastapi.responses import FileResponse
from pydantic import AfterValidator
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.uploads import resolve_stored_image_path
from app.core.validation import reject_nul_chars_optional
from app.db.session import get_db
from app.models import OrderStatus, QuotationStatus, RFQStatus, RoleName, User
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
from app.schemas.order import PaginatedOrderResponse
from app.schemas.quotation import PaginatedQuotationResponse
from app.schemas.rfq import PaginatedRFQResponse
from app.services import (
    admin_service,
    marketplace_service,
    order_service,
    quotation_service,
    rfq_service,
)

router = APIRouter(prefix="/admin", tags=["Admin"])


@router.get("/dashboard", response_model=AdminDashboardResponse)
def admin_dashboard(
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> AdminDashboardResponse:
    return admin_service.get_admin_dashboard(db)


@router.get("/buyers", response_model=list[AdminBuyerRecord])
def admin_list_buyers(
    response: Response,
    search: Annotated[str | None, Query(max_length=100), AfterValidator(reject_nul_chars_optional)] = None,
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=100_000),
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> list[AdminBuyerRecord]:
    records, total = admin_service.list_buyers_bounded(db, search=search, limit=limit, offset=offset)
    response.headers["X-Total-Count"] = str(total)
    return records


@router.get("/suppliers", response_model=list[AdminSupplierRecord])
def admin_list_suppliers(
    response: Response,
    search: Annotated[str | None, Query(max_length=100), AfterValidator(reject_nul_chars_optional)] = None,
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=100_000),
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> list[AdminSupplierRecord]:
    records, total = admin_service.list_suppliers_bounded(db, search=search, limit=limit, offset=offset)
    response.headers["X-Total-Count"] = str(total)
    return records


# ---------------------------------------------------------------------------
# Stage 2: Admin Product & Category Administration
# ---------------------------------------------------------------------------


@router.get("/products", response_model=AdminCatalogOverviewResponse)
def admin_list_products(
    q: Annotated[str | None, Query(max_length=150), AfterValidator(reject_nul_chars_optional)] = None,
    category_id: UUID | None = Query(default=None),
    supplier_id: UUID | None = Query(default=None),
    status_filter: str = Query(default="all", pattern="^(all|active|inactive|suspended)$"),
    page: int = Query(default=1, ge=1, le=100_000),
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
def admin_toggle_product_moderation(
    product_id: UUID,
    payload: AdminProductStatusUpdateRequest,
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> ProductDetailResponse:
    """Admin-only product suspension / reinstatement."""
    return marketplace_service.admin_update_product_moderation(
        db,
        product_id,
        is_suspended=payload.is_suspended,
        reason=payload.reason,
    )


@router.get("/products/{product_id}/images/{image_id}/content")
def admin_preview_product_image(
    product_id: UUID,
    image_id: UUID,
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Protected admin-only preview of any product image, including suspended listings."""
    image = marketplace_service.get_admin_product_image(db, product_id, image_id)
    file_path = resolve_stored_image_path(image.storage_filename)
    ext = file_path.suffix or ".bin"
    return FileResponse(
        path=file_path,
        media_type=image.content_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'inline; filename="product-{image.id}{ext}"',
            "Cache-Control": "private, no-store",
        },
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


# ---------------------------------------------------------------------------
# Stage 3A: Admin Platform RFQ Read-Only Overview
# ---------------------------------------------------------------------------


@router.get("/rfqs", response_model=PaginatedRFQResponse)
def admin_list_rfqs(
    rfq_status: RFQStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=20, ge=1, le=50),
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> PaginatedRFQResponse:
    return rfq_service.list_admin_rfqs(
        db,
        status_filter=rfq_status.value if rfq_status is not None else None,
        page=page,
        page_size=page_size,
    )


# ---------------------------------------------------------------------------
# Stage 3B: Admin Platform Quotation Read-Only Overview
# ---------------------------------------------------------------------------


@router.get("/quotations", response_model=PaginatedQuotationResponse)
def admin_list_quotations(
    quotation_status: QuotationStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=20, ge=1, le=50),
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> PaginatedQuotationResponse:
    return quotation_service.list_admin_quotations(
        db,
        status_filter=quotation_status.value if quotation_status is not None else None,
        page=page,
        page_size=page_size,
    )


# ---------------------------------------------------------------------------
# Stage 3C: Admin Platform Order Read-Only Overview
# ---------------------------------------------------------------------------


@router.get("/orders", response_model=PaginatedOrderResponse)
def admin_list_orders(
    order_status: OrderStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=20, ge=1, le=50),
    _admin: User = Depends(require_roles(RoleName.ADMIN)),
    db: Session = Depends(get_db),
) -> PaginatedOrderResponse:
    return order_service.list_admin_orders(
        db,
        status_filter=order_status.value if order_status is not None else None,
        page=page,
        page_size=page_size,
    )
