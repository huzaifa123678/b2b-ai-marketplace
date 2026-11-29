"""Dashboard metrics agree with the underlying lifecycle and UTC reporting window."""

from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import text, update

from app.models import Order, Quotation
from tests.test_stage3a_rfq import _create_product, _register_buyer, _register_supplier
from tests.test_stage3b_quotations import _create_open_rfq
from tests.test_stage3d_stage4 import _create_rfq_quote_and_order


def test_dashboard_counts_only_effectively_pending_quotations(client, db_session):
    buyer, _ = _register_buyer(client, "s6-expiry-buyer@example.com", "Expiry Buyer")
    supplier, _ = _register_supplier(client, "s6-expiry-supplier@example.com", "Expiry Supplier")
    product = _create_product(client, supplier)
    quotes = []
    for _ in range(2):
        rfq = _create_open_rfq(client, buyer, product["id"])
        response = client.post(
            f"/api/v1/supplier/rfqs/{rfq['id']}/quotations", headers=supplier,
            json={"quoted_quantity": 25, "unit_price_pkr": "100.00", "delivery_lead_time_days": 2},
        )
        assert response.status_code == 201, response.text
        quotes.append(response.json()["id"])

    expired, current = quotes
    for quote_id, day in [(expired, date.today() - timedelta(days=1)), (current, date.today())]:
        db_session.execute(update(Quotation).where(Quotation.id == UUID(quote_id)).values(valid_until=day))
    db_session.commit()

    buyer_dashboard = client.get("/api/v1/buyer/dashboard", headers=buyer).json()
    supplier_dashboard = client.get("/api/v1/supplier/dashboard", headers=supplier).json()
    assert supplier_dashboard["metrics"]["pending_quotations"] == 1
    assert supplier_dashboard["metrics"]["quotations_submitted_count"] == 2
    assert buyer_dashboard["metrics"]["received_quotations"] == 2
    for dashboard in [buyer_dashboard, supplier_dashboard]:
        assert {quote["id"]: quote["status"] for quote in dashboard["recent_quotations"]} == {
            expired: "EXPIRED", current: "PENDING",
        }
    assert db_session.get(Quotation, UUID(expired)).status == "PENDING"


def test_dashboard_month_buckets_match_the_utc_window_in_other_time_zones(client, db_session):
    buyer, _ = _register_buyer(client, "s6-month-buyer@example.com", "Month Buyer")
    supplier, _ = _register_supplier(client, "s6-month-supplier@example.com", "Month Supplier")
    product = _create_product(client, supplier, min_order_quantity=1)
    _, _, order = _create_rfq_quote_and_order(client, buyer, supplier, product["id"], quantity=10, unit_price_pkr="123.45")
    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    db_session.execute(update(Order).where(Order.id == UUID(order["id"])).values(created_at=month_start))
    db_session.commit()
    db_session.execute(text("SET LOCAL TIME ZONE 'America/Los_Angeles'"))

    for role, headers in [("buyer", buyer), ("supplier", supplier)]:
        response = client.get(f"/api/v1/{role}/dashboard", headers=headers)
        assert response.status_code == 200, response.text
        trends = response.json()["monthly_order_trends"]
        assert trends[-1]["month"] == month_start.strftime("%Y-%m")
        assert (trends[-1]["order_count"], trends[-1]["order_value_pkr"]) == (1, "1234.50")
        assert sum(point["order_count"] for point in trends[:-1]) == 0
