"""Authentication, registration, login, and token revocation service."""

from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    hash_password,
    password_needs_rehash,
    verify_password,
)
from app.models import BuyerProfile, RevokedToken, Role, RoleName, SupplierProfile, User
from app.schemas.auth import (
    BuyerRegisterRequest,
    LoginRequest,
    SupplierRegisterRequest,
    TokenResponse,
    UserSummary,
)


def _get_role_or_500(db: Session, role_name: RoleName) -> Role:
    role = db.scalar(select(Role).where(Role.name == role_name.value))
    if role is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Role '{role_name.value}' is not seeded. Run database migrations first.",
        )
    return role


def _to_user_summary(user: User) -> UserSummary:
    return UserSummary(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role_name,
        is_active=user.is_active,
        created_at=user.created_at,
        last_login_at=user.last_login_at,
    )


def _issue_token_response(user: User) -> TokenResponse:
    access_token, _, expires_at = create_access_token(
        subject=str(user.id),
        role=user.role_name,
    )
    return TokenResponse(
        access_token=access_token,
        token_type="bearer",
        expires_at=expires_at,
        user=_to_user_summary(user),
    )


def register_buyer(db: Session, payload: BuyerRegisterRequest) -> TokenResponse:
    existing = db.scalar(select(User).where(User.email == payload.email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        )

    buyer_role = _get_role_or_500(db, RoleName.BUYER)

    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        role_id=buyer_role.id,
        is_active=True,
    )
    user.role = buyer_role

    profile = BuyerProfile(
        user=user,
        company_name=payload.company_name,
        industry=payload.industry,
        phone=payload.phone,
        city=payload.city,
        country=payload.country,
    )

    db.add_all([user, profile])
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        )

    db.refresh(user)
    return _issue_token_response(user)


def register_supplier(db: Session, payload: SupplierRegisterRequest) -> TokenResponse:
    existing = db.scalar(select(User).where(User.email == payload.email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        )

    if payload.registration_number:
        existing_reg = db.scalar(
            select(SupplierProfile).where(
                SupplierProfile.registration_number == payload.registration_number
            )
        )
        if existing_reg is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A supplier with this business registration number already exists.",
            )

    supplier_role = _get_role_or_500(db, RoleName.SUPPLIER)

    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        role_id=supplier_role.id,
        is_active=True,
    )
    user.role = supplier_role

    profile = SupplierProfile(
        user=user,
        company_name=payload.company_name,
        business_type=payload.business_type,
        registration_number=payload.registration_number,
        phone=payload.phone,
        contact_email=payload.email,
        city=payload.city,
        country=payload.country,
        description=payload.description,
        verification_status="PENDING",
    )

    db.add_all([user, profile])
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Duplicate email or business registration number.",
        )

    db.refresh(user)
    return _issue_token_response(user)


def authenticate_user(db: Session, payload: LoginRequest) -> TokenResponse:
    user = db.scalar(select(User).where(User.email == payload.email))
    if user is None:
        # Run constant-work Argon2id verification against dummy hash to prevent timing enumeration
        verify_password(payload.password, DUMMY_PASSWORD_HASH)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account has been deactivated. Contact platform support.",
        )

    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)

    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(user)
    return _issue_token_response(user)


def logout_user(db: Session, token_payload: dict[str, Any], user: User) -> None:
    jti = str(token_payload["jti"])
    exp_ts = int(token_payload["exp"])
    expires_at = datetime.fromtimestamp(exp_ts, tz=timezone.utc)
    now_utc = datetime.now(timezone.utc)

    # Acquire exclusive transaction-scoped advisory lock on this token's jti so logout
    # strictly serializes against upload pre-commit authorization checks (shared lock on same key).
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"auth_token:{jti}"},
    )

    # Atomic idempotent upsert prevents HTTP 500 IntegrityError on concurrent logouts
    db.execute(
        pg_insert(RevokedToken)
        .values(
            jti=jti,
            user_id=user.id,
            expires_at=expires_at,
        )
        .on_conflict_do_nothing(index_elements=[RevokedToken.jti])
    )
    # Opportunistically purge already-expired revoked tokens so the table stays bounded
    db.execute(delete(RevokedToken).where(RevokedToken.expires_at < now_utc))
    db.commit()
