"""Authentication endpoints: buyer/supplier registration, login, logout, current user."""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_token_payload
from app.core import rate_limit
from app.core.logging_config import log_structured_event
from app.core.rate_limit import get_client_ip, login_rate_limiter, registration_rate_limiter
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
auth_logger = logging.getLogger("app.auth")


def _enforce_registration_rate_limit(request: Request) -> None:
    client_ip = get_client_ip(request)
    settings = rate_limit.get_settings()
    allowed, retry_after = registration_rate_limiter.consume(
        client_ip,
        max_attempts=settings.REGISTER_RATE_LIMIT_MAX_ATTEMPTS,
        window_seconds=settings.REGISTER_RATE_LIMIT_WINDOW_SECONDS,
    )
    if not allowed:
        log_structured_event(
            auth_logger,
            logging.WARNING,
            "auth_register_rate_limited",
            client_ip=client_ip,
            outcome="blocked",
            reason="too_many_registration_attempts",
            retry_after_seconds=retry_after,
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many registration attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )


@router.post(
    "/register/buyer",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_buyer(
    request: Request,
    payload: BuyerRegisterRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Register a new BUYER account and associated buyer profile."""
    _enforce_registration_rate_limit(request)
    response = auth_service.register_buyer(db, payload)
    log_structured_event(
        auth_logger,
        logging.INFO,
        "auth_register_succeeded",
        user_id=str(response.user.id),
        role=response.user.role,
        outcome="created",
    )
    return response


@router.post(
    "/register/supplier",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def register_supplier(
    request: Request,
    payload: SupplierRegisterRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Register a new SUPPLIER account and associated business profile."""
    _enforce_registration_rate_limit(request)
    response = auth_service.register_supplier(db, payload)
    log_structured_event(
        auth_logger,
        logging.INFO,
        "auth_register_succeeded",
        user_id=str(response.user.id),
        role=response.user.role,
        outcome="created",
    )
    return response


@router.post("/login", response_model=TokenResponse)
def login(
    request: Request,
    payload: LoginRequest,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Authenticate an existing buyer, supplier, or administrator with atomic rate limiting."""
    client_ip = get_client_ip(request)
    allowed, retry_after, reservation_id = login_rate_limiter.acquire(client_ip, payload.email)
    if not allowed or reservation_id is None:
        log_structured_event(
            auth_logger,
            logging.WARNING,
            "auth_login_rate_limited",
            client_ip=client_ip,
            outcome="blocked",
            reason="too_many_failed_attempts",
            retry_after_seconds=retry_after,
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    settled = False
    try:
        response = auth_service.authenticate_user(db, payload)
        login_rate_limiter.settle_success(client_ip, payload.email, reservation_id)
        settled = True
    except HTTPException as exc:
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            login_rate_limiter.settle_failure(client_ip, payload.email, reservation_id)
            settled = True
            log_structured_event(
                auth_logger,
                logging.WARNING,
                "auth_login_failed",
                client_ip=client_ip,
                outcome="denied",
                reason="invalid_credentials",
            )
        elif exc.status_code == status.HTTP_403_FORBIDDEN:
            login_rate_limiter.settle_failure(client_ip, payload.email, reservation_id)
            settled = True
            log_structured_event(
                auth_logger,
                logging.WARNING,
                "auth_login_failed",
                client_ip=client_ip,
                outcome="denied",
                reason="inactive_account",
            )
        else:
            login_rate_limiter.settle_release(client_ip, payload.email, reservation_id)
            settled = True
        raise
    finally:
        if not settled:
            login_rate_limiter.settle_release(client_ip, payload.email, reservation_id)

    log_structured_event(
        auth_logger,
        logging.INFO,
        "auth_login_succeeded",
        user_id=str(response.user.id),
        role=response.user.role,
        outcome="authenticated",
    )
    return response


@router.post("/logout", response_model=LogoutResponse)
def logout(
    token_payload: dict[str, Any] = Depends(get_token_payload),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> LogoutResponse:
    """Revoke the current JWT access token server-side."""
    auth_service.logout_user(db, token_payload, current_user)
    log_structured_event(
        auth_logger,
        logging.INFO,
        "auth_logout_succeeded",
        user_id=str(current_user.id),
        role=current_user.role_name,
        outcome="revoked",
    )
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
