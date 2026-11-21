"""Stage 3B Supplier Quotation & Buyer Decision service with exact Decimal math and row-level locking."""

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import logging
import math
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.core.logging_config import log_structured_event
from app.models import (
    BuyerProfile,
    Quotation,
    QuotationStatus,
    RFQ,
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


def _quantize_pkr(amount: Decimal) -> Decimal:
    return amount.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _quotation_eager_options():
    return (
        joinedload(Quotation.rfq),
        joinedload(Quotation.buyer),
        joinedload(Quotation.supplier),
    )


def _generate_quotation_number() -> str:
    today_stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"QUO-{today_stamp}-{uuid4().hex[:8].upper()}"


def _is_quotation_expired(quotation: Quotation) -> bool:
    if quotation.status == QuotationStatus.EXPIRED.value:
        return True
    if (
        quotation.status == QuotationStatus.PENDING.value
        and quotation.valid_until is not None
        and quotation.valid_until < date.today()
    ):
        return True
    return False


def _serialize_quotation(quotation: Quotation) -> QuotationDetailResponse:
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


def _paginate_quotations(
    db: Session,
    base_stmt,
    *,
    status_filter: str | None,
    rfq_id: UUID | None,
    page: int,
    page_size: int,
) -> PaginatedQuotationResponse:
    stmt = base_stmt
    if status_filter:
        stmt = stmt.where(Quotation.status == status_filter)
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
            .order_by(Quotation.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .unique()
        .all()
    )
    return PaginatedQuotationResponse(
        items=[_serialize_quotation(row) for row in rows],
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
    """Submit a formal PKR quotation for an eligible OPEN RFQ owned by this supplier."""
    supplier = _get_supplier_profile_or_404(db, current_user)

    # Owner-scoped FOR UPDATE ensures unauthorized callers never block/hold another supplier's lock
    rfq = db.scalar(
        select(RFQ)
        .where(RFQ.id == rfq_id, RFQ.supplier_id == supplier.id)
        .with_for_update()
    )
    if rfq is None:
        exists = db.scalar(select(RFQ.id).where(RFQ.id == rfq_id))
        if exists is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not authorized to submit a quotation for another supplier's RFQ.",
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="RFQ not found.",
        )

    if rfq.status != RFQStatus.OPEN.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot submit quotation because RFQ status is {rfq.status}.",
        )

    unit_price = _quantize_pkr(payload.unit_price_pkr)
    total_price = _quantize_pkr(unit_price * Decimal(payload.quoted_quantity))

    quotation = Quotation(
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
    rfq.status = RFQStatus.QUOTED.value
    db.add(quotation)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active quotation already exists for this RFQ.",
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
    return _serialize_quotation(quotation)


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
    return _serialize_quotation(quotation)


def _lock_buyer_quotation_and_rfq(
    db: Session,
    buyer: BuyerProfile,
    quotation_id: UUID,
    *,
    action_verb: str,
) -> tuple[RFQ, Quotation]:
    """Deterministically lock parent RFQ then Quotation scoped strictly to the authenticated buyer."""
    # First non-locking lookup of rfq_id scoped to buyer so unauthorized callers never acquire a lock
    owned_rfq_id = db.scalar(
        select(Quotation.rfq_id).where(
            Quotation.id == quotation_id,
            Quotation.buyer_id == buyer.id,
        )
    )
    if owned_rfq_id is None:
        exists = db.scalar(select(Quotation.id).where(Quotation.id == quotation_id))
        if exists is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"You are not authorized to {action_verb} another buyer's quotation.",
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Quotation not found.",
        )

    # Lock RFQ first, then Quotation (consistent lock order prevents deadlocks with RFQ cancel)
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
    """Atomically accept a valid, non-expired PENDING quotation without reserving inventory."""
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

    now_utc = datetime.now(timezone.utc)
    quotation.status = QuotationStatus.ACCEPTED.value
    quotation.accepted_at = now_utc
    quotation.decision_reason = payload.reason if payload is not None else None
    rfq.status = RFQStatus.ACCEPTED.value
    rfq.closed_at = now_utc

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
    """Atomically reject a PENDING quotation and return parent QUOTED RFQ to OPEN."""
    buyer = _get_buyer_profile_or_404(db, current_user)
    rfq, quotation = _lock_buyer_quotation_and_rfq(db, buyer, quotation_id, action_verb="reject")

    if quotation.status != QuotationStatus.PENDING.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot reject quotation because its current status is {quotation.status}.",
        )

    now_utc = datetime.now(timezone.utc)
    quotation.status = QuotationStatus.REJECTED.value
    quotation.rejected_at = now_utc
    quotation.decision_reason = payload.reason if payload is not None else None

    if rfq.status == RFQStatus.QUOTED.value:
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
