"""Buyer dashboard, profile management, and Stage 3A RFQ endpoints."""

from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.db.session import get_db
from app.models import RFQStatus, RoleName, User
from app.schemas.buyer import (
    BuyerDashboardResponse,
    BuyerProfileResponse,
    BuyerProfileUpdateRequest,
)
from app.schemas.rfq import (
    PaginatedRFQResponse,
    RFQCreateRequest,
    RFQDetailResponse,
    RFQStatusActionRequest,
)
from app.services import profile_service, rfq_service

router = APIRouter(prefix="/buyer", tags=["Buyer"])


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
