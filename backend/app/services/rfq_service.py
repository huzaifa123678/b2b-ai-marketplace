"""Stage 3A/3B RFQ business logic: creation, multi-supplier eligibility, RBAC isolation & lifecycle."""

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import logging
import math
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.logging_config import log_structured_event
from app.models import (
    BuyerProfile,
    Product,
    Quotation,
    QuotationStatus,
    RFQ,
    RFQInvitedSupplier,
    RFQStatus,
    SupplierProfile,
    User,
)
from app.schemas.rfq import (
    PaginatedRFQResponse,
    RFQCreateRequest,
    RFQDetailResponse,
    RFQInviteSuppliersRequest,
    RFQStatusActionRequest,
)
from app.services.marketplace_service import _is_product_buyer_visible, _product_eager_options

rfq_logger = logging.getLogger("app.rfq")
TWO_PLACES = Decimal("0.01")


def _quantize_pkr(amount: Decimal) -> Decimal:
    return amount.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _rfq_eager_options():
    return (
        joinedload(RFQ.buyer),
        joinedload(RFQ.supplier),
        selectinload(RFQ.invited_suppliers),
    )


def _generate_rfq_number() -> str:
    today_stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"RFQ-{today_stamp}-{uuid4().hex[:8].upper()}"


def _serialize_rfq(
    rfq: RFQ,
    *,
    viewer_supplier_id: UUID | None = None,
    active_pending_rfq_ids: set[UUID] | None = None,
) -> RFQDetailResponse:
    all_eligible_ids = list(
        dict.fromkeys([rfq.supplier_id, *(inv.supplier_id for inv in rfq.invited_suppliers)])
    )
    can_decline: bool | None = None
    has_active_quotation: bool | None = None

    if viewer_supplier_id is not None:
        # Strict supplier privacy: never reveal competing invited suppliers to another supplier.
        eligible_supplier_ids = [viewer_supplier_id]
        can_decline = (
            rfq.status == RFQStatus.OPEN.value
            and rfq.supplier_id == viewer_supplier_id
            and len(all_eligible_ids) <= 1
        )
        if active_pending_rfq_ids is not None:
            has_active_quotation = rfq.id in active_pending_rfq_ids
    else:
        eligible_supplier_ids = all_eligible_ids

    return RFQDetailResponse(
        id=rfq.id,
        rfq_number=rfq.rfq_number,
        buyer_id=rfq.buyer_id,
        buyer_company_name=rfq.buyer.company_name,
        buyer_city=rfq.buyer.city,
        supplier_id=rfq.supplier_id,
        supplier_company_name=rfq.supplier.company_name,
        supplier_city=rfq.supplier.city,
        eligible_supplier_ids=eligible_supplier_ids,
        can_decline=can_decline,
        has_active_quotation=has_active_quotation,
        product_id=rfq.product_id,
        product_name_snapshot=rfq.product_name_snapshot,
        product_sku_snapshot=rfq.product_sku_snapshot,
        unit_of_measure_snapshot=rfq.unit_of_measure_snapshot,
        requested_quantity=rfq.requested_quantity,
        target_unit_price_pkr=(
            _quantize_pkr(Decimal(rfq.target_unit_price_pkr))
            if rfq.target_unit_price_pkr is not None
            else None
        ),
        currency=rfq.currency,
        requirements=rfq.requirements,
        delivery_city=rfq.delivery_city,
        delivery_address=rfq.delivery_address,
        required_delivery_date=rfq.required_delivery_date,
        status=rfq.status,
        status_reason=rfq.status_reason,
        closed_at=rfq.closed_at,
        created_at=rfq.created_at,
        updated_at=rfq.updated_at,
    )


def _get_buyer_profile_or_404(db: Session, current_user: User) -> BuyerProfile:
    buyer = db.scalar(select(BuyerProfile).where(BuyerProfile.user_id == current_user.id))
    if buyer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Buyer business profile not found.",
        )
    return buyer


def _get_supplier_profile_or_404(db: Session, current_user: User) -> SupplierProfile:
    supplier = db.scalar(select(SupplierProfile).where(SupplierProfile.user_id == current_user.id))
    if supplier is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier business profile not found.",
        )
    return supplier


