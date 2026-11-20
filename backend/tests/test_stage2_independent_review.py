"""Independent checks of the Stage 2 pricing, authorization, and logging fixes."""

from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from io import StringIO
import json
import logging
from threading import Event

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event
from uvicorn.logging import DefaultFormatter

from app.core.logging_config import SensitiveDataFilter
from app.db.session import get_db
from app.main import app
from app.schemas.marketplace import ProductDetailResponse
from tests.conftest import TestingSessionLocal
from tests.test_stage2_codex_fixes import _create_admin, _register_buyer
from tests.test_stage2_final_codex_fixes import _create_product, _register_supplier


def test_combined_and_standalone_price_writes_serialize(client, monkeypatch):
    seller = _register_supplier(client, "independent.race@example.com", "Concurrency Review")
    buyer = _register_buyer(client, "independent.quote@example.com")
    product = _create_product(client, seller, name="Original Review Listing")
    product_id = product["id"]
    supplier_path = f"/api/v1/supplier/products/{product_id}"
    first_reached_delete = Event()
    second_attempted_lock = Event()
    request_session = ContextVar("review_request_session")

    def request_db():
        yield request_session.get()

    def send_update(first):
        with TestingSessionLocal() as db:
            def observe_sql(conn, cursor, statement, params, context, executemany):
                sql = statement.upper().lstrip()
                if first and sql.startswith("DELETE FROM PRODUCT_PRICING_TIERS"):
                    first_reached_delete.set()
                    assert second_attempted_lock.wait(10), "Second request did not reach the lock"
                elif not first and "FOR UPDATE" in sql and "FROM PRODUCTS" in sql:
                    second_attempted_lock.set()

            event.listen(db.connection(), "before_cursor_execute", observe_sql)
            token = request_session.set(db)
            try:
                with TestClient(app) as worker:
                    if first:
                        return worker.put(
                            supplier_path,
                            headers=seller,
                            json={
                                "name": "Updated Review Listing",
                                "available_quantity": 42,
                                "base_price_pkr": "34.50",
                                "pricing_tiers": [{"min_quantity": 8, "unit_price_pkr": "23.10"}],
                            },
                        )
                    return worker.put(
                        f"{supplier_path}/pricing-tiers",
                        headers=seller,
                        json={"tiers": [{"min_quantity": 12, "unit_price_pkr": "17.30"}]},
                    )
            finally:
                request_session.reset(token)

    # Each request gets a separate session. Observe the competing lock attempt
    # while the combined request still owns the row lock.
    monkeypatch.setitem(app.dependency_overrides, get_db, request_db)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first_request = pool.submit(send_update, True)
        assert first_reached_delete.wait(10)
        second_request = pool.submit(send_update, False)
        assert first_request.result(timeout=15).status_code == 200
        assert second_request.result(timeout=15).status_code == 200

    def fresh_db():
        with TestingSessionLocal() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, fresh_db)
    result = client.get(supplier_path, headers=seller).json()
    assert result["name"] == "Updated Review Listing"
    assert result["inventory"]["available_quantity"] == 42
    assert [
        (tier["min_quantity"], tier["max_quantity"], tier["unit_price_pkr"])
        for tier in result["pricing_tiers"]
    ] == [(12, None, "17.30")]
    quote = client.post(
        f"/api/v1/marketplace/products/{product_id}/calculate-price",
        headers=buyer,
        json={"quantity": 12},
    )
    assert quote.status_code == 200
    assert quote.json()["total_amount_pkr"] == "207.60"


