"""Buyer and supplier profile & dashboard services with strict ownership checks."""

from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import BuyerProfile, Product, RoleName, SupplierProfile, User
from app.schemas.buyer import (
    BuyerDashboardMetrics,
    BuyerDashboardResponse,
    BuyerProfileResponse,
    BuyerProfileUpdateRequest,
)
from app.schemas.supplier import (
    SupplierDashboardMetrics,
    SupplierDashboardResponse,
    SupplierProfileResponse,
    SupplierProfileUpdateRequest,
)


def _buyer_profile_to_response(user: User, profile: BuyerProfile) -> BuyerProfileResponse:
    return BuyerProfileResponse(
        id=profile.id,
        user_id=user.id,
        full_name=user.full_name,
        email=user.email,
        company_name=profile.company_name,
        industry=profile.industry,
        phone=profile.phone,
        website=profile.website,
        tax_id=profile.tax_id,
        address=profile.address,
        city=profile.city,
        country=profile.country,
        procurement_notes=profile.procurement_notes,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


def _supplier_profile_to_response(user: User, profile: SupplierProfile) -> SupplierProfileResponse:
    return SupplierProfileResponse(
        id=profile.id,
        user_id=user.id,
        full_name=user.full_name,
        email=user.email,
        company_name=profile.company_name,
        business_type=profile.business_type,
        registration_number=profile.registration_number,
        tax_id=profile.tax_id,
        description=profile.description,
        phone=profile.phone,
        contact_email=profile.contact_email,
        website=profile.website,
        address=profile.address,
        city=profile.city,
        country=profile.country,
        verification_status=profile.verification_status,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )


def _compute_completion_percent(values: list[str | None]) -> int:
    if not values:
        return 0
    filled = sum(1 for item in values if item is not None and str(item).strip() != "")
    return round((filled / len(values)) * 100)


def get_own_buyer_profile(db: Session, current_user: User) -> BuyerProfileResponse:
    profile = db.scalar(select(BuyerProfile).where(BuyerProfile.user_id == current_user.id))
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Buyer profile not found.",
        )
    return _buyer_profile_to_response(current_user, profile)


def get_buyer_profile_by_user_id(
    db: Session,
    target_user_id: UUID,
    current_user: User,
) -> BuyerProfileResponse:
    if current_user.role_name != RoleName.ADMIN.value and current_user.id != target_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to access another user's buyer profile.",
        )

    target_user = db.scalar(select(User).where(User.id == target_user_id))
    profile = db.scalar(select(BuyerProfile).where(BuyerProfile.user_id == target_user_id))
    if target_user is None or profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Buyer profile not found.",
        )
    return _buyer_profile_to_response(target_user, profile)


def update_own_buyer_profile(
    db: Session,
    current_user: User,
    payload: BuyerProfileUpdateRequest,
) -> BuyerProfileResponse:
    profile = db.scalar(select(BuyerProfile).where(BuyerProfile.user_id == current_user.id))
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Buyer profile not found.",
        )

    update_data = payload.model_dump(exclude_unset=True)
    if "full_name" in update_data and update_data["full_name"] is not None:
        current_user.full_name = update_data.pop("full_name")
    else:
        update_data.pop("full_name", None)

    for field_name, field_value in update_data.items():
        if field_name == "company_name" and field_value is None:
            continue
        setattr(profile, field_name, field_value)

    db.commit()
    db.refresh(current_user)
    db.refresh(profile)
    return _buyer_profile_to_response(current_user, profile)


