"""Authentication endpoints: buyer/supplier registration, login, logout, current user."""

from typing import Any

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_token_payload
from app.db.session import get_db
from app.models import User
from app.schemas.auth import (
    BuyerRegisterRequest,
    LoginRequest,
    LogoutResponse,
    SupplierRegisterRequest,
    TokenResponse,
    UserSummary,
)
from app.services import auth_service

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post(
    "/register/buyer",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_buyer(
    payload: BuyerRegisterRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Register a new BUYER account and associated buyer profile."""
    return auth_service.register_buyer(db, payload)


@router.post(
    "/register/supplier",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_supplier(
    payload: SupplierRegisterRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Register a new SUPPLIER account and associated business profile."""
    return auth_service.register_supplier(db, payload)


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Authenticate an existing buyer, supplier, or administrator."""
    return auth_service.authenticate_user(db, payload)


@router.post("/logout", response_model=LogoutResponse)
def logout(
    token_payload: dict[str, Any] = Depends(get_token_payload),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LogoutResponse:
    """Revoke the current JWT access token server-side."""
    auth_service.logout_user(db, token_payload, current_user)
    return LogoutResponse(message="Logged out successfully.")


@router.get("/me", response_model=UserSummary)
def get_me(current_user: User = Depends(get_current_user)) -> UserSummary:
    """Return the authenticated user's identity and role."""
    return UserSummary(
        id=current_user.id,
        email=current_user.email,
        full_name=current_user.full_name,
        role=current_user.role_name,
        is_active=current_user.is_active,
        created_at=current_user.created_at,
        last_login_at=current_user.last_login_at,
    )
