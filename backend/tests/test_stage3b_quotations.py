"""Stage 3B TDD test suite: supplier quotations, exact PKR decimals, buyer accept/reject, concurrency & schema."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import logging
import threading
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select, update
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


def _create_open_rfq(
    client: TestClient,
    buyer_headers: dict[str, str],
    product_id: str,
    *,
    requested_quantity: int = 25,
) -> dict:
    res = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": product_id,
            "requested_quantity": requested_quantity,
            "target_unit_price_pkr": "22000.00",
            "requirements": "Bulk wholesale procurement inquiry requiring formal quotation.",
            "delivery_city": "Lahore",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def test_supplier_submits_quotation_with_exact_decimal_total_and_buyer_accepts_preserving_snapshot(
    client: TestClient,
) -> None:
    sup_headers, supplier_id = _register_supplier(
        client, "s3b.flow.sup@example.com", "Indus Wholesale"
    )
    buy_headers, buyer_id = _register_buyer(
        client, "s3b.flow.buy@example.com", "Ravi Procurement"
    )
    product = _create_product(
        client, sup_headers, name="Industrial Switch 24P", sku="SW-24P-01", available_quantity=100
    )
    inventory_before = client.get(
        f"/api/v1/supplier/products/{product['id']}", headers=sup_headers
    ).json()["inventory"]

    rfq = _create_open_rfq(client, buy_headers, product["id"], requested_quantity=33)
    valid_until = (date.today() + timedelta(days=10)).isoformat()

    # Exact decimal test: 1234.56 * 33 = 40740.48 (exact)
    quote_res = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_headers,
        json={
            "quoted_quantity": 33,
            "unit_price_pkr": "1234.56",
            "delivery_lead_time_days": 7,
            "valid_until": valid_until,
            "supplier_notes": "Includes standard factory warranty and pallet packaging.",
        },
    )
    assert quote_res.status_code == 201, quote_res.text
    quote = quote_res.json()

    assert quote["quotation_number"].startswith("QUO-")
    assert quote["status"] == "PENDING"
    assert quote["is_expired"] is False
    assert quote["rfq_id"] == rfq["id"]
    assert quote["rfq_number"] == rfq["rfq_number"]
    assert quote["buyer_id"] == buyer_id
    assert quote["supplier_id"] == supplier_id
    assert quote["product_id"] == product["id"]
    assert quote["product_name_snapshot"] == "Industrial Switch 24P"
    assert quote["product_sku_snapshot"] == "SW-24P-01"
    assert quote["quoted_quantity"] == 33
    assert quote["unit_price_pkr"] == "1234.56"
    assert quote["total_price_pkr"] == "40740.48"
    assert quote["currency"] == "PKR"
    assert quote["delivery_lead_time_days"] == 7
    assert quote["valid_until"] == valid_until
    assert quote["accepted_at"] is None
    assert quote["rejected_at"] is None

    # Parent RFQ transitioned OPEN -> QUOTED
    rfq_after_quote = client.get(f"/api/v1/buyer/rfqs/{rfq['id']}", headers=buy_headers).json()
    assert rfq_after_quote["status"] == "QUOTED"

    # Supplier lists own quotations & fetches detail
    sup_list = client.get("/api/v1/supplier/quotations", headers=sup_headers)
    assert sup_list.status_code == 200
    assert sup_list.json()["total"] == 1
    assert sup_list.json()["items"][0]["id"] == quote["id"]
    assert (
        client.get(
            f"/api/v1/supplier/quotations/{quote['id']}", headers=sup_headers
        ).status_code
        == 200
    )

    # Buyer lists received quotations & accepts
    buy_list = client.get(
        f"/api/v1/buyer/quotations?rfq_id={rfq['id']}", headers=buy_headers
    )
    assert buy_list.status_code == 200
    assert buy_list.json()["total"] == 1

    accept_res = client.post(
        f"/api/v1/buyer/quotations/{quote['id']}/accept",
        headers=buy_headers,
        json={"reason": "Approved by procurement committee."},
    )
    assert accept_res.status_code == 200, accept_res.text
    accepted = accept_res.json()
    assert accepted["status"] == "ACCEPTED"
    assert accepted["accepted_at"] is not None
    assert accepted["decision_reason"] == "Approved by procurement committee."
    assert accepted["total_price_pkr"] == "40740.48"

    # Parent RFQ transitioned QUOTED -> ACCEPTED with closed_at set
    rfq_after_accept = client.get(f"/api/v1/buyer/rfqs/{rfq['id']}", headers=buy_headers).json()
    assert rfq_after_accept["status"] == "ACCEPTED"
    assert rfq_after_accept["closed_at"] is not None

    # Stage 3B must NOT reserve or mutate inventory
    inventory_after = client.get(
        f"/api/v1/supplier/products/{product['id']}", headers=sup_headers
    ).json()["inventory"]
    assert inventory_after == inventory_before

    # Even if supplier later changes product name & price, accepted agreement snapshot stays immutable
    upd = client.put(
        f"/api/v1/supplier/products/{product['id']}",
        headers=sup_headers,
        json={"name": "Renamed Switch V2", "base_price_pkr": "99999.00"},
    )
    assert upd.status_code == 200
    frozen = client.get(
        f"/api/v1/buyer/quotations/{quote['id']}", headers=buy_headers
    ).json()
    assert frozen["product_name_snapshot"] == "Industrial Switch 24P"
    assert frozen["unit_price_pkr"] == "1234.56"
    assert frozen["total_price_pkr"] == "40740.48"


def test_exact_decimal_avoids_binary_float_drift(client: TestClient) -> None:
    sup_headers, _ = _register_supplier(client, "s3b.dec.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3b.dec.buy@example.com")
    product = _create_product(client, sup_headers, min_order_quantity=1)
    rfq = _create_open_rfq(client, buy_headers, product["id"], requested_quantity=3)

    # Classic IEEE-754 float trap: 0.10 * 3 == 0.30000000000000004 in float, must be exact "0.30"
    res = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_headers,
        json={
            "quoted_quantity": 3,
            "unit_price_pkr": "0.10",
            "delivery_lead_time_days": 2,
        },
    )
    assert res.status_code == 201, res.text
    assert res.json()["unit_price_pkr"] == "0.10"
    assert res.json()["total_price_pkr"] == "0.30"


def test_quotation_validation_rejects_invalid_prices_quantities_lead_times_dates_nul_and_overflow(
    client: TestClient,
    db_session: Session,
) -> None:
    sup_headers, _ = _register_supplier(client, "s3b.val.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3b.val.buy@example.com")
    product = _create_product(client, sup_headers)
    rfq = _create_open_rfq(client, buy_headers, product["id"])

    url = f"/api/v1/supplier/rfqs/{rfq['id']}/quotations"

    # Invalid quantities (bool, float, 0, negative, > 10_000_000)
    for bad_qty in (True, False, 10.5, 0, -5, 10_000_001):
        res = client.post(
            url,
            headers=sup_headers,
            json={"quoted_quantity": bad_qty, "unit_price_pkr": "100.00", "delivery_lead_time_days": 5},
        )
        assert res.status_code == 422, f"Expected 422 for qty={bad_qty!r}"

    # Invalid unit prices (0, negative, > 2 decimals, > max)
    for bad_price in ("0", "-50.00", "12.345", "1000000000.00"):
        res = client.post(
            url,
            headers=sup_headers,
            json={"quoted_quantity": 10, "unit_price_pkr": bad_price, "delivery_lead_time_days": 5},
        )
        assert res.status_code == 422, f"Expected 422 for price={bad_price!r}"

    # Total price overflow exceeding Numeric(14, 2) max (999,999,999,999.99)
    overflow_res = client.post(
        url,
        headers=sup_headers,
        json={
            "quoted_quantity": 10_000_000,
            "unit_price_pkr": "500000.00",
            "delivery_lead_time_days": 5,
        },
    )
    assert overflow_res.status_code == 422

    # Invalid delivery lead times (bool, 0, negative, > 365)
    for bad_days in (True, 0, -1, 366):
        res = client.post(
            url,
            headers=sup_headers,
            json={"quoted_quantity": 10, "unit_price_pkr": "100.00", "delivery_lead_time_days": bad_days},
        )
        assert res.status_code == 422, f"Expected 422 for days={bad_days!r}"

    # Past valid_until date
    past = (date.today() - timedelta(days=1)).isoformat()
    assert (
        client.post(
            url,
            headers=sup_headers,
            json={
                "quoted_quantity": 10,
                "unit_price_pkr": "100.00",
                "delivery_lead_time_days": 5,
                "valid_until": past,
            },
        ).status_code
        == 422
    )

    # NUL byte in supplier_notes -> 422 (never 500)
    quiet = TestClient(app, raise_server_exceptions=False)
    nul_create = quiet.post(
        url,
        headers=sup_headers,
        json={
            "quoted_quantity": 10,
            "unit_price_pkr": "100.00",
            "delivery_lead_time_days": 5,
            "supplier_notes": "Bad note\x00suffix",
        },
    )
    db_session.rollback()
    assert nul_create.status_code == 422

    # Client cannot inject total_price_pkr or unknown secret field -> 422 and masked
    tamper = client.post(
        url,
        headers=sup_headers,
        json={
            "quoted_quantity": 10,
            "unit_price_pkr": "100.00",
            "delivery_lead_time_days": 5,
            "total_price_pkr": "1.00",
            "client_secret_xyz": "secret_val",
        },
    )
    assert tamper.status_code == 422
    assert "client_secret_xyz" not in tamper.text
    assert "secret_val" not in tamper.text
    assert "unknown_field" in tamper.text

    # Create valid quotation, then verify NUL in accept/reject reason returns 422 without changing status
    valid_q = client.post(
        url,
        headers=sup_headers,
        json={"quoted_quantity": 10, "unit_price_pkr": "100.00", "delivery_lead_time_days": 5},
    )
    assert valid_q.status_code == 201
    qid = valid_q.json()["id"]

    for action in ("accept", "reject"):
        res = quiet.post(
            f"/api/v1/buyer/quotations/{qid}/{action}",
            headers=buy_headers,
            json={"reason": "Invalid decision\x00byte"},
        )
        db_session.rollback()
        assert res.status_code == 422
        still_pending = client.get(f"/api/v1/buyer/quotations/{qid}", headers=buy_headers).json()
        assert still_pending["status"] == "PENDING"

    # Extreme page overflow -> 422 across all roles
    admin_headers = _create_admin(client, db_session)
    for role_path, headers in (
        ("buyer", buy_headers),
        ("supplier", sup_headers),
        ("admin", admin_headers),
    ):
        res = quiet.get(
            f"/api/v1/{role_path}/quotations",
            headers=headers,
            params={"page": str(2**63), "page_size": 50},
        )
        db_session.rollback()
        assert res.status_code == 422


def test_quotation_rbac_and_cross_tenant_isolation(
    client: TestClient,
    db_session: Session,
) -> None:
    admin_headers = _create_admin(client, db_session)
    sup_a, _ = _register_supplier(client, "s3b.iso.supa@example.com", "Supplier A")
    sup_b, _ = _register_supplier(client, "s3b.iso.supb@example.com", "Supplier B")
    buy_a, _ = _register_buyer(client, "s3b.iso.buya@example.com", "Buyer A")
    buy_b, _ = _register_buyer(client, "s3b.iso.buyb@example.com", "Buyer B")

    prod_a = _create_product(client, sup_a)
    rfq_a = _create_open_rfq(client, buy_a, prod_a["id"])

    # Unauthenticated -> 401
    assert client.get("/api/v1/supplier/quotations").status_code == 401
    assert client.get("/api/v1/buyer/quotations").status_code == 401
    assert client.get("/api/v1/admin/quotations").status_code == 401

    # Wrong roles -> 403
    for non_sup in (buy_a, admin_headers):
        assert (
            client.post(
                f"/api/v1/supplier/rfqs/{rfq_a['id']}/quotations",
                headers=non_sup,
                json={"quoted_quantity": 25, "unit_price_pkr": "1000.00", "delivery_lead_time_days": 5},
            ).status_code
            == 403
        )
        assert client.get("/api/v1/supplier/quotations", headers=non_sup).status_code == 403

    for non_buy in (sup_a, admin_headers):
        assert client.get("/api/v1/buyer/quotations", headers=non_buy).status_code == 403

    for non_admin in (buy_a, sup_a):
        assert client.get("/api/v1/admin/quotations", headers=non_admin).status_code == 403

    # Supplier B cannot submit quotation for Supplier A's RFQ -> 403
    assert (
        client.post(
            f"/api/v1/supplier/rfqs/{rfq_a['id']}/quotations",
            headers=sup_b,
            json={"quoted_quantity": 25, "unit_price_pkr": "1000.00", "delivery_lead_time_days": 5},
        ).status_code
        == 403
    )

    # Supplier A submits valid quotation
    quote_a = client.post(
        f"/api/v1/supplier/rfqs/{rfq_a['id']}/quotations",
        headers=sup_a,
        json={"quoted_quantity": 25, "unit_price_pkr": "20000.00", "delivery_lead_time_days": 6},
    )
    assert quote_a.status_code == 201
    qid = quote_a.json()["id"]

    # Supplier B cannot view Supplier A's quotation
    assert client.get("/api/v1/supplier/quotations", headers=sup_b).json()["total"] == 0
    assert client.get(f"/api/v1/supplier/quotations/{qid}", headers=sup_b).status_code == 403

    # Buyer B cannot list, inspect, accept, or reject Buyer A's quotation
    assert client.get("/api/v1/buyer/quotations", headers=buy_b).json()["total"] == 0
    assert client.get(f"/api/v1/buyer/quotations/{qid}", headers=buy_b).status_code == 403
    assert client.post(f"/api/v1/buyer/quotations/{qid}/accept", headers=buy_b).status_code == 403
    assert client.post(f"/api/v1/buyer/quotations/{qid}/reject", headers=buy_b).status_code == 403

    # Admin can see platform overview
    admin_res = client.get("/api/v1/admin/quotations", headers=admin_headers)
    assert admin_res.status_code == 200
    assert admin_res.json()["total"] == 1
    assert admin_res.json()["items"][0]["id"] == qid


def test_quotation_transitions_duplicate_rejection_revision_expiry_and_cancel_withdrawal(
    client: TestClient,
    db_session: Session,
) -> None:
    from app.models import Quotation

    sup_headers, _ = _register_supplier(client, "s3b.tr.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3b.tr.buy@example.com")
    product = _create_product(client, sup_headers)
    rfq = _create_open_rfq(client, buy_headers, product["id"])

    # 1. Submit first quotation -> 201; duplicate submission while PENDING/QUOTED -> 409
    q1 = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_headers,
        json={"quoted_quantity": 25, "unit_price_pkr": "22000.00", "delivery_lead_time_days": 10},
    )
    assert q1.status_code == 201
    q1_id = q1.json()["id"]

    dup = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_headers,
        json={"quoted_quantity": 25, "unit_price_pkr": "21500.00", "delivery_lead_time_days": 8},
    )
    assert dup.status_code == 409

    # 2. Buyer rejects first quotation -> REJECTED, parent RFQ returns to OPEN
    rej = client.post(
        f"/api/v1/buyer/quotations/{q1_id}/reject",
        headers=buy_headers,
        json={"reason": "Unit price above budget."},
    )
    assert rej.status_code == 200
    assert rej.json()["status"] == "REJECTED"
    assert rej.json()["rejected_at"] is not None
    assert client.get(f"/api/v1/buyer/rfqs/{rfq['id']}", headers=buy_headers).json()["status"] == "OPEN"

    # Cannot accept or re-reject a REJECTED quotation -> 409
    assert client.post(f"/api/v1/buyer/quotations/{q1_id}/accept", headers=buy_headers).status_code == 409
    assert client.post(f"/api/v1/buyer/quotations/{q1_id}/reject", headers=buy_headers).status_code == 409

    # 3. Supplier submits a revised quotation -> 201, then simulate expiry (valid_until = yesterday)
    q2 = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_headers,
        json={
            "quoted_quantity": 25,
            "unit_price_pkr": "19500.00",
            "delivery_lead_time_days": 7,
            "valid_until": date.today().isoformat(),
        },
    )
    assert q2.status_code == 201
    q2_id = q2.json()["id"]

    # Backdate valid_until directly in test DB to simulate elapsed expiry date
    db_session.execute(
        update(Quotation)
        .where(Quotation.id == q2_id)
        .values(valid_until=date.today() - timedelta(days=1))
    )
    db_session.commit()

    # Serialized detail reports is_expired=True; attempting to accept expired offer -> 409 without mutating DB
    expired_detail = client.get(f"/api/v1/buyer/quotations/{q2_id}", headers=buy_headers).json()
    assert expired_detail["is_expired"] is True

    accept_expired = client.post(
        f"/api/v1/buyer/quotations/{q2_id}/accept", headers=buy_headers
    )
    assert accept_expired.status_code == 409
    assert "expired" in accept_expired.json()["detail"].lower()
    assert client.get(f"/api/v1/buyer/rfqs/{rfq['id']}", headers=buy_headers).json()["status"] == "QUOTED"

    # 4. Buyer cancelling a QUOTED RFQ withdraws active PENDING quotation atomically
    cancel_rfq = client.post(
        f"/api/v1/buyer/rfqs/{rfq['id']}/cancel",
        headers=buy_headers,
        json={"reason": "No longer required."},
    )
    assert cancel_rfq.status_code == 200
    assert cancel_rfq.json()["status"] == "CANCELLED"
    q2_after_cancel = client.get(f"/api/v1/buyer/quotations/{q2_id}", headers=buy_headers).json()
    assert q2_after_cancel["status"] == "WITHDRAWN"

    # Cannot submit quotation on CANCELLED or DECLINED RFQ -> 409
    assert (
        client.post(
            f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
            headers=sup_headers,
            json={"quoted_quantity": 25, "unit_price_pkr": "19000.00", "delivery_lead_time_days": 5},
        ).status_code
        == 409
    )

    # Missing UUID -> 404
    missing_id = str(uuid4())
    assert (
        client.post(
            f"/api/v1/supplier/rfqs/{missing_id}/quotations",
            headers=sup_headers,
            json={"quoted_quantity": 10, "unit_price_pkr": "100.00", "delivery_lead_time_days": 3},
        ).status_code
        == 404
    )
    assert client.post(f"/api/v1/buyer/quotations/{missing_id}/accept", headers=buy_headers).status_code == 404


def test_quotation_concurrent_duplicate_submit_and_concurrent_accept_reject_races(
    db_session: Session,
) -> None:
    """Simultaneous duplicate submissions ([201, 409]) and accept/reject races ([200, 409]) must serialize safely."""
    def _per_request_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _per_request_db
    try:
        with TestClient(app) as setup_client:
            sup_headers, _ = _register_supplier(setup_client, "s3b.race.sup@example.com")
            buy_headers, _ = _register_buyer(setup_client, "s3b.race.buy@example.com")
            product = _create_product(setup_client, sup_headers)
            rfq = _create_open_rfq(setup_client, buy_headers, product["id"])

        # Race 1: Two simultaneous quotation submissions on the same OPEN RFQ
        b1 = threading.Barrier(2)

        def _submit_quote(price: str) -> int:
            with TestClient(app) as c:
                b1.wait(timeout=5)
                res = c.post(
                    f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
                    headers=sup_headers,
                    json={
                        "quoted_quantity": 25,
                        "unit_price_pkr": price,
                        "delivery_lead_time_days": 5,
                    },
                )
                return res.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_submit_quote, "18000.00")
            f2 = pool.submit(_submit_quote, "18500.00")
            submit_statuses = sorted([f1.result(timeout=15), f2.result(timeout=15)])

        assert submit_statuses == [201, 409], f"Expected [201, 409], got {submit_statuses}"

        with TestClient(app) as check_client:
            listed = check_client.get(
                f"/api/v1/buyer/quotations?rfq_id={rfq['id']}", headers=buy_headers
            ).json()
            assert listed["total"] == 1
            qid = listed["items"][0]["id"]

        # Race 2: Simultaneous accept vs reject on the same PENDING quotation
        b2 = threading.Barrier(2)

        def _decision(action: str) -> int:
            with TestClient(app) as c:
                b2.wait(timeout=5)
                res = c.post(
                    f"/api/v1/buyer/quotations/{qid}/{action}",
                    headers=buy_headers,
                    json={"reason": f"Concurrent {action}"},
                )
                return res.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            fa = pool.submit(_decision, "accept")
            fr = pool.submit(_decision, "reject")
            decision_statuses = sorted([fa.result(timeout=15), fr.result(timeout=15)])

        assert decision_statuses == [200, 409], f"Expected [200, 409], got {decision_statuses}"

        with TestClient(app) as verify_client:
            final_q = verify_client.get(
                f"/api/v1/buyer/quotations/{qid}", headers=buy_headers
            ).json()
            final_rfq = verify_client.get(
                f"/api/v1/buyer/rfqs/{rfq['id']}", headers=buy_headers
            ).json()
            assert final_q["status"] in {"ACCEPTED", "REJECTED"}
            if final_q["status"] == "ACCEPTED":
                assert final_rfq["status"] == "ACCEPTED"
            else:
                assert final_rfq["status"] == "OPEN"
    finally:
        app.dependency_overrides.clear()


def test_quotation_structured_logging_and_schema_consistency(
    client: TestClient,
    db_session: Session,
    caplog,
) -> None:
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from sqlalchemy import inspect as sa_inspect
    from app.db.base import Base

    sup_headers, _ = _register_supplier(client, "s3b.log.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3b.log.buy@example.com")
    product = _create_product(client, sup_headers)
    rfq = _create_open_rfq(client, buy_headers, product["id"])

    secret_note = "PRIVATE_QUOTATION_NOTE_5544"
    secret_decision = "PRIVATE_ACCEPT_NOTE_6633"

    with caplog.at_level(logging.INFO, logger="app.quotation"):
        q_res = client.post(
            f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
            headers=sup_headers,
            json={
                "quoted_quantity": 25,
                "unit_price_pkr": "20500.00",
                "delivery_lead_time_days": 5,
                "supplier_notes": secret_note,
            },
        )
        assert q_res.status_code == 201
        qid = q_res.json()["id"]

        acc = client.post(
            f"/api/v1/buyer/quotations/{qid}/accept",
            headers=buy_headers,
            json={"reason": secret_decision},
        )
        assert acc.status_code == 200

    combined = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "quotation_submitted" in combined
    assert "quotation_accepted" in combined
    assert qid in combined
    assert secret_note not in combined
    assert secret_decision not in combined
    assert "s3b.log.buy@example.com" not in combined

    # Verify zero ORM-vs-DB schema drift on quotations & rfq_invited_suppliers tables
    conn = db_session.connection()
    inspector = sa_inspect(conn)
    assert inspector.get_unique_constraints("quotations") == []
    assert inspector.get_unique_constraints("rfq_invited_suppliers") == []
    indexes = inspector.get_indexes("quotations")
    index_names = {i["name"] for i in indexes}
    assert "ix_quotations_one_pending_per_rfq_supplier" in index_names
    assert "ix_quotations_one_accepted_per_rfq" in index_names
    assert "ix_quotations_one_active_per_rfq" not in index_names
    qnum_indexes = [i for i in indexes if i["column_names"] == ["quotation_number"]]
    assert len(qnum_indexes) == 1 and qnum_indexes[0]["unique"] is True

    ctx = MigrationContext.configure(conn, opts={"compare_type": True})
    all_diffs = compare_metadata(ctx, Base.metadata)
    stage3b_tables = {"quotations", "rfq_invited_suppliers"}
    q_diffs = [
        d for d in all_diffs
        if any(
            getattr(getattr(part, "table", None), "name", None) in stage3b_tables
            or getattr(part, "name", None) in stage3b_tables
            for part in (d if isinstance(d, tuple) else (d,))
        )
    ]
    assert q_diffs == [], f"Unexpected Alembic schema diff on Stage 3B tables: {q_diffs}"


def test_quotation_simultaneous_double_accept_and_db_partial_unique_index(
    db_session: Session,
) -> None:
    """Simultaneous double-accept yields [200, 409] and DB partial unique indexes block duplicate ACCEPTED or same-supplier PENDING rows."""
    from decimal import Decimal
    from sqlalchemy.exc import IntegrityError
    from app.models import Quotation

    def _per_request_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _per_request_db
    try:
        with TestClient(app) as setup_client:
            sup_headers, _ = _register_supplier(setup_client, "s3b.dbl.sup@example.com")
            buy_headers, _ = _register_buyer(setup_client, "s3b.dbl.buy@example.com")
            product = _create_product(setup_client, sup_headers)
            rfq = _create_open_rfq(setup_client, buy_headers, product["id"])
            quote = setup_client.post(
                f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
                headers=sup_headers,
                json={"quoted_quantity": 25, "unit_price_pkr": "15000.00", "delivery_lead_time_days": 5},
            ).json()
            qid = quote["id"]

            # Second RFQ with a PENDING quotation to verify ix_quotations_one_pending_per_rfq_supplier
            rfq2 = _create_open_rfq(setup_client, buy_headers, product["id"])
            quote2 = setup_client.post(
                f"/api/v1/supplier/rfqs/{rfq2['id']}/quotations",
                headers=sup_headers,
                json={"quoted_quantity": 10, "unit_price_pkr": "15000.00", "delivery_lead_time_days": 4},
            ).json()

        barrier = threading.Barrier(2)

        def _accept() -> int:
            with TestClient(app) as c:
                barrier.wait(timeout=5)
                res = c.post(f"/api/v1/buyer/quotations/{qid}/accept", headers=buy_headers)
                return res.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_accept)
            f2 = pool.submit(_accept)
            statuses = sorted([f1.result(timeout=15), f2.result(timeout=15)])

        assert statuses == [200, 409], f"Expected [200, 409] for double accept, got {statuses}"

        # 1) Direct DB attempt to insert a second ACCEPTED quotation on the same RFQ must hit ix_quotations_one_accepted_per_rfq
        conflicting_accepted = Quotation(
            quotation_number="QUO-CONFLICT-ACC-001",
            rfq_id=rfq["id"],
            buyer_id=quote["buyer_id"],
            supplier_id=quote["supplier_id"],
            product_id=quote["product_id"],
            product_name_snapshot="Conflict Accepted Test",
            unit_of_measure_snapshot="unit",
            quoted_quantity=25,
            unit_price_pkr=Decimal("14000.00"),
            total_price_pkr=Decimal("350000.00"),
            currency="PKR",
            delivery_lead_time_days=4,
            status="ACCEPTED",
        )
        db_session.add(conflicting_accepted)
        try:
            db_session.flush()
            raise AssertionError("Expected IntegrityError from ix_quotations_one_accepted_per_rfq")
        except IntegrityError as exc:
            assert "ix_quotations_one_accepted_per_rfq" in str(exc)
            db_session.rollback()

        # 2) Direct DB attempt to insert a second PENDING quotation for same (rfq_id, supplier_id) must hit ix_quotations_one_pending_per_rfq_supplier
        conflicting_pending = Quotation(
            quotation_number="QUO-CONFLICT-PEND-001",
            rfq_id=rfq2["id"],
            buyer_id=quote2["buyer_id"],
            supplier_id=quote2["supplier_id"],
            product_id=quote2["product_id"],
            product_name_snapshot="Conflict Pending Test",
            unit_of_measure_snapshot="unit",
            quoted_quantity=10,
            unit_price_pkr=Decimal("14000.00"),
            total_price_pkr=Decimal("140000.00"),
            currency="PKR",
            delivery_lead_time_days=4,
            status="PENDING",
        )
        db_session.add(conflicting_pending)
        try:
            db_session.flush()
            raise AssertionError("Expected IntegrityError from ix_quotations_one_pending_per_rfq_supplier")
        except IntegrityError as exc:
            assert "ix_quotations_one_pending_per_rfq_supplier" in str(exc)
            db_session.rollback()
    finally:
        app.dependency_overrides.clear()


def test_stage3b_multi_supplier_competition_isolation_and_atomic_decisions(
    client: TestClient,
) -> None:
    """Multiple eligible suppliers submit competing offers, stay isolated from each other, and follow atomic RFQ transitions."""
    sup_a_headers, sup_a_id = _register_supplier(client, "s3b.multi.a@example.com", "Alpha Industrial")
    sup_b_headers, sup_b_id = _register_supplier(client, "s3b.multi.b@example.com", "Beta Industrial")
    sup_c_headers, _ = _register_supplier(client, "s3b.multi.c@example.com", "Uninvited Corp")
    buy_headers, _ = _register_buyer(client, "s3b.multi.buy@example.com")

    product = _create_product(client, sup_a_headers)
    rfq_res = client.post(
        "/api/v1/buyer/rfqs",
        headers=buy_headers,
        json={
            "product_id": product["id"],
            "requested_quantity": 25,
            "target_unit_price_pkr": "20000.00",
            "requirements": "Compare competing supplier bids.",
            "delivery_city": "Lahore",
            "invited_supplier_ids": [sup_b_id],
        },
    )
    assert rfq_res.status_code == 201, rfq_res.text
    rfq = rfq_res.json()
    assert set(rfq["eligible_supplier_ids"]) == {sup_a_id, sup_b_id}

    # Supplier A submits first quote -> RFQ transitions OPEN -> QUOTED
    q_a_res = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_a_headers,
        json={"quoted_quantity": 25, "unit_price_pkr": "20500.00", "delivery_lead_time_days": 8},
    )
    assert q_a_res.status_code == 201, q_a_res.text
    q_a = q_a_res.json()

    # Supplier B (invited) submits competing quote while RFQ is QUOTED -> 201
    q_b_res = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_b_headers,
        json={"quoted_quantity": 25, "unit_price_pkr": "19500.00", "delivery_lead_time_days": 5},
    )
    assert q_b_res.status_code == 201, q_b_res.text
    q_b = q_b_res.json()

    # Duplicate PENDING quote by same supplier is blocked (409)
    dup_b = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_b_headers,
        json={"quoted_quantity": 25, "unit_price_pkr": "19000.00", "delivery_lead_time_days": 5},
    )
    assert dup_b.status_code == 409

    # Uninvited Supplier C is blocked from viewing and quoting (403)
    assert client.get(f"/api/v1/supplier/rfqs/{rfq['id']}", headers=sup_c_headers).status_code == 403
    assert (
        client.post(
            f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
            headers=sup_c_headers,
            json={"quoted_quantity": 25, "unit_price_pkr": "18000.00", "delivery_lead_time_days": 3},
        ).status_code
        == 403
    )

    # Supplier isolation: Supplier A cannot read Supplier B's offer and only sees itself in eligible_supplier_ids
    assert client.get(f"/api/v1/supplier/quotations/{q_b['id']}", headers=sup_a_headers).status_code == 403
    sup_a_rfq = client.get(f"/api/v1/supplier/rfqs/{rfq['id']}", headers=sup_a_headers).json()
    assert sup_a_rfq["eligible_supplier_ids"] == [sup_a_id]

    # Buyer can compare both offers scoped to the RFQ
    comp = client.get(f"/api/v1/buyer/quotations?rfq_id={rfq['id']}", headers=buy_headers)
    assert comp.status_code == 200
    assert comp.json()["total"] == 2

    # Rejecting 1 of 2 competing offers keeps RFQ QUOTED
    rej_a = client.post(
        f"/api/v1/buyer/quotations/{q_a['id']}/reject",
        headers=buy_headers,
        json={"reason": "Higher price"},
    )
    assert rej_a.status_code == 200
    assert client.get(f"/api/v1/buyer/rfqs/{rfq['id']}", headers=buy_headers).json()["status"] == "QUOTED"

    # Rejecting the last active offer reopens RFQ to OPEN
    rej_b = client.post(
        f"/api/v1/buyer/quotations/{q_b['id']}/reject",
        headers=buy_headers,
        json={"reason": "Requesting revised lead time"},
    )
    assert rej_b.status_code == 200
    assert client.get(f"/api/v1/buyer/rfqs/{rfq['id']}", headers=buy_headers).json()["status"] == "OPEN"

    # Both suppliers resubmit, then Buyer cancels the QUOTED RFQ -> both pending offers become WITHDRAWN atomically
    q_a2 = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_a_headers,
        json={"quoted_quantity": 25, "unit_price_pkr": "19800.00", "delivery_lead_time_days": 6},
    ).json()
    q_b2 = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_b_headers,
        json={"quoted_quantity": 25, "unit_price_pkr": "19200.00", "delivery_lead_time_days": 4},
    ).json()

    cancel_res = client.post(
        f"/api/v1/buyer/rfqs/{rfq['id']}/cancel",
        headers=buy_headers,
        json={"reason": "Budget deferred"},
    )
    assert cancel_res.status_code == 200
    assert cancel_res.json()["status"] == "CANCELLED"
    assert client.get(f"/api/v1/buyer/quotations/{q_a2['id']}", headers=buy_headers).json()["status"] == "WITHDRAWN"
    assert client.get(f"/api/v1/buyer/quotations/{q_b2['id']}", headers=buy_headers).json()["status"] == "WITHDRAWN"


def test_stage3b_concurrent_competing_offer_acceptance() -> None:
    """Concurrent acceptance of two competing supplier offers on one RFQ yields [200, 409] with atomic loser rejection."""

    def _per_request_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _per_request_db
    try:
        with TestClient(app) as setup_client:
            sup_a_headers, _ = _register_supplier(setup_client, "s3b.race2.a@example.com", "Race Supplier A")
            sup_b_headers, sup_b_id = _register_supplier(setup_client, "s3b.race2.b@example.com", "Race Supplier B")
            buy_headers, _ = _register_buyer(setup_client, "s3b.race2.buy@example.com")
            product = _create_product(setup_client, sup_a_headers)
            rfq = _create_open_rfq(setup_client, buy_headers, product["id"])

            # Invite Supplier B after RFQ creation via dedicated invite endpoint
            inv_res = setup_client.post(
                f"/api/v1/buyer/rfqs/{rfq['id']}/invite-suppliers",
                headers=buy_headers,
                json={"supplier_ids": [sup_b_id]},
            )
            assert inv_res.status_code == 200, inv_res.text

            q1 = setup_client.post(
                f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
                headers=sup_a_headers,
                json={"quoted_quantity": 25, "unit_price_pkr": "15000.00", "delivery_lead_time_days": 5},
            ).json()
            q2 = setup_client.post(
                f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
                headers=sup_b_headers,
                json={"quoted_quantity": 25, "unit_price_pkr": "14800.00", "delivery_lead_time_days": 6},
            ).json()

        barrier = threading.Barrier(2)

        def _accept_offer(qid: str) -> int:
            with TestClient(app) as c:
                barrier.wait(timeout=5)
                res = c.post(f"/api/v1/buyer/quotations/{qid}/accept", headers=buy_headers)
                return res.status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_accept_offer, q1["id"])
            f2 = pool.submit(_accept_offer, q2["id"])
            statuses = sorted([f1.result(timeout=15), f2.result(timeout=15)])

        assert statuses == [200, 409], f"Expected [200, 409] for competing offer race, got {statuses}"

        with TestClient(app) as verify_client:
            final_1 = verify_client.get(f"/api/v1/buyer/quotations/{q1['id']}", headers=buy_headers).json()
            final_2 = verify_client.get(f"/api/v1/buyer/quotations/{q2['id']}", headers=buy_headers).json()
            assert sorted([final_1["status"], final_2["status"]]) == ["ACCEPTED", "REJECTED"]
            final_rfq = verify_client.get(f"/api/v1/buyer/rfqs/{rfq['id']}", headers=buy_headers).json()
            assert final_rfq["status"] == "ACCEPTED"
    finally:
        app.dependency_overrides.clear()


def test_stage3b_effective_expiry_filtering_across_roles(
    client: TestClient,
    db_session: Session,
) -> None:
    """?status=EXPIRED includes lapsed PENDING offers and ?status=PENDING excludes them across buyer, supplier, and admin."""
    from datetime import date, timedelta
    from app.models import Quotation

    sup_headers, _ = _register_supplier(client, "s3b.expf.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3b.expf.buy@example.com")
    admin_headers = _create_admin(client, db_session)
    product = _create_product(client, sup_headers)

    rfq_lapsed = _create_open_rfq(client, buy_headers, product["id"])
    rfq_active = _create_open_rfq(client, buy_headers, product["id"])

    q_lapsed = client.post(
        f"/api/v1/supplier/rfqs/{rfq_lapsed['id']}/quotations",
        headers=sup_headers,
        json={
            "quoted_quantity": 25,
            "unit_price_pkr": "15000.00",
            "delivery_lead_time_days": 5,
            "valid_until": (date.today() + timedelta(days=5)).isoformat(),
        },
    ).json()
    q_active = client.post(
        f"/api/v1/supplier/rfqs/{rfq_active['id']}/quotations",
        headers=sup_headers,
        json={
            "quoted_quantity": 25,
            "unit_price_pkr": "15500.00",
            "delivery_lead_time_days": 5,
            "valid_until": (date.today() + timedelta(days=5)).isoformat(),
        },
    ).json()

    db_row = db_session.query(Quotation).filter(Quotation.id == q_lapsed["id"]).first()
    assert db_row is not None
    db_row.valid_until = date.today() - timedelta(days=1)
    db_session.commit()

    for path, hdrs in [
        ("/api/v1/buyer/quotations", buy_headers),
        ("/api/v1/supplier/quotations", sup_headers),
        ("/api/v1/admin/quotations", admin_headers),
    ]:
        exp_res = client.get(f"{path}?status=EXPIRED", headers=hdrs).json()
        pend_res = client.get(f"{path}?status=PENDING", headers=hdrs).json()
        assert exp_res["total"] == 1
        assert [item["id"] for item in exp_res["items"]] == [q_lapsed["id"]]
        assert exp_res["items"][0]["is_expired"] is True
        assert pend_res["total"] == 1
        assert [item["id"] for item in pend_res["items"]] == [q_active["id"]]

    # Lapsed offer still cannot be accepted
    acc = client.post(f"/api/v1/buyer/quotations/{q_lapsed['id']}/accept", headers=buy_headers)
    assert acc.status_code == 409


def test_stage3b_exact_json_decimal_precision_and_no_float_rounding(
    client: TestClient,
) -> None:
    """Raw JSON numbers exceeding 2 decimal places must fail with 422 without IEEE-754 rounding."""
    sup_headers, _ = _register_supplier(client, "s3b.prec.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3b.prec.buy@example.com")
    product = _create_product(client, sup_headers)

    # RFQ target_unit_price_pkr precision check
    bad_rfq = client.post(
        "/api/v1/buyer/rfqs",
        headers={**buy_headers, "Content-Type": "application/json"},
        content=(
            f'{{"product_id":"{product["id"]}","requested_quantity":25,'
            '"target_unit_price_pkr":999999999.9900000001,"requirements":"Precision check",'
            '"delivery_city":"Lahore"}'
        ),
    )
    assert bad_rfq.status_code == 422

    rfq = _create_open_rfq(client, buy_headers, product["id"])
    bad_quote = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers={**sup_headers, "Content-Type": "application/json"},
        content='{"quoted_quantity":25,"unit_price_pkr":999999999.9900000001,"delivery_lead_time_days":7}',
    )
    assert bad_quote.status_code == 422
    assert client.get(f"/api/v1/buyer/rfqs/{rfq['id']}", headers=buy_headers).json()["status"] == "OPEN"


def test_stage3b_deterministic_pagination_with_tied_timestamps(
    client: TestClient,
    db_session: Session,
) -> None:
    """Quotations with identical created_at timestamps paginate deterministically without duplicates or skips."""
    from datetime import datetime, timezone
    from decimal import Decimal
    from app.models import Quotation

    sup_headers, _ = _register_supplier(client, "s3b.tie.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3b.tie.buy@example.com")
    product = _create_product(client, sup_headers)
    rfq = _create_open_rfq(client, buy_headers, product["id"])
    seed = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_headers,
        json={"quoted_quantity": 25, "unit_price_pkr": "15000.00", "delivery_lead_time_days": 5},
    ).json()

    tied_ts = datetime(2026, 11, 22, 12, 0, 0, tzinfo=timezone.utc)
    seed_row = db_session.query(Quotation).filter(Quotation.id == seed["id"]).first()
    assert seed_row is not None
    seed_row.created_at = tied_ts

    for idx in range(11):
        db_session.add(
            Quotation(
                quotation_number=f"QUO-TIE-{idx:03d}",
                rfq_id=rfq["id"],
                buyer_id=seed["buyer_id"],
                supplier_id=seed["supplier_id"],
                product_id=seed["product_id"],
                product_name_snapshot="Tied Timestamp Product",
                unit_of_measure_snapshot="unit",
                quoted_quantity=25,
                unit_price_pkr=Decimal("15000.00"),
                total_price_pkr=Decimal("375000.00"),
                currency="PKR",
                delivery_lead_time_days=5,
                status="REJECTED",
                created_at=tied_ts,
                updated_at=tied_ts,
            )
        )
    db_session.commit()

    seen_ids: list[str] = []
    for page_num in range(1, 13):
        res = client.get(
            f"/api/v1/buyer/quotations?page={page_num}&page_size=1",
            headers=buy_headers,
        )
        assert res.status_code == 200
        data = res.json()
        assert data["total"] == 12
        assert len(data["items"]) == 1
        seen_ids.append(data["items"][0]["id"])

    assert len(set(seen_ids)) == 12
    assert seen_ids == sorted(seen_ids, reverse=True)


def test_stage3b_quotation_number_collision_retries_and_exhaustion(
    client: TestClient,
    monkeypatch,
) -> None:
    """Quotation number collision retries cleanly via savepoint and returns 503 if retries are exhausted."""
    from app.services import quotation_service

    sup_headers, _ = _register_supplier(client, "s3b.col.sup@example.com")
    buy_headers, _ = _register_buyer(client, "s3b.col.buy@example.com")
    product = _create_product(client, sup_headers)

    rfq1 = _create_open_rfq(client, buy_headers, product["id"])
    q1 = client.post(
        f"/api/v1/supplier/rfqs/{rfq1['id']}/quotations",
        headers=sup_headers,
        json={"quoted_quantity": 25, "unit_price_pkr": "15000.00", "delivery_lead_time_days": 5},
    ).json()
    existing_num = q1["quotation_number"]

    # Case 1: Collide once then recover -> 201
    rfq2 = _create_open_rfq(client, buy_headers, product["id"])
    seq = iter([existing_num, "QUO-20261122-RECOV001"])
    monkeypatch.setattr(quotation_service, "_generate_quotation_number", lambda: next(seq))
    recovered = client.post(
        f"/api/v1/supplier/rfqs/{rfq2['id']}/quotations",
        headers=sup_headers,
        json={"quoted_quantity": 25, "unit_price_pkr": "15000.00", "delivery_lead_time_days": 5},
    )
    assert recovered.status_code == 201, recovered.text
    assert recovered.json()["quotation_number"] == "QUO-20261122-RECOV001"

    # Case 2: Exhaust all retries -> 503 and RFQ remains OPEN
    rfq3 = _create_open_rfq(client, buy_headers, product["id"])
    monkeypatch.setattr(quotation_service, "_generate_quotation_number", lambda: existing_num)
    exhausted = client.post(
        f"/api/v1/supplier/rfqs/{rfq3['id']}/quotations",
        headers=sup_headers,
        json={"quoted_quantity": 25, "unit_price_pkr": "15000.00", "delivery_lead_time_days": 5},
    )
    assert exhausted.status_code == 503, exhausted.text
    assert client.get(f"/api/v1/buyer/rfqs/{rfq3['id']}", headers=buy_headers).json()["status"] == "OPEN"


def test_stage3b_expired_reconciliation_replacement_permissions_and_terminal_guards(
    client: TestClient,
    db_session: Session,
) -> None:
    """Lapsed offers reconcile under lock, allow replacement, respect supplier permission flags, and cannot be decided after RFQ cancellation."""
    from app.models import Quotation

    sup_a, sup_a_id = _register_supplier(client, "s3b.exp2.a@example.com", "Supplier Exp A")
    sup_b, sup_b_id = _register_supplier(client, "s3b.exp2.b@example.com", "Supplier Exp B")
    buy_headers, _ = _register_buyer(client, "s3b.exp2.buy@example.com")
    product = _create_product(client, sup_a)

    # Single-supplier RFQ: primary supplier has can_decline=True, has_active_quotation=False
    rfq = _create_open_rfq(client, buy_headers, product["id"])
    sup_view_before = client.get(f"/api/v1/supplier/rfqs/{rfq['id']}", headers=sup_a).json()
    assert sup_view_before["can_decline"] is True
    assert sup_view_before["has_active_quotation"] is False

    # Invite Supplier B -> multi-supplier RFQ disables global decline for both suppliers
    assert (
        client.post(
            f"/api/v1/buyer/rfqs/{rfq['id']}/invite-suppliers",
            headers=buy_headers,
            json={"supplier_ids": [sup_b_id]},
        ).status_code
        == 200
    )
    assert client.get(f"/api/v1/supplier/rfqs/{rfq['id']}", headers=sup_a).json()["can_decline"] is False
    assert client.get(f"/api/v1/supplier/rfqs/{rfq['id']}", headers=sup_b).json()["can_decline"] is False

    # Supplier A submits offer -> has_active_quotation=True
    q1 = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_a,
        json={
            "quoted_quantity": 25,
            "unit_price_pkr": "15000.00",
            "delivery_lead_time_days": 5,
            "valid_until": (date.today() + timedelta(days=3)).isoformat(),
        },
    ).json()
    assert client.get(f"/api/v1/supplier/rfqs/{rfq['id']}", headers=sup_a).json()["has_active_quotation"] is True
    assert client.get(f"/api/v1/supplier/rfqs/{rfq['id']}", headers=sup_b).json()["has_active_quotation"] is False

    # Backdate q1 so it lapses -> has_active_quotation becomes False and Supplier A can submit replacement directly
    db_session.execute(
        update(Quotation)
        .where(Quotation.id == q1["id"])
        .values(valid_until=date.today() - timedelta(days=1))
    )
    db_session.commit()
    assert client.get(f"/api/v1/supplier/rfqs/{rfq['id']}", headers=sup_a).json()["has_active_quotation"] is False

    q2 = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_a,
        json={"quoted_quantity": 25, "unit_price_pkr": "14200.00", "delivery_lead_time_days": 4},
    )
    assert q2.status_code == 201, q2.text
    q1_after = client.get(f"/api/v1/supplier/quotations/{q1['id']}", headers=sup_a).json()
    assert q1_after["status"] == "EXPIRED"
    assert q1_after["unit_price_pkr"] == "15000.00"

    # Cancel RFQ -> terminates remaining pending offer and blocks late accept/reject
    assert client.post(f"/api/v1/buyer/rfqs/{rfq['id']}/cancel", headers=buy_headers).status_code == 200
    assert client.get(f"/api/v1/buyer/quotations/{q2.json()['id']}", headers=buy_headers).json()["status"] == "WITHDRAWN"
    assert client.post(f"/api/v1/buyer/quotations/{q2.json()['id']}/accept", headers=buy_headers).status_code == 409
    assert client.post(f"/api/v1/buyer/quotations/{q2.json()['id']}/reject", headers=buy_headers).status_code == 409
    assert client.post(f"/api/v1/buyer/quotations/{q1['id']}/reject", headers=buy_headers).status_code == 409


def test_stage3b_0008_offline_upgrade_and_downgrade_sql_and_zero_archive_leak(
    db_session: Session,
) -> None:
    """Offline SQL generation succeeds for 0008 upgrade and downgrade and leaves no stray archive table at head."""
    from io import StringIO
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect as sa_inspect

    backend_dir = Path(__file__).resolve().parents[1]
    down_buf = StringIO()
    down_cfg = Config(str(backend_dir / "alembic.ini"))
    down_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    down_cfg.output_buffer = down_buf
    command.downgrade(down_cfg, "0008_stage3b_multi_supplier:0007_stage3b_quotations", sql=True)
    down_sql = down_buf.getvalue()
    assert "RAISE EXCEPTION" in down_sql
    assert "rfq_invited_suppliers_0008_archive" in down_sql
    assert "ix_quotations_one_active_per_rfq" in down_sql

    up_buf = StringIO()
    up_cfg = Config(str(backend_dir / "alembic.ini"))
    up_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    up_cfg.output_buffer = up_buf
    command.upgrade(up_cfg, "0007_stage3b_quotations:0008_stage3b_multi_supplier", sql=True)
    up_sql = up_buf.getvalue()
    assert "DROP TABLE %I.%I" in up_sql
    assert "rfq_invited_suppliers_0008_archive" in up_sql
    assert "public.rfq_invited_suppliers_0008_archive" not in up_sql
    assert "ix_quotations_one_pending_per_rfq_supplier" in up_sql
    assert "ix_quotations_one_accepted_per_rfq" in up_sql

    inspector = sa_inspect(db_session.connection())
    assert "rfq_invited_suppliers_0008_archive" not in inspector.get_table_names()




