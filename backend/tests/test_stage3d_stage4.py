"""Stage 3D (Order Tracking & Fulfillment Lifecycle) and Stage 4 (Buyer & Supplier Dashboards) TDD suite."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import os
from pathlib import Path
from uuid import uuid4

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db.base import Base
from app.models import Category, InventoryRecord, Order, Product
from tests.conftest import TestingSessionLocal


def _register_buyer(client: TestClient, email: str, company: str, city: str = "Lahore") -> dict:
    res = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": email,
            "password": "BuyerPassword123",
            "full_name": f"Procurement Lead ({company})",
            "company_name": company,
            "city": city,
            "country": "Pakistan",
            "phone": "+92-300-1112233",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _register_supplier(client: TestClient, email: str, company: str, city: str = "Karachi") -> dict:
    res = client.post(
        "/api/v1/auth/register/supplier",
        json={
            "email": email,
            "password": "SupplierPassword123",
            "full_name": f"Sales Director ({company})",
            "company_name": company,
            "business_type": "Manufacturer",
            "city": city,
            "country": "Pakistan",
            "phone": "+92-321-4445566",
        },
    )
    assert res.status_code == 201, res.text
    data = res.json()
    prof_res = client.put(
        "/api/v1/supplier/profile",
        headers={"Authorization": f"Bearer {data['access_token']}"},
        json={"contact_email": f"sales.{email}"},
    )
    assert prof_res.status_code == 200, prof_res.text
    return data


def _get_seeded_category(db_session: Session) -> Category:
    category = db_session.scalar(select(Category).where(Category.slug == "electronics-it"))
    assert category is not None
    return category


def _create_product(
    client: TestClient,
    supplier_headers: dict[str, str],
    category_id: str,
    *,
    name: str,
    sku: str,
    base_price_pkr: str = "25000.00",
    available_quantity: int = 100,
    low_stock_threshold: int = 10,
    min_order_quantity: int = 5,
) -> dict:
    res = client.post(
        "/api/v1/supplier/products",
        headers=supplier_headers,
        json={
            "category_id": category_id,
            "name": name,
            "sku": sku,
            "description": f"Industrial B2B supply item: {name}",
            "unit_of_measure": "units",
            "base_price_pkr": base_price_pkr,
            "min_order_quantity": min_order_quantity,
            "available_quantity": available_quantity,
            "low_stock_threshold": low_stock_threshold,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _create_rfq_quote_and_order(
    client: TestClient,
    buyer_headers: dict[str, str],
    supplier_headers: dict[str, str],
    product_id: str,
    *,
    quantity: int = 10,
    unit_price_pkr: str = "24000.00",
    delivery_city: str = "Lahore",
) -> tuple[dict, dict, dict]:
    rfq_res = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": product_id,
            "requested_quantity": quantity,
            "target_unit_price_pkr": unit_price_pkr,
            "requirements": "Standard B2B bulk delivery with GST invoice.",
            "delivery_city": delivery_city,
            "delivery_address": "Plot 14, Industrial Estate, Lahore",
        },
    )
    assert rfq_res.status_code == 201, rfq_res.text
    rfq = rfq_res.json()

    quote_res = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=supplier_headers,
        json={
            "quoted_quantity": quantity,
            "unit_price_pkr": unit_price_pkr,
            "delivery_lead_time_days": 5,
            "supplier_notes": "Ready in Karachi warehouse.",
        },
    )
    assert quote_res.status_code == 201, quote_res.text
    quote = quote_res.json()

    accept_res = client.post(
        f"/api/v1/buyer/quotations/{quote['id']}/accept",
        headers=buyer_headers,
        json={"reason": "Approved commercial pricing."},
    )
    assert accept_res.status_code == 200, accept_res.text

    order_res = client.post(
        f"/api/v1/buyer/quotations/{quote['id']}/orders",
        headers=buyer_headers,
        json={"buyer_notes": "Deliver to Dock B."},
    )
    assert order_res.status_code == 201, order_res.text
    return rfq, quote, order_res.json()


def test_stage3d_full_order_tracking_lifecycle_and_audit_history(
    client: TestClient,
    db_session: Session,
) -> None:
    buyer = _register_buyer(client, "buyer.track@example.com", "Apex Builders")
    supplier = _register_supplier(client, "supplier.track@example.com", "Indus Tech Supply")
    buyer_headers = {"Authorization": f"Bearer {buyer['access_token']}"}
    supplier_headers = {"Authorization": f"Bearer {supplier['access_token']}"}
    category = _get_seeded_category(db_session)

    product = _create_product(
        client,
        supplier_headers,
        str(category.id),
        name="Enterprise Rack Switch 24P",
        sku="SW-24P-3D",
        available_quantity=50,
    )
    _, _, order = _create_rfq_quote_and_order(
        client, buyer_headers, supplier_headers, product["id"], quantity=10
    )
    order_id = order["id"]

    # Initial CONFIRMED state includes initial audit event & authorized supplier contact info
    assert order["status"] == "CONFIRMED"
    assert order["processing_at"] is None
    assert order["shipped_at"] is None
    assert order["delivered_at"] is None
    assert order["carrier_name"] is None
    assert order["tracking_number"] is None
    assert order["supplier_phone"] == "+92-321-4445566"
    assert order["supplier_contact_email"] == "sales.supplier.track@example.com"
    assert len(order["status_history"]) == 1
    assert order["status_history"][0]["from_status"] is None
    assert order["status_history"][0]["to_status"] == "CONFIRMED"
    assert order["status_history"][0]["actor_role"] == "BUYER"

    # 1) CONFIRMED -> PROCESSING
    proc_res = client.post(
        f"/api/v1/supplier/orders/{order_id}/process",
        headers=supplier_headers,
        json={"note": "Picking and quality inspection started in Karachi warehouse."},
    )
    assert proc_res.status_code == 200, proc_res.text
    proc_order = proc_res.json()
    assert proc_order["status"] == "PROCESSING"
    assert proc_order["processing_at"] is not None
    assert proc_order["reservation_status"] == "RESERVED"
    assert proc_order["reserved_quantity"] == 10
    assert [e["to_status"] for e in proc_order["status_history"]] == ["CONFIRMED", "PROCESSING"]
    assert proc_order["status_history"][-1]["from_status"] == "CONFIRMED"
    assert proc_order["status_history"][-1]["actor_role"] == "SUPPLIER"
    assert "quality inspection" in (proc_order["status_history"][-1]["note"] or "")

    # 2) PROCESSING -> SHIPPED
    ship_res = client.post(
        f"/api/v1/supplier/orders/{order_id}/ship",
        headers=supplier_headers,
        json={
            "carrier_name": "TCS Cargo Freight",
            "tracking_number": "TCS-PK-99887766",
            "shipment_notes": "Palletized in 2 sealed crates; bilty attached.",
        },
    )
    assert ship_res.status_code == 200, ship_res.text
    ship_order = ship_res.json()
    assert ship_order["status"] == "SHIPPED"
    assert ship_order["shipped_at"] is not None
    assert ship_order["carrier_name"] == "TCS Cargo Freight"
    assert ship_order["tracking_number"] == "TCS-PK-99887766"
    assert ship_order["shipment_notes"] == "Palletized in 2 sealed crates; bilty attached."
    assert [e["to_status"] for e in ship_order["status_history"]] == [
        "CONFIRMED",
        "PROCESSING",
        "SHIPPED",
    ]
    assert ship_order["status_history"][-1]["carrier_name"] == "TCS Cargo Freight"
    assert ship_order["status_history"][-1]["tracking_number"] == "TCS-PK-99887766"

    # Buyer sees updated shipment details immediately
    buyer_view = client.get(f"/api/v1/buyer/orders/{order_id}", headers=buyer_headers)
    assert buyer_view.status_code == 200
    assert buyer_view.json()["status"] == "SHIPPED"
    assert buyer_view.json()["tracking_number"] == "TCS-PK-99887766"
    assert buyer_view.json()["carrier_name"] == "TCS Cargo Freight"

    # 3) SHIPPED -> DELIVERED
    deliv_res = client.post(
        f"/api/v1/supplier/orders/{order_id}/deliver",
        headers=supplier_headers,
        json={"note": "Signed POD received by Warehouse Manager."},
    )
    assert deliv_res.status_code == 200, deliv_res.text
    deliv_order = deliv_res.json()
    assert deliv_order["status"] == "DELIVERED"
    assert deliv_order["delivered_at"] is not None
    assert [e["to_status"] for e in deliv_order["status_history"]] == [
        "CONFIRMED",
        "PROCESSING",
        "SHIPPED",
        "DELIVERED",
    ]

    # Inventory remains reserved (40 available, 10 reserved) across fulfillment
    inv = db_session.scalar(select(InventoryRecord).where(InventoryRecord.product_id == product["id"]))
    assert inv is not None
    assert inv.available_quantity == 40
    assert inv.reserved_quantity == 10


def test_stage3d_forbidden_transitions_rbac_and_validation(
    client: TestClient,
    db_session: Session,
) -> None:
    buyer = _register_buyer(client, "buyer.rules@example.com", "Buyer Rules Co")
    supplier_a = _register_supplier(client, "supa.rules@example.com", "Supplier A Co")
    supplier_b = _register_supplier(client, "supb.rules@example.com", "Supplier B Co")
    buyer_headers = {"Authorization": f"Bearer {buyer['access_token']}"}
    sup_a_headers = {"Authorization": f"Bearer {supplier_a['access_token']}"}
    sup_b_headers = {"Authorization": f"Bearer {supplier_b['access_token']}"}
    category = _get_seeded_category(db_session)

    product = _create_product(
        client, sup_a_headers, str(category.id), name="Bulk Cable Spool", sku="CBL-3D-1"
    )
    _, _, order = _create_rfq_quote_and_order(
        client, buyer_headers, sup_a_headers, product["id"], quantity=10
    )
    order_id = order["id"]

    # RBAC: Buyer cannot invoke supplier fulfillment endpoints (403)
    assert client.post(f"/api/v1/supplier/orders/{order_id}/process", headers=buyer_headers).status_code == 403
    assert (
        client.post(
            f"/api/v1/supplier/orders/{order_id}/ship",
            headers=buyer_headers,
            json={"carrier_name": "DHL", "tracking_number": "TRK-1"},
        ).status_code
        == 403
    )
    assert client.post(f"/api/v1/supplier/orders/{order_id}/deliver", headers=buyer_headers).status_code == 403

    # Cross-tenant: Supplier B cannot transition Supplier A's order (403)
    assert client.post(f"/api/v1/supplier/orders/{order_id}/process", headers=sup_b_headers).status_code == 403
    assert (
        client.post(
            f"/api/v1/supplier/orders/{order_id}/ship",
            headers=sup_b_headers,
            json={"carrier_name": "TCS", "tracking_number": "TRK-99"},
        ).status_code
        == 403
    )
    assert client.post(f"/api/v1/supplier/orders/{order_id}/deliver", headers=sup_b_headers).status_code == 403

    # Non-existent order returns 404
    assert client.post(f"/api/v1/supplier/orders/{uuid4()}/process", headers=sup_a_headers).status_code == 404

    # Cannot skip CONFIRMED -> SHIPPED or CONFIRMED -> DELIVERED
    assert (
        client.post(
            f"/api/v1/supplier/orders/{order_id}/ship",
            headers=sup_a_headers,
            json={"carrier_name": "TCS", "tracking_number": "TRK-123"},
        ).status_code
        == 409
    )
    assert client.post(f"/api/v1/supplier/orders/{order_id}/deliver", headers=sup_a_headers).status_code == 409

    # Move to PROCESSING
    assert client.post(f"/api/v1/supplier/orders/{order_id}/process", headers=sup_a_headers).status_code == 200

    # Duplicate PROCESSING -> PROCESSING rejected (409)
    assert client.post(f"/api/v1/supplier/orders/{order_id}/process", headers=sup_a_headers).status_code == 409

    # Cannot skip PROCESSING -> DELIVERED
    assert client.post(f"/api/v1/supplier/orders/{order_id}/deliver", headers=sup_a_headers).status_code == 409

    # Cancellation rejected once PROCESSING begins (both buyer and supplier)
    assert client.post(f"/api/v1/buyer/orders/{order_id}/cancel", headers=buyer_headers).status_code == 409
    assert client.post(f"/api/v1/supplier/orders/{order_id}/cancel", headers=sup_a_headers).status_code == 409

    # Shipment validation: blank carrier/tracking, NUL chars, extra fields rejected with 422
    bad_ship = client.post(
        f"/api/v1/supplier/orders/{order_id}/ship",
        headers=sup_a_headers,
        json={"carrier_name": "   ", "tracking_number": "TRK-10"},
    )
    assert bad_ship.status_code == 422

    bad_extra = client.post(
        f"/api/v1/supplier/orders/{order_id}/ship",
        headers=sup_a_headers,
        json={"carrier_name": "TCS", "tracking_number": "TRK-10", "unexpected": "nope"},
    )
    assert bad_extra.status_code == 422

    # Valid ship & deliver
    assert (
        client.post(
            f"/api/v1/supplier/orders/{order_id}/ship",
            headers=sup_a_headers,
            json={"carrier_name": "Leopards Cargo", "tracking_number": "LEO-7788"},
        ).status_code
        == 200
    )
    assert client.post(f"/api/v1/supplier/orders/{order_id}/deliver", headers=sup_a_headers).status_code == 200

    # DELIVERED is terminal: cannot reverse or cancel
    assert client.post(f"/api/v1/supplier/orders/{order_id}/process", headers=sup_a_headers).status_code == 409
    assert (
        client.post(
            f"/api/v1/supplier/orders/{order_id}/ship",
            headers=sup_a_headers,
            json={"carrier_name": "Leopards", "tracking_number": "LEO-9999"},
        ).status_code
        == 409
    )
    assert client.post(f"/api/v1/buyer/orders/{order_id}/cancel", headers=buyer_headers).status_code == 409

    # CANCELLED is terminal: cannot start processing
    _, _, order2 = _create_rfq_quote_and_order(
        client, buyer_headers, sup_a_headers, product["id"], quantity=5
    )
    cancel_res = client.post(
        f"/api/v1/buyer/orders/{order2['id']}/cancel",
        headers=buyer_headers,
        json={"reason": "Budget revision."},
    )
    assert cancel_res.status_code == 200
    assert [e["to_status"] for e in cancel_res.json()["status_history"]] == ["CONFIRMED", "CANCELLED"]
    assert client.post(f"/api/v1/supplier/orders/{order2['id']}/process", headers=sup_a_headers).status_code == 409


def test_stage3d_sibling_order_cancellation_accounts_for_in_progress_and_delivered_reservations(
    client: TestClient,
    db_session: Session,
) -> None:
    """Cancelling a CONFIRMED order must succeed when sibling orders on the same SKU are PROCESSING/DELIVERED."""
    buyer = _register_buyer(client, "buyer.sib@example.com", "Sibling Buyer")
    supplier = _register_supplier(client, "sup.sib@example.com", "Sibling Supplier")
    buyer_headers = {"Authorization": f"Bearer {buyer['access_token']}"}
    sup_headers = {"Authorization": f"Bearer {supplier['access_token']}"}
    category = _get_seeded_category(db_session)

    product = _create_product(
        client, sup_headers, str(category.id), name="Industrial UPS 5kVA", sku="UPS-5K-SIB", available_quantity=100
    )

    _, _, order1 = _create_rfq_quote_and_order(client, buyer_headers, sup_headers, product["id"], quantity=20)
    _, _, order2 = _create_rfq_quote_and_order(client, buyer_headers, sup_headers, product["id"], quantity=15)

    # Advance order1 all the way to DELIVERED (20 units remain reserved)
    assert client.post(f"/api/v1/supplier/orders/{order1['id']}/process", headers=sup_headers).status_code == 200
    assert (
        client.post(
            f"/api/v1/supplier/orders/{order1['id']}/ship",
            headers=sup_headers,
            json={"carrier_name": "DHL Cargo", "tracking_number": "DHL-5511"},
        ).status_code
        == 200
    )
    assert client.post(f"/api/v1/supplier/orders/{order1['id']}/deliver", headers=sup_headers).status_code == 200

    # Now cancel CONFIRMED order2 (15 units) -> must succeed and leave 80 available, 20 reserved!
    cancel_res = client.post(
        f"/api/v1/buyer/orders/{order2['id']}/cancel",
        headers=buyer_headers,
        json={"reason": "No longer needed."},
    )
    assert cancel_res.status_code == 200, cancel_res.text
    assert cancel_res.json()["reservation_status"] == "RELEASED"

    db_session.expire_all()
    inv = db_session.scalar(select(InventoryRecord).where(InventoryRecord.product_id == product["id"]))
    assert inv is not None
    assert inv.available_quantity == 80
    assert inv.reserved_quantity == 20


def test_stage3d_concurrent_process_and_cancel_race_serializes_cleanly(
    client: TestClient,
    db_session: Session,
) -> None:
    from app.db.session import get_db
    from app.main import app

    buyer = _register_buyer(client, "buyer.race3d@example.com", "Race Buyer")
    supplier = _register_supplier(client, "sup.race3d@example.com", "Race Supplier")
    buyer_headers = {"Authorization": f"Bearer {buyer['access_token']}"}
    sup_headers = {"Authorization": f"Bearer {supplier['access_token']}"}
    category = _get_seeded_category(db_session)

    product = _create_product(
        client, sup_headers, str(category.id), name="Concurrency Test Unit", sku="RACE-3D-1", available_quantity=40
    )
    _, _, order = _create_rfq_quote_and_order(client, buyer_headers, sup_headers, product["id"], quantity=10)
    order_id = order["id"]

    def _thread_db():
        s = TestingSessionLocal()
        try:
            yield s
        finally:
            s.close()

    prev_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _thread_db
    try:
        def _call_process() -> int:
            with TestClient(app) as tc:
                return tc.post(
                    f"/api/v1/supplier/orders/{order_id}/process",
                    headers=sup_headers,
                    json={"note": "Concurrent process"},
                ).status_code

        def _call_cancel() -> int:
            with TestClient(app) as tc:
                return tc.post(
                    f"/api/v1/buyer/orders/{order_id}/cancel",
                    headers=buyer_headers,
                    json={"reason": "Concurrent cancel"},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_proc = pool.submit(_call_process)
            f_canc = pool.submit(_call_cancel)
            codes = sorted([f_proc.result(), f_canc.result()])
    finally:
        if prev_override is not None:
            app.dependency_overrides[get_db] = prev_override

    assert codes == [200, 409]
    db_session.expire_all()
    final_order = db_session.scalar(select(Order).where(Order.id == order_id))
    inv = db_session.scalar(select(InventoryRecord).where(InventoryRecord.product_id == product["id"]))
    assert final_order is not None and inv is not None
    if final_order.status == "PROCESSING":
        assert inv.available_quantity == 30
        assert inv.reserved_quantity == 10
    else:
        assert final_order.status == "CANCELLED"
        assert inv.available_quantity == 40
        assert inv.reserved_quantity == 0


def test_stage3d_order_search_by_order_number_and_status(
    client: TestClient,
    db_session: Session,
) -> None:
    buyer = _register_buyer(client, "buyer.search3d@example.com", "Search Buyer")
    supplier = _register_supplier(client, "sup.search3d@example.com", "Search Supplier")
    buyer_headers = {"Authorization": f"Bearer {buyer['access_token']}"}
    sup_headers = {"Authorization": f"Bearer {supplier['access_token']}"}
    category = _get_seeded_category(db_session)

    product = _create_product(
        client, sup_headers, str(category.id), name="Searchable Laptop Bundle", sku="LAP-SRCH-1", available_quantity=80
    )
    _, _, order1 = _create_rfq_quote_and_order(client, buyer_headers, sup_headers, product["id"], quantity=5)
    _, _, order2 = _create_rfq_quote_and_order(client, buyer_headers, sup_headers, product["id"], quantity=6)
    assert client.post(f"/api/v1/supplier/orders/{order1['id']}/process", headers=sup_headers).status_code == 200

    # Search buyer orders by exact order_number substring
    b_res = client.get(
        "/api/v1/buyer/orders",
        headers=buyer_headers,
        params={"q": order1["order_number"], "status": "PROCESSING"},
    )
    assert b_res.status_code == 200, b_res.text
    assert b_res.json()["total"] == 1
    assert b_res.json()["items"][0]["id"] == order1["id"]

    # Search supplier orders by order2 number
    s_res = client.get(
        "/api/v1/supplier/orders",
        headers=sup_headers,
        params={"q": order2["order_number"]},
    )
    assert s_res.status_code == 200, s_res.text
    assert s_res.json()["total"] == 1
    assert s_res.json()["items"][0]["id"] == order2["id"]


def test_stage4_buyer_and_supplier_dashboards_real_metrics_and_tenant_isolation(
    client: TestClient,
    db_session: Session,
) -> None:
    buyer_a = _register_buyer(client, "buyer.dash.a@example.com", "Atlas Procurement")
    buyer_b = _register_buyer(client, "buyer.dash.b@example.com", "Beacon Procurement")
    buyer_empty = _register_buyer(client, "buyer.dash.empty@example.com", "Fresh Buyer Co")
    sup_a = _register_supplier(client, "sup.dash.a@example.com", "Crescent Industrial")
    sup_b = _register_supplier(client, "sup.dash.b@example.com", "Delta Industrial")
    sup_empty = _register_supplier(client, "sup.dash.empty@example.com", "Fresh Supplier Co")

    ba_headers = {"Authorization": f"Bearer {buyer_a['access_token']}"}
    bb_headers = {"Authorization": f"Bearer {buyer_b['access_token']}"}
    be_headers = {"Authorization": f"Bearer {buyer_empty['access_token']}"}
    sa_headers = {"Authorization": f"Bearer {sup_a['access_token']}"}
    sb_headers = {"Authorization": f"Bearer {sup_b['access_token']}"}
    se_headers = {"Authorization": f"Bearer {sup_empty['access_token']}"}
    category = _get_seeded_category(db_session)

    # Supplier A has 2 products: one healthy stock (100), one low stock (8 <= threshold 10)
    prod_a1 = _create_product(
        client,
        sa_headers,
        str(category.id),
        name="Steel Beam Grade A",
        sku="STL-A1",
        base_price_pkr="10000.00",
        available_quantity=100,
        low_stock_threshold=10,
    )
    prod_a2 = _create_product(
        client,
        sa_headers,
        str(category.id),
        name="Copper Wire Spool",
        sku="COP-A2",
        base_price_pkr="5000.00",
        available_quantity=8,
        low_stock_threshold=10,
    )
    # Supplier B has a separate product for tenant isolation checks
    prod_b1 = _create_product(
        client,
        sb_headers,
        str(category.id),
        name="Other Supplier Item",
        sku="OTH-B1",
        base_price_pkr="99000.00",
        available_quantity=50,
    )

    # Buyer A + Supplier A orders:
    # 1) CONFIRMED order: 10 * 10,000 = 100,000 PKR
    _, _, ord_confirmed = _create_rfq_quote_and_order(
        client, ba_headers, sa_headers, prod_a1["id"], quantity=10, unit_price_pkr="10000.00"
    )
    # 2) DELIVERED order: 5 * 12,000 = 60,000 PKR
    _, _, ord_delivered = _create_rfq_quote_and_order(
        client, ba_headers, sa_headers, prod_a1["id"], quantity=5, unit_price_pkr="12000.00"
    )
    assert client.post(f"/api/v1/supplier/orders/{ord_delivered['id']}/process", headers=sa_headers).status_code == 200
    assert (
        client.post(
            f"/api/v1/supplier/orders/{ord_delivered['id']}/ship",
            headers=sa_headers,
            json={"carrier_name": "TCS", "tracking_number": "TCS-DASH-1"},
        ).status_code
        == 200
    )
    assert client.post(f"/api/v1/supplier/orders/{ord_delivered['id']}/deliver", headers=sa_headers).status_code == 200

    # 3) CANCELLED order: 8 * 10,000 = 80,000 PKR (excluded from confirmed order value!)
    _, _, ord_cancelled = _create_rfq_quote_and_order(
        client, ba_headers, sa_headers, prod_a1["id"], quantity=8, unit_price_pkr="10000.00"
    )
    assert client.post(f"/api/v1/buyer/orders/{ord_cancelled['id']}/cancel", headers=ba_headers).status_code == 200

    # 4) Active OPEN RFQ from Buyer A to Supplier A (not yet quoted)
    open_rfq_res = client.post(
        "/api/v1/buyer/rfqs",
        headers=ba_headers,
        json={
            "product_id": prod_a2["id"],
            "requested_quantity": 5,
            "requirements": "Urgent procurement quote needed for copper wire spools.",
            "delivery_city": "Islamabad",
        },
    )
    assert open_rfq_res.status_code == 201

    # 5) Buyer B + Supplier B activity (must NEVER leak into Buyer A or Supplier A dashboards)
    _create_rfq_quote_and_order(
        client, bb_headers, sb_headers, prod_b1["id"], quantity=10, unit_price_pkr="99000.00"
    )

    # Verify Buyer A Dashboard
    ba_dash = client.get("/api/v1/buyer/dashboard", headers=ba_headers)
    assert ba_dash.status_code == 200, ba_dash.text
    b_data = ba_dash.json()
    bm = b_data["metrics"]
    assert bm["total_rfqs"] == 4
    assert bm["active_rfqs"] == 1
    assert bm["received_quotations"] == 3
    assert bm["total_placed_orders"] == 3
    assert bm["pending_orders"] == 1  # CONFIRMED (in progress)
    assert bm["orders_in_progress"] == 1
    assert bm["completed_orders"] == 1
    assert bm["delivered_orders"] == 1
    assert bm["cancelled_orders"] == 1
    # Confirmed order value = 100,000 + 60,000 = 160,000.00 (cancelled 80,000 excluded; Buyer B 990,000 excluded!)
    assert Decimal(str(bm["total_order_value_pkr"])) == Decimal("160000.00")
    assert len(b_data["recent_rfqs"]) == 4
    assert len(b_data["recent_quotations"]) == 3
    assert len(b_data["recent_orders"]) == 3
    dist_map = {item["status"]: item["count"] for item in b_data["order_status_distribution"]}
    assert dist_map == {"CONFIRMED": 1, "PROCESSING": 0, "SHIPPED": 0, "DELIVERED": 1, "CANCELLED": 1}
    assert len(b_data["monthly_order_trends"]) == 6
    assert sum(m["order_count"] for m in b_data["monthly_order_trends"]) == 2  # non-cancelled orders

    # Verify Supplier A Dashboard
    sa_dash = client.get("/api/v1/supplier/dashboard", headers=sa_headers)
    assert sa_dash.status_code == 200, sa_dash.text
    s_data = sa_dash.json()
    sm = s_data["metrics"]
    assert sm["total_listed_products"] == 2
    assert sm["active_listings_count"] == 2
    # prod_a1: 100 - 10 - 5 = 85 available, 15 reserved; prod_a2: 8 available, 0 reserved => 93 avail, 15 reserved
    assert sm["available_inventory_units"] == 93
    assert sm["reserved_inventory_units"] == 15
    assert sm["low_stock_products_count"] == 1
    assert sm["rfqs_received_count"] == 4
    assert sm["pending_rfqs_count"] == 1
    assert sm["quotations_submitted_count"] == 3
    assert sm["quotations_accepted_count"] == 3
    assert sm["pending_quotations"] == 0
    assert sm["total_received_orders"] == 3
    assert sm["orders_requiring_action"] == 1  # CONFIRMED
    assert sm["delivered_orders"] == 1
    assert sm["cancelled_orders"] == 1
    assert Decimal(str(sm["confirmed_order_value_pkr"])) == Decimal("160000.00")
    assert len(s_data["low_stock_alerts"]) == 1
    assert s_data["low_stock_alerts"][0]["sku"] == "COP-A2"
    assert len(s_data["rfq_opportunities"]) == 1
    assert len(s_data["recent_orders"]) == 3
    s_dist = {item["status"]: item["count"] for item in s_data["order_status_distribution"]}
    assert s_dist == {"CONFIRMED": 1, "PROCESSING": 0, "SHIPPED": 0, "DELIVERED": 1, "CANCELLED": 1}

    # Verify clean empty states for Fresh Buyer & Fresh Supplier
    be_dash = client.get("/api/v1/buyer/dashboard", headers=be_headers)
    assert be_dash.status_code == 200
    assert be_dash.json()["metrics"]["total_placed_orders"] == 0
    assert Decimal(str(be_dash.json()["metrics"]["total_order_value_pkr"])) == Decimal("0.00")
    assert be_dash.json()["recent_orders"] == []

    se_dash = client.get("/api/v1/supplier/dashboard", headers=se_headers)
    assert se_dash.status_code == 200
    assert se_dash.json()["metrics"]["total_listed_products"] == 0
    assert Decimal(str(se_dash.json()["metrics"]["confirmed_order_value_pkr"])) == Decimal("0.00")
    assert se_dash.json()["low_stock_alerts"] == []


def test_stage3d_migration_0010_zero_drift_and_downgrade_safety(
    client: TestClient,
    db_session: Session,
) -> None:
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    test_db_url = get_settings().TEST_DATABASE_URL
    assert test_db_url

    # 1) Verify zero Alembic metadata drift on orders & order_status_events at head (0010)
    engine = create_engine(test_db_url, pool_pre_ping=True, future=True)
    try:
        with engine.connect() as conn:
            mc = MigrationContext.configure(
                conn,
                opts={
                    "compare_type": True,
                    "include_object": lambda obj, name, type_, reflected, compare_to: (
                        getattr(obj, "name", name) in {"orders", "order_status_events"}
                        or getattr(getattr(obj, "table", None), "name", None)
                        in {"orders", "order_status_events"}
                    ),
                },
            )
            diffs = compare_metadata(mc, Base.metadata)
            assert diffs == [], f"Unexpected Alembic schema drift on order tracking tables: {diffs}"
    finally:
        engine.dispose()

    # 2) Verify offline SQL generation works for 0009 -> 0010 and 0010 -> 0009
    prev_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = test_db_url
    try:
        command.upgrade(alembic_cfg, "0009_stage3c_orders:0010_stage3d_order_tracking", sql=True)
        command.downgrade(alembic_cfg, "0010_stage3d_order_tracking:0009_stage3c_orders", sql=True)

        # 3) Verify downgrade 0010 -> 0009 refuses populated PROCESSING order atomically
        buyer = _register_buyer(client, "buyer.mig10@example.com", "Mig Buyer")
        supplier = _register_supplier(client, "sup.mig10@example.com", "Mig Supplier")
        b_h = {"Authorization": f"Bearer {buyer['access_token']}"}
        s_h = {"Authorization": f"Bearer {supplier['access_token']}"}
        cat = _get_seeded_category(db_session)
        prod = _create_product(client, s_h, str(cat.id), name="Mig Item", sku="MIG-10-1")
        _, _, ord_item = _create_rfq_quote_and_order(client, b_h, s_h, prod["id"], quantity=5)
        assert client.post(f"/api/v1/supplier/orders/{ord_item['id']}/process", headers=s_h).status_code == 200
        db_session.close()

        from sqlalchemy.exc import DBAPIError

        with pytest.raises((RuntimeError, DBAPIError), match="Cannot downgrade"):
            command.downgrade(alembic_cfg, "0009_stage3c_orders")
    finally:
        if prev_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev_url