def _validate_active_supplier_ids(db: Session, supplier_ids: list[UUID]) -> list[UUID]:
    deduped = list(dict.fromkeys(supplier_ids))
    if not deduped:
        return []
    found_ids = set(
        db.scalars(
            select(SupplierProfile.id)
            .join(User, User.id == SupplierProfile.user_id)
            .where(SupplierProfile.id.in_(deduped), User.is_active.is_(True))
        ).all()
    )
    if len(found_ids) != len(deduped):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="One or more invited suppliers were not found or are inactive.",
        )
    return deduped


def _is_supplier_eligible_for_rfq(rfq: RFQ, supplier_id: UUID) -> bool:
    if rfq.supplier_id == supplier_id:
        return True
    return any(inv.supplier_id == supplier_id for inv in rfq.invited_suppliers)


def _paginate_rfqs(
    db: Session,
    base_stmt,
    *,
    status_filter: str | None,
    page: int,
    page_size: int,
    viewer_supplier_id: UUID | None = None,
) -> PaginatedRFQResponse:
    stmt = base_stmt
    if status_filter:
        stmt = stmt.where(RFQ.status == status_filter)

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1

    if total == 0 or page > total_pages:
        return PaginatedRFQResponse(
            items=[],
            total=int(total),
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )

    rows = list(
        db.scalars(
            stmt.options(*_rfq_eager_options())
            .order_by(RFQ.created_at.desc(), RFQ.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .unique()
        .all()
    )
    active_pending_rfq_ids: set[UUID] | None = None
    if viewer_supplier_id is not None and rows:
        today = date.today()
        row_ids = [row.id for row in rows]
        active_pending_rfq_ids = set(
            db.scalars(
                select(Quotation.rfq_id).where(
                    Quotation.rfq_id.in_(row_ids),
                    Quotation.supplier_id == viewer_supplier_id,
                    Quotation.status == QuotationStatus.PENDING.value,
                    or_(Quotation.valid_until.is_(None), Quotation.valid_until >= today),
                )
            ).all()
        )
    return PaginatedRFQResponse(
        items=[
            _serialize_rfq(
                row,
                viewer_supplier_id=viewer_supplier_id,
                active_pending_rfq_ids=active_pending_rfq_ids,
            )
            for row in rows
        ],
        total=int(total),
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def create_buyer_rfq(
    db: Session,
    current_user: User,
    payload: RFQCreateRequest,
) -> RFQDetailResponse:
    """Create a new OPEN RFQ for a buyer-visible marketplace product and optional invited suppliers."""
    buyer = _get_buyer_profile_or_404(db, current_user)

    product = db.scalar(
        select(Product).options(*_product_eager_options()).where(Product.id == payload.product_id)
    )
    if product is None or not _is_product_buyer_visible(product):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found or unavailable for quotation requests.",
        )

    if payload.requested_quantity < product.min_order_quantity:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Requested quantity ({payload.requested_quantity}) is below the product's "
                f"minimum order quantity ({product.min_order_quantity})."
            ),
        )

    extra_supplier_ids: list[UUID] = []
    if payload.invited_supplier_ids:
        extra_supplier_ids = _validate_active_supplier_ids(
            db,
            [sid for sid in payload.invited_supplier_ids if sid != product.supplier_id],
        )

    all_eligible_ids = list(dict.fromkeys([product.supplier_id, *extra_supplier_ids]))

    rfq = RFQ(
        rfq_number=_generate_rfq_number(),
        buyer_id=buyer.id,
        supplier_id=product.supplier_id,
        product_id=product.id,
        product_name_snapshot=product.name,
        product_sku_snapshot=product.sku,
        unit_of_measure_snapshot=product.unit_of_measure,
        requested_quantity=payload.requested_quantity,
        target_unit_price_pkr=(
            _quantize_pkr(payload.target_unit_price_pkr)
            if payload.target_unit_price_pkr is not None
            else None
        ),
        currency="PKR",
        requirements=payload.requirements,
        delivery_city=payload.delivery_city,
        delivery_address=payload.delivery_address,
        required_delivery_date=payload.required_delivery_date,
        status=RFQStatus.OPEN.value,
    )
    db.add(rfq)
    try:
        db.flush()
        for sid in all_eligible_ids:
            db.add(RFQInvitedSupplier(rfq_id=rfq.id, supplier_id=sid))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Could not save quotation request due to a conflict. Please retry.",
        )

    db.expire_all()
    created = db.scalar(select(RFQ).options(*_rfq_eager_options()).where(RFQ.id == rfq.id))
    assert created is not None

    log_structured_event(
        rfq_logger,
        logging.INFO,
        "rfq_created",
        user_id=str(current_user.id),
        role=current_user.role_name,
        rfq_id=str(created.id),
        outcome="created",
    )
    return _serialize_rfq(created)


