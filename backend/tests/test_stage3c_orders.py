"""Stage 3C TDD test suite: bulk orders, atomic inventory reservation, idempotency, cancellation, concurrency & schema."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from io import StringIO
import logging
from pathlib import Path
import threading
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.main import app
from tests.conftest import TestingSessionLocal
from tests.test_stage3a_rfq import (
    _create_admin,
    _create_product,
    _register_buyer,
    _register_supplier,
)
from tests.test_stage3b_quotations import _create_open_rfq


def _create_accepted_quotation(
    client: TestClient,
    supplier_headers: dict[str, str],
    buyer_headers: dict[str, str],
    product_id: str,
    *,
    quantity: int = 25,
    unit_price: str = "1234.56",
    lead_days: int = 7,
) -> tuple[dict, dict]:
    rfq = _create_open_rfq(client, buyer_headers, product_id, requested_quantity=quantity)
    q_res = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=supplier_headers,
        json={
            "quoted_quantity": quantity,
            "unit_price_pkr": unit_price,
            "delivery_lead_time_days": lead_days,
        },
    )
    assert q_res.status_code == 201, q_res.text
    quote = q_res.json()
    acc_res = client.post(
        f"/api/v1/buyer/quotations/{quote['id']}/accept",
        headers=buyer_headers,
        json={"reason": "Accepted for Stage 3C bulk order."},
    )
    assert acc_res.status_code == 200, acc_res.text
    return rfq, acc_res.json()


def test_buyer_places_order_from_accepted_quotation_reserves_stock_and_preserves_immutable_snapshot(
    client: TestClient,
) -> None:
    sup_headers, supplier_id = _register_supplier(client, "s3c.flow.sup@example.com", "Indus Industrial")
    buy_headers, buyer_id = _register_buyer(client, "s3c.flow.buy@example.com", "Ravi Retail")
    product = _create_product(
        client,
        sup_headers,
        name="Industrial Switch 24P",
        sku="S3C-SW-24P",
        available_quantity=100,
    )
    rfq, accepted = _create_accepted_quotation(
        client, sup_headers, buy_headers, product["id"], quantity=33, unit_price="1234.56", lead_days=6
    )

    order_res = client.post(
        f"/api/v1/buyer/quotations/{accepted['id']}/orders",
        headers=buy_headers,
        json={
            "delivery_city": "Lahore",
            "delivery_address": "Plot 42, Sundar Industrial Estate",
            "buyer_notes": "Deliver during weekday business hours.",
        },
    )
    assert order_res.status_code == 201, order_res.text
    order = order_res.json()

    assert order["order_number"].startswith("ORD-")
    assert order["status"] == "CONFIRMED"
    assert order["reservation_status"] == "RESERVED"
    assert order["quotation_id"] == accepted["id"]
    assert order["quotation_number"] == accepted["quotation_number"]
    assert order["rfq_id"] == rfq["id"]
    assert order["rfq_number"] == rfq["rfq_number"]
    assert order["buyer_id"] == buyer_id
    assert order["supplier_id"] == supplier_id
    assert order["product_id"] == product["id"]
    assert order["product_name_snapshot"] == "Industrial Switch 24P"
    assert order["product_sku_snapshot"] == "S3C-SW-24P"
    assert order["ordered_quantity"] == 33
    assert order["reserved_quantity"] == 33
    assert order["unit_price_pkr"] == "1234.56"
    assert order["total_price_pkr"] == "40740.48"
    assert order["currency"] == "PKR"
    assert order["delivery_lead_time_days"] == 6
    assert order["delivery_city"] == "Lahore"
    assert order["delivery_address"] == "Plot 42, Sundar Industrial Estate"
    assert order["buyer_notes"] == "Deliver during weekday business hours."
    assert order["confirmed_at"] is not None
    assert order["reserved_at"] is not None
    assert order["cancelled_at"] is None

    # Inventory updated atomically: 100 -> 67 available, 33 reserved
    prod_after = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()
    assert prod_after["inventory"]["available_quantity"] == 67
    assert prod_after["inventory"]["reserved_quantity"] == 33

    inv_dash = client.get("/api/v1/supplier/inventory", headers=sup_headers).json()
    inv_row = next(item for item in inv_dash["items"] if item["product_id"] == product["id"])
    assert inv_row["available_quantity"] == 67
    assert inv_row["reserved_quantity"] == 33

    # Accepted quotation exposes linked order_id and order_number
    q_after = client.get(f"/api/v1/buyer/quotations/{accepted['id']}", headers=buy_headers).json()
    assert q_after["order_id"] == order["id"]
    assert q_after["order_number"] == order["order_number"]

    # Mutating product price & name later never alters frozen order snapshot
    edit_res = client.put(
        f"/api/v1/supplier/products/{product['id']}",
        headers=sup_headers,
        json={"name": "Renamed Switch", "base_price_pkr": "99999.00"},
    )
    assert edit_res.status_code == 200
    reloaded = client.get(f"/api/v1/buyer/orders/{order['id']}", headers=buy_headers).json()
    assert reloaded["product_name_snapshot"] == "Industrial Switch 24P"
    assert reloaded["unit_price_pkr"] == "1234.56"
    assert reloaded["total_price_pkr"] == "40740.48"

    # Supplier and buyer lists both include the order
    sup_list = client.get("/api/v1/supplier/orders", headers=sup_headers).json()
    assert sup_list["total"] == 1
    assert sup_list["items"][0]["id"] == order["id"]
    sup_detail = client.get(f"/api/v1/supplier/orders/{order['id']}", headers=sup_headers)
    assert sup_detail.status_code == 200
    assert sup_detail.json()["order_number"] == order["order_number"]

    buy_list = client.get("/api/v1/buyer/orders", headers=buy_headers).json()
    assert buy_list["total"] == 1
    assert buy_list["items"][0]["id"] == order["id"]


def test_order_validation_rejects_client_price_manipulation_nul_chars_and_non_accepted_quotations(
    client: TestClient,
    db_session: Session,
) -> None:
    sup_headers, _ = _register_supplier(client, "s3c.val.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3c.val.buy@example.com")
    admin_headers = _create_admin(client, db_session)
    product = _create_product(client, sup_headers, available_quantity=100)

    # 1) Non-accepted PENDING quotation cannot become an order -> 409
    rfq_pend = _create_open_rfq(client, buy_headers, product["id"], requested_quantity=20)
    q_pend = client.post(
        f"/api/v1/supplier/rfqs/{rfq_pend['id']}/quotations",
        headers=sup_headers,
        json={"quoted_quantity": 20, "unit_price_pkr": "1000.00", "delivery_lead_time_days": 5},
    ).json()
    assert client.post(f"/api/v1/buyer/quotations/{q_pend['id']}/orders", headers=buy_headers).status_code == 409

    # Reject it -> REJECTED quotation cannot become an order -> 409
    assert client.post(f"/api/v1/buyer/quotations/{q_pend['id']}/reject", headers=buy_headers).status_code == 200
    assert client.post(f"/api/v1/buyer/quotations/{q_pend['id']}/orders", headers=buy_headers).status_code == 409

    # 2) Accepted quotation rejects client-supplied price/quantity/total manipulation (422, extra="forbid")
    _, accepted = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=20)
    for tampered_payload in [
        {"unit_price_pkr": "1.00"},
        {"total_price_pkr": "1.00"},
        {"ordered_quantity": 1},
        {"reserved_quantity": 0},
        {"supplier_id": str(uuid4())},
        {"delivery_city": "Lahore\x00Bad"},
        {"delivery_address": "Street\x00Bad"},
        {"buyer_notes": "Notes\x00Bad"},
    ]:
        res = client.post(
            f"/api/v1/buyer/quotations/{accepted['id']}/orders",
            headers=buy_headers,
            json=tampered_payload,
        )
        assert res.status_code == 422, f"Expected 422 for {tampered_payload}, got {res.status_code}: {res.text}"

    # Invalid Idempotency-Key header (control char / too long) -> 422
    assert (
        client.post(
            f"/api/v1/buyer/quotations/{accepted['id']}/orders",
            headers={**buy_headers, "Idempotency-Key": "x" * 129},
        ).status_code
        == 422
    )

    # Admin-suspended product cannot be ordered -> 409 and stock untouched
    susp = client.patch(
        f"/api/v1/admin/products/{product['id']}/status",
        headers=admin_headers,
        json={"is_suspended": True, "reason": "Compliance review"},
    )
    assert susp.status_code == 200
    assert client.post(f"/api/v1/buyer/quotations/{accepted['id']}/orders", headers=buy_headers).status_code == 409

    inv_after = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    assert inv_after["available_quantity"] == 100
    assert inv_after["reserved_quantity"] == 0


def test_order_insufficient_stock_rolls_back_atomically_and_supplier_cannot_bypass_reserved_stock(
    client: TestClient,
) -> None:
    sup_headers, _ = _register_supplier(client, "s3c.inv.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3c.inv.buy@example.com")
    product = _create_product(client, sup_headers, available_quantity=20)
    _, accepted = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=25)

    # Insufficient stock -> 409, zero orders created, stock unchanged
    fail_res = client.post(f"/api/v1/buyer/quotations/{accepted['id']}/orders", headers=buy_headers)
    assert fail_res.status_code == 409
    assert "insufficient" in fail_res.json()["detail"].lower()
    assert client.get("/api/v1/buyer/orders", headers=buy_headers).json()["total"] == 0
    inv = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    assert (inv["available_quantity"], inv["reserved_quantity"]) == (20, 0)

    # Restock to 50 -> order succeeds reserving 25 units
    assert (
        client.put(
            f"/api/v1/supplier/products/{product['id']}/inventory",
            headers=sup_headers,
            json={"available_quantity": 50},
        ).status_code
        == 200
    )
    ok_res = client.post(f"/api/v1/buyer/quotations/{accepted['id']}/orders", headers=buy_headers)
    assert ok_res.status_code == 201
    inv2 = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    assert (inv2["available_quantity"], inv2["reserved_quantity"]) == (25, 25)

    # Supplier cannot directly edit reserved_quantity (422)
    assert (
        client.put(
            f"/api/v1/supplier/products/{product['id']}/inventory",
            headers=sup_headers,
            json={"available_quantity": 25, "reserved_quantity": 0},
        ).status_code
        == 422
    )

    # Supplier reducing available_quantity to 0 leaves reserved_quantity completely intact
    assert (
        client.put(
            f"/api/v1/supplier/products/{product['id']}/inventory",
            headers=sup_headers,
            json={"available_quantity": 0},
        ).status_code
        == 200
    )
    inv3 = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    assert (inv3["available_quantity"], inv3["reserved_quantity"]) == (0, 25)


def test_order_duplicate_prevention_and_safe_idempotent_retries(
    client: TestClient,
) -> None:
    sup_headers, _ = _register_supplier(client, "s3c.idem.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3c.idem.buy@example.com")
    product = _create_product(client, sup_headers, available_quantity=100)
    _, accepted1 = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=25)
    _, accepted2 = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=10)

    # First request with Idempotency-Key -> 201 Created, reserves 25 units
    # Also verify CORS preflight explicitly allows Idempotency-Key for browser clients
    preflight = client.options(
        f"/api/v1/buyer/quotations/{accepted1['id']}/orders",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type,idempotency-key",
        },
    )
    assert preflight.status_code == 200, preflight.text
    assert "idempotency-key" in preflight.headers.get("access-control-allow-headers", "").lower()

    first = client.post(
        f"/api/v1/buyer/quotations/{accepted1['id']}/orders",
        headers={**buy_headers, "Idempotency-Key": "order-retry-key-001"},
    )
    assert first.status_code == 201, first.text
    first_order = first.json()

    # Identical retry with same Idempotency-Key -> 200 OK returning the SAME order, stock reserved ONCE
    retry = client.post(
        f"/api/v1/buyer/quotations/{accepted1['id']}/orders",
        headers={**buy_headers, "Idempotency-Key": "order-retry-key-001"},
    )
    assert retry.status_code == 200, retry.text
    assert retry.json()["id"] == first_order["id"]
    assert retry.json()["order_number"] == first_order["order_number"]

    # Reusing same Idempotency-Key on the SAME quotation with DIFFERENT delivery parameters -> 409 Conflict
    payload_mismatch = client.post(
        f"/api/v1/buyer/quotations/{accepted1['id']}/orders",
        headers={**buy_headers, "Idempotency-Key": "order-retry-key-001"},
        json={"delivery_city": "Islamabad"},
    )
    assert payload_mismatch.status_code == 409

    inv = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    assert (inv["available_quantity"], inv["reserved_quantity"]) == (75, 25)

    # Reusing same Idempotency-Key on a DIFFERENT quotation -> 409 Conflict
    mismatch = client.post(
        f"/api/v1/buyer/quotations/{accepted2['id']}/orders",
        headers={**buy_headers, "Idempotency-Key": "order-retry-key-001"},
    )
    assert mismatch.status_code == 409

    # Duplicate order on accepted1 without Idempotency-Key or with a new key -> 409 Conflict
    assert client.post(f"/api/v1/buyer/quotations/{accepted1['id']}/orders", headers=buy_headers).status_code == 409
    assert (
        client.post(
            f"/api/v1/buyer/quotations/{accepted1['id']}/orders",
            headers={**buy_headers, "Idempotency-Key": "order-retry-key-999"},
        ).status_code
        == 409
    )

    assert client.get("/api/v1/buyer/orders", headers=buy_headers).json()["total"] == 1
    inv_final = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    assert (inv_final["available_quantity"], inv_final["reserved_quantity"]) == (75, 25)


def test_order_rbac_cross_tenant_isolation_and_invited_supplier_non_catalog_order(
    client: TestClient,
    db_session: Session,
) -> None:
    sup_a, _ = _register_supplier(client, "s3c.rbac.sa@example.com", "Supplier A")
    sup_b, sup_b_id = _register_supplier(client, "s3c.rbac.sb@example.com", "Supplier B")
    buy_a, _ = _register_buyer(client, "s3c.rbac.ba@example.com", "Buyer A")
    buy_b, _ = _register_buyer(client, "s3c.rbac.bb@example.com", "Buyer B")
    admin_headers = _create_admin(client, db_session)

    product = _create_product(client, sup_a, available_quantity=100)
    _, accepted = _create_accepted_quotation(client, sup_a, buy_a, product["id"], quantity=20)

    # Buyer B cannot place order from Buyer A's accepted quotation -> 403
    assert client.post(f"/api/v1/buyer/quotations/{accepted['id']}/orders", headers=buy_b).status_code == 403
    # Supplier cannot call buyer place-order endpoint -> 403
    assert client.post(f"/api/v1/buyer/quotations/{accepted['id']}/orders", headers=sup_a).status_code == 403

    order = client.post(f"/api/v1/buyer/quotations/{accepted['id']}/orders", headers=buy_a).json()
    oid = order["id"]

    # Buyer B cannot read, list, or cancel Buyer A's order
    assert client.get("/api/v1/buyer/orders", headers=buy_b).json()["total"] == 0
    assert client.get(f"/api/v1/buyer/orders/{oid}", headers=buy_b).status_code == 403
    assert client.post(f"/api/v1/buyer/orders/{oid}/cancel", headers=buy_b).status_code == 403

    # Supplier B cannot read, list, or cancel Supplier A's order
    assert client.get("/api/v1/supplier/orders", headers=sup_b).json()["total"] == 0
    assert client.get(f"/api/v1/supplier/orders/{oid}", headers=sup_b).status_code == 403
    assert client.post(f"/api/v1/supplier/orders/{oid}/cancel", headers=sup_b).status_code == 403

    # Non-admins cannot read /admin/orders; Admin can
    assert client.get("/api/v1/admin/orders", headers=buy_a).status_code == 403
    assert client.get("/api/v1/admin/orders", headers=sup_a).status_code == 403
    admin_res = client.get("/api/v1/admin/orders", headers=admin_headers)
    assert admin_res.status_code == 200
    assert admin_res.json()["total"] == 1

    # Invited competing supplier B wins a multi-supplier RFQ -> order does NOT touch Supplier A's inventory
    rfq_multi = _create_open_rfq(client, buy_a, product["id"], requested_quantity=15)
    assert (
        client.post(
            f"/api/v1/buyer/rfqs/{rfq_multi['id']}/invite-suppliers",
            headers=buy_a,
            json={"supplier_ids": [sup_b_id]},
        ).status_code
        == 200
    )
    q_b = client.post(
        f"/api/v1/supplier/rfqs/{rfq_multi['id']}/quotations",
        headers=sup_b,
        json={"quoted_quantity": 15, "unit_price_pkr": "950.00", "delivery_lead_time_days": 4},
    ).json()
    assert client.post(f"/api/v1/buyer/quotations/{q_b['id']}/accept", headers=buy_a).status_code == 200

    inv_before_b = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_a).json()["inventory"]
    ord_b_res = client.post(f"/api/v1/buyer/quotations/{q_b['id']}/orders", headers=buy_a)
    assert ord_b_res.status_code == 201, ord_b_res.text
    ord_b = ord_b_res.json()
    assert ord_b["supplier_id"] == sup_b_id
    assert ord_b["reservation_status"] == "NOT_APPLICABLE"
    assert ord_b["reserved_quantity"] == 0
    inv_after_b = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_a).json()["inventory"]
    assert inv_after_b == inv_before_b


def test_order_cancellation_releases_reservation_once_and_prevents_double_release(
    client: TestClient,
) -> None:
    sup_headers, _ = _register_supplier(client, "s3c.can.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3c.can.buy@example.com")
    product = _create_product(client, sup_headers, available_quantity=100)

    # 1) Buyer cancels CONFIRMED order -> stock released once; re-cancel fails with 409
    _, acc1 = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=25)
    ord1 = client.post(f"/api/v1/buyer/quotations/{acc1['id']}/orders", headers=buy_headers).json()
    assert client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]["available_quantity"] == 75

    cancel1 = client.post(
        f"/api/v1/buyer/orders/{ord1['id']}/cancel",
        headers=buy_headers,
        json={"reason": "Buyer revised schedule"},
    )
    assert cancel1.status_code == 200, cancel1.text
    c1 = cancel1.json()
    assert c1["status"] == "CANCELLED"
    assert c1["reservation_status"] == "RELEASED"
    assert c1["cancelled_by_role"] == "BUYER"
    assert c1["cancellation_reason"] == "Buyer revised schedule"
    assert c1["cancelled_at"] is not None
    assert c1["reservation_released_at"] is not None

    inv1 = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    assert (inv1["available_quantity"], inv1["reserved_quantity"]) == (100, 0)

    # Second cancel by Buyer or Supplier -> 409 and stock NEVER double-released
    assert client.post(f"/api/v1/buyer/orders/{ord1['id']}/cancel", headers=buy_headers).status_code == 409
    assert client.post(f"/api/v1/supplier/orders/{ord1['id']}/cancel", headers=sup_headers).status_code == 409
    inv_check = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    assert (inv_check["available_quantity"], inv_check["reserved_quantity"]) == (100, 0)

    # Cancelled order's quotation cannot spawn a duplicate order
    assert client.post(f"/api/v1/buyer/quotations/{acc1['id']}/orders", headers=buy_headers).status_code == 409

    # 2) Supplier cancels CONFIRMED order -> stock released once
    _, acc2 = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=30)
    ord2 = client.post(f"/api/v1/buyer/quotations/{acc2['id']}/orders", headers=buy_headers).json()
    cancel2 = client.post(
        f"/api/v1/supplier/orders/{ord2['id']}/cancel",
        headers=sup_headers,
        json={"reason": "Warehouse disruption"},
    )
    assert cancel2.status_code == 200
    assert cancel2.json()["cancelled_by_role"] == "SUPPLIER"
    assert cancel2.json()["reservation_status"] == "RELEASED"
    inv2 = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    assert (inv2["available_quantity"], inv2["reserved_quantity"]) == (100, 0)


def test_concurrent_buyers_cannot_oversell_and_concurrent_duplicate_and_cancel_serialize() -> None:
    """Real PostgreSQL concurrency tests: no overselling, no duplicate orders, no double reservation release."""

    def _per_request_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _per_request_db
    try:
        with TestClient(app) as setup_client:
            sup_headers, _ = _register_supplier(setup_client, "s3c.race.sup@example.com")
            buy1, _ = _register_buyer(setup_client, "s3c.race.b1@example.com", "Buyer Race 1")
            buy2, _ = _register_buyer(setup_client, "s3c.race.b2@example.com", "Buyer Race 2")

            # Product with ONLY 30 units available; two buyers each accepted for 20 units (40 > 30)
            product = _create_product(setup_client, sup_headers, available_quantity=30, sku="S3C-RACE-1")
            _, acc1 = _create_accepted_quotation(setup_client, sup_headers, buy1, product["id"], quantity=20)
            _, acc2 = _create_accepted_quotation(setup_client, sup_headers, buy2, product["id"], quantity=20)

            # Second product for concurrent duplicate order & double-cancel races
            product2 = _create_product(setup_client, sup_headers, available_quantity=50, sku="S3C-RACE-2")
            _, acc_dup = _create_accepted_quotation(setup_client, sup_headers, buy1, product2["id"], quantity=15)

        # A) Two buyers racing for limited stock (30 available, each wants 20) -> [201, 409]
        b_oversell = threading.Barrier(2)

        def _place(hdrs: dict[str, str], qid: str) -> int:
            with TestClient(app) as c:
                b_oversell.wait(timeout=5)
                return c.post(f"/api/v1/buyer/quotations/{qid}/orders", headers=hdrs).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_place, buy1, acc1["id"])
            f2 = pool.submit(_place, buy2, acc2["id"])
            oversell_statuses = sorted([f1.result(timeout=15), f2.result(timeout=15)])

        assert oversell_statuses == [201, 409], f"Expected [201, 409] for oversell race, got {oversell_statuses}"

        with TestClient(app) as verify_client:
            inv1 = verify_client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
            assert (inv1["available_quantity"], inv1["reserved_quantity"]) == (10, 20)

        # B) Same buyer racing 2 duplicate requests for same accepted quotation -> [201, 409]
        b_dup = threading.Barrier(2)

        def _place_dup() -> tuple[int, str | None]:
            with TestClient(app) as c:
                b_dup.wait(timeout=5)
                res = c.post(f"/api/v1/buyer/quotations/{acc_dup['id']}/orders", headers=buy1)
                return res.status_code, (res.json().get("id") if res.status_code == 201 else None)

        with ThreadPoolExecutor(max_workers=2) as pool:
            r1 = pool.submit(_place_dup)
            r2 = pool.submit(_place_dup)
            dup_results = [r1.result(timeout=15), r2.result(timeout=15)]

        assert sorted(r[0] for r in dup_results) == [201, 409]
        order_id = next(r[1] for r in dup_results if r[1] is not None)

        with TestClient(app) as verify_client:
            inv2 = verify_client.get(f"/api/v1/supplier/products/{product2['id']}", headers=sup_headers).json()["inventory"]
            assert (inv2["available_quantity"], inv2["reserved_quantity"]) == (35, 15)

        # C) Buyer and Supplier simultaneously cancelling the same CONFIRMED order -> [200, 409], stock released ONCE
        b_cancel = threading.Barrier(2)

        def _cancel(path: str, hdrs: dict[str, str]) -> int:
            with TestClient(app) as c:
                b_cancel.wait(timeout=5)
                return c.post(path, headers=hdrs).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            fc1 = pool.submit(_cancel, f"/api/v1/buyer/orders/{order_id}/cancel", buy1)
            fc2 = pool.submit(_cancel, f"/api/v1/supplier/orders/{order_id}/cancel", sup_headers)
            cancel_statuses = sorted([fc1.result(timeout=15), fc2.result(timeout=15)])

        assert cancel_statuses == [200, 409], f"Expected [200, 409] for concurrent cancel, got {cancel_statuses}"

        with TestClient(app) as verify_client:
            inv2_after = verify_client.get(f"/api/v1/supplier/products/{product2['id']}", headers=sup_headers).json()["inventory"]
            assert (inv2_after["available_quantity"], inv2_after["reserved_quantity"]) == (50, 0)
    finally:
        app.dependency_overrides.clear()


def test_order_pagination_logging_and_schema_consistency(
    client: TestClient,
    db_session: Session,
    caplog,
) -> None:
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.config import Config
    from alembic.migration import MigrationContext
    from sqlalchemy import inspect as sa_inspect
    from app.db.base import Base
    from app.models import Order

    sup_headers, _ = _register_supplier(client, "s3c.log.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3c.log.buy@example.com")
    product = _create_product(client, sup_headers, available_quantity=500)

    secret_note = "PRIVATE_ORDER_NOTE_8899"
    secret_reason = "PRIVATE_CANCEL_REASON_7766"
    secret_addr = "PRIVATE_WAREHOUSE_ADDR_5544"

    created_ids: list[str] = []
    with caplog.at_level(logging.INFO, logger="app.order"):
        for idx in range(3):
            _, acc = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=10)
            res = client.post(
                f"/api/v1/buyer/quotations/{acc['id']}/orders",
                headers=buy_headers,
                json={
                    "delivery_city": "Lahore",
                    "delivery_address": secret_addr,
                    "buyer_notes": secret_note,
                },
            )
            assert res.status_code == 201
            created_ids.append(res.json()["id"])

        can = client.post(
            f"/api/v1/buyer/orders/{created_ids[0]}/cancel",
            headers=buy_headers,
            json={"reason": secret_reason},
        )
        assert can.status_code == 200

    combined = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "order_placed" in combined
    assert "order_cancelled" in combined
    assert created_ids[0] in combined
    assert secret_note not in combined
    assert secret_reason not in combined
    assert secret_addr not in combined
    assert "s3c.log.buy@example.com" not in combined

    # Tied-timestamp pagination determinism
    tied_ts = datetime(2026, 11, 22, 12, 0, 0, tzinfo=timezone.utc)
    for oid in created_ids:
        row = db_session.scalar(select(Order).where(Order.id == UUID(oid)))
        assert row is not None
        row.created_at = tied_ts
    db_session.commit()

    seen: list[str] = []
    for p in range(1, 4):
        page_res = client.get(f"/api/v1/buyer/orders?page={p}&page_size=1", headers=buy_headers).json()
        assert page_res["total"] == 3
        seen.append(page_res["items"][0]["id"])
    assert len(set(seen)) == 3
    assert seen == sorted(seen, reverse=True)

    # Zero Alembic compare_metadata schema drift on orders table + single unique indexes
    conn = db_session.connection()
    inspector = sa_inspect(conn)
    assert inspector.get_unique_constraints("orders") == []
    idx_names = {i["name"] for i in inspector.get_indexes("orders")}
    assert "ix_orders_order_number" in idx_names
    assert "ix_orders_quotation_id" in idx_names
    assert "ix_orders_buyer_idempotency_key" in idx_names

    ctx = MigrationContext.configure(conn, opts={"compare_type": True})
    diffs = [
        d
        for d in compare_metadata(ctx, Base.metadata)
        if any(
            getattr(getattr(part, "table", None), "name", None) == "orders"
            or getattr(part, "name", None) == "orders"
            for part in (d if isinstance(d, tuple) else (d,))
        )
    ]
    assert diffs == [], f"Unexpected Alembic schema diff on orders: {diffs}"

    # Offline --sql generation for 0009 upgrade and downgrade
    backend_dir = Path(__file__).resolve().parents[1]
    for mode in ("upgrade", "downgrade"):
        buf = StringIO()
        cfg = Config(str(backend_dir / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_dir / "alembic"))
        cfg.output_buffer = buf
        if mode == "upgrade":
            command.upgrade(cfg, "0008_stage3b_multi_supplier:0009_stage3c_orders", sql=True)
            assert "CREATE TABLE orders" in buf.getvalue()
        else:
            command.downgrade(cfg, "0009_stage3c_orders:0008_stage3b_multi_supplier", sql=True)
            sql_out = buf.getvalue()
            assert "LOCK TABLE orders, inventory_records IN ACCESS EXCLUSIVE MODE;" in sql_out
            assert "DROP TABLE orders" in sql_out
        assert "COMMIT;" in buf.getvalue()


def test_migration_0009_downgrade_restores_reserved_stock_and_reupgrades_cleanly(
    client: TestClient,
    db_session: Session,
) -> None:
    """Populated 0009 -> 0008 -> 0009 preserves active, cancelled, and external orders + idempotency and exact stock."""
    import os
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect as sa_inspect, text
    from tests.conftest import TEST_DB_URL

    sup_headers, _ = _register_supplier(client, "s3c.mig.sup@example.com")
    ext_headers, ext_id = _register_supplier(client, "s3c.mig.ext@example.com", "External Supplier")
    buy_headers, _ = _register_buyer(client, "s3c.mig.buy@example.com")
    product = _create_product(client, sup_headers, available_quantity=100)

    # 1. Active catalog-backed order (35 units reserved -> 65 available, 35 reserved)
    _, q_active = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=35)
    active_res = client.post(
        f"/api/v1/buyer/quotations/{q_active['id']}/orders",
        headers={**buy_headers, "Idempotency-Key": "mig-active-key"},
    )
    assert active_res.status_code == 201
    active_order = active_res.json()

    # 2. Cancelled order with idempotency key (10 units reserved then released -> still 65 available, 35 reserved)
    _, q_cancelled = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=10)
    cancelled_create = client.post(
        f"/api/v1/buyer/quotations/{q_cancelled['id']}/orders",
        headers={**buy_headers, "Idempotency-Key": "mig-cancelled-key"},
    )
    assert cancelled_create.status_code == 201
    cancelled_order_id = cancelled_create.json()["id"]
    assert client.post(
        f"/api/v1/buyer/orders/{cancelled_order_id}/cancel",
        headers=buy_headers,
        json={"reason": "Cancelled prior to downgrade"},
    ).status_code == 200

    # 3. External invited-supplier order (NOT_APPLICABLE, 0 catalog stock reserved)
    ext_rfq = _create_open_rfq(client, buy_headers, product["id"])
    assert client.post(
        f"/api/v1/buyer/rfqs/{ext_rfq['id']}/invite-suppliers",
        headers=buy_headers,
        json={"supplier_ids": [ext_id]},
    ).status_code == 200
    ext_quote = client.post(
        f"/api/v1/supplier/rfqs/{ext_rfq['id']}/quotations",
        headers=ext_headers,
        json={"quoted_quantity": 20, "unit_price_pkr": "950.00", "delivery_lead_time_days": 4},
    ).json()
    assert client.post(f"/api/v1/buyer/quotations/{ext_quote['id']}/accept", headers=buy_headers).status_code == 200
    ext_order_res = client.post(
        f"/api/v1/buyer/quotations/{ext_quote['id']}/orders",
        headers={**buy_headers, "Idempotency-Key": "mig-external-key"},
    )
    assert ext_order_res.status_code == 201
    ext_order = ext_order_res.json()

    inv_before = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    assert (inv_before["available_quantity"], inv_before["reserved_quantity"]) == (65, 35)

    # Release any active transaction on db_session before running Alembic DDL locks
    db_session.commit()
    db_session.close()

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))

    original_db_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = TEST_DB_URL
    try:
        command.downgrade(cfg, "0008_stage3b_multi_supplier")
        # At 0008: active reservation is cleanly released and archive table preserves order history
        inv_at_0008 = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
        assert (inv_at_0008["available_quantity"], inv_at_0008["reserved_quantity"]) == (100, 0)
        db_session.commit()
        db_session.close()

        command.upgrade(cfg, "head")
    finally:
        if original_db_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = original_db_url

    # After 0009 re-upgrade: archive removed, active reservation re-applied, all 3 orders + idempotency preserved
    assert "orders_0009_archive" not in sa_inspect(db_session.connection()).get_table_names()
    inv_after = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    assert (inv_after["available_quantity"], inv_after["reserved_quantity"]) == (65, 35)

    restored_active = client.get(f"/api/v1/buyer/orders/{active_order['id']}", headers=buy_headers).json()
    assert restored_active["order_number"] == active_order["order_number"]
    assert restored_active["status"] == "CONFIRMED"
    assert restored_active["reservation_status"] == "RESERVED"
    assert restored_active["reserved_quantity"] == 35

    restored_ext = client.get(f"/api/v1/buyer/orders/{ext_order['id']}", headers=buy_headers).json()
    assert restored_ext["reservation_status"] == "NOT_APPLICABLE"
    assert restored_ext["reserved_quantity"] == 0
    assert restored_ext["supplier_id"] == ext_id

    # Cancelled order's idempotency key replays the CANCELLED order (never recreates a new CONFIRMED order)
    replay_cancelled = client.post(
        f"/api/v1/buyer/quotations/{q_cancelled['id']}/orders",
        headers={**buy_headers, "Idempotency-Key": "mig-cancelled-key"},
    )
    assert replay_cancelled.status_code == 200
    assert replay_cancelled.json()["id"] == cancelled_order_id
    assert replay_cancelled.json()["status"] == "CANCELLED"
    assert db_session.scalar(text("SELECT COUNT(*) FROM orders")) == 3


def test_concurrent_product_deactivation_vs_order_placement_and_idempotent_replay(
    client: TestClient,
) -> None:
    """Concurrent product deactivation vs order placement serializes cleanly, and existing idempotent replays stay valid."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app.db.session import get_db
    from app.main import app
    from tests.conftest import TestingSessionLocal

    sup_headers, _ = _register_supplier(client, "s3c.deact.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3c.deact.buy@example.com")
    product = _create_product(client, sup_headers, available_quantity=100)
    _, q_existing = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=15)
    _, q_race = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=20)

    # Place one order BEFORE deactivation with an Idempotency-Key
    placed = client.post(
        f"/api/v1/buyer/quotations/{q_existing['id']}/orders",
        headers={**buy_headers, "Idempotency-Key": "pre-deactivation-replay"},
    )
    assert placed.status_code == 201
    existing_order_id = placed.json()["id"]

    # Race supplier product deactivation against a new catalog-backed order placement
    barrier = Barrier(2, timeout=10)
    original_override = app.dependency_overrides[get_db]

    def _thread_db():
        with TestingSessionLocal() as session:
            yield session

    def _deactivate():
        with TestClient(app, raise_server_exceptions=False) as worker:
            barrier.wait()
            return worker.delete(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).status_code

    def _order_race():
        with TestClient(app, raise_server_exceptions=False) as worker:
            barrier.wait()
            return worker.post(f"/api/v1/buyer/quotations/{q_race['id']}/orders", headers=buy_headers).status_code

    app.dependency_overrides[get_db] = _thread_db
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_deact = pool.submit(_deactivate)
            f_order = pool.submit(_order_race)
            deact_code, order_code = f_deact.result(timeout=15), f_order.result(timeout=15)
    finally:
        app.dependency_overrides[get_db] = original_override

    assert deact_code == 200
    assert order_code in {201, 409}

    inv = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    if order_code == 201:
        assert (inv["available_quantity"], inv["reserved_quantity"]) == (65, 35)
    else:
        assert (inv["available_quantity"], inv["reserved_quantity"]) == (85, 15)

    # Existing valid idempotent replay STILL succeeds (200 OK) after deactivation without touching stock
    replay = client.post(
        f"/api/v1/buyer/quotations/{q_existing['id']}/orders",
        headers={**buy_headers, "Idempotency-Key": "pre-deactivation-replay"},
    )
    assert replay.status_code == 200
    assert replay.json()["id"] == existing_order_id
    inv_after_replay = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    assert (inv_after_replay["available_quantity"], inv_after_replay["reserved_quantity"]) == (
        inv["available_quantity"],
        inv["reserved_quantity"],
    )


