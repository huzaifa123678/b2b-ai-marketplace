"""Stage 3B Supplier Quotation & Buyer Decision service with multi-supplier competition, exact Decimal math, and row-level locking."""

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import logging
import math
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.logging_config import log_structured_event
from app.models import (
    BuyerProfile,
    Order,
    Quotation,
    QuotationStatus,
    RFQ,
    RFQInvitedSupplier,
    RFQStatus,
    SupplierProfile,
    User,
)
from app.schemas.quotation import (
    PaginatedQuotationResponse,
    QuotationCreateRequest,
    QuotationDecisionRequest,
    QuotationDetailResponse,
)

quotation_logger = logging.getLogger("app.quotation")
TWO_PLACES = Decimal("0.01")
MAX_QUOTATION_NUMBER_RETRIES = 5


def _quantize_pkr(amount: Decimal) -> Decimal:
    return amount.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _quotation_eager_options():
    return (
        joinedload(Quotation.rfq),
        joinedload(Quotation.buyer),
        joinedload(Quotation.supplier),
        joinedload(Quotation.product),
    )


def _generate_quotation_number() -> str:
    today_stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"QUO-{today_stamp}-{uuid4().hex[:8].upper()}"


def _get_integrity_constraint_name(exc: IntegrityError) -> str:
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if isinstance(constraint_name, str) and constraint_name:
        return constraint_name
    return str(orig or exc)


def _is_quotation_expired(quotation: Quotation, *, today: date | None = None) -> bool:
    if quotation.status == QuotationStatus.EXPIRED.value:
        return True
    if (
        quotation.status == QuotationStatus.PENDING.value
        and quotation.valid_until is not None
        and quotation.valid_until < (today or date.today())
    ):
        return True
    return False


def effective_quotation_status(quotation: Quotation, *, today: date) -> str:
    return QuotationStatus.EXPIRED.value if _is_quotation_expired(quotation, today=today) else quotation.status


def lapsed_pending_quotation(today: date):
    return and_(
        Quotation.status == QuotationStatus.PENDING.value,
        Quotation.valid_until < today,
    )


def reconcile_expired_quotations_for_rfq(
    db: Session,
    rfq_id: UUID,
    *,
    exclude_quotation_id: UUID | None = None,
) -> int:
    """Persistently transition lapsed PENDING quotations for a locked RFQ to EXPIRED."""
    stmt = update(Quotation).where(
        Quotation.rfq_id == rfq_id,
        lapsed_pending_quotation(date.today()),
    )
    if exclude_quotation_id is not None:
        stmt = stmt.where(Quotation.id != exclude_quotation_id)
    result = db.execute(stmt.values(status=QuotationStatus.EXPIRED.value))
    return int(result.rowcount or 0)


def _fetch_orders_by_quotation_ids(
    db: Session,
    quotation_ids: list[UUID],
) -> dict[UUID, tuple[UUID, str]]:
    if not quotation_ids:
        return {}
    rows = db.execute(
        select(Order.quotation_id, Order.id, Order.order_number).where(
            Order.quotation_id.in_(quotation_ids)
        )
    ).all()
    return {row[0]: (row[1], row[2]) for row in rows}