def invite_suppliers_to_rfq(
    db: Session,
    current_user: User,
    rfq_id: UUID,
    payload: RFQInviteSuppliersRequest,
) -> RFQDetailResponse:
    """Invite additional active suppliers to submit competing quotations on a buyer's OPEN or QUOTED RFQ."""
    buyer = _get_buyer_profile_or_404(db, current_user)

    rfq = db.scalar(
        select(RFQ)
        .where(RFQ.id == rfq_id, RFQ.buyer_id == buyer.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if rfq is None:
        exists_row = db.scalar(select(RFQ.id).where(RFQ.id == rfq_id))
        if exists_row is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not authorized to invite suppliers to another buyer's RFQ.",
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="RFQ not found.",
        )

    if rfq.status not in {RFQStatus.OPEN.value, RFQStatus.QUOTED.value}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot invite suppliers because the RFQ status is {rfq.status}.",
        )

    validated_ids = _validate_active_supplier_ids(db, payload.supplier_ids)
    existing_ids = set(
        db.scalars(
            select(RFQInvitedSupplier.supplier_id).where(RFQInvitedSupplier.rfq_id == rfq.id)
        ).all()
    )
    existing_ids.add(rfq.supplier_id)

    for sid in validated_ids:
        if sid not in existing_ids:
            db.add(RFQInvitedSupplier(rfq_id=rfq.id, supplier_id=sid))
            existing_ids.add(sid)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Could not update invited suppliers due to a concurrent change. Please retry.",
        )

    db.expire_all()
    refreshed = db.scalar(select(RFQ).options(*_rfq_eager_options()).where(RFQ.id == rfq.id))
    assert refreshed is not None

    log_structured_event(
        rfq_logger,
        logging.INFO,
        "rfq_suppliers_invited",
        user_id=str(current_user.id),
        role=current_user.role_name,
        rfq_id=str(refreshed.id),
        outcome="updated",
    )
    return _serialize_rfq(refreshed)


def list_buyer_rfqs(
    db: Session,
    current_user: User,
    *,
    status_filter: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedRFQResponse:
    buyer = _get_buyer_profile_or_404(db, current_user)
    return _paginate_rfqs(
        db,
        select(RFQ).where(RFQ.buyer_id == buyer.id),
        status_filter=status_filter,
        page=page,
        page_size=page_size,
    )


def get_buyer_rfq(
    db: Session,
    current_user: User,
    rfq_id: UUID,
) -> RFQDetailResponse:
    buyer = _get_buyer_profile_or_404(db, current_user)
    rfq = db.scalar(select(RFQ).options(*_rfq_eager_options()).where(RFQ.id == rfq_id))
    if rfq is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="RFQ not found.",
        )
    if rfq.buyer_id != buyer.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to access another buyer's RFQ.",
        )
    return _serialize_rfq(rfq)


def cancel_buyer_rfq(
    db: Session,
    current_user: User,
    rfq_id: UUID,
    payload: RFQStatusActionRequest | None = None,
) -> RFQDetailResponse:
    """Cancel a buyer's own OPEN or QUOTED RFQ using an owner-scoped row lock."""
    buyer = _get_buyer_profile_or_404(db, current_user)

    # Owner-scoped FOR UPDATE ensures unauthorized callers never block/hold another tenant's lock
    rfq = db.scalar(
        select(RFQ)
        .where(RFQ.id == rfq_id, RFQ.buyer_id == buyer.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if rfq is None:
        exists_row = db.scalar(select(RFQ.id).where(RFQ.id == rfq_id))
        if exists_row is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not authorized to cancel another buyer's RFQ.",
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="RFQ not found.",
        )

    if rfq.status not in {RFQStatus.OPEN.value, RFQStatus.QUOTED.value}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot cancel RFQ because its current status is {rfq.status}.",
        )

    # Atomically terminate ALL PENDING quotations (including lapsed ones) regardless of whether RFQ is OPEN or QUOTED
    db.execute(
        update(Quotation)
        .where(
            Quotation.rfq_id == rfq.id,
            Quotation.status == QuotationStatus.PENDING.value,
        )
        .values(status=QuotationStatus.WITHDRAWN.value)
    )

    rfq.status = RFQStatus.CANCELLED.value
    rfq.status_reason = payload.reason if payload is not None else None
    rfq.closed_at = datetime.now(timezone.utc)
    db.commit()

    db.expire_all()
    refreshed = db.scalar(select(RFQ).options(*_rfq_eager_options()).where(RFQ.id == rfq.id))
    assert refreshed is not None

    log_structured_event(
        rfq_logger,
        logging.INFO,
        "rfq_cancelled",
        user_id=str(current_user.id),
        role=current_user.role_name,
        rfq_id=str(refreshed.id),
        outcome="cancelled",
    )
    return _serialize_rfq(refreshed)


