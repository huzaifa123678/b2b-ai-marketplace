"""Administrator dashboard and registered user directory services."""

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.core.validation import escape_like_pattern
from app.models import BuyerProfile, Role, RoleName, SupplierProfile, User
from app.schemas.admin import (
    AdminBuyerRecord,
    AdminDashboardResponse,
    AdminMetrics,
    AdminSupplierRecord,
)


def list_buyers(db: Session, search: str | None = None) -> list[AdminBuyerRecord]:
    stmt = (
        select(User)
        .join(Role, User.role_id == Role.id)
        .outerjoin(BuyerProfile, BuyerProfile.user_id == User.id)
        .options(joinedload(User.buyer_profile))
        .where(Role.name == RoleName.BUYER.value)
        .order_by(User.created_at.desc())
    )
    if search and search.strip():
        pattern = f"%{escape_like_pattern(search.strip())}%"
        stmt = stmt.where(
            or_(
                User.email.ilike(pattern, escape="\\"),
                User.full_name.ilike(pattern, escape="\\"),
                BuyerProfile.company_name.ilike(pattern, escape="\\"),
                BuyerProfile.city.ilike(pattern, escape="\\"),
            )
        )

    users = list(db.scalars(stmt).unique().all())
    return [
        AdminBuyerRecord(
            user_id=u.id,
            email=u.email,
            full_name=u.full_name,
            is_active=u.is_active,
            company_name=u.buyer_profile.company_name if u.buyer_profile else None,
            industry=u.buyer_profile.industry if u.buyer_profile else None,
            phone=u.buyer_profile.phone if u.buyer_profile else None,
            city=u.buyer_profile.city if u.buyer_profile else None,
            country=u.buyer_profile.country if u.buyer_profile else None,
            created_at=u.created_at,
            last_login_at=u.last_login_at,
        )
        for u in users
    ]


def list_suppliers(db: Session, search: str | None = None) -> list[AdminSupplierRecord]:
    stmt = (
        select(User)
        .join(Role, User.role_id == Role.id)
        .outerjoin(SupplierProfile, SupplierProfile.user_id == User.id)
        .options(joinedload(User.supplier_profile))
        .where(Role.name == RoleName.SUPPLIER.value)
        .order_by(User.created_at.desc())
    )
    if search and search.strip():
        pattern = f"%{escape_like_pattern(search.strip())}%"
        stmt = stmt.where(
            or_(
                User.email.ilike(pattern, escape="\\"),
                User.full_name.ilike(pattern, escape="\\"),
                SupplierProfile.company_name.ilike(pattern, escape="\\"),
                SupplierProfile.city.ilike(pattern, escape="\\"),
            )
        )

    users = list(db.scalars(stmt).unique().all())
    return [
        AdminSupplierRecord(
            user_id=u.id,
            email=u.email,
            full_name=u.full_name,
            is_active=u.is_active,
            company_name=u.supplier_profile.company_name if u.supplier_profile else None,
            business_type=u.supplier_profile.business_type if u.supplier_profile else None,
            registration_number=u.supplier_profile.registration_number if u.supplier_profile else None,
            verification_status=u.supplier_profile.verification_status if u.supplier_profile else None,
            phone=u.supplier_profile.phone if u.supplier_profile else None,
            city=u.supplier_profile.city if u.supplier_profile else None,
            country=u.supplier_profile.country if u.supplier_profile else None,
            created_at=u.created_at,
            last_login_at=u.last_login_at,
        )
        for u in users
    ]


def get_admin_dashboard(db: Session) -> AdminDashboardResponse:
    total_users = db.scalar(select(func.count(User.id))) or 0
    active_users = db.scalar(select(func.count(User.id)).where(User.is_active.is_(True))) or 0

    total_buyers = (
        db.scalar(
            select(func.count(User.id))
            .join(Role, User.role_id == Role.id)
            .where(Role.name == RoleName.BUYER.value)
        )
        or 0
    )
    total_suppliers = (
        db.scalar(
            select(func.count(User.id))
            .join(Role, User.role_id == Role.id)
            .where(Role.name == RoleName.SUPPLIER.value)
        )
        or 0
    )
    total_admins = (
        db.scalar(
            select(func.count(User.id))
            .join(Role, User.role_id == Role.id)
            .where(Role.name == RoleName.ADMIN.value)
        )
        or 0
    )
    pending_verifications = (
        db.scalar(
            select(func.count(SupplierProfile.id)).where(
                SupplierProfile.verification_status == "PENDING"
            )
        )
        or 0
    )

    return AdminDashboardResponse(
        metrics=AdminMetrics(
            total_users=int(total_users),
            total_buyers=int(total_buyers),
            total_suppliers=int(total_suppliers),
            total_admins=int(total_admins),
            active_users=int(active_users),
            pending_supplier_verifications=int(pending_verifications),
        ),
        buyers=list_buyers(db),
        suppliers=list_suppliers(db),
    )