def get_buyer_dashboard(db: Session, current_user: User) -> BuyerDashboardResponse:
    profile = db.scalar(select(BuyerProfile).where(BuyerProfile.user_id == current_user.id))
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Buyer profile not found.",
        )

    suppliers_count = db.scalar(select(func.count(SupplierProfile.id))) or 0
    completion = _compute_completion_percent(
        [
            profile.company_name,
            profile.industry,
            profile.phone,
            profile.website,
            profile.tax_id,
            profile.address,
            profile.city,
            profile.country,
            profile.procurement_notes,
        ]
    )

    return BuyerDashboardResponse(
        user_id=current_user.id,
        full_name=current_user.full_name,
        email=current_user.email,
        role=current_user.role_name,
        profile=_buyer_profile_to_response(current_user, profile),
        metrics=BuyerDashboardMetrics(
            profile_completion_percent=completion,
            available_suppliers_count=int(suppliers_count),
            total_placed_orders=0,
            pending_orders=0,
            completed_orders=0,
            received_quotations=0,
        ),
    )


def get_own_supplier_profile(db: Session, current_user: User) -> SupplierProfileResponse:
    profile = db.scalar(select(SupplierProfile).where(SupplierProfile.user_id == current_user.id))
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier profile not found.",
        )
    return _supplier_profile_to_response(current_user, profile)


def get_supplier_profile_by_user_id(
    db: Session,
    target_user_id: UUID,
    current_user: User,
) -> SupplierProfileResponse:
    if current_user.role_name != RoleName.ADMIN.value and current_user.id != target_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to access another user's supplier profile.",
        )

    target_user = db.scalar(select(User).where(User.id == target_user_id))
    profile = db.scalar(select(SupplierProfile).where(SupplierProfile.user_id == target_user_id))
    if target_user is None or profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier profile not found.",
        )
    return _supplier_profile_to_response(target_user, profile)


def update_own_supplier_profile(
    db: Session,
    current_user: User,
    payload: SupplierProfileUpdateRequest,
) -> SupplierProfileResponse:
    profile = db.scalar(select(SupplierProfile).where(SupplierProfile.user_id == current_user.id))
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier profile not found.",
        )

    update_data = payload.model_dump(exclude_unset=True)
    if "full_name" in update_data and update_data["full_name"] is not None:
        current_user.full_name = update_data.pop("full_name")
    else:
        update_data.pop("full_name", None)

    new_reg = update_data.get("registration_number")
    if new_reg is not None and new_reg != profile.registration_number:
        duplicate = db.scalar(
            select(SupplierProfile).where(
                SupplierProfile.registration_number == new_reg,
                SupplierProfile.id != profile.id,
            )
        )
        if duplicate is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Another supplier already uses this business registration number.",
            )

    for field_name, field_value in update_data.items():
        if field_name == "company_name" and field_value is None:
            continue
        setattr(profile, field_name, field_value)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Business registration number must be unique.",
        )

    db.refresh(current_user)
    db.refresh(profile)
    return _supplier_profile_to_response(current_user, profile)


def get_supplier_dashboard(db: Session, current_user: User) -> SupplierDashboardResponse:
    profile = db.scalar(select(SupplierProfile).where(SupplierProfile.user_id == current_user.id))
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier profile not found.",
        )

    buyers_count = db.scalar(select(func.count(BuyerProfile.id))) or 0
    listed_products_count = (
        db.scalar(select(func.count(Product.id)).where(Product.supplier_id == profile.id)) or 0
    )
    completion = _compute_completion_percent(
        [
            profile.company_name,
            profile.business_type,
            profile.registration_number,
            profile.tax_id,
            profile.description,
            profile.phone,
            profile.contact_email,
            profile.website,
            profile.address,
            profile.city,
            profile.country,
        ]
    )

    return SupplierDashboardResponse(
        user_id=current_user.id,
        full_name=current_user.full_name,
        email=current_user.email,
        role=current_user.role_name,
        profile=_supplier_profile_to_response(current_user, profile),
        metrics=SupplierDashboardMetrics(
            profile_completion_percent=completion,
            verification_status=profile.verification_status,
            registered_buyers_count=int(buyers_count),
            total_listed_products=int(listed_products_count),
            pending_quotations=0,
            total_received_orders=0,
        ),
    )
