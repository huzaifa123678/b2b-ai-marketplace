"""Independent RFQ validation and marketplace integration checks."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.main import app
from app.models import RFQ
from tests.test_stage3a_rfq import _create_admin, _create_product, _register_buyer, _register_supplier


@pytest.fixture
def participants(client):
    buyer, _ = _register_buyer(client, "rfq-independent-buyer@example.com")
    supplier, _ = _register_supplier(client, "rfq-independent-supplier@example.com")
    product = _create_product(client, supplier, available_quantity=20)
    return buyer, supplier, product["id"]


def _request(product_id, quantity=10, **fields):
    return {
        "product_id": product_id,
        "requested_quantity": quantity,
        "requirements": "Synthetic quotation for bulk packaging.",
        **fields,
    }


def test_non_binding_inquiry_does_not_reserve_catalog_stock(client, participants):
    buyer, supplier, product_id = participants
    product_path = f"/api/v1/supplier/products/{product_id}"
    before = client.get(product_path, headers=supplier).json()["inventory"]
    response = client.post("/api/v1/buyer/rfqs", headers=buyer, json=_request(product_id, 21))
    assert response.status_code == 201
    assert response.json()["requested_quantity"] == 21
    assert response.json()["status"] == "OPEN"
    assert client.get(product_path, headers=supplier).json()["inventory"] == before


@pytest.mark.parametrize("field", ["requirements", "delivery_city", "delivery_address"])
def test_create_rejects_non_postgresql_text_as_validation_error(db_session, participants, field):
    buyer, _, product_id = participants
    data = _request(product_id, **{field: "Synthetic validation text\x00trailing"})
    quiet = TestClient(app, raise_server_exceptions=False)
    response = quiet.post("/api/v1/buyer/rfqs", headers=buyer, json=data)
    db_session.rollback()
    assert db_session.scalar(select(func.count()).select_from(RFQ)) == 0
    assert response.status_code == 422


@pytest.mark.parametrize(("role", "action"), [("buyer", "cancel"), ("supplier", "decline")])
def test_action_rejects_non_postgresql_reason_without_changing_state(
    client, db_session, participants, role, action
):
    buyer, supplier, product_id = participants
    created = client.post("/api/v1/buyer/rfqs", headers=buyer, json=_request(product_id))
    assert created.status_code == 201
    rfq_id = created.json()["id"]
    quiet = TestClient(app, raise_server_exceptions=False)
    response = quiet.post(
        f"/api/v1/{role}/rfqs/{rfq_id}/{action}",
        headers=buyer if role == "buyer" else supplier,
        json={"reason": "Synthetic validation reason\x00trailing"},
    )
    db_session.rollback()
    saved = client.get(f"/api/v1/buyer/rfqs/{rfq_id}", headers=buyer).json()
    assert saved["status"] == "OPEN"
    assert saved["status_reason"] is None
    assert saved["closed_at"] is None
    assert response.status_code == 422


@pytest.mark.parametrize("role", ["buyer", "supplier", "admin"])
def test_rfq_list_handles_page_beyond_database_offset_range(
    client, db_session, participants, role
):
    buyer, supplier, _ = participants
    headers = {"buyer": buyer, "supplier": supplier}
    if role == "admin":
        headers["admin"] = _create_admin(client, db_session)
    quiet = TestClient(app, raise_server_exceptions=False)
    response = quiet.get(
        f"/api/v1/{role}/rfqs",
        headers=headers[role],
        params={"page": str(2**63), "page_size": 50},
    )
    db_session.rollback()
    assert response.status_code in (200, 422)
    if response.status_code == 200:
        assert response.json()["items"] == []
