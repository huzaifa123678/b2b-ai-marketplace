"""Stage 3C & 3D Bulk Order, Atomic Inventory Reservation, and Fulfillment Tracking service.

Deterministic Lock Order (deadlock-free across Stage 2/3A/3B/3C/3D):
1. Product (`SELECT ... FOR UPDATE` on supplier/admin edits; `SELECT ... FOR SHARE` on order placement)
2. Quotation (`SELECT ... FOR UPDATE` on order placement)
3. Order (`SELECT ... FOR UPDATE` on order cancellation and fulfillment transitions)
4. InventoryRecord (`SELECT ... FOR UPDATE` on reservation, release, and supplier stock updates)
"""

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import logging
import math
from uuid import UUID, uuid4

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.logging_config import log_structured_event
from app.models import (
    BuyerProfile,
    InventoryRecord,
    Order,
    OrderStatus,
    OrderStatusEvent,
    Product,
    Quotation,
    QuotationStatus,
    ReservationStatus,
    SupplierProfile,
    User,
)
from app.schemas.order import (
    OrderCancelRequest,
    OrderCreateRequest,
    OrderDeliverRequest,
    OrderDetailResponse,
    OrderProcessingRequest,
    OrderShipRequest,
    OrderStatusEventResponse,
    PaginatedOrderResponse,
)

order_logger = logging.getLogger("app.order")
TWO_PLACES = Decimal("0.01")
MAX_ORDER_NUMBER_RETRIES = 5
MAX_TOTAL_INVENTORY_CAPACITY = 100_000_000

# Formal server-side order fulfillment transition matrix
ALLOWED_ORDER_TRANSITIONS: dict[str, frozenset[str]] = {
    OrderStatus.CONFIRMED.value: frozenset({OrderStatus.PROCESSING.value, OrderStatus.CANCELLED.value}),
    OrderStatus.PROCESSING.value: frozenset({OrderStatus.SHIPPED.value}),
    OrderStatus.SHIPPED.value: frozenset({OrderStatus.DELIVERED.value}),
    OrderStatus.DELIVERED.value: frozenset(),
    OrderStatus.CANCELLED.value: frozenset(),
}


def _quantize_pkr(amount: Decimal) -> Decimal:
    return amount.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _escape_like_pattern(raw: str) -> str:
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _order_eager_options():
    return (
        joinedload(Order.quotation),
        joinedload(Order.rfq),
        joinedload(Order.buyer),
        joinedload(Order.supplier),
        selectinload(Order.status_events),
    )


def _generate_order_number() -> str:
    today_stamp = datetime.now(timezone.utc).strftime("%Y%m%d")
    return f"ORD-{today_stamp}-{uuid4().hex[:8].upper()}"


def _get_integrity_constraint_name(exc: IntegrityError) -> str:
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if isinstance(constraint_name, str) and constraint_name:
        return constraint_name
    return str(orig or exc)


def _validate_idempotency_key(raw_key: str | None) -> str | None:
    if raw_key is None:
        return None
    cleaned = raw_key.strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Idempotency-Key header cannot be empty.",
        )
    if len(cleaned) > 128 or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Idempotency-Key must be 1 to 128 printable characters without control characters.",
        )
    return cleaned


