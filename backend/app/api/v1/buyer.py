"""Buyer dashboard, profile management, and Stage 3A/3B/3C RFQ, Quotation & Order endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Header, Query, Response, status
from pydantic import AfterValidator
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.core.exact_json import ExactDecimalAPIRoute
from app.core.validation import reject_nul_chars_optional
from app.db.session import get_db
from app.models import OrderStatus, QuotationStatus, RFQStatus, RoleName, User
from app.schemas.buyer import (
    BuyerDashboardResponse,
    BuyerProfileResponse,
    BuyerProfileUpdateRequest,
)
from app.schemas.order import (
    OrderCancelRequest,
    OrderCreateRequest,
    OrderDetailResponse,
    PaginatedOrderResponse,
)
from app.schemas.quotation import (
    PaginatedQuotationResponse,
    QuotationDecisionRequest,
    QuotationDetailResponse,
)
from app.schemas.rfq import (
    PaginatedRFQResponse,
    RFQCreateRequest,
    RFQDetailResponse,
    RFQInviteSuppliersRequest,
    RFQStatusActionRequest,
)
from app.services import order_service, profile_service, quotation_service, rfq_service

router = APIRouter(prefix="/buyer", tags=["Buyer"], route_class=ExactDecimalAPIRoute)


@router.get("/dashboard", response_model=BuyerDashboardResponse)
def buyer_dashboard(
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> BuyerDashboardResponse:
    return profile_service.get_buyer_dashboard(db, current_user)


@router.get("/profile", response_model=BuyerProfileResponse)
def get_buyer_profile(
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> BuyerProfileResponse:
    return profile_service.get_own_buyer_profile(db, current_user)


@router.put("/profile", response_model=BuyerProfileResponse)
def update_buyer_profile(
    payload: BuyerProfileUpdateRequest,
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> BuyerProfileResponse:
    return profile_service.update_own_buyer_profile(db, current_user, payload)


@router.get("/profiles/{user_id}", response_model=BuyerProfileResponse)
def get_buyer_profile_by_id(
    user_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> BuyerProfileResponse:
    """Explicitly enforces cross-user profile isolation (owner or ADMIN only)."""
    return profile_service.get_buyer_profile_by_user_id(db, user_id, current_user)


# ---------------------------------------------------------------------------
# Stage 3A: Buyer RFQ Endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/rfqs",
    response_model=RFQDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_rfq(
    payload: RFQCreateRequest,
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> RFQDetailResponse:
    return rfq_service.create_buyer_rfq(db, current_user, payload)


@router.get("/rfqs", response_model=PaginatedRFQResponse)
def list_own_rfqs(
    rfq_status: RFQStatus | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> PaginatedRFQResponse:
    return rfq_service.list_buyer_rfqs(
        db,
        current_user,
        status_filter=rfq_status.value if rfq_status is not None else None,
        page=page,
        page_size=page_size,
    )


@router.get("/rfqs/{rfq_id}", response_model=RFQDetailResponse)
def get_own_rfq(
    rfq_id: UUID,
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> RFQDetailResponse:
    return rfq_service.get_buyer_rfq(db, current_user, rfq_id)


@router.post("/rfqs/{rfq_id}/cancel", response_model=RFQDetailResponse)
def cancel_own_rfq(
    rfq_id: UUID,
    payload: RFQStatusActionRequest | None = Body(default=None),
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> RFQDetailResponse:
    return rfq_service.cancel_buyer_rfq(db, current_user, rfq_id, payload)


@router.post("/rfqs/{rfq_id}/invite-suppliers", response_model=RFQDetailResponse)
def invite_suppliers_to_own_rfq(
    rfq_id: UUID,
    payload: RFQInviteSuppliersRequest,
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> RFQDetailResponse:
    return rfq_service.invite_suppliers_to_rfq(db, current_user, rfq_id, payload)


# ---------------------------------------------------------------------------
# Stage 3B: Buyer Quotation Review & Decision Endpoints
# ---------------------------------------------------------------------------


@router.get("/quotations", response_model=PaginatedQuotationResponse)
def list_received_quotations(
    quotation_status: QuotationStatus | None = Query(default=None, alias="status"),
    rfq_id: UUID | None = Query(default=None),
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> PaginatedQuotationResponse:
    return quotation_service.list_buyer_quotations(
        db,
        current_user,
        status_filter=quotation_status.value if quotation_status is not None else None,
        rfq_id=rfq_id,
        page=page,
        page_size=page_size,
    )


@router.get("/quotations/{quotation_id}", response_model=QuotationDetailResponse)
def get_received_quotation(
    quotation_id: UUID,
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> QuotationDetailResponse:
    return quotation_service.get_buyer_quotation(db, current_user, quotation_id)


@router.post("/quotations/{quotation_id}/accept", response_model=QuotationDetailResponse)
def accept_received_quotation(
    quotation_id: UUID,
    payload: QuotationDecisionRequest | None = Body(default=None),
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> QuotationDetailResponse:
    return quotation_service.accept_buyer_quotation(db, current_user, quotation_id, payload)


@router.post("/quotations/{quotation_id}/reject", response_model=QuotationDetailResponse)
def reject_received_quotation(
    quotation_id: UUID,
    payload: QuotationDecisionRequest | None = Body(default=None),
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> QuotationDetailResponse:
    return quotation_service.reject_buyer_quotation(db, current_user, quotation_id, payload)


# ---------------------------------------------------------------------------
# Stage 3C: Buyer Bulk Order & Atomic Inventory Reservation Endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/quotations/{quotation_id}/orders",
    response_model=OrderDetailResponse,
    status_code=status.HTTP_201_CREATED,
)
def place_order_from_quotation(
    quotation_id: UUID,
    response: Response,
    payload: OrderCreateRequest | None = Body(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> OrderDetailResponse:
    order, created = order_service.place_buyer_order(
        db,
        current_user,
        quotation_id,
        payload,
        idempotency_key=idempotency_key,
    )
    response.status_code = status.HTTP_201_CREATED if created else status.HTTP_200_OK
    return order


@router.get("/orders", response_model=PaginatedOrderResponse)
def list_own_orders(
    order_status: OrderStatus | None = Query(default=None, alias="status"),
    q: Annotated[str | None, Query(max_length=120), AfterValidator(reject_nul_chars_optional)] = None,
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> PaginatedOrderResponse:
    return order_service.list_buyer_orders(
        db,
        current_user,
        status_filter=order_status.value if order_status is not None else None,
        q=q,
        page=page,
        page_size=page_size,
    )


@router.get("/orders/{order_id}", response_model=OrderDetailResponse)
def get_own_order(
    order_id: UUID,
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> OrderDetailResponse:
    return order_service.get_buyer_order(db, current_user, order_id)


@router.post("/orders/{order_id}/cancel", response_model=OrderDetailResponse)
def cancel_own_order(
    order_id: UUID,
    payload: OrderCancelRequest | None = Body(default=None),
    current_user: User = Depends(require_roles(RoleName.BUYER)),
    db: Session = Depends(get_db),
) -> OrderDetailResponse:
    return order_service.cancel_buyer_order(db, current_user, order_id, payload)