def test_aggregate_reservation_accounting_and_concurrent_cancel_vs_placement(
    client: TestClient,
    db_session: Session,
) -> None:
    """Aggregate reservation validation catches shortfall/excess atomically and serializes cancel vs placement without deadlock."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from sqlalchemy import text
    from app.db.session import get_db
    from app.main import app
    from tests.conftest import TestingSessionLocal

    sup_headers, _ = _register_supplier(client, "s3c.agg.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3c.agg.buy@example.com")
    product = _create_product(client, sup_headers, available_quantity=100)

    _, q1 = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=25)
    _, q2 = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=25)
    _, q3 = _create_accepted_quotation(client, sup_headers, buy_headers, product["id"], quantity=30)

    o1 = client.post(f"/api/v1/buyer/quotations/{q1['id']}/orders", headers=buy_headers)
    o2 = client.post(f"/api/v1/buyer/quotations/{q2['id']}/orders", headers=buy_headers)
    assert (o1.status_code, o2.status_code) == (201, 201)
    o1_id = o1.json()["id"]

    # Corrupt aggregate reserved_quantity to EXCESS (75 vs aggregate 50) -> 409, nothing mutated
    db_session.execute(
        text("UPDATE inventory_records SET reserved_quantity = 75 WHERE product_id = :pid"),
        {"pid": product["id"]},
    )
    db_session.commit()
    excess_cancel = client.post(f"/api/v1/buyer/orders/{o1_id}/cancel", headers=buy_headers)
    assert excess_cancel.status_code == 409
    assert client.get(f"/api/v1/buyer/orders/{o1_id}", headers=buy_headers).json()["status"] == "CONFIRMED"

    # Restore exact aggregate balance (50) and race cancel(o1) vs place(q3) on the same InventoryRecord
    db_session.execute(
        text("UPDATE inventory_records SET reserved_quantity = 50 WHERE product_id = :pid"),
        {"pid": product["id"]},
    )
    db_session.commit()

    barrier = Barrier(2, timeout=10)
    original_override = app.dependency_overrides[get_db]

    def _thread_db():
        with TestingSessionLocal() as session:
            yield session

    def _cancel_o1():
        with TestClient(app, raise_server_exceptions=False) as worker:
            barrier.wait()
            return worker.post(f"/api/v1/buyer/orders/{o1_id}/cancel", headers=buy_headers).status_code

    def _place_q3():
        with TestClient(app, raise_server_exceptions=False) as worker:
            barrier.wait()
            return worker.post(f"/api/v1/buyer/quotations/{q3['id']}/orders", headers=buy_headers).status_code

    app.dependency_overrides[get_db] = _thread_db
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_c = pool.submit(_cancel_o1)
            f_p = pool.submit(_place_q3)
            cancel_code, place_code = f_c.result(timeout=15), f_p.result(timeout=15)
    finally:
        app.dependency_overrides[get_db] = original_override

    assert (cancel_code, place_code) == (200, 201)
    inv_final = client.get(f"/api/v1/supplier/products/{product['id']}", headers=sup_headers).json()["inventory"]
    # Initial 100 -> o1(25) + o2(25) reserved -> cancel o1 (-25) + place q3 (+30) => 45 available, 55 reserved
    assert (inv_final["available_quantity"], inv_final["reserved_quantity"]) == (45, 55)


def test_migration_0009_isolation_and_orphaned_reserved_accounting_guards(
    client: TestClient,
    db_session: Session,
) -> None:
    """Offline SQL enforces READ COMMITTED isolation and rejects orphaned reserved_quantity atomically."""
    from io import StringIO
    from alembic import command
    from alembic.config import Config
    from psycopg import Error as PostgreSQLError, connect
    from sqlalchemy import make_url, text
    from tests.conftest import TEST_DB_URL

    sup_headers, _ = _register_supplier(client, "s3c.iso.sup@example.com")
    product = _create_product(client, sup_headers, available_quantity=100)

    # Corrupt inventory with orphaned reserved_quantity = 10 while 0 active orders exist
    db_session.execute(
        text("UPDATE inventory_records SET reserved_quantity = 10 WHERE product_id = :pid"),
        {"pid": product["id"]},
    )
    db_session.commit()
    db_session.close()

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    buf = StringIO()
    cfg.output_buffer = buf
    command.downgrade(cfg, "0012_step3_category_uniqueness:0008_stage3b_multi_supplier", sql=True)
    sql_script = buf.getvalue()
    assert "current_setting('transaction_isolation') <> 'read committed'" in sql_script

    body = sql_script.split("BEGIN;", 1)[1].rsplit("COMMIT;", 1)[0]
    dsn = make_url(TEST_DB_URL).set(drivername="postgresql").render_as_string(hide_password=False)
    with connect(dsn) as conn:
        try:
            conn.execute(body)
        except PostgreSQLError as exc:
            assert "aggregate active order reservations" in str(exc)
            conn.rollback()
        else:
            raise AssertionError("Expected 0009 downgrade to reject orphaned reserved_quantity=10")

        rev = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        assert rev == "0012_step3_category_uniqueness"


def test_migration_0009_upgrade_refuses_serializable_and_offline_orphaned_reserved_atomically(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SERIALIZABLE fails before DDL under quotation lock; offline upgrade rejects orphaned stock and restores multiple active orders cleanly under READ COMMITTED."""
    from io import StringIO
    from alembic import command
    from alembic.config import Config
    from psycopg import Error as PostgreSQLError, connect
    from sqlalchemy import make_url, text
    from sqlalchemy.exc import DBAPIError
    from tests.conftest import TEST_DB_URL

    sup_headers, _ = _register_supplier(client, "s3c.upguard.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3c.upguard.buy@example.com")
    prod_a = _create_product(client, sup_headers, available_quantity=100, sku="UPG-A")
    prod_b = _create_product(client, sup_headers, available_quantity=80, sku="UPG-B")

    _, q1 = _create_accepted_quotation(client, sup_headers, buy_headers, prod_a["id"], quantity=25)
    _, q2 = _create_accepted_quotation(client, sup_headers, buy_headers, prod_a["id"], quantity=15)
    o1 = client.post(f"/api/v1/buyer/quotations/{q1['id']}/orders", headers=buy_headers)
    o2 = client.post(f"/api/v1/buyer/quotations/{q2['id']}/orders", headers=buy_headers)
    assert (o1.status_code, o2.status_code) == (201, 201)
    db_session.commit()
    db_session.close()

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    url = make_url(TEST_DB_URL)
    dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)

    monkeypatch.setenv("DATABASE_URL", TEST_DB_URL)
    command.downgrade(cfg, "0008_stage3b_multi_supplier")
    try:
        # 1) SERIALIZABLE with quotations locked in ACCESS EXCLUSIVE mode fails BEFORE CREATE TABLE orders
        existing_opts = url.query.get("options", "")
        serializable_url = url.update_query_dict({
            "options": f"{existing_opts} -cdefault_transaction_isolation=serializable -clock_timeout=1000"
        }).render_as_string(hide_password=False)
        with connect(dsn) as holder, monkeypatch.context() as mp:
            holder.execute("LOCK TABLE quotations IN ACCESS EXCLUSIVE MODE")
            mp.setenv("DATABASE_URL", serializable_url)
            with pytest.raises(DBAPIError) as exc_info:
                command.upgrade(cfg, "head")
        assert "requires READ COMMITTED" in str(exc_info.value.orig)

        # 2) Generate offline upgrade SQL and verify it atomically rejects orphaned reserved_quantity on unrelated prod_b
        buf = StringIO()
        cfg.output_buffer = buf
        command.upgrade(cfg, "0008_stage3b_multi_supplier:0009_stage3c_orders", sql=True)
        sql_script = buf.getvalue()
        assert sql_script.index("requires READ COMMITTED") < sql_script.index("CREATE TABLE orders")
        body = sql_script.split("BEGIN;", 1)[1].rsplit("COMMIT;", 1)[0]

        with connect(dsn) as conn:
            conn.execute("UPDATE inventory_records SET reserved_quantity = 5 WHERE product_id = %s", (prod_b["id"],))
            conn.commit()
            try:
                conn.execute(body)
            except PostgreSQLError as err:
                assert "orphaned reserved_quantity" in str(err)
                conn.rollback()
            else:
                raise AssertionError("Expected offline 0009 upgrade to reject orphaned reserved stock on unrelated product")

            assert conn.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0008_stage3b_multi_supplier"
            assert conn.execute("SELECT to_regclass('orders')").fetchone()[0] is None
            assert conn.execute("SELECT COUNT(*) FROM orders_0009_archive").fetchone()[0] == 2

            # 3) Clean baseline -> offline READ COMMITTED upgrade restores both active orders & exact stock
            conn.execute("UPDATE inventory_records SET reserved_quantity = 0 WHERE product_id = %s", (prod_b["id"],))
            conn.commit()
            conn.execute(body)
            conn.commit()

            assert conn.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0009_stage3c_orders"
            assert conn.execute("SELECT to_regclass('orders_0009_archive')").fetchone()[0] is None
            assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 2
            assert conn.execute(
                "SELECT available_quantity, reserved_quantity FROM inventory_records WHERE product_id = %s",
                (prod_a["id"],),
            ).fetchone() == (60, 40)
            assert conn.execute(
                "SELECT available_quantity, reserved_quantity FROM inventory_records WHERE product_id = %s",
                (prod_b["id"],),
            ).fetchone() == (80, 0)
    finally:
        with connect(dsn) as conn:
            conn.execute("UPDATE inventory_records SET reserved_quantity = 0 WHERE product_id = %s", (prod_b["id"],))
            conn.commit()
        monkeypatch.setenv("DATABASE_URL", TEST_DB_URL)
        command.upgrade(cfg, "head")


