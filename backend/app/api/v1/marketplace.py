"""Marketplace catalog browsing, search, bulk pricing, storefronts, and safe image serving."""

from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse
from pydantic import AfterValidator
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.uploads import resolve_stored_image_path
from app.core.validation import reject_nul_chars_optional
from app.db.session import get_db
from app.models import User
from app.schemas.marketplace import (
    PaginatedProductsResponse,
    PriceCalculationRequest,
    PriceCalculationResponse,
    ProductDetailResponse,
    PublicSupplierStorefrontResponse,
    PublicSupplierSummary,
)
from app.services import marketplace_service

router = APIRouter(prefix="/marketplace", tags=["Marketplace"])


@router.get("/products", response_model=PaginatedProductsResponse)
def list_marketplace_products(
    q: Annotated[str | None, Query(max_length=150), AfterValidator(reject_nul_chars_optional)] = None,
    category_id: UUID | None = Query(default=None),
    subcategory_id: UUID | None = Query(default=None),
    supplier_id: UUID | None = Query(default=None),
    min_price: Decimal | None = Query(
        default=None,
        ge=Decimal("0"),
        le=Decimal("9999999999.99"),
        allow_inf_nan=False,
    ),
    max_price: Decimal | None = Query(
        default=None,
        ge=Decimal("0"),
        le=Decimal("9999999999.99"),
        allow_inf_nan=False,
    ),
    sort_by: str = Query(default="newest", pattern="^(newest|price_asc|price_desc|name_asc)$"),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=12, ge=1, le=50),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedProductsResponse:
    """Browse active, in-stock products available for purchase."""
    return marketplace_service.browse_marketplace_products(
        db,
        q=q,
        category_id=category_id,
        subcategory_id=subcategory_id,
        supplier_id=supplier_id,
        min_price=min_price,
        max_price=max_price,
        sort_by=sort_by,
        page=page,
        page_size=page_size,
    )


@router.get("/products/{product_id}", response_model=ProductDetailResponse)
def get_marketplace_product(
    product_id: UUID,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProductDetailResponse:
    """Retrieve detail for an active, in-stock product."""
    return marketplace_service.get_marketplace_product_detail(db, product_id)


@router.post(
    "/products/{product_id}/calculate-price",
    response_model=PriceCalculationResponse,
)
def calculate_product_bulk_price(
    product_id: UUID,
    payload: PriceCalculationRequest,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PriceCalculationResponse:
    """Compute exact PKR unit price and total amount on the backend using Decimal arithmetic."""
    return marketplace_service.calculate_bulk_price(db, product_id, payload.quantity)


@router.get("/suppliers", response_model=list[PublicSupplierSummary])
def list_marketplace_suppliers(
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[PublicSupplierSummary]:
    """List public supplier summaries for marketplace filtering."""
    return marketplace_service.list_public_suppliers(db)


@router.get("/suppliers/{supplier_id}", response_model=PublicSupplierStorefrontResponse)
def get_marketplace_supplier_storefront(
    supplier_id: UUID,
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PublicSupplierStorefrontResponse:
    """Return a supplier's public-safe storefront profile and available products."""
    return marketplace_service.get_public_supplier_storefront(db, supplier_id)


@router.get("/images/{image_id}")
def serve_product_image(
    image_id: UUID,
    db: Session = Depends(get_db),
) -> FileResponse:
    """Serve a validated product image strictly by UUID only when its listing is buyer-visible.

    Uses `Cache-Control: no-store` so takedowns/suspensions take effect immediately.
    """
    image = marketplace_service.get_buyer_visible_image(db, image_id)
    file_path = resolve_stored_image_path(image.storage_filename)
    ext = file_path.suffix or ".bin"
    return FileResponse(
        path=file_path,
        media_type=image.content_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'inline; filename="product-{image.id}{ext}"',
            "Cache-Control": "no-store",
        },
    )