def _serialize_quotation(
    quotation: Quotation,
    *,
    order_info: tuple[UUID, str] | None = None,
) -> QuotationDetailResponse:
    return QuotationDetailResponse(
        id=quotation.id,
        quotation_number=quotation.quotation_number,
        rfq_id=quotation.rfq_id,
        rfq_number=quotation.rfq.rfq_number,
        buyer_id=quotation.buyer_id,
        buyer_company_name=quotation.buyer.company_name,
        buyer_city=quotation.buyer.city,
        supplier_id=quotation.supplier_id,
        supplier_company_name=quotation.supplier.company_name,
        supplier_city=quotation.supplier.city,
        product_id=quotation.product_id,
        product_name_snapshot=quotation.product_name_snapshot,
        product_sku_snapshot=quotation.product_sku_snapshot,
        unit_of_measure_snapshot=quotation.unit_of_measure_snapshot,
        quoted_quantity=quotation.quoted_quantity,
        unit_price_pkr=_quantize_pkr(Decimal(quotation.unit_price_pkr)),
        total_price_pkr=_quantize_pkr(Decimal(quotation.total_price_pkr)),
        currency=quotation.currency,
        delivery_lead_time_days=quotation.delivery_lead_time_days,
        valid_until=quotation.valid_until,
        supplier_notes=quotation.supplier_notes,
        status=quotation.status,
        is_expired=_is_quotation_expired(quotation),
        decision_reason=quotation.decision_reason,
        accepted_at=quotation.accepted_at,
        rejected_at=quotation.rejected_at,
        is_catalog_backed=(
            quotation.supplier_id == quotation.product.supplier_id
            if quotation.product is not None
            else None
        ),
        order_id=order_info[0] if order_info is not None else None,
        order_number=order_info[1] if order_info is not None else None,
        created_at=quotation.created_at,
        updated_at=quotation.updated_at,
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


def _is_supplier_eligible_for_rfq_id(db: Session, rfq_id: UUID, supplier_id: UUID) -> tuple[bool, bool]:
    """Return (rfq_exists, is_eligible) without acquiring row locks."""
    rfq_supplier_id = db.scalar(select(RFQ.supplier_id).where(RFQ.id == rfq_id))
    if rfq_supplier_id is None:
        return False, False
    if rfq_supplier_id == supplier_id:
        return True, True
    invited_id = db.scalar(
        select(RFQInvitedSupplier.id).where(
            RFQInvitedSupplier.rfq_id == rfq_id,
            RFQInvitedSupplier.supplier_id == supplier_id,
        )
    )
    return True, invited_id is not None


def _apply_effective_status_filter(stmt, status_filter: str | None):
    """Apply consistent effective-expiry status filtering across buyer, supplier, and admin lists."""
    if not status_filter:
        return stmt

    today = date.today()
    if status_filter == QuotationStatus.EXPIRED.value:
        return stmt.where(
            or_(
                Quotation.status == QuotationStatus.EXPIRED.value,
                lapsed_pending_quotation(today),
            )
        )
    if status_filter == QuotationStatus.PENDING.value:
        return stmt.where(
            Quotation.status == QuotationStatus.PENDING.value,
            or_(
                Quotation.valid_until.is_(None),
                Quotation.valid_until >= today,
            ),
        )
    return stmt.where(Quotation.status == status_filter)


def _paginate_quotations(
    db: Session,
    base_stmt,
    *,
    status_filter: str | None,
    rfq_id: UUID | None,
    page: int,
    page_size: int,
) -> PaginatedQuotationResponse:
    stmt = _apply_effective_status_filter(base_stmt, status_filter)
    if rfq_id is not None:
        stmt = stmt.where(Quotation.rfq_id == rfq_id)

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1

    if total == 0 or page > total_pages:
        return PaginatedQuotationResponse(
            items=[],
            total=int(total),
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )

    rows = list(
        db.scalars(
            stmt.options(*_quotation_eager_options())
            .order_by(Quotation.created_at.desc(), Quotation.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .unique()
        .all()
    )
    order_map = _fetch_orders_by_quotation_ids(db, [row.id for row in rows])
    return PaginatedQuotationResponse(
        items=[_serialize_quotation(row, order_info=order_map.get(row.id)) for row in rows],
        total=int(total),
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def submit_supplier_quotation(
    db: Session,
    current_user: User,
    rfq_id: UUID,
    payload: QuotationCreateRequest,
) -> QuotationDetailResponse:
    """Submit a formal PKR quotation for an eligible OPEN or QUOTED RFQ."""
    supplier = _get_supplier_profile_or_404(db, current_user)

    # Non-locking eligibility pre-check so unauthorized callers never wait on another tenant's row lock
    rfq_exists, eligible = _is_supplier_eligible_for_rfq_id(db, rfq_id, supplier.id)
    if not rfq_exists:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="RFQ not found.",
        )
    if not eligible:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to submit a quotation for another supplier's RFQ.",
        )

    # Lock RFQ row to serialize status checks and transitions atomically
    rfq = db.scalar(select(RFQ).where(RFQ.id == rfq_id).with_for_update())
    if rfq is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="RFQ not found.",
        )

    # Re-verify eligibility under lock
    _, still_eligible = _is_supplier_eligible_for_rfq_id(db, rfq.id, supplier.id)
    if not still_eligible:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to submit a quotation for another supplier's RFQ.",
        )

    if rfq.status not in {RFQStatus.OPEN.value, RFQStatus.QUOTED.value}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot submit quotation because RFQ status is {rfq.status}.",
        )

    # Reconcile any lapsed PENDING quotations under the RFQ row lock so suppliers can replace expired offers
    if reconcile_expired_quotations_for_rfq(db, rfq.id) > 0:
        db.flush()

    # Enforce at most one non-expired active PENDING quotation per supplier per RFQ
    existing_pending_id = db.scalar(
        select(Quotation.id).where(
            Quotation.rfq_id == rfq.id,
            Quotation.supplier_id == supplier.id,
            Quotation.status == QuotationStatus.PENDING.value,
        )
    )
    if existing_pending_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You already have an active pending quotation for this RFQ.",
        )

    unit_price = _quantize_pkr(payload.unit_price_pkr)
    total_price = _quantize_pkr(unit_price * Decimal(payload.quoted_quantity))

    quotation: Quotation | None = None
    for attempt in range(MAX_QUOTATION_NUMBER_RETRIES):
        candidate = Quotation(
            quotation_number=_generate_quotation_number(),
            rfq_id=rfq.id,
            buyer_id=rfq.buyer_id,
            supplier_id=supplier.id,
            product_id=rfq.product_id,
            product_name_snapshot=rfq.product_name_snapshot,
            product_sku_snapshot=rfq.product_sku_snapshot,
            unit_of_measure_snapshot=rfq.unit_of_measure_snapshot,
            quoted_quantity=payload.quoted_quantity,
            unit_price_pkr=unit_price,
            total_price_pkr=total_price,
            currency="PKR",
            delivery_lead_time_days=payload.delivery_lead_time_days,
            valid_until=payload.valid_until,
            supplier_notes=payload.supplier_notes,
            status=QuotationStatus.PENDING.value,
        )
        try:
            with db.begin_nested():
                db.add(candidate)
                db.flush()
            quotation = candidate
            break
        except IntegrityError as exc:
            constraint = _get_integrity_constraint_name(exc)
            if "ix_quotations_quotation_number" in constraint or "quotation_number" in constraint:
                if attempt + 1 >= MAX_QUOTATION_NUMBER_RETRIES:
                    db.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Unable to generate a unique quotation reference number. Please retry.",
                    )
                continue
            db.rollback()
            if "ix_quotations_one_pending_per_rfq_supplier" in constraint:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="You already have an active pending quotation for this RFQ.",
                )
            if "ix_quotations_one_accepted_per_rfq" in constraint:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A quotation has already been accepted for this RFQ.",
                )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Conflicting quotation submission detected. Please retry.",
            )

    assert quotation is not None
    if rfq.status == RFQStatus.OPEN.value:
        rfq.status = RFQStatus.QUOTED.value

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conflicting quotation submission detected. Please retry.",
        )

    db.expire_all()
    created = db.scalar(
        select(Quotation).options(*_quotation_eager_options()).where(Quotation.id == quotation.id)
    )
    assert created is not None

    log_structured_event(
        quotation_logger,
        logging.INFO,
        "quotation_submitted",
        user_id=str(current_user.id),
        role=current_user.role_name,
        rfq_id=str(created.rfq_id),
        quotation_id=str(created.id),
        outcome="created",
    )
    return _serialize_quotation(created)


