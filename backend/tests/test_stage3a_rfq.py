"""Stage 3A TDD test suite: RFQ creation, visibility rules, RBAC isolation, lifecycle & concurrency."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import logging
import threading
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.main import app
from scripts.bootstrap_admin import bootstrap_admin_account
from tests.conftest import TestingSessionLocal

CAT_ELECTRONICS = "10000000-0000-4000-8000-000000000001"
SUB_LAPTOPS = "10000000-0000-4000-8000-000000000101"


def _register_buyer(
    client: TestClient,
    email: str,
    company: str = "Horizon Retail Corp",
) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": email,
            "password": "BuyerPassword123",
            "full_name": f"Buyer {company}",
            "company_name": company,
            "city": "Lahore",
            "country": "Pakistan",
        },
    )
    assert res.status_code == 201
    headers = {"Authorization": f"Bearer {res.json()['access_token']}"}
    profile = client.get("/api/v1/buyer/profile", headers=headers).json()
    return headers, profile["id"]


def _register_supplier(
    client: TestClient,
    email: str,
    company: str = "Indus Wholesale Ltd",
) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/v1/auth/register/supplier",
        json={
            "email": email,
            "password": "SupplierPassword123",
            "full_name": f"Rep {company}",
            "company_name": company,
            "business_type": "Manufacturer",
            "city": "Karachi",
            "country": "Pakistan",
        },
    )
    assert res.status_code == 201
    headers = {"Authorization": f"Bearer {res.json()['access_token']}"}
    profile = client.get("/api/v1/supplier/profile", headers=headers).json()
    return headers, profile["id"]


def _create_admin(client: TestClient, db_session: Session) -> dict[str, str]:
    bootstrap_admin_account(
        db_session,
        email="stage3a.admin@nexusb2b.com",
        password="AdminStrongPassword123",
        full_name="Stage 3A Admin",
        app_env="test",
    )
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "stage3a.admin@nexusb2b.com", "password": "AdminStrongPassword123"},
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _create_product(
    client: TestClient,
    supplier_headers: dict[str, str],
    *,
    name: str = "Enterprise ProBook 14 Laptop",
    sku: str | None = None,
    category_id: str = CAT_ELECTRONICS,
    subcategory_id: str | None = SUB_LAPTOPS,
    base_price_pkr: str = "25000.00",
    min_order_quantity: int = 10,
    available_quantity: int = 200,
) -> dict:
    payload = {
        "name": name,
        "sku": sku or f"SKU-{uuid4().hex[:8].upper()}",
        "description": "Wholesale enterprise hardware with 3-year business warranty.",
        "category_id": category_id,
        "subcategory_id": subcategory_id,
        "unit_of_measure": "unit",
        "base_price_pkr": base_price_pkr,
        "min_order_quantity": min_order_quantity,
        "available_quantity": available_quantity,
        "low_stock_threshold": 15,
    }
    res = client.post("/api/v1/supplier/products", json=payload, headers=supplier_headers)
    assert res.status_code == 201, res.text
    return res.json()


def test_buyer_creates_and_views_rfq_and_authorized_supplier_receives_it(
    client: TestClient,
) -> None:
    supplier_headers, supplier_id = _register_supplier(
        client, "s3a.supplier1@example.com", "Indus Electronics"
    )
    buyer_headers, buyer_id = _register_buyer(
        client, "s3a.buyer1@example.com", "Lahore Tech Buyers"
    )
    product = _create_product(client, supplier_headers, min_order_quantity=10)

    target_date = (date.today() + timedelta(days=14)).isoformat()
    create_res = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": product["id"],
            "requested_quantity": 50,
            "target_unit_price_pkr": "23250.50",
            "requirements": "Need 50 laptops with Windows 11 Pro pre-installed and palletized delivery.",
            "delivery_city": "Lahore",
            "delivery_address": "Plot 42, Gulberg III Industrial Park, Lahore",
            "required_delivery_date": target_date,
        },
    )
    assert create_res.status_code == 201, create_res.text
    rfq = create_res.json()

    assert rfq["rfq_number"].startswith("RFQ-")
    assert rfq["status"] == "OPEN"
    assert rfq["buyer_id"] == buyer_id
    assert rfq["supplier_id"] == supplier_id
    assert rfq["product_id"] == product["id"]
    assert rfq["product_name_snapshot"] == product["name"]
    assert rfq["product_sku_snapshot"] == product["sku"]
    assert rfq["unit_of_measure_snapshot"] == "unit"
    assert rfq["requested_quantity"] == 50
    assert rfq["target_unit_price_pkr"] == "23250.50"
    assert rfq["currency"] == "PKR"
    assert rfq["delivery_city"] == "Lahore"
    assert rfq["required_delivery_date"] == target_date
    assert rfq["buyer_company_name"] == "Lahore Tech Buyers"
    assert rfq["supplier_company_name"] == "Indus Electronics"
    assert rfq["closed_at"] is None

    # Buyer lists & fetches own RFQ
    buyer_list = client.get("/api/v1/buyer/rfqs", headers=buyer_headers)
    assert buyer_list.status_code == 200
    assert buyer_list.json()["total"] == 1
    assert buyer_list.json()["items"][0]["id"] == rfq["id"]

    buyer_detail = client.get(f"/api/v1/buyer/rfqs/{rfq['id']}", headers=buyer_headers)
    assert buyer_detail.status_code == 200
    assert buyer_detail.json()["rfq_number"] == rfq["rfq_number"]

    # Authorized supplier lists & fetches incoming RFQ
    supplier_list = client.get("/api/v1/supplier/rfqs", headers=supplier_headers)
    assert supplier_list.status_code == 200
    assert supplier_list.json()["total"] == 1
    assert supplier_list.json()["items"][0]["id"] == rfq["id"]

    supplier_detail = client.get(
        f"/api/v1/supplier/rfqs/{rfq['id']}", headers=supplier_headers
    )
    assert supplier_detail.status_code == 200
    assert supplier_detail.json()["buyer_company_name"] == "Lahore Tech Buyers"


def test_rfq_validation_rejects_moq_strict_types_past_date_and_extra_fields(
    client: TestClient,
) -> None:
    supplier_headers, _ = _register_supplier(client, "s3a.val.sup@example.com")
    buyer_headers, _ = _register_buyer(client, "s3a.val.buy@example.com")
    product = _create_product(client, supplier_headers, min_order_quantity=25)

    # Below MOQ -> 400
    below_moq = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": product["id"],
            "requested_quantity": 10,
            "requirements": "Valid requirements text with enough length.",
        },
    )
    assert below_moq.status_code == 400
    assert "minimum order quantity" in below_moq.json()["detail"].lower()

    # Boolean / float / zero / negative quantities -> 422
    for bad_qty in (True, False, 25.5, 0, -10):
        res = client.post(
            "/api/v1/buyer/rfqs",
            headers=buyer_headers,
            json={
                "product_id": product["id"],
                "requested_quantity": bad_qty,
                "requirements": "Valid requirements text with enough length.",
            },
        )
        assert res.status_code == 422, f"Expected 422 for qty={bad_qty!r}, got {res.status_code}"

    # Invalid target prices -> 422
    for bad_price in ("0", "-100.00", "150.123"):
        res = client.post(
            "/api/v1/buyer/rfqs",
            headers=buyer_headers,
            json={
                "product_id": product["id"],
                "requested_quantity": 30,
                "target_unit_price_pkr": bad_price,
                "requirements": "Valid requirements text with enough length.",
            },
        )
        assert res.status_code == 422, f"Expected 422 for price={bad_price!r}"

    # Past required_delivery_date -> 422
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    past_date = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": product["id"],
            "requested_quantity": 30,
            "requirements": "Valid requirements text with enough length.",
            "required_delivery_date": yesterday,
        },
    )
    assert past_date.status_code == 422

    # Blank or too-short requirements -> 422
    short_req = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": product["id"],
            "requested_quantity": 30,
            "requirements": "   short ",
        },
    )
    assert short_req.status_code == 422

    # Extra forbidden field -> 422 and unknown field key MUST be masked
    extra_res = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": product["id"],
            "requested_quantity": 30,
            "requirements": "Valid requirements text with enough length.",
            "injected_secret_field_xyz": "should_not_echo",
        },
    )
    assert extra_res.status_code == 422
    body_text = extra_res.text
    assert "injected_secret_field_xyz" not in body_text
    assert "should_not_echo" not in body_text
    assert "unknown_field" in body_text


def test_rfq_rejects_non_visible_products_with_404_no_oracle(
    client: TestClient,
    db_session: Session,
) -> None:
    admin_headers = _create_admin(client, db_session)
    supplier_headers, _ = _register_supplier(client, "s3a.vis.sup@example.com")
    buyer_headers, _ = _register_buyer(client, "s3a.vis.buy@example.com")

    # 1. Missing UUID -> 404 from RFQ service (not generic route 404)
    missing = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": str(uuid4()),
            "requested_quantity": 10,
            "requirements": "Detailed specifications for nonexistent item.",
        },
    )
    assert missing.status_code == 404
    assert "product" in missing.json()["detail"].lower()

    # 2. Deactivated product -> 404
    inactive_prod = _create_product(client, supplier_headers, name="Deactivated Item")
    deact = client.delete(
        f"/api/v1/supplier/products/{inactive_prod['id']}", headers=supplier_headers
    )
    assert deact.status_code == 200
    res_inactive = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": inactive_prod["id"],
            "requested_quantity": 10,
            "requirements": "Detailed specifications for deactivated item.",
        },
    )
    assert res_inactive.status_code == 404
    assert "product" in res_inactive.json()["detail"].lower()

    # 3. Admin-suspended product -> 404
    suspended_prod = _create_product(client, supplier_headers, name="Suspended Item")
    susp = client.patch(
        f"/api/v1/admin/products/{suspended_prod['id']}/status",
        headers=admin_headers,
        json={"is_suspended": True, "reason": "Compliance hold"},
    )
    assert susp.status_code == 200
    res_suspended = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": suspended_prod["id"],
            "requested_quantity": 10,
            "requirements": "Detailed specifications for suspended item.",
        },
    )
    assert res_suspended.status_code == 404
    assert "product" in res_suspended.json()["detail"].lower()

    # 4. Inventory below MOQ -> 404
    low_stock_prod = _create_product(
        client, supplier_headers, name="Low Stock Item", min_order_quantity=20, available_quantity=5
    )
    res_oos = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": low_stock_prod["id"],
            "requested_quantity": 20,
            "requirements": "Detailed specifications for low stock item.",
        },
    )
    assert res_oos.status_code == 404
    assert "product" in res_oos.json()["detail"].lower()

    # 5. Inactive category -> 404
    custom_cat = client.post(
        "/api/v1/admin/categories",
        headers=admin_headers,
        json={"name": "Temporary RFQ Category"},
    )
    assert custom_cat.status_code == 201
    cat_id = custom_cat.json()["id"]
    cat_prod = _create_product(
        client,
        supplier_headers,
        name="Category Hidden Item",
        category_id=cat_id,
        subcategory_id=None,
    )
    disable_cat = client.put(
        f"/api/v1/admin/categories/{cat_id}",
        headers=admin_headers,
        json={"is_active": False},
    )
    assert disable_cat.status_code == 200
    res_cat = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": cat_prod["id"],
            "requested_quantity": 10,
            "requirements": "Detailed specifications for disabled category item.",
        },
    )
    assert res_cat.status_code == 404
    assert "product" in res_cat.json()["detail"].lower()


def test_rfq_rbac_and_cross_tenant_isolation(
    client: TestClient,
    db_session: Session,
) -> None:
    admin_headers = _create_admin(client, db_session)
    sup_a_headers, _ = _register_supplier(client, "s3a.iso.supa@example.com", "Supplier A")
    sup_b_headers, _ = _register_supplier(client, "s3a.iso.supb@example.com", "Supplier B")
    buy_a_headers, _ = _register_buyer(client, "s3a.iso.buya@example.com", "Buyer A")
    buy_b_headers, _ = _register_buyer(client, "s3a.iso.buyb@example.com", "Buyer B")

    product_a = _create_product(client, sup_a_headers, name="Supplier A Exclusive")

    # Unauthenticated -> 401
    assert client.get("/api/v1/buyer/rfqs").status_code == 401
    assert client.get("/api/v1/supplier/rfqs").status_code == 401
    assert client.get("/api/v1/admin/rfqs").status_code == 401

    # Wrong roles -> 403
    for non_buyer in (sup_a_headers, admin_headers):
        assert (
            client.post(
                "/api/v1/buyer/rfqs",
                headers=non_buyer,
                json={
                    "product_id": product_a["id"],
                    "requested_quantity": 15,
                    "requirements": "Attempting buyer RFQ creation with wrong role.",
                },
            ).status_code
            == 403
        )
        assert client.get("/api/v1/buyer/rfqs", headers=non_buyer).status_code == 403

    for non_supplier in (buy_a_headers, admin_headers):
        assert client.get("/api/v1/supplier/rfqs", headers=non_supplier).status_code == 403

    for non_admin in (buy_a_headers, sup_a_headers):
        assert client.get("/api/v1/admin/rfqs", headers=non_admin).status_code == 403

    # Buyer A creates RFQ for Supplier A's product
    rfq_res = client.post(
        "/api/v1/buyer/rfqs",
        headers=buy_a_headers,
        json={
            "product_id": product_a["id"],
            "requested_quantity": 20,
            "requirements": "Confidential procurement terms for Buyer A.",
        },
    )
    assert rfq_res.status_code == 201
    rfq_id = rfq_res.json()["id"]

    # Buyer B cannot list, inspect, or cancel Buyer A's RFQ
    assert client.get("/api/v1/buyer/rfqs", headers=buy_b_headers).json()["total"] == 0
    assert client.get(f"/api/v1/buyer/rfqs/{rfq_id}", headers=buy_b_headers).status_code == 403
    assert (
        client.post(f"/api/v1/buyer/rfqs/{rfq_id}/cancel", headers=buy_b_headers).status_code
        == 403
    )

    # Supplier B cannot list, inspect, or decline Supplier A's incoming RFQ
    assert client.get("/api/v1/supplier/rfqs", headers=sup_b_headers).json()["total"] == 0
    assert client.get(f"/api/v1/supplier/rfqs/{rfq_id}", headers=sup_b_headers).status_code == 403
    assert (
        client.post(f"/api/v1/supplier/rfqs/{rfq_id}/decline", headers=sup_b_headers).status_code
        == 403
    )

    # Admin can see platform RFQ overview
    admin_list = client.get("/api/v1/admin/rfqs", headers=admin_headers)
    assert admin_list.status_code == 200
    assert admin_list.json()["total"] == 1
    assert admin_list.json()["items"][0]["id"] == rfq_id


def test_rfq_lifecycle_cancel_and_decline_transitions(client: TestClient) -> None:
    sup_headers, _ = _register_supplier(client, "s3a.life.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3a.life.buy@example.com")
    product = _create_product(client, sup_headers)

    # Flow 1: Buyer cancels OPEN RFQ -> CANCELLED; repeated cancel or supplier decline -> 409
    rfq1 = client.post(
        "/api/v1/buyer/rfqs",
        headers=buy_headers,
        json={
            "product_id": product["id"],
            "requested_quantity": 15,
            "requirements": "Batch 1 procurement inquiry to be cancelled by buyer.",
        },
    ).json()

    cancel_res = client.post(
        f"/api/v1/buyer/rfqs/{rfq1['id']}/cancel",
        headers=buy_headers,
        json={"reason": "Project timeline shifted to next quarter."},
    )
    assert cancel_res.status_code == 200
    cancelled = cancel_res.json()
    assert cancelled["status"] == "CANCELLED"
    assert cancelled["status_reason"] == "Project timeline shifted to next quarter."
    assert cancelled["closed_at"] is not None

    # Second cancel -> 409
    assert (
        client.post(
            f"/api/v1/buyer/rfqs/{rfq1['id']}/cancel",
            headers=buy_headers,
            json={"reason": "Duplicate cancel"},
        ).status_code
        == 409
    )
    # Supplier cannot decline already cancelled RFQ -> 409
    assert (
        client.post(
            f"/api/v1/supplier/rfqs/{rfq1['id']}/decline",
            headers=sup_headers,
            json={"reason": "Too late"},
        ).status_code
        == 409
    )

    # Flow 2: Supplier declines OPEN RFQ -> DECLINED; repeated decline or buyer cancel -> 409
    rfq2 = client.post(
        "/api/v1/buyer/rfqs",
        headers=buy_headers,
        json={
            "product_id": product["id"],
            "requested_quantity": 40,
            "requirements": "Batch 2 procurement inquiry to be declined by supplier.",
        },
    ).json()

    decline_res = client.post(
        f"/api/v1/supplier/rfqs/{rfq2['id']}/decline",
        headers=sup_headers,
        json={"reason": "Cannot meet requested custom packaging deadline."},
    )
    assert decline_res.status_code == 200
    declined = decline_res.json()
    assert declined["status"] == "DECLINED"
    assert declined["status_reason"] == "Cannot meet requested custom packaging deadline."
    assert declined["closed_at"] is not None

    # Second decline -> 409
    assert (
        client.post(
            f"/api/v1/supplier/rfqs/{rfq2['id']}/decline",
            headers=sup_headers,
        ).status_code
        == 409
    )
    # Buyer cannot cancel already declined RFQ -> 409
    assert (
        client.post(
            f"/api/v1/buyer/rfqs/{rfq2['id']}/cancel",
            headers=buy_headers,
        ).status_code
        == 409
    )

    # Missing RFQ UUID -> 404
    missing_id = str(uuid4())
    assert (
        client.post(f"/api/v1/buyer/rfqs/{missing_id}/cancel", headers=buy_headers).status_code
        == 404
    )
    assert (
        client.post(f"/api/v1/supplier/rfqs/{missing_id}/decline", headers=sup_headers).status_code
        == 404
    )


def test_rfq_filtering_and_pagination(
    client: TestClient,
    db_session: Session,
) -> None:
    admin_headers = _create_admin(client, db_session)
    sup_headers, _ = _register_supplier(client, "s3a.page.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3a.page.buy@example.com")
    product = _create_product(client, sup_headers)

    created_ids = []
    for idx in range(3):
        res = client.post(
            "/api/v1/buyer/rfqs",
            headers=buy_headers,
            json={
                "product_id": product["id"],
                "requested_quantity": 10 + idx,
                "requirements": f"Bulk order specification batch number {idx + 1}.",
            },
        )
        assert res.status_code == 201
        created_ids.append(res.json()["id"])

    # Cancel one, decline one, leave one OPEN
    assert client.post(f"/api/v1/buyer/rfqs/{created_ids[0]}/cancel", headers=buy_headers).status_code == 200
    assert client.post(f"/api/v1/supplier/rfqs/{created_ids[1]}/decline", headers=sup_headers).status_code == 200

    # Status filtering
    open_buyer = client.get("/api/v1/buyer/rfqs?status=OPEN", headers=buy_headers).json()
    assert open_buyer["total"] == 1
    assert open_buyer["items"][0]["id"] == created_ids[2]

    declined_sup = client.get("/api/v1/supplier/rfqs?status=DECLINED", headers=sup_headers).json()
    assert declined_sup["total"] == 1
    assert declined_sup["items"][0]["id"] == created_ids[1]

    # Pagination
    page1 = client.get("/api/v1/admin/rfqs?page=1&page_size=2", headers=admin_headers).json()
    assert page1["total"] == 3
    assert page1["total_pages"] == 2
    assert len(page1["items"]) == 2

    page2 = client.get("/api/v1/admin/rfqs?page=2&page_size=2", headers=admin_headers).json()
    assert len(page2["items"]) == 1

    # Invalid status value -> 422
    assert client.get("/api/v1/buyer/rfqs?status=BOGUS", headers=buy_headers).status_code == 422


def test_rfq_concurrent_cancel_and_decline_race_is_serialized(
    db_session: Session,
) -> None:
    """Two concurrent PostgreSQL transactions racing cancel vs decline must yield exactly one 200 and one 409."""
    def _per_request_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _per_request_db
    try:
        with TestClient(app) as setup_client:
            sup_headers, _ = _register_supplier(setup_client, "s3a.race.sup@example.com")
            buy_headers, _ = _register_buyer(setup_client, "s3a.race.buy@example.com")
            product = _create_product(setup_client, sup_headers)
            rfq_id = setup_client.post(
                "/api/v1/buyer/rfqs",
                headers=buy_headers,
                json={
                    "product_id": product["id"],
                    "requested_quantity": 25,
                    "requirements": "Concurrent cancel vs decline race condition verification.",
                },
            ).json()["id"]

        barrier = threading.Barrier(2)

        def _buyer_cancel() -> int:
            with TestClient(app) as c:
                barrier.wait(timeout=5)
                res = c.post(
                    f"/api/v1/buyer/rfqs/{rfq_id}/cancel",
                    headers=buy_headers,
                    json={"reason": "Buyer raced cancel"},
                )
                return res.status_code

        def _supplier_decline() -> int:
            with TestClient(app) as c:
                barrier.wait(timeout=5)
                res = c.post(
                    f"/api/v1/supplier/rfqs/{rfq_id}/decline",
                    headers=sup_headers,
                    json={"reason": "Supplier raced decline"},
                )
                return res.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_cancel = pool.submit(_buyer_cancel)
            f_decline = pool.submit(_supplier_decline)
            statuses = sorted([f_cancel.result(timeout=15), f_decline.result(timeout=15)])

        assert statuses == [200, 409], f"Expected [200, 409] under race, got {statuses}"

        # Confirm final persisted state is clean and terminal
        with TestClient(app) as verify_client:
            final_rfq = verify_client.get(
                f"/api/v1/buyer/rfqs/{rfq_id}", headers=buy_headers
            ).json()
            assert final_rfq["status"] in {"CANCELLED", "DECLINED"}
            assert final_rfq["closed_at"] is not None
    finally:
        app.dependency_overrides.clear()


def test_rfq_structured_logging_omits_sensitive_and_free_text_fields(
    client: TestClient,
    caplog,
) -> None:
    sup_headers, _ = _register_supplier(client, "s3a.log.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3a.log.buy@example.com")
    product = _create_product(client, sup_headers)

    sentinel_body = "CONFIDENTIAL_RFQ_SPEC_SENTINEL_9911"
    sentinel_addr = "SECRET_WAREHOUSE_ADDRESS_8822"

    with caplog.at_level(logging.INFO, logger="app.rfq"):
        create_res = client.post(
            "/api/v1/buyer/rfqs",
            headers=buy_headers,
            json={
                "product_id": product["id"],
                "requested_quantity": 30,
                "requirements": f"Bulk procurement notes {sentinel_body}",
                "delivery_address": sentinel_addr,
            },
        )
        assert create_res.status_code == 201
        rfq_id = create_res.json()["id"]

        cancel_res = client.post(
            f"/api/v1/buyer/rfqs/{rfq_id}/cancel",
            headers=buy_headers,
            json={"reason": "PRIVATE_CANCEL_REASON_7733"},
        )
        assert cancel_res.status_code == 200

    combined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "rfq_created" in combined_logs
    assert "rfq_cancelled" in combined_logs
    assert rfq_id in combined_logs
    assert sentinel_body not in combined_logs
    assert sentinel_addr not in combined_logs
    assert "PRIVATE_CANCEL_REASON_7733" not in combined_logs
    assert "s3a.log.buy@example.com" not in combined_logs


def test_rfq_preserves_product_snapshot_after_product_edit_and_deactivation(
    client: TestClient,
) -> None:
    sup_headers, _ = _register_supplier(client, "s3a.snap.sup@example.com", "Snap Supply Co")
    buy_headers, _ = _register_buyer(client, "s3a.snap.buy@example.com", "Snap Buyers Ltd")
    product = _create_product(
        client,
        sup_headers,
        name="Original Steel Beam",
        sku="BEAM-ORIG-01",
        min_order_quantity=5,
    )

    today_str = date.today().isoformat()
    create_res = client.post(
        "/api/v1/buyer/rfqs",
        headers=buy_headers,
        json={
            "product_id": product["id"],
            "requested_quantity": 5,
            "requirements": "Standard structural steel beams for Lahore site delivery.",
            "required_delivery_date": today_str,
        },
    )
    assert create_res.status_code == 201
    rfq_id = create_res.json()["id"]
    assert create_res.json()["target_unit_price_pkr"] is None

    # Supplier renames and then deactivates the product
    upd = client.put(
        f"/api/v1/supplier/products/{product['id']}",
        headers=sup_headers,
        json={"name": "Renamed Steel Beam V2", "sku": "BEAM-V2-99"},
    )
    assert upd.status_code == 200
    deact = client.delete(
        f"/api/v1/supplier/products/{product['id']}",
        headers=sup_headers,
    )
    assert deact.status_code == 200

    # Both buyer and supplier still see the immutable snapshot on the RFQ
    buyer_rfq = client.get(f"/api/v1/buyer/rfqs/{rfq_id}", headers=buy_headers)
    assert buyer_rfq.status_code == 200
    assert buyer_rfq.json()["product_name_snapshot"] == "Original Steel Beam"
    assert buyer_rfq.json()["product_sku_snapshot"] == "BEAM-ORIG-01"
    assert buyer_rfq.json()["required_delivery_date"] == today_str

    supplier_rfq = client.get(f"/api/v1/supplier/rfqs/{rfq_id}", headers=sup_headers)
    assert supplier_rfq.status_code == 200
    assert supplier_rfq.json()["product_name_snapshot"] == "Original Steel Beam"


def test_rfq_rejects_nul_characters_across_create_cancel_and_decline(
    client: TestClient,
    db_session: Session,
) -> None:
    """Finding #4 regression: PostgreSQL-incompatible NUL bytes must return 422 without DB mutation."""
    from sqlalchemy import func
    from app.models import RFQ

    sup_headers, _ = _register_supplier(client, "s3a.nul.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3a.nul.buy@example.com")
    product = _create_product(client, sup_headers)

    quiet_client = TestClient(app, raise_server_exceptions=False)

    # Create with NUL byte in each text field -> 422 and zero rows created
    for field_name in ("requirements", "delivery_city", "delivery_address"):
        payload = {
            "product_id": product["id"],
            "requested_quantity": 10,
            "requirements": "Valid wholesale specifications text.",
            field_name: "Invalid NUL text\x00payload",
        }
        res = quiet_client.post("/api/v1/buyer/rfqs", headers=buy_headers, json=payload)
        db_session.rollback()
        assert res.status_code == 422, f"Expected 422 for NUL in {field_name}, got {res.status_code}"
        assert db_session.scalar(select(func.count()).select_from(RFQ)) == 0

    # Create a valid OPEN RFQ, then verify NUL in cancel/decline reason returns 422 without state change
    created = client.post(
        "/api/v1/buyer/rfqs",
        headers=buy_headers,
        json={
            "product_id": product["id"],
            "requested_quantity": 15,
            "requirements": "Valid wholesale specifications for cancel/decline NUL check.",
        },
    )
    assert created.status_code == 201
    rfq_id = created.json()["id"]

    for role_path, action, headers in (
        ("buyer", "cancel", buy_headers),
        ("supplier", "decline", sup_headers),
    ):
        res = quiet_client.post(
            f"/api/v1/{role_path}/rfqs/{rfq_id}/{action}",
            headers=headers,
            json={"reason": "Invalid reason\x00suffix"},
        )
        db_session.rollback()
        assert res.status_code == 422, f"Expected 422 for {role_path} {action}, got {res.status_code}"
        current = client.get(f"/api/v1/buyer/rfqs/{rfq_id}", headers=buy_headers).json()
        assert current["status"] == "OPEN"
        assert current["status_reason"] is None
        assert current["closed_at"] is None