def _serialize_order(order: Order) -> OrderDetailResponse:
    events = [
        OrderStatusEventResponse(
            id=ev.id,
            from_status=ev.from_status,
            to_status=ev.to_status,
            actor_role=ev.actor_role,
            note=ev.note,
            carrier_name=ev.carrier_name,
            tracking_number=ev.tracking_number,
            created_at=ev.created_at,
        )
        for ev in (order.status_events or [])
    ]
    return OrderDetailResponse(
        id=order.id,
        order_number=order.order_number,
        quotation_id=order.quotation_id,
        quotation_number=order.quotation.quotation_number,
        rfq_id=order.rfq_id,
        rfq_number=order.rfq.rfq_number,
        buyer_id=order.buyer_id,
        buyer_company_name=order.buyer.company_name,
        buyer_city=order.buyer.city,
        buyer_phone=order.buyer.phone,
        supplier_id=order.supplier_id,
        supplier_company_name=order.supplier.company_name,
        supplier_city=order.supplier.city,
        supplier_phone=order.supplier.phone,
        supplier_contact_email=order.supplier.contact_email,
        product_id=order.product_id,
        inventory_record_id=order.inventory_record_id,
        product_name_snapshot=order.product_name_snapshot,
        product_sku_snapshot=order.product_sku_snapshot,
        unit_of_measure_snapshot=order.unit_of_measure_snapshot,
        ordered_quantity=order.ordered_quantity,
        unit_price_pkr=_quantize_pkr(Decimal(order.unit_price_pkr)),
        total_price_pkr=_quantize_pkr(Decimal(order.total_price_pkr)),
        currency=order.currency,
        delivery_lead_time_days=order.delivery_lead_time_days,
        delivery_city=order.delivery_city,
        delivery_address=order.delivery_address,
        buyer_notes=order.buyer_notes,
        reserved_quantity=order.reserved_quantity,
        reservation_status=order.reservation_status,
        reserved_at=order.reserved_at,
        reservation_released_at=order.reservation_released_at,
        status=order.status,
        confirmed_at=order.confirmed_at,
        processing_at=order.processing_at,
        shipped_at=order.shipped_at,
        delivered_at=order.delivered_at,
        carrier_name=order.carrier_name,
        tracking_number=order.tracking_number,
        shipment_notes=order.shipment_notes,
        cancelled_at=order.cancelled_at,
        cancelled_by_role=order.cancelled_by_role,
        cancellation_reason=order.cancellation_reason,
        status_history=events,
        created_at=order.created_at,
        updated_at=order.updated_at,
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


def _paginate_orders(
    db: Session,
    base_stmt,
    *,
    status_filter: str | None,
    q: str | None = None,
    page: int,
    page_size: int,
) -> PaginatedOrderResponse:
    stmt = base_stmt
    if status_filter:
        stmt = stmt.where(Order.status == status_filter)
    if q is not None and q.strip():
        pattern = f"%{_escape_like_pattern(q.strip())}%"
        stmt = stmt.where(
            or_(
                Order.order_number.ilike(pattern, escape="\\"),
                Order.product_name_snapshot.ilike(pattern, escape="\\"),
                Order.product_sku_snapshot.ilike(pattern, escape="\\"),
            )
        )

    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1

    if total == 0 or page > total_pages:
        return PaginatedOrderResponse(
            items=[],
            total=int(total),
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )

    rows = list(
        db.scalars(
            stmt.options(*_order_eager_options())
            .order_by(Order.created_at.desc(), Order.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        .unique()
        .all()
    )
    return PaginatedOrderResponse(
        items=[_serialize_order(row) for row in rows],
        total=int(total),
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def place_buyer_order(
    db: Session,
    current_user: User,
    quotation_id: UUID,
    payload: OrderCreateRequest | None = None,
    *,
    idempotency_key: str | None = None,
) -> tuple[OrderDetailResponse, bool]:
    """Atomically place a CONFIRMED bulk order from an ACCEPTED quotation and reserve inventory.

    Returns (OrderDetailResponse, created: bool).
    `created=False` indicates a safe idempotent replay returning HTTP 200 OK.
    """
    validated_key = _validate_idempotency_key(idempotency_key)
    buyer = _get_buyer_profile_or_404(db, current_user)

    # Non-locking ownership pre-check so unauthorized callers never wait on another tenant's row lock
    owned_row = db.execute(
        select(Quotation.id, Quotation.product_id).where(
            Quotation.id == quotation_id,
            Quotation.buyer_id == buyer.id,
        )
    ).first()
    if owned_row is None:
        exists_row = db.scalar(select(Quotation.id).where(Quotation.id == quotation_id))
        if exists_row is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not authorized to place an order for another buyer's quotation.",
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Quotation not found.",
        )

    owned_product_id: UUID = owned_row[1]

    # Consistent global lock order: Product (FOR SHARE) -> Quotation (FOR UPDATE) -> InventoryRecord (FOR UPDATE).
    product = db.scalar(
        select(Product)
        .where(Product.id == owned_product_id)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    )
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Associated product record not found.",
        )

    quotation = db.scalar(
        select(Quotation)
        .where(Quotation.id == quotation_id, Quotation.buyer_id == buyer.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if quotation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Quotation not found.",
        )

    req_delivery_city = (
        payload.delivery_city
        if (payload is not None and payload.delivery_city is not None)
        else quotation.rfq.delivery_city
    )
    req_delivery_address = (
        payload.delivery_address
        if (payload is not None and payload.delivery_address is not None)
        else quotation.rfq.delivery_address
    )
    req_buyer_notes = payload.buyer_notes if payload is not None else None

    # 1) Check idempotency key reuse across different quotations or safe replay on this quotation
    if validated_key is not None:
        keyed_order = db.scalar(
            select(Order)
            .options(*_order_eager_options())
            .where(
                Order.buyer_id == buyer.id,
                Order.idempotency_key == validated_key,
            )
        )
        if keyed_order is not None:
            if (
                keyed_order.quotation_id == quotation.id
                and keyed_order.delivery_city == req_delivery_city
                and keyed_order.delivery_address == req_delivery_address
                and keyed_order.buyer_notes == req_buyer_notes
            ):
                return _serialize_order(keyed_order), False
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Idempotency-Key has already been used for a different order request.",
            )

    # 2) Prevent duplicate order for the same quotation
    existing_for_quote = db.scalar(
        select(Order.id).where(Order.quotation_id == quotation.id)
    )
    if existing_for_quote is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An order has already been placed for this accepted quotation.",
        )

    # 3) Only ACCEPTED quotations can become orders
    if quotation.status != QuotationStatus.ACCEPTED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Only ACCEPTED quotations can be converted into orders (current status: {quotation.status}).",
        )

    # Revalidate supplier account active status and product listing eligibility under lock
    supplier_is_active = db.scalar(
        select(User.is_active)
        .join(SupplierProfile, SupplierProfile.user_id == User.id)
        .where(SupplierProfile.id == quotation.supplier_id)
    )
    if not supplier_is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot place order because the supplier account is currently inactive.",
        )

    if product.is_admin_suspended:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot place order because the product listing is currently suspended by an administrator.",
        )

    is_catalog_backed = quotation.supplier_id == product.supplier_id
    if is_catalog_backed and not product.is_active:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot place order because the product listing is currently inactive.",
        )

    now_utc = datetime.now(timezone.utc)
    ordered_qty = int(quotation.quoted_quantity)
    unit_price = _quantize_pkr(Decimal(quotation.unit_price_pkr))
    total_price = _quantize_pkr(unit_price * Decimal(ordered_qty))

    inventory_record_id: UUID | None = None
    reserved_qty = 0
    reservation_status = ReservationStatus.NOT_APPLICABLE.value
    reserved_at: datetime | None = None

    # 4) Catalog-backed atomic inventory reservation strictly for the product-owning supplier
    if is_catalog_backed:
        inv = db.scalar(
            select(InventoryRecord)
            .where(InventoryRecord.product_id == product.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if inv is None or inv.available_quantity < ordered_qty:
            avail = inv.available_quantity if inv is not None else 0
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Insufficient available inventory to reserve {ordered_qty} unit(s) "
                    f"(currently available: {avail})."
                ),
            )
        if inv.reserved_quantity + ordered_qty > MAX_TOTAL_INVENTORY_CAPACITY:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Reserving this quantity would exceed supported inventory capacity.",
            )

        inv.available_quantity -= ordered_qty
        inv.reserved_quantity += ordered_qty
        inventory_record_id = inv.id
        reserved_qty = ordered_qty
        reservation_status = ReservationStatus.RESERVED.value
        reserved_at = now_utc

    delivery_city = req_delivery_city
    delivery_address = req_delivery_address
    buyer_notes = req_buyer_notes

    order: Order | None = None
    for attempt in range(MAX_ORDER_NUMBER_RETRIES):
        candidate = Order(
            order_number=_generate_order_number(),
            quotation_id=quotation.id,
            rfq_id=quotation.rfq_id,
            buyer_id=buyer.id,
            supplier_id=quotation.supplier_id,
            product_id=quotation.product_id,
            inventory_record_id=inventory_record_id,
            product_name_snapshot=quotation.product_name_snapshot,
            product_sku_snapshot=quotation.product_sku_snapshot,
            unit_of_measure_snapshot=quotation.unit_of_measure_snapshot,
            ordered_quantity=ordered_qty,
            unit_price_pkr=unit_price,
            total_price_pkr=total_price,
            currency="PKR",
            delivery_lead_time_days=quotation.delivery_lead_time_days,
            delivery_city=delivery_city,
            delivery_address=delivery_address,
            buyer_notes=buyer_notes,
            reserved_quantity=reserved_qty,
            reservation_status=reservation_status,
            reserved_at=reserved_at,
            status=OrderStatus.CONFIRMED.value,
            confirmed_at=now_utc,
            idempotency_key=validated_key,
        )
        try:
            with db.begin_nested():
                db.add(candidate)
                db.flush()
            order = candidate
            break
        except IntegrityError as exc:
            constraint = _get_integrity_constraint_name(exc)
            if "ix_orders_order_number" in constraint or "order_number" in constraint:
                if attempt + 1 >= MAX_ORDER_NUMBER_RETRIES:
                    db.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Unable to generate a unique order reference number. Please retry.",
                    )
                continue
            db.rollback()
            if "ix_orders_buyer_idempotency_key" in constraint and validated_key is not None:
                existing = db.scalar(
                    select(Order)
                    .options(*_order_eager_options())
                    .where(
                        Order.buyer_id == buyer.id,
                        Order.idempotency_key == validated_key,
                    )
                )
                if (
                    existing is not None
                    and existing.quotation_id == quotation.id
                    and existing.delivery_city == req_delivery_city
                    and existing.delivery_address == req_delivery_address
                    and existing.buyer_notes == req_buyer_notes
                ):
                    return _serialize_order(existing), False
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Idempotency-Key has already been used for a different order request.",
                )
            if "ix_orders_quotation_id" in constraint or "quotation_id" in constraint:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="An order has already been placed for this accepted quotation.",
                )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Conflicting order request detected. Please retry.",
            )

    assert order is not None
    # Record initial immutable audit event atomically with order creation
    db.add(
        OrderStatusEvent(
            order_id=order.id,
            from_status=None,
            to_status=OrderStatus.CONFIRMED.value,
            actor_role="BUYER",
            actor_user_id=current_user.id,
            note="Bulk order placed and confirmed.",
            created_at=now_utc,
        )
    )

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conflicting order or inventory state detected. Please retry.",
        )

    db.expire_all()
    created = db.scalar(select(Order).options(*_order_eager_options()).where(Order.id == order.id))
    assert created is not None

    log_structured_event(
        order_logger,
        logging.INFO,
        "order_placed",
        user_id=str(current_user.id),
        role=current_user.role_name,
        rfq_id=str(created.rfq_id),
        quotation_id=str(created.quotation_id),
        order_id=str(created.id),
        outcome="confirmed",
    )
    return _serialize_order(created), True