def list_supplier_quotations(
    db: Session,
    current_user: User,
    *,
    status_filter: str | None = None,
    rfq_id: UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedQuotationResponse:
    supplier = _get_supplier_profile_or_404(db, current_user)
    return _paginate_quotations(
        db,
        select(Quotation).where(Quotation.supplier_id == supplier.id),
        status_filter=status_filter,
        rfq_id=rfq_id,
        page=page,
        page_size=page_size,
    )


def get_supplier_quotation(
    db: Session,
    current_user: User,
    quotation_id: UUID,
) -> QuotationDetailResponse:
    supplier = _get_supplier_profile_or_404(db, current_user)
    quotation = db.scalar(
        select(Quotation).options(*_quotation_eager_options()).where(Quotation.id == quotation_id)
    )
    if quotation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Quotation not found.",
        )
    if quotation.supplier_id != supplier.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to access another supplier's quotation.",
        )
    order_map = _fetch_orders_by_quotation_ids(db, [quotation.id])
    return _serialize_quotation(quotation, order_info=order_map.get(quotation.id))


def list_buyer_quotations(
    db: Session,
    current_user: User,
    *,
    status_filter: str | None = None,
    rfq_id: UUID | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedQuotationResponse:
    buyer = _get_buyer_profile_or_404(db, current_user)
    return _paginate_quotations(
        db,
        select(Quotation).where(Quotation.buyer_id == buyer.id),
        status_filter=status_filter,
        rfq_id=rfq_id,
        page=page,
        page_size=page_size,
    )


def get_buyer_quotation(
    db: Session,
    current_user: User,
    quotation_id: UUID,
) -> QuotationDetailResponse:
    buyer = _get_buyer_profile_or_404(db, current_user)
    quotation = db.scalar(
        select(Quotation).options(*_quotation_eager_options()).where(Quotation.id == quotation_id)
    )
    if quotation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Quotation not found.",
        )
    if quotation.buyer_id != buyer.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to access another buyer's quotation.",
        )
    order_map = _fetch_orders_by_quotation_ids(db, [quotation.id])
    return _serialize_quotation(quotation, order_info=order_map.get(quotation.id))


