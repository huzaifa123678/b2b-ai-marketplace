"""Stage 4 real database-backed Buyer & Supplier Dashboard aggregation service.

Uses grouped SQL aggregations and eager-loaded bounded queries (zero N+1, strict tenant isolation).
"""

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.models import (
    BuyerProfile,
    InventoryRecord,
    Order,
    OrderStatus,
    Product,
    Quotation,
    QuotationStatus,
    RFQ,
    RFQInvitedSupplier,
    RFQStatus,
    SupplierProfile,
    User,
)
from app.schemas.buyer import (
    BuyerDashboardMetrics,
    BuyerDashboardOrderItem,
    BuyerDashboardQuotationItem,
    BuyerDashboardRFQItem,
    BuyerDashboardResponse,
    BuyerProfileResponse,
    MonthlyOrderTrendPoint,
    OrderStatusBucket,
)
from app.schemas.supplier import (
    SupplierDashboardMetrics,
    SupplierDashboardOrderItem,
    SupplierDashboardProductItem,
    SupplierDashboardQuotationItem,
    SupplierDashboardRFQItem,
    SupplierDashboardResponse,
    SupplierProfileResponse,
)
from app.services.quotation_service import effective_quotation_status, lapsed_pending_quotation

TWO_PLACES = Decimal("0.01")
STATUS_DISPLAY_ORDER = (
    OrderStatus.CONFIRMED.value,
    OrderStatus.PROCESSING.value,
    OrderStatus.SHIPPED.value,
    OrderStatus.DELIVERED.value,
    OrderStatus.CANCELLED.value,
)
IN_PROGRESS_STATUSES = {
    OrderStatus.CONFIRMED.value,
    OrderStatus.PROCESSING.value,
    OrderStatus.SHIPPED.value,
}
ACTION_REQUIRED_STATUSES = {
    OrderStatus.CONFIRMED.value,
    OrderStatus.PROCESSING.value,
}