def list_buyer_orders(
    db: Session,
    current_user: User,
    *,
    status_filter: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedOrderResponse:
    buyer = _get_buyer_profile_or_404(db, current_user)
    return _paginate_orders(
        db,
        select(Order).where(Order.buyer_id == buyer.id),
        status_filter=status_filter,
        q=q,
        page=page,
        page_size=page_size,
    )


def get_buyer_order(
    db: Session,
    current_user: User,
    order_id: UUID,
) -> OrderDetailResponse:
    buyer = _get_buyer_profile_or_404(db, current_user)
    order = db.scalar(select(Order).options(*_order_eager_options()).where(Order.id == order_id))
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found.")
    if order.buyer_id != buyer.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to access another buyer's order.",
        )
    return _serialize_order(order)


def list_supplier_orders(
    db: Session,
    current_user: User,
    *,
    status_filter: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedOrderResponse:
    supplier = _get_supplier_profile_or_404(db, current_user)
    return _paginate_orders(
        db,
        select(Order).where(Order.supplier_id == supplier.id),
        status_filter=status_filter,
        q=q,
        page=page,
        page_size=page_size,
    )


def get_supplier_order(
    db: Session,
    current_user: User,
    order_id: UUID,
) -> OrderDetailResponse:
    supplier = _get_supplier_profile_or_404(db, current_user)
    order = db.scalar(select(Order).options(*_order_eager_options()).where(Order.id == order_id))
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found.")
    if order.supplier_id != supplier.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to access another supplier's order.",
        )
    return _serialize_order(order)


