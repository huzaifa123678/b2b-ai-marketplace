"""Buyer dashboard and profile management endpoints."""

from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_roles
from app.db.session import get_db
from app.models import RoleName, User
from app.schemas.buyer import (
    BuyerDashboardResponse,
    BuyerProfileResponse,
    BuyerProfileUpdateRequest,
)
from app.services import profile_service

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