def _quantize_pkr(amount: Decimal | int | float | None) -> Decimal:
    if amount is None:
        return Decimal("0.00")
    return Decimal(str(amount)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _last_six_month_keys(now_utc: datetime) -> list[tuple[str, str, datetime]]:
    """Return last 6 calendar months in chronological order as (YYYY-MM, 'Mon YYYY', start_utc)."""
    year = now_utc.year
    month = now_utc.month
    months: list[tuple[int, int]] = []
    for _ in range(6):
        months.append((year, month))
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    months.reverse()
    result: list[tuple[str, str, datetime]] = []
    for y, m in months:
        dt = datetime(y, m, 1, tzinfo=timezone.utc)
        result.append((f"{y:04d}-{m:02d}", dt.strftime("%b %Y"), dt))
    return result


def _build_order_analytics(
    db: Session,
    *,
    owner_filter,
) -> tuple[dict[str, int], Decimal, list[OrderStatusBucket], list[MonthlyOrderTrendPoint]]:
    """Compute status counts, non-cancelled PKR total, distribution buckets, and 6-month trend in 2 queries."""
    status_rows = db.execute(
        select(
            Order.status,
            func.count(Order.id),
            func.coalesce(func.sum(Order.total_price_pkr), 0),
        )
        .where(owner_filter)
        .group_by(Order.status)
    ).all()

    counts_by_status: dict[str, int] = {st: 0 for st in STATUS_DISPLAY_ORDER}
    confirmed_value = Decimal("0.00")
    for status_val, cnt, val_sum in status_rows:
        st_str = str(status_val)
        counts_by_status[st_str] = int(cnt or 0)
        if st_str != OrderStatus.CANCELLED.value:
            confirmed_value += _quantize_pkr(val_sum)

    distribution = [
        OrderStatusBucket(status=st, count=counts_by_status.get(st, 0))
        for st in STATUS_DISPLAY_ORDER
    ]

    now_utc = datetime.now(timezone.utc)
    month_specs = _last_six_month_keys(now_utc)
    window_start = month_specs[0][2]

    # Use a timestamp without time zone in UTC so the bucket key is also UTC
    # when the database session returns timestamptz values in another zone.
    month_bucket_expr = func.date_trunc("month", func.timezone("UTC", Order.created_at))
    monthly_rows = db.execute(
        select(
            month_bucket_expr.label("bucket"),
            func.count(Order.id),
            func.coalesce(func.sum(Order.total_price_pkr), 0),
        )
        .where(
            owner_filter,
            Order.status != OrderStatus.CANCELLED.value,
            Order.created_at >= window_start,
        )
        .group_by(month_bucket_expr)
    ).all()

    monthly_map: dict[str, tuple[int, Decimal]] = {}
    for bucket_dt, cnt, val_sum in monthly_rows:
        if bucket_dt is not None:
            key = f"{bucket_dt.year:04d}-{bucket_dt.month:02d}"
            monthly_map[key] = (int(cnt or 0), _quantize_pkr(val_sum))

    trends = [
        MonthlyOrderTrendPoint(
            month=key,
            label=label,
            order_count=monthly_map.get(key, (0, Decimal("0.00")))[0],
            order_value_pkr=monthly_map.get(key, (0, Decimal("0.00")))[1],
        )
        for key, label, _ in month_specs
    ]
    return counts_by_status, _quantize_pkr(confirmed_value), distribution, trends


def build_buyer_dashboard(
    db: Session,
    current_user: User,
    profile: BuyerProfile,
    *,
    profile_response: BuyerProfileResponse,
    completion_percent: int,
) -> BuyerDashboardResponse:
    today = date.today()
    suppliers_count = int(
        db.scalar(
            select(func.count(SupplierProfile.id))
            .join(User, User.id == SupplierProfile.user_id)
            .where(User.is_active.is_(True))
        )
        or 0
    )

    # 1) RFQ status summary
    rfq_status_rows = db.execute(
        select(RFQ.status, func.count(RFQ.id))
        .where(RFQ.buyer_id == profile.id)
        .group_by(RFQ.status)
    ).all()
    total_rfqs = sum(int(cnt or 0) for _, cnt in rfq_status_rows)
    active_rfqs = sum(
        int(cnt or 0)
        for st, cnt in rfq_status_rows
        if str(st) in {RFQStatus.OPEN.value, RFQStatus.QUOTED.value}
    )

    # 2) Quotations received count
    received_quotations = int(
        db.scalar(select(func.count(Quotation.id)).where(Quotation.buyer_id == profile.id)) or 0
    )

    # 3) Order metrics & analytics
    counts_by_status, total_order_value_pkr, distribution, trends = _build_order_analytics(
        db,
        owner_filter=(Order.buyer_id == profile.id),
    )
    total_placed_orders = sum(counts_by_status.values())
    orders_in_progress = sum(counts_by_status.get(st, 0) for st in IN_PROGRESS_STATUSES)
    delivered_orders = counts_by_status.get(OrderStatus.DELIVERED.value, 0)
    cancelled_orders = counts_by_status.get(OrderStatus.CANCELLED.value, 0)

    # 4) Recent RFQs (up to 5) with quotation counts in a single grouped query
    quote_counts_subq = (
        select(Quotation.rfq_id, func.count(Quotation.id).label("quote_count"))
        .where(Quotation.buyer_id == profile.id)
        .group_by(Quotation.rfq_id)
        .subquery()
    )
    recent_rfq_rows = db.execute(
        select(RFQ, func.coalesce(quote_counts_subq.c.quote_count, 0))
        .outerjoin(quote_counts_subq, RFQ.id == quote_counts_subq.c.rfq_id)
        .where(RFQ.buyer_id == profile.id)
        .order_by(RFQ.created_at.desc(), RFQ.id.desc())
        .limit(5)
    ).all()
    recent_rfqs = [
        BuyerDashboardRFQItem(
            id=rfq.id,
            rfq_number=rfq.rfq_number,
            product_name_snapshot=rfq.product_name_snapshot,
            requested_quantity=rfq.requested_quantity,
            unit_of_measure_snapshot=rfq.unit_of_measure_snapshot,
            status=rfq.status,
            quotation_count=int(q_cnt or 0),
            created_at=rfq.created_at,
        )
        for rfq, q_cnt in recent_rfq_rows
    ]

    # 5) Recent Quotations (up to 5)
    recent_quote_rows = list(
        db.scalars(
            select(Quotation)
            .options(joinedload(Quotation.rfq), joinedload(Quotation.supplier))
            .where(Quotation.buyer_id == profile.id)
            .order_by(Quotation.created_at.desc(), Quotation.id.desc())
            .limit(5)
        )
        .unique()
        .all()
    )
    recent_quotations = [
        BuyerDashboardQuotationItem(
            id=q.id,
            quotation_number=q.quotation_number,
            rfq_id=q.rfq_id,
            rfq_number=q.rfq.rfq_number,
            supplier_company_name=q.supplier.company_name,
            product_name_snapshot=q.product_name_snapshot,
            quoted_quantity=q.quoted_quantity,
            total_price_pkr=_quantize_pkr(q.total_price_pkr),
            delivery_lead_time_days=q.delivery_lead_time_days,
            status=effective_quotation_status(q, today=today),
            created_at=q.created_at,
        )
        for q in recent_quote_rows
    ]

    # 6) Recent Orders (up to 5)
    recent_order_rows = list(
        db.scalars(
            select(Order)
            .options(joinedload(Order.supplier))
            .where(Order.buyer_id == profile.id)
            .order_by(Order.created_at.desc(), Order.id.desc())
            .limit(5)
        )
        .unique()
        .all()
    )
    recent_orders = [
        BuyerDashboardOrderItem(
            id=o.id,
            order_number=o.order_number,
            product_name_snapshot=o.product_name_snapshot,
            supplier_company_name=o.supplier.company_name,
            ordered_quantity=o.ordered_quantity,
            unit_of_measure_snapshot=o.unit_of_measure_snapshot,
            total_price_pkr=_quantize_pkr(o.total_price_pkr),
            status=o.status,
            carrier_name=o.carrier_name,
            tracking_number=o.tracking_number,
            created_at=o.created_at,
            updated_at=o.updated_at,
        )
        for o in recent_order_rows
    ]

    return BuyerDashboardResponse(
        user_id=current_user.id,
        full_name=current_user.full_name,
        email=current_user.email,
        role=current_user.role_name,
        profile=profile_response,
        metrics=BuyerDashboardMetrics(
            profile_completion_percent=completion_percent,
            available_suppliers_count=suppliers_count,
            total_placed_orders=total_placed_orders,
            pending_orders=orders_in_progress,
            completed_orders=delivered_orders,
            received_quotations=received_quotations,
            total_rfqs=total_rfqs,
            active_rfqs=active_rfqs,
            orders_in_progress=orders_in_progress,
            delivered_orders=delivered_orders,
            cancelled_orders=cancelled_orders,
            total_order_value_pkr=total_order_value_pkr,
        ),
        recent_rfqs=recent_rfqs,
        recent_quotations=recent_quotations,
        recent_orders=recent_orders,
        order_status_distribution=distribution,
        monthly_order_trends=trends,
    )


def build_supplier_dashboard(
    db: Session,
    current_user: User,
    profile: SupplierProfile,
    *,
    profile_response: SupplierProfileResponse,
    completion_percent: int,
) -> SupplierDashboardResponse:
    today = date.today()
    buyers_count = int(
        db.scalar(
            select(func.count(BuyerProfile.id))
            .join(User, User.id == BuyerProfile.user_id)
            .where(User.is_active.is_(True))
        )
        or 0
    )

    # 1) Product & Inventory summary in one grouped SQL query
    inv_row = db.execute(
        select(
            func.count(Product.id),
            func.coalesce(
                func.sum(
                    case(
                        (
                            (Product.is_active.is_(True)) & (Product.is_admin_suspended.is_(False)),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
            func.coalesce(func.sum(InventoryRecord.available_quantity), 0),
            func.coalesce(func.sum(InventoryRecord.reserved_quantity), 0),
            func.coalesce(
                func.sum(
                    case(
                        (
                            InventoryRecord.available_quantity <= InventoryRecord.low_stock_threshold,
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ),
        )
        .select_from(Product)
        .outerjoin(InventoryRecord, InventoryRecord.product_id == Product.id)
        .where(Product.supplier_id == profile.id)
    ).one()

    total_listed_products = int(inv_row[0] or 0)
    active_listings_count = int(inv_row[1] or 0)
    available_inventory_units = int(inv_row[2] or 0)
    reserved_inventory_units = int(inv_row[3] or 0)
    low_stock_products_count = int(inv_row[4] or 0)

    # 2) Incoming RFQs (direct or invited) & pending actionable opportunities
    invited_rfq_ids = select(RFQInvitedSupplier.rfq_id).where(
        RFQInvitedSupplier.supplier_id == profile.id
    )
    incoming_rfq_filter = or_(
        RFQ.supplier_id == profile.id,
        RFQ.id.in_(invited_rfq_ids),
    )
    quoted_rfq_ids = select(Quotation.rfq_id).where(Quotation.supplier_id == profile.id)

    rfqs_received_count = int(
        db.scalar(select(func.count(func.distinct(RFQ.id))).where(incoming_rfq_filter)) or 0
    )
    pending_rfqs_count = int(
        db.scalar(
            select(func.count(func.distinct(RFQ.id))).where(
                incoming_rfq_filter,
                RFQ.status.in_([RFQStatus.OPEN.value, RFQStatus.QUOTED.value]),
                RFQ.id.not_in(quoted_rfq_ids),
            )
        )
        or 0
    )

    # 3) Quotations summary
    quote_status = case(
        (lapsed_pending_quotation(today), QuotationStatus.EXPIRED.value),
        else_=Quotation.status,
    )
    quote_status_rows = db.execute(
        select(quote_status, func.count(Quotation.id))
        .where(Quotation.supplier_id == profile.id)
        .group_by(quote_status)
    ).all()
    q_counts = {str(st): int(cnt or 0) for st, cnt in quote_status_rows}
    quotations_submitted_count = sum(q_counts.values())
    quotations_accepted_count = q_counts.get(QuotationStatus.ACCEPTED.value, 0)
    pending_quotations = q_counts.get(QuotationStatus.PENDING.value, 0)

    # 4) Order metrics & analytics
    counts_by_status, confirmed_order_value_pkr, distribution, trends = _build_order_analytics(
        db,
        owner_filter=(Order.supplier_id == profile.id),
    )
    total_received_orders = sum(counts_by_status.values())
    orders_requiring_action = sum(counts_by_status.get(st, 0) for st in ACTION_REQUIRED_STATUSES)
    delivered_orders = counts_by_status.get(OrderStatus.DELIVERED.value, 0)
    cancelled_orders = counts_by_status.get(OrderStatus.CANCELLED.value, 0)

    # 5) Recent products & low-stock alerts
    def _serialize_product(prod: Product) -> SupplierDashboardProductItem:
        inv = prod.inventory
        avail = int(inv.available_quantity) if inv is not None else 0
        resv = int(inv.reserved_quantity) if inv is not None else 0
        thresh = int(inv.low_stock_threshold) if inv is not None else 0
        return SupplierDashboardProductItem(
            id=prod.id,
            name=prod.name,
            sku=prod.sku,
            is_active=prod.is_active,
            is_admin_suspended=prod.is_admin_suspended,
            base_price_pkr=_quantize_pkr(prod.base_price_pkr),
            available_quantity=avail,
            reserved_quantity=resv,
            low_stock_threshold=thresh,
            is_low_stock=(inv is not None and avail <= thresh),
        )

    recent_prod_rows = list(
        db.scalars(
            select(Product)
            .options(joinedload(Product.inventory))
            .where(Product.supplier_id == profile.id)
            .order_by(Product.created_at.desc(), Product.id.desc())
            .limit(5)
        )
        .unique()
        .all()
    )
    recent_products = [_serialize_product(p) for p in recent_prod_rows]

    low_stock_rows = list(
        db.scalars(
            select(Product)
            .join(InventoryRecord, InventoryRecord.product_id == Product.id)
            .options(joinedload(Product.inventory))
            .where(
                Product.supplier_id == profile.id,
                InventoryRecord.available_quantity <= InventoryRecord.low_stock_threshold,
            )
            .order_by(InventoryRecord.available_quantity.asc(), Product.name.asc())
            .limit(5)
        )
        .unique()
        .all()
    )
    low_stock_alerts = [_serialize_product(p) for p in low_stock_rows]

    # 6) RFQ opportunities (latest 5 OPEN/QUOTED incoming RFQs)
    opp_rows = list(
        db.scalars(
            select(RFQ)
            .options(joinedload(RFQ.buyer))
            .where(
                incoming_rfq_filter,
                RFQ.status.in_([RFQStatus.OPEN.value, RFQStatus.QUOTED.value]),
            )
            .order_by(RFQ.created_at.desc(), RFQ.id.desc())
            .limit(5)
        )
        .unique()
        .all()
    )
    opp_ids = [r.id for r in opp_rows]
    quoted_opp_set = (
        set(
            db.scalars(
                select(Quotation.rfq_id).where(
                    Quotation.supplier_id == profile.id,
                    Quotation.rfq_id.in_(opp_ids),
                )
            ).all()
        )
        if opp_ids
        else set()
    )
    rfq_opportunities = [
        SupplierDashboardRFQItem(
            id=r.id,
            rfq_number=r.rfq_number,
            buyer_company_name=r.buyer.company_name,
            product_name_snapshot=r.product_name_snapshot,
            requested_quantity=r.requested_quantity,
            unit_of_measure_snapshot=r.unit_of_measure_snapshot,
            delivery_city=r.delivery_city,
            status=r.status,
            has_submitted_quotation=(r.id in quoted_opp_set),
            created_at=r.created_at,
        )
        for r in opp_rows
    ]

    # 7) Recent Quotations (up to 5)
    recent_quote_rows = list(
        db.scalars(
            select(Quotation)
            .options(joinedload(Quotation.rfq), joinedload(Quotation.buyer))
            .where(Quotation.supplier_id == profile.id)
            .order_by(Quotation.created_at.desc(), Quotation.id.desc())
            .limit(5)
        )
        .unique()
        .all()
    )
    recent_quotations = [
        SupplierDashboardQuotationItem(
            id=q.id,
            quotation_number=q.quotation_number,
            rfq_id=q.rfq_id,
            rfq_number=q.rfq.rfq_number,
            buyer_company_name=q.buyer.company_name,
            product_name_snapshot=q.product_name_snapshot,
            quoted_quantity=q.quoted_quantity,
            total_price_pkr=_quantize_pkr(q.total_price_pkr),
            delivery_lead_time_days=q.delivery_lead_time_days,
            status=effective_quotation_status(q, today=today),
            created_at=q.created_at,
        )
        for q in recent_quote_rows
    ]

    # 8) Recent Orders (up to 5)
    recent_order_rows = list(
        db.scalars(
            select(Order)
            .options(joinedload(Order.buyer))
            .where(Order.supplier_id == profile.id)
            .order_by(Order.created_at.desc(), Order.id.desc())
            .limit(5)
        )
        .unique()
        .all()
    )
    recent_orders = [
        SupplierDashboardOrderItem(
            id=o.id,
            order_number=o.order_number,
            buyer_company_name=o.buyer.company_name,
            product_name_snapshot=o.product_name_snapshot,
            ordered_quantity=o.ordered_quantity,
            unit_of_measure_snapshot=o.unit_of_measure_snapshot,
            total_price_pkr=_quantize_pkr(o.total_price_pkr),
            status=o.status,
            carrier_name=o.carrier_name,
            tracking_number=o.tracking_number,
            created_at=o.created_at,
            updated_at=o.updated_at,
        )
        for o in recent_order_rows
    ]

    return SupplierDashboardResponse(
        user_id=current_user.id,
        full_name=current_user.full_name,
        email=current_user.email,
        role=current_user.role_name,
        profile=profile_response,
        metrics=SupplierDashboardMetrics(
            profile_completion_percent=completion_percent,
            verification_status=profile.verification_status,
            registered_buyers_count=buyers_count,
            total_listed_products=total_listed_products,
            pending_quotations=pending_quotations,
            total_received_orders=total_received_orders,
            active_listings_count=active_listings_count,
            available_inventory_units=available_inventory_units,
            reserved_inventory_units=reserved_inventory_units,
            low_stock_products_count=low_stock_products_count,
            rfqs_received_count=rfqs_received_count,
            pending_rfqs_count=pending_rfqs_count,
            quotations_submitted_count=quotations_submitted_count,
            quotations_accepted_count=quotations_accepted_count,
            orders_requiring_action=orders_requiring_action,
            delivered_orders=delivered_orders,
            cancelled_orders=cancelled_orders,
            confirmed_order_value_pkr=confirmed_order_value_pkr,
        ),
        recent_products=recent_products,
        low_stock_alerts=low_stock_alerts,
        rfq_opportunities=rfq_opportunities,
        recent_quotations=recent_quotations,
        recent_orders=recent_orders,
        order_status_distribution=distribution,
        monthly_order_trends=trends,
    )