@pytest.mark.parametrize("conflict,expected_status", [("shared_boundary", 422), ("sku", 409)])
def test_failed_combined_edit_preserves_complete_listing(client, conflict, expected_status):
    seller = _register_supplier(client, "independent.rollback@example.com", "Rollback Review")
    _create_product(client, seller, name="Existing SKU", sku="REVIEW-TAKEN")
    before = _create_product(client, seller, name="Review Listing", sku="REVIEW-KEEP")
    route = f"/api/v1/supplier/products/{before['id']}"
    tiers = [
        {"min_quantity": 1, "max_quantity": 20, "unit_price_pkr": "44.10"},
        {"min_quantity": 20 if conflict == "shared_boundary" else 21, "unit_price_pkr": "21.70"},
    ]
    result = client.put(
        route,
        headers=seller,
        json={
            "name": "Must Not Persist",
            "sku": "REVIEW-TAKEN" if conflict == "sku" else "REVIEW-UPDATE",
            "base_price_pkr": "55.30",
            "available_quantity": 70,
            "low_stock_threshold": 20,
            "pricing_tiers": tiers,
        },
    )
    assert result.status_code == expected_status
    after = client.get(route, headers=seller)
    assert after.status_code == 200
    assert ProductDetailResponse.model_validate(after.json()) == ProductDetailResponse.model_validate(before)


def test_foreign_supplier_and_suspended_owner_cannot_change_listing_visibility(client, db_session):
    owner = _register_supplier(client, "independent.owner@example.com", "Review Owner")
    other = _register_supplier(client, "independent.other@example.com", "Other Supplier")
    buyer = _register_buyer(client, "independent.visibility@example.com")
    admin = _create_admin(client, db_session)
    before = _create_product(client, owner, name="Moderation Review")
    product_id = before["id"]
    supplier_path = f"/api/v1/supplier/products/{product_id}"
    admin_path = f"/api/v1/admin/products/{product_id}/status"
    buyer_path = f"/api/v1/marketplace/products/{product_id}"
    tiers = [{"min_quantity": 1, "unit_price_pkr": "13.50"}]

    assert client.put(supplier_path, headers=other, json={"pricing_tiers": tiers}).status_code == 403
    assert client.put(
        f"{supplier_path}/pricing-tiers", headers=other, json={"tiers": tiers}
    ).status_code == 403
    after = client.get(supplier_path, headers=owner)
    assert after.status_code == 200
    assert ProductDetailResponse.model_validate(after.json()) == ProductDetailResponse.model_validate(before)
    assert client.patch(admin_path, headers=admin, json={"is_suspended": True}).status_code == 200
    assert client.delete(supplier_path, headers=owner).status_code == 200
    assert client.put(
        supplier_path, headers=owner, json={"is_active": True, "pricing_tiers": tiers}
    ).status_code == 403
    assert client.post(
        f"{buyer_path}/calculate-price", headers=buyer, json={"quantity": 10}
    ).status_code == 404
    assert client.patch(admin_path, headers=admin, json={"is_suspended": False}).status_code == 200
    assert client.get(buyer_path, headers=buyer).status_code == 404
    assert client.get(supplier_path, headers=owner).json()["pricing_tiers"] == before["pricing_tiers"]


@pytest.mark.parametrize("formatter_arguments", ["rendered_json", "template"])
def test_uvicorn_formatter_redacts_special_characters_and_preserves_status(formatter_arguments):
    class ReviewHandler(logging.StreamHandler):
        def handleError(self, record):
            raise RuntimeError("Uvicorn was unable to format the redacted record") from None

    stream = StringIO()
    handler = ReviewHandler(stream)
    handler.setFormatter(DefaultFormatter(use_colors=True))
    handler.addFilter(SensitiveDataFilter())
    encoded = json.dumps('ReviewStart"ReviewTail\\line\nnext\t✓%s')
    if formatter_arguments == "rendered_json":
        message, args = "Auth %s status=%d", (f'{{"password": {encoded}}}', 401)
    else:
        message, args = 'Auth {"password": %s} status=%d', (encoded, 401)
    record = logging.LogRecord("uvicorn.error", logging.WARNING, __file__, 1, message, args, None)
    record.color_message = message

    handler.handle(record)

    logged = stream.getvalue()
    assert "status=401" in logged
    assert "[REDACTED]" in logged
    assert "ReviewStart" not in logged and "ReviewTail" not in logged