def _lock_buyer_quotation_and_rfq(
    db: Session,
    buyer: BuyerProfile,
    quotation_id: UUID,
    *,
    action_verb: str,
) -> tuple[RFQ, Quotation]:
    """Deterministically lock parent RFQ then Quotation scoped strictly to the authenticated buyer."""
    owned_rfq_id = db.scalar(
        select(Quotation.rfq_id).where(
            Quotation.id == quotation_id,
            Quotation.buyer_id == buyer.id,
        )
    )
    if owned_rfq_id is None:
        exists_row = db.scalar(select(Quotation.id).where(Quotation.id == quotation_id))
        if exists_row is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"You are not authorized to {action_verb} another buyer's quotation.",
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Quotation not found.",
        )

    # Lock RFQ first, then Quotation (consistent lock order prevents deadlocks across concurrent decisions)
    rfq = db.scalar(
        select(RFQ)
        .where(RFQ.id == owned_rfq_id, RFQ.buyer_id == buyer.id)
        .with_for_update()
    )
    quotation = db.scalar(
        select(Quotation)
        .where(Quotation.id == quotation_id, Quotation.buyer_id == buyer.id)
        .with_for_update()
    )
    if rfq is None or quotation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Quotation not found.",
        )
    return rfq, quotation


def accept_buyer_quotation(
    db: Session,
    current_user: User,
    quotation_id: UUID,
    payload: QuotationDecisionRequest | None = None,
) -> QuotationDetailResponse:
    """Atomically accept one valid PENDING quotation and reject any competing PENDING offers for the RFQ."""
    buyer = _get_buyer_profile_or_404(db, current_user)
    rfq, quotation = _lock_buyer_quotation_and_rfq(db, buyer, quotation_id, action_verb="accept")

    if quotation.status != QuotationStatus.PENDING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot accept quotation because its current status is {quotation.status}.",
        )
    if rfq.status != RFQStatus.QUOTED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot accept quotation because parent RFQ status is {rfq.status}.",
        )
    if quotation.valid_until is not None and quotation.valid_until < date.today():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This quotation has expired and cannot be accepted.",
        )

    supplier_is_active = db.scalar(
        select(User.is_active)
        .join(SupplierProfile, SupplierProfile.user_id == User.id)
        .where(SupplierProfile.id == quotation.supplier_id)
    )
    if not supplier_is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot accept quotation because the supplier account is currently inactive.",
        )

    now_utc = datetime.now(timezone.utc)
    quotation.status = QuotationStatus.ACCEPTED.value
    quotation.accepted_at = now_utc
    quotation.decision_reason = payload.reason if payload is not None else None
    rfq.status = RFQStatus.ACCEPTED.value
    rfq.closed_at = now_utc

    # Reconcile any lapsed competing offers to EXPIRED, then reject remaining active competing PENDING offers
    reconcile_expired_quotations_for_rfq(db, rfq.id, exclude_quotation_id=quotation.id)
    db.execute(
        update(Quotation)
        .where(
            Quotation.rfq_id == rfq.id,
            Quotation.id != quotation.id,
            Quotation.status == QuotationStatus.PENDING.value,
        )
        .values(
            status=QuotationStatus.REJECTED.value,
            rejected_at=now_utc,
            decision_reason="Another supplier quotation was accepted for this RFQ.",
        )
    )

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A conflicting quotation acceptance already occurred for this RFQ.",
        )

    db.expire_all()
    refreshed = db.scalar(
        select(Quotation).options(*_quotation_eager_options()).where(Quotation.id == quotation.id)
    )
    assert refreshed is not None

    log_structured_event(
        quotation_logger,
        logging.INFO,
        "quotation_accepted",
        user_id=str(current_user.id),
        role=current_user.role_name,
        rfq_id=str(refreshed.rfq_id),
        quotation_id=str(refreshed.id),
        outcome="accepted",
    )
    return _serialize_quotation(refreshed)