def test_rfq_list_rejects_extreme_page_overflow_across_all_roles(
    client: TestClient,
    db_session: Session,
) -> None:
    """Finding #5 regression: Extreme pagination values must never cause PostgreSQL offset overflow (500)."""
    admin_headers = _create_admin(client, db_session)
    sup_headers, _ = _register_supplier(client, "s3a.ovf.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3a.ovf.buy@example.com")

    quiet_client = TestClient(app, raise_server_exceptions=False)
    role_headers = {
        "buyer": buy_headers,
        "supplier": sup_headers,
        "admin": admin_headers,
    }

    for role_path, headers in role_headers.items():
        for extreme_page in (str(2**63), "100001"):
            res = quiet_client.get(
                f"/api/v1/{role_path}/rfqs",
                headers=headers,
                params={"page": extreme_page, "page_size": 50},
            )
            db_session.rollback()
            assert res.status_code == 422, (
                f"Expected 422 for {role_path} page={extreme_page}, got {res.status_code}"
            )

        # Valid empty high page within bounds returns 200 with empty items
        empty_high = client.get(
            f"/api/v1/{role_path}/rfqs",
            headers=headers,
            params={"page": 500, "page_size": 50},
        )
        assert empty_high.status_code == 200
        assert empty_high.json()["items"] == []


