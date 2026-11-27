"""Supplier dashboard, profile, product catalog, bulk pricing, inventory, and image endpoints."""

import logging
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, status
from fastapi.responses import FileResponse
from pydantic import AfterValidator
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_current_user, get_token_payload, require_roles
from app.core import rate_limit
from app.core.exact_json import ExactDecimalAPIRoute
from app.core.logging_config import log_structured_event
from app.core.rate_limit import get_client_ip, upload_rate_limiter
from app.core.uploads import (
    parse_bounded_image_upload,
    resolve_stored_image_path,
    upload_concurrency_slot,
)
from app.core.validation import reject_nul_chars_optional
from app.db.session import get_db
from app.models import OrderStatus, QuotationStatus, RFQStatus, RoleName, User
from app.schemas.marketplace import (
    InventoryUpdateRequest,
    PaginatedProductsResponse,
    PricingTiersReplaceRequest,
    ProductCreateRequest,
    ProductDetailResponse,
    ProductImageResponse,
    ProductUpdateRequest,
    SupplierInventoryDashboardResponse,
)
from app.schemas.order import (
    OrderCancelRequest,
    OrderDeliverRequest,
    OrderDetailResponse,
    OrderProcessingRequest,
    OrderShipRequest,
    PaginatedOrderResponse,
)
from app.schemas.quotation import (
    PaginatedQuotationResponse,
    QuotationCreateRequest,
    QuotationDetailResponse,
)
from app.schemas.rfq import (
    PaginatedRFQResponse,
    RFQDetailResponse,
    RFQStatusActionRequest,
)
from app.schemas.supplier import (
    SupplierDashboardResponse,
    SupplierProfileResponse,
    SupplierProfileUpdateRequest,
)
from app.services import (
    marketplace_service,
    order_service,
    profile_service,
    quotation_service,
    rfq_service,
)

router = APIRouter(prefix="/supplier", tags=["Supplier"], route_class=ExactDecimalAPIRoute)
supplier_logger = logging.getLogger("app")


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


# ---------------------------------------------------------------------------
# Stage 2: Supplier Product, Pricing Tier, Inventory, and Image Endpoints
# ---------------------------------------------------------------------------