def test_migration_0009_non_public_schema_round_trip_and_public_isolation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Populated 0009 -> 0008 -> 0009 inside search_path=review_stage3c_schema isolates public archive sentinel."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect as sa_inspect, text
    from sqlalchemy.orm import sessionmaker
    from app.db.session import get_db
    from app.main import app
    from tests.conftest import TEST_DB_URL

    def _with_sp(base_url: str, sp: str) -> str:
        parts = urlsplit(base_url)
        params = dict(parse_qsl(parts.query))
        params["options"] = f"-csearch_path={sp}"
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))

    schema_name = "review_stage3c_schema"
    bootstrap_url = _with_sp(TEST_DB_URL, f"{schema_name},public")
    strict_url = _with_sp(TEST_DB_URL, schema_name)
    admin_engine = create_engine(TEST_DB_URL, pool_pre_ping=True, future=True)

    with admin_engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))
        conn.execute(text(f'CREATE TABLE "{schema_name}".alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)'))
        conn.execute(text("DROP TABLE IF EXISTS public.orders_0009_archive"))
        conn.execute(text("CREATE TABLE public.orders_0009_archive (sentinel TEXT PRIMARY KEY)"))
        conn.execute(text("INSERT INTO public.orders_0009_archive (sentinel) VALUES ('keep-public-safe')"))

    schema_engine = create_engine(strict_url, pool_pre_ping=True, future=True)
    SchemaSession = sessionmaker(bind=schema_engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def _override_db():
        db = SchemaSession()
        try:
            yield db
        finally:
            db.close()

    backend_dir = Path(__file__).resolve().parents[1]
    original_overrides = dict(app.dependency_overrides)
    try:
        cfg = Config(str(backend_dir / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_dir / "alembic"))
        monkeypatch.setenv("DATABASE_URL", bootstrap_url)
        command.upgrade(cfg, "head")

        app.dependency_overrides[get_db] = _override_db
        with TestClient(app) as sc:
            sup_h, _ = _register_supplier(sc, "nonpub.s3c.sup@example.com")
            buy_h, _ = _register_buyer(sc, "nonpub.s3c.buy@example.com")
            prod = _create_product(sc, sup_h, available_quantity=100)
            _, quote = _create_accepted_quotation(sc, sup_h, buy_h, prod["id"], quantity=25)
            order = sc.post(f"/api/v1/buyer/quotations/{quote['id']}/orders", headers=buy_h)
            assert order.status_code == 201
            order_id = order.json()["id"]

        monkeypatch.setenv("DATABASE_URL", strict_url)
        command.downgrade(cfg, "0008_stage3b_multi_supplier")
        with admin_engine.connect() as conn:
            assert "orders_0009_archive" in sa_inspect(conn).get_table_names(schema=schema_name)
            assert conn.execute(text("SELECT sentinel FROM public.orders_0009_archive")).scalar_one() == "keep-public-safe"

        command.upgrade(cfg, "head")
        with admin_engine.connect() as conn:
            assert "orders_0009_archive" not in sa_inspect(conn).get_table_names(schema=schema_name)
            assert conn.execute(text("SELECT sentinel FROM public.orders_0009_archive")).scalar_one() == "keep-public-safe"

        with TestClient(app) as sc:
            restored = sc.get(f"/api/v1/buyer/orders/{order_id}", headers=buy_h)
            assert restored.status_code == 200
            assert restored.json()["reserved_quantity"] == 25
            inv = sc.get(f"/api/v1/supplier/products/{prod['id']}", headers=sup_h).json()["inventory"]
            assert (inv["available_quantity"], inv["reserved_quantity"]) == (75, 25)
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
        schema_engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
            conn.execute(text("DROP TABLE IF EXISTS public.orders_0009_archive"))
        admin_engine.dispose()


def test_migration_0009_no_archive_upgrade_rejects_unsafe_isolation_before_ddl(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No-archive 0008 -> 0009 upgrade rejects REPEATABLE READ and SERIALIZABLE before CREATE TABLE DDL."""
    from alembic import command
    from alembic.config import Config
    from psycopg import connect
    from sqlalchemy import make_url, text
    from sqlalchemy.exc import DBAPIError
    from tests.conftest import TEST_DB_URL

    sup_headers, _ = _register_supplier(client, "s3c.noarc.sup@example.com")
    _create_product(client, sup_headers, available_quantity=100)
    db_session.commit()
    db_session.close()

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    url = make_url(TEST_DB_URL)
    dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)

    monkeypatch.setenv("DATABASE_URL", TEST_DB_URL)
    command.downgrade(cfg, "0008_stage3b_multi_supplier")
    try:
        assert db_session.scalar(text("SELECT to_regclass('orders_0009_archive')")) is None
        existing_opts = url.query.get("options", "")
        for iso in (r"repeatable\ read", "serializable"):
            unsafe_url = url.update_query_dict({
                "options": f"{existing_opts} -cdefault_transaction_isolation={iso} -clock_timeout=1000"
            }).render_as_string(hide_password=False)
            with connect(dsn) as holder, monkeypatch.context() as mp:
                holder.execute("LOCK TABLE quotations IN ACCESS EXCLUSIVE MODE")
                mp.setenv("DATABASE_URL", unsafe_url)
                with pytest.raises(DBAPIError) as exc_info:
                    command.upgrade(cfg, "head")
            assert "requires READ COMMITTED" in str(exc_info.value.orig)
            assert db_session.scalar(text("SELECT version_num FROM alembic_version")) == "0008_stage3b_multi_supplier"
            assert db_session.scalar(text("SELECT to_regclass('orders')")) is None
    finally:
        db_session.rollback()
        monkeypatch.setenv("DATABASE_URL", TEST_DB_URL)
        command.upgrade(cfg, "head")