def list_supplier_rfqs(
    db: Session,
    current_user: User,
    *,
    status_filter: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedRFQResponse:
    supplier = _get_supplier_profile_or_404(db, current_user)
    invited_exists = exists(
        select(1).where(
            RFQInvitedSupplier.rfq_id == RFQ.id,
            RFQInvitedSupplier.supplier_id == supplier.id,
        )
    )
    return _paginate_rfqs(
        db,
        select(RFQ).where(or_(RFQ.supplier_id == supplier.id, invited_exists)),
        status_filter=status_filter,
        page=page,
        page_size=page_size,
        viewer_supplier_id=supplier.id,
    )


def get_supplier_rfq(
    db: Session,
    current_user: User,
    rfq_id: UUID,
) -> RFQDetailResponse:
    supplier = _get_supplier_profile_or_404(db, current_user)
    rfq = db.scalar(select(RFQ).options(*_rfq_eager_options()).where(RFQ.id == rfq_id))
    if rfq is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="RFQ not found.",
        )
    if not _is_supplier_eligible_for_rfq(rfq, supplier.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to access another supplier's incoming RFQ.",
        )
    today = date.today()
    active_ids = set(
        db.scalars(
            select(Quotation.rfq_id).where(
                Quotation.rfq_id == rfq.id,
                Quotation.supplier_id == supplier.id,
                Quotation.status == QuotationStatus.PENDING.value,
                or_(Quotation.valid_until.is_(None), Quotation.valid_until >= today),
            )
        ).all()
    )
    return _serialize_rfq(rfq, viewer_supplier_id=supplier.id, active_pending_rfq_ids=active_ids)


def decline_supplier_rfq(
    db: Session,
    current_user: User,
    rfq_id: UUID,
    payload: RFQStatusActionRequest | None = None,
) -> RFQDetailResponse:
    """Decline a supplier's own incoming OPEN RFQ using an eligible-scoped row lock."""
    supplier = _get_supplier_profile_or_404(db, current_user)

    rfq = db.scalar(
        select(RFQ)
        .where(RFQ.id == rfq_id, RFQ.supplier_id == supplier.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if rfq is None:
        exists_row = db.scalar(select(RFQ.id).where(RFQ.id == rfq_id))
        if exists_row is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not authorized to decline another supplier's incoming RFQ.",
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="RFQ not found.",
        )

    if rfq.status != RFQStatus.OPEN.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot decline RFQ because its current status is {rfq.status}.",
        )

    other_invited = db.scalar(
        select(RFQInvitedSupplier.id).where(
            RFQInvitedSupplier.rfq_id == rfq.id,
            RFQInvitedSupplier.supplier_id != supplier.id,
        )
    )
    if other_invited is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot globally decline an RFQ that has other invited suppliers.",
        )

    rfq.status = RFQStatus.DECLINED.value
    rfq.status_reason = payload.reason if payload is not None else None
    rfq.closed_at = datetime.now(timezone.utc)
    db.commit()

    db.expire_all()
    refreshed = db.scalar(select(RFQ).options(*_rfq_eager_options()).where(RFQ.id == rfq.id))
    assert refreshed is not None

    log_structured_event(
        rfq_logger,
        logging.INFO,
        "rfq_declined",
        user_id=str(current_user.id),
        role=current_user.role_name,
        rfq_id=str(refreshed.id),
        outcome="declined",
    )
    return _serialize_rfq(refreshed, viewer_supplier_id=supplier.id)


def list_admin_rfqs(
    db: Session,
    *,
    status_filter: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedRFQResponse:
    return _paginate_rfqs(
        db,
        select(RFQ),
        status_filter=status_filter,
        page=page,
        page_size=page_size,
    )