@router.get("/products", response_model=PaginatedProductsResponse)
def list_own_products(
    q: Annotated[str | None, Query(max_length=150), AfterValidator(reject_nul_chars_optional)] = None,
    status_filter: str = Query(default="all", pattern="^(all|active|inactive)$"),
    stock_status: str = Query(default="all", pattern="^(all|in_stock|low_stock|out_of_stock)$"),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> PaginatedProductsResponse:
    return marketplace_service.list_supplier_products(
        db,
        current_user,
        q=q,
        status_filter=status_filter,
        stock_status=stock_status,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/products",
    response_model=ProductDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_product(
    payload: ProductCreateRequest,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> ProductDetailResponse:
    return marketplace_service.create_supplier_product(db, current_user, payload)


@router.get("/products/{product_id}", response_model=ProductDetailResponse)
def get_own_product(
    product_id: UUID,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> ProductDetailResponse:
    return marketplace_service.get_supplier_product(db, current_user, product_id)


@router.put("/products/{product_id}", response_model=ProductDetailResponse)
def update_own_product(
    product_id: UUID,
    payload: ProductUpdateRequest,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> ProductDetailResponse:
    return marketplace_service.update_supplier_product(db, current_user, product_id, payload)


@router.delete("/products/{product_id}", response_model=ProductDetailResponse)
def deactivate_own_product(
    product_id: UUID,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> ProductDetailResponse:
    """Safely deactivate a supplier's own product so it is removed from buyer browsing."""
    return marketplace_service.deactivate_supplier_product(db, current_user, product_id)


@router.put("/products/{product_id}/pricing-tiers", response_model=ProductDetailResponse)
def set_product_pricing_tiers(
    product_id: UUID,
    payload: PricingTiersReplaceRequest,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> ProductDetailResponse:
    return marketplace_service.replace_product_pricing_tiers(
        db,
        current_user,
        product_id,
        payload.tiers,
    )


@router.put("/products/{product_id}/inventory", response_model=ProductDetailResponse)
def update_own_product_inventory(
    product_id: UUID,
    payload: InventoryUpdateRequest,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> ProductDetailResponse:
    return marketplace_service.update_product_inventory(db, current_user, product_id, payload)


@router.get("/inventory", response_model=SupplierInventoryDashboardResponse)
def supplier_inventory_dashboard(
    stock_status: str = Query(default="all", pattern="^(all|in_stock|low_stock|out_of_stock)$"),
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> SupplierInventoryDashboardResponse:
    return marketplace_service.get_supplier_inventory_dashboard(
        db,
        current_user,
        stock_status=stock_status,
    )


@router.post(
    "/products/{product_id}/images",
    response_model=ProductImageResponse,
    status_code=status.HTTP_201_CREATED,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["file"],
                        "properties": {"file": {"type": "string", "format": "binary"}},
                    }
                }
            },
        }
    },
)
async def upload_product_image(
    request: Request,
    product_id: UUID,
    token_payload: dict[str, Any] = Depends(get_token_payload),
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> ProductImageResponse:
    """Enforce auth, release auth DB tx, run off-loop rate limit + bounded streaming, and revalidate under lock before commit."""
    client_ip = get_client_ip(request)
    settings = rate_limit.get_settings()
    user_max = settings.UPLOAD_RATE_LIMIT_MAX_ATTEMPTS
    ip_max = getattr(settings, "UPLOAD_RATE_LIMIT_IP_MAX_ATTEMPTS", max(user_max * 2, user_max))
    window_seconds = settings.UPLOAD_RATE_LIMIT_WINDOW_SECONDS

    # Capture scalar auth context and immediately release the authentication DB transaction
    # BEFORE any potentially blocking rate-limit check, semaphore wait, streaming, or decoding.
    user_id = current_user.id
    user_role = current_user.role_name
    token_jti = str(token_payload["jti"])
    token_exp = float(token_payload["exp"])
    db.rollback()

    allowed, retry_after = await run_in_threadpool(
        upload_rate_limiter.consume_multi,
        [
            (f"user:{user_id}", user_max, window_seconds),
            (f"ip:{client_ip}", ip_max, window_seconds),
        ],
    )
    if not allowed:
        log_structured_event(
            supplier_logger,
            logging.WARNING,
            "supplier_upload_rate_limited",
            user_id=str(user_id),
            role=user_role,
            client_ip=client_ip,
            outcome="blocked",
            reason="too_many_upload_attempts",
            retry_after_seconds=retry_after,
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many image upload attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    async with upload_concurrency_slot():
        # Verify ownership in an independent short-lived worker DB session (closed before I/O)
        await marketplace_service.precheck_supplier_product_upload_access(user_id, product_id)

        # parse_bounded_image_upload establishes one unified monotonic deadline and attaches it
        # onto the returned UploadFile so validate_and_reencode_product_image shares the budget.
        upload = await parse_bounded_image_upload(request)
        try:
            return await marketplace_service.upload_supplier_product_image(
                user_id,
                product_id,
                upload,
                token_jti=token_jti,
                token_exp=token_exp,
                skip_precheck=True,
            )
        finally:
            await upload.close()


@router.get("/products/{product_id}/images/{image_id}/content")
def preview_own_product_image(
    product_id: UUID,
    image_id: UUID,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> FileResponse:
    """Protected owner-only image preview (works even when listing is inactive, OOS, or suspended)."""
    image = marketplace_service.get_supplier_owned_image(db, current_user, product_id, image_id)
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


@router.delete(
    "/products/{product_id}/images/{image_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_product_image(
    product_id: UUID,
    image_id: UUID,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> None:
    marketplace_service.delete_supplier_product_image(db, current_user, product_id, image_id)


# ---------------------------------------------------------------------------
# Stage 3A: Supplier Incoming RFQ Endpoints
# ---------------------------------------------------------------------------


@router.get("/rfqs", response_model=PaginatedRFQResponse)
def list_incoming_rfqs(
    rfq_status: RFQStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> PaginatedRFQResponse:
    return rfq_service.list_supplier_rfqs(
        db,
        current_user,
        status_filter=rfq_status.value if rfq_status is not None else None,
        page=page,
        page_size=page_size,
    )


@router.get("/rfqs/{rfq_id}", response_model=RFQDetailResponse)
def get_incoming_rfq(
    rfq_id: UUID,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> RFQDetailResponse:
    return rfq_service.get_supplier_rfq(db, current_user, rfq_id)


@router.post("/rfqs/{rfq_id}/decline", response_model=RFQDetailResponse)
def decline_incoming_rfq(
    rfq_id: UUID,
    payload: RFQStatusActionRequest | None = Body(default=None),
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> RFQDetailResponse:
    return rfq_service.decline_supplier_rfq(db, current_user, rfq_id, payload)


# ---------------------------------------------------------------------------
# Stage 3B: Supplier Quotation Endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/rfqs/{rfq_id}/quotations",
    response_model=QuotationDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def submit_quotation_for_rfq(
    rfq_id: UUID,
    payload: QuotationCreateRequest,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> QuotationDetailResponse:
    return quotation_service.submit_supplier_quotation(db, current_user, rfq_id, payload)


@router.get("/quotations", response_model=PaginatedQuotationResponse)
def list_own_quotations(
    quotation_status: QuotationStatus | None = Query(default=None, alias="status"),
    rfq_id: UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> PaginatedQuotationResponse:
    return quotation_service.list_supplier_quotations(
        db,
        current_user,
        status_filter=quotation_status.value if quotation_status is not None else None,
        rfq_id=rfq_id,
        page=page,
        page_size=page_size,
    )


@router.get("/quotations/{quotation_id}", response_model=QuotationDetailResponse)
def get_own_quotation(
    quotation_id: UUID,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> QuotationDetailResponse:
    return quotation_service.get_supplier_quotation(db, current_user, quotation_id)


# ---------------------------------------------------------------------------
# Stage 3C & 3D: Supplier Bulk Order & Fulfillment Tracking Endpoints
# ---------------------------------------------------------------------------


@router.get("/orders", response_model=PaginatedOrderResponse)
def list_received_orders(
    order_status: OrderStatus | None = Query(default=None, alias="status"),
    q: Annotated[str | None, Query(max_length=120), AfterValidator(reject_nul_chars_optional)] = None,
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> PaginatedOrderResponse:
    return order_service.list_supplier_orders(
        db,
        current_user,
        status_filter=order_status.value if order_status is not None else None,
        q=q,
        page=page,
        page_size=page_size,
    )


@router.get("/orders/{order_id}", response_model=OrderDetailResponse)
def get_received_order(
    order_id: UUID,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> OrderDetailResponse:
    return order_service.get_supplier_order(db, current_user, order_id)


@router.post("/orders/{order_id}/process", response_model=OrderDetailResponse)
def start_received_order_processing(
    order_id: UUID,
    payload: OrderProcessingRequest | None = Body(default=None),
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> OrderDetailResponse:
    return order_service.start_supplier_order_processing(db, current_user, order_id, payload)


@router.post("/orders/{order_id}/ship", response_model=OrderDetailResponse)
def ship_received_order(
    order_id: UUID,
    payload: OrderShipRequest,
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> OrderDetailResponse:
    return order_service.ship_supplier_order(db, current_user, order_id, payload)


@router.post("/orders/{order_id}/deliver", response_model=OrderDetailResponse)
def deliver_received_order(
    order_id: UUID,
    payload: OrderDeliverRequest | None = Body(default=None),
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> OrderDetailResponse:
    return order_service.deliver_supplier_order(db, current_user, order_id, payload)


@router.post("/orders/{order_id}/cancel", response_model=OrderDetailResponse)
def cancel_received_order(
    order_id: UUID,
    payload: OrderCancelRequest | None = Body(default=None),
    current_user: User = Depends(require_roles(RoleName.SUPPLIER)),
    db: Session = Depends(get_db),
) -> OrderDetailResponse:
    return order_service.cancel_supplier_order(db, current_user, order_id, payload)