def _lock_supplier_order_for_update(
    db: Session,
    current_user: User,
    order_id: UUID,
    *,
    action_label: str,
) -> Order:
    supplier = _get_supplier_profile_or_404(db, current_user)
    # Owner-scoped FOR UPDATE ensures unauthorized callers never block another tenant's row lock
    order = db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.supplier_id == supplier.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if order is None:
        exists_row = db.scalar(select(Order.id).where(Order.id == order_id))
        if exists_row is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"You are not authorized to {action_label} another supplier's order.",
            )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found.")
    return order


def _assert_transition_allowed(order: Order, target_status: OrderStatus) -> None:
    allowed = ALLOWED_ORDER_TRANSITIONS.get(order.status, frozenset())
    if target_status.value not in allowed:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Cannot transition order from {order.status} to {target_status.value}. "
                f"Permitted next status(es): {', '.join(sorted(allowed)) or 'none (terminal state)'}."
            ),
        )


def start_supplier_order_processing(
    db: Session,
    current_user: User,
    order_id: UUID,
    payload: OrderProcessingRequest | None = None,
) -> OrderDetailResponse:
    order = _lock_supplier_order_for_update(db, current_user, order_id, action_label="process")
    _assert_transition_allowed(order, OrderStatus.PROCESSING)

    now_utc = datetime.now(timezone.utc)
    note = payload.note if payload is not None else None
    from_status = order.status
    order.status = OrderStatus.PROCESSING.value
    order.processing_at = now_utc

    db.add(
        OrderStatusEvent(
            order_id=order.id,
            from_status=from_status,
            to_status=OrderStatus.PROCESSING.value,
            actor_role="SUPPLIER",
            actor_user_id=current_user.id,
            note=note or "Supplier started order preparation and fulfillment.",
            created_at=now_utc,
        )
    )
    db.commit()
    db.expire_all()

    refreshed = db.scalar(select(Order).options(*_order_eager_options()).where(Order.id == order.id))
    assert refreshed is not None
    log_structured_event(
        order_logger,
        logging.INFO,
        "order_processing_started",
        user_id=str(current_user.id),
        role=current_user.role_name,
        order_id=str(refreshed.id),
        outcome="processing",
    )
    return _serialize_order(refreshed)