def test_rfq_number_has_single_unique_index_no_schema_drift_and_enforces_uniqueness(
    client: TestClient,
    db_session: Session,
) -> None:
    """Verify migration 0006 removed duplicate uq_rfqs_rfq_number while preserving unique index protection."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import inspect as sa_inspect
    from sqlalchemy.exc import IntegrityError
    from app.db.base import Base
    from app.models import RFQ

    conn = db_session.connection()
    inspector = sa_inspect(conn)

    # Duplicate UniqueConstraint is gone; single unique index ix_rfqs_rfq_number remains
    unique_constraints = inspector.get_unique_constraints("rfqs")
    assert all(uc["name"] != "uq_rfqs_rfq_number" for uc in unique_constraints)

    indexes = inspector.get_indexes("rfqs")
    rfq_num_indexes = [idx for idx in indexes if idx["column_names"] == ["rfq_number"]]
    assert len(rfq_num_indexes) == 1
    assert rfq_num_indexes[0]["name"] == "ix_rfqs_rfq_number"
    assert rfq_num_indexes[0]["unique"] is True

    # Alembic ORM-vs-DB schema comparison reports zero drift for table 'rfqs'
    migration_ctx = MigrationContext.configure(conn, opts={"compare_type": True})
    all_diffs = compare_metadata(migration_ctx, Base.metadata)
    rfq_diffs = [
        diff for diff in all_diffs
        if any(
            getattr(getattr(part, "table", None), "name", None) == "rfqs"
            or getattr(part, "name", None) == "rfqs"
            for part in (diff if isinstance(diff, tuple) else (diff,))
        )
    ]
    assert rfq_diffs == [], f"Unexpected Alembic schema diff on rfqs: {rfq_diffs}"

    # Actual uniqueness enforcement remains intact at the database level
    sup_headers, _ = _register_supplier(client, "s3a.uniq.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3a.uniq.buy@example.com")
    product = _create_product(client, sup_headers)
    created = client.post(
        "/api/v1/buyer/rfqs",
        headers=buy_headers,
        json={
            "product_id": product["id"],
            "requested_quantity": 10,
            "requirements": "Uniqueness verification baseline RFQ.",
        },
    ).json()

    duplicate = RFQ(
        rfq_number=created["rfq_number"],
        buyer_id=created["buyer_id"],
        supplier_id=created["supplier_id"],
        product_id=created["product_id"],
        product_name_snapshot="Duplicate",
        unit_of_measure_snapshot="unit",
        requested_quantity=10,
        currency="PKR",
        requirements="Duplicate RFQ number must be rejected by DB unique index.",
        status="OPEN",
    )
    db_session.add(duplicate)
    try:
        db_session.flush()
        raise AssertionError("Expected IntegrityError for duplicate rfq_number")
    except IntegrityError:
        db_session.rollback()



