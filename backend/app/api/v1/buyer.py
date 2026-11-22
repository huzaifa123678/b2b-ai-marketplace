"""Buyer dashboard, profile management, and Stage 3A RFQ endpoints."""

from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.core.exact_json import ExactDecimalAPIRoute
from app.db.session import get_db
from app.models import QuotationStatus, RFQStatus, RoleName, User
from app.schemas.buyer import (
    BuyerDashboardResponse,
    BuyerProfileResponse,
    BuyerProfileUpdateRequest,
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
from app.services import profile_service, quotation_service, rfq_service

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