def reject_buyer_quotation(
    db: Session,
    current_user: User,
    quotation_id: UUID,
    payload: QuotationDecisionRequest | None = None,
) -> QuotationDetailResponse:
    """Atomically reject a PENDING quotation; return parent RFQ to OPEN only if no other active offers remain."""
    buyer = _get_buyer_profile_or_404(db, current_user)
    rfq, quotation = _lock_buyer_quotation_and_rfq(db, buyer, quotation_id, action_verb="reject")

    if rfq.status not in {RFQStatus.OPEN.value, RFQStatus.QUOTED.value}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot reject quotation because parent RFQ status is {rfq.status}.",
        )

    if quotation.status != QuotationStatus.PENDING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot reject quotation because its current status is {quotation.status}.",
        )

    if quotation.valid_until is not None and quotation.valid_until < date.today():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This quotation has expired and cannot be rejected.",
        )

    # Reconcile any other lapsed PENDING offers under the RFQ transaction lock
    reconcile_expired_quotations_for_rfq(db, rfq.id, exclude_quotation_id=quotation.id)

    now_utc = datetime.now(timezone.utc)
    quotation.status = QuotationStatus.REJECTED.value
    quotation.rejected_at = now_utc
    quotation.decision_reason = payload.reason if payload is not None else None

    if rfq.status == RFQStatus.QUOTED.value:
        remaining_active = (
            db.scalar(
                select(func.count(Quotation.id)).where(
                    Quotation.rfq_id == rfq.id,
                    Quotation.id != quotation.id,
                    Quotation.status == QuotationStatus.PENDING.value,
                )
            )
            or 0
        )
        if remaining_active == 0:
            rfq.status = RFQStatus.OPEN.value

    db.commit()

    db.expire_all()
    refreshed = db.scalar(
        select(Quotation).options(*_quotation_eager_options()).where(Quotation.id == quotation.id)
    )
    assert refreshed is not None

    log_structured_event(
        quotation_logger,
        logging.INFO,
        "quotation_rejected",
        user_id=str(current_user.id),
        role=current_user.role_name,
        rfq_id=str(refreshed.rfq_id),
        quotation_id=str(refreshed.id),
        outcome="rejected",
    )
    return _serialize_quotation(refreshed)


def list_admin_quotations(
    db: Session,
    *,
    status_filter: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedQuotationResponse:
    return _paginate_quotations(
        db,
        select(Quotation),
        status_filter=status_filter,
        rfq_id=None,
        page=page,
        page_size=page_size,
    )