def ship_supplier_order(
    db: Session,
    current_user: User,
    order_id: UUID,
    payload: OrderShipRequest,
) -> OrderDetailResponse:
    order = _lock_supplier_order_for_update(db, current_user, order_id, action_label="ship")
    _assert_transition_allowed(order, OrderStatus.SHIPPED)

    now_utc = datetime.now(timezone.utc)
    from_status = order.status
    order.status = OrderStatus.SHIPPED.value
    order.shipped_at = now_utc
    order.carrier_name = payload.carrier_name
    order.tracking_number = payload.tracking_number
    order.shipment_notes = payload.shipment_notes

    db.add(
        OrderStatusEvent(
            order_id=order.id,
            from_status=from_status,
            to_status=OrderStatus.SHIPPED.value,
            actor_role="SUPPLIER",
            actor_user_id=current_user.id,
            note=payload.shipment_notes or f"Dispatched via {payload.carrier_name}.",
            carrier_name=payload.carrier_name,
            tracking_number=payload.tracking_number,
            created_at=now_utc,
        )
    )
    db.commit()
    db.expire_all()

    refreshed = db.scalar(select(Order).options(*_order_eager_options()).where(Order.id == order.id))
    assert refreshed is not None
    log_structured_event(
        order_logger,
        logging.INFO,
        "order_shipped",
        user_id=str(current_user.id),
        role=current_user.role_name,
        order_id=str(refreshed.id),
        outcome="shipped",
    )
    return _serialize_order(refreshed)


def deliver_supplier_order(
    db: Session,
    current_user: User,
    order_id: UUID,
    payload: OrderDeliverRequest | None = None,
) -> OrderDetailResponse:
    order = _lock_supplier_order_for_update(db, current_user, order_id, action_label="deliver")
    _assert_transition_allowed(order, OrderStatus.DELIVERED)

    now_utc = datetime.now(timezone.utc)
    note = payload.note if payload is not None else None
    from_status = order.status
    order.status = OrderStatus.DELIVERED.value
    order.delivered_at = now_utc

    db.add(
        OrderStatusEvent(
            order_id=order.id,
            from_status=from_status,
            to_status=OrderStatus.DELIVERED.value,
            actor_role="SUPPLIER",
            actor_user_id=current_user.id,
            note=note or "Order marked delivered to buyer.",
            created_at=now_utc,
        )
    )
    db.commit()
    db.expire_all()

    refreshed = db.scalar(select(Order).options(*_order_eager_options()).where(Order.id == order.id))
    assert refreshed is not None
    log_structured_event(
        order_logger,
        logging.INFO,
        "order_delivered",
        user_id=str(current_user.id),
        role=current_user.role_name,
        order_id=str(refreshed.id),
        outcome="delivered",
    )
    return _serialize_order(refreshed)


def _cancel_order_locked(
    db: Session,
    current_user: User,
    order: Order,
    *,
    cancelled_by_role: str,
    payload: OrderCancelRequest | None,
) -> OrderDetailResponse:
    if order.status != OrderStatus.CONFIRMED.value:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot cancel order because its current status is {order.status}.",
        )

    now_utc = datetime.now(timezone.utc)

    # Atomic reservation release with strict accounting validation across all non-cancelled reserved orders
    if order.reservation_status == ReservationStatus.RESERVED.value:
        if order.inventory_record_id is None or order.reserved_quantity <= 0:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Order reservation record is inconsistent and cannot be released.",
            )
        inv = db.scalar(
            select(InventoryRecord)
            .where(InventoryRecord.id == order.inventory_record_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if inv is None:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Associated inventory record is missing; cannot safely release order reservation.",
            )
        aggregate_active_reserved = int(
            db.scalar(
                select(func.coalesce(func.sum(Order.reserved_quantity), 0)).where(
                    Order.inventory_record_id == inv.id,
                    Order.status != OrderStatus.CANCELLED.value,
                    Order.reservation_status == ReservationStatus.RESERVED.value,
                )
            )
            or 0
        )
        if inv.reserved_quantity != aggregate_active_reserved or inv.reserved_quantity < order.reserved_quantity:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Inventory reserved balance ({inv.reserved_quantity}) does not match "
                    f"aggregate active order reservations ({aggregate_active_reserved}); cannot safely release."
                ),
            )
        if inv.available_quantity + order.reserved_quantity > MAX_TOTAL_INVENTORY_CAPACITY:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Releasing reserved stock would exceed supported inventory capacity.",
            )
        inv.reserved_quantity -= order.reserved_quantity
        inv.available_quantity += order.reserved_quantity
        order.reservation_status = ReservationStatus.RELEASED.value
        order.reservation_released_at = now_utc
    elif order.reservation_status == ReservationStatus.NOT_APPLICABLE.value:
        if order.inventory_record_id is not None or order.reserved_quantity != 0:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="External order reservation metadata is inconsistent and cannot be cancelled safely.",
            )
    else:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot cancel CONFIRMED order with inconsistent reservation_status={order.reservation_status}.",
        )

    order.status = OrderStatus.CANCELLED.value
    order.cancelled_at = now_utc
    order.cancelled_by_role = cancelled_by_role
    order.cancellation_reason = payload.reason if payload is not None else None

    db.add(
        OrderStatusEvent(
            order_id=order.id,
            from_status=OrderStatus.CONFIRMED.value,
            to_status=OrderStatus.CANCELLED.value,
            actor_role=cancelled_by_role,
            actor_user_id=current_user.id,
            note=order.cancellation_reason or f"Order cancelled by {cancelled_by_role.lower()}.",
            created_at=now_utc,
        )
    )

    db.commit()
    db.expire_all()

    refreshed = db.scalar(select(Order).options(*_order_eager_options()).where(Order.id == order.id))
    assert refreshed is not None

    log_structured_event(
        order_logger,
        logging.INFO,
        "order_cancelled",
        user_id=str(current_user.id),
        role=current_user.role_name,
        rfq_id=str(refreshed.rfq_id),
        quotation_id=str(refreshed.quotation_id),
        order_id=str(refreshed.id),
        outcome="cancelled",
    )
    return _serialize_order(refreshed)


def cancel_buyer_order(
    db: Session,
    current_user: User,
    order_id: UUID,
    payload: OrderCancelRequest | None = None,
) -> OrderDetailResponse:
    buyer = _get_buyer_profile_or_404(db, current_user)
    order = db.scalar(
        select(Order)
        .where(Order.id == order_id, Order.buyer_id == buyer.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if order is None:
        exists_row = db.scalar(select(Order.id).where(Order.id == order_id))
        if exists_row is not None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not authorized to cancel another buyer's order.",
            )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found.")

    return _cancel_order_locked(
        db,
        current_user,
        order,
        cancelled_by_role="BUYER",
        payload=payload,
    )


def cancel_supplier_order(
    db: Session,
    current_user: User,
    order_id: UUID,
    payload: OrderCancelRequest | None = None,
) -> OrderDetailResponse:
    order = _lock_supplier_order_for_update(db, current_user, order_id, action_label="cancel")
    return _cancel_order_locked(
        db,
        current_user,
        order,
        cancelled_by_role="SUPPLIER",
        payload=payload,
    )


def list_admin_orders(
    db: Session,
    *,
    status_filter: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> PaginatedOrderResponse:
    return _paginate_orders(
        db,
        select(Order),
        status_filter=status_filter,
        q=q,
        page=page,
        page_size=page_size,
    )
