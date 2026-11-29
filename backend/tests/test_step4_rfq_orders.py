"""Step 4 lifecycle invariants exercised through the normal HTTP entry points."""

from uuid import UUID

from sqlalchemy import select

from app.models import BuyerProfile, Order, Quotation, RFQ, SupplierProfile, User
from app.services import order_service, quotation_service, rfq_service
from tests.conftest import TestingSessionLocal
from tests.test_stage3c_independent_review import _setup
from tests.test_stage3a_rfq import _create_product, _register_buyer, _register_supplier
from tests.test_stage3b_quotations import _create_open_rfq


def test_order_cancellation_rechecks_the_locked_state(client, db_session):
    supplier, buyer, _, quote_id = _setup(client)
    created = client.post(f"/api/v1/buyer/quotations/{quote_id}/orders", headers=buyer)
    assert created.status_code == 201
    order_id = created.json()["id"]
    cached = db_session.get(Order, UUID(order_id))
    assert cached.status == "CONFIRMED"
    with TestingSessionLocal() as writer:
        user_id = writer.scalar(select(SupplierProfile.user_id).where(SupplierProfile.id == cached.supplier_id))
        order_service.start_supplier_order_processing(writer, writer.get(User, user_id), cached.id)
    response = client.post(f"/api/v1/buyer/orders/{order_id}/cancel", headers=buyer)
    assert response.status_code == 409, response.text
    db_session.expire_all()
    assert cached.status == "PROCESSING"


def test_rfq_cancellation_rechecks_the_locked_state(client, db_session):
    supplier, _ = _register_supplier(client, "step4-supplier@example.com")
    buyer, _ = _register_buyer(client, "step4-buyer@example.com")
    product = _create_product(client, supplier)
    rfq = _create_open_rfq(client, buyer, product["id"])
    cached = db_session.get(RFQ, UUID(rfq["id"]))
    assert cached.status == "OPEN"
    with TestingSessionLocal() as writer:
        user_id = writer.scalar(select(SupplierProfile.user_id).where(SupplierProfile.id == cached.supplier_id))
        rfq_service.decline_supplier_rfq(writer, writer.get(User, user_id), cached.id)
    response = client.post(f"/api/v1/buyer/rfqs/{cached.id}/cancel", headers=buyer)
    assert response.status_code == 409, response.text
    db_session.expire_all()
    assert cached.status == "DECLINED"


def test_quotation_acceptance_rechecks_the_locked_state(client, db_session):
    supplier, _ = _register_supplier(client, "step4-quote-supplier@example.com")
    buyer, _ = _register_buyer(client, "step4-quote-buyer@example.com")
    product = _create_product(client, supplier)
    rfq = _create_open_rfq(client, buyer, product["id"])
    result = client.post(f"/api/v1/supplier/rfqs/{rfq['id']}/quotations", headers=supplier,
                         json={"quoted_quantity": 25, "unit_price_pkr": "1234.56",
                               "delivery_lead_time_days": 7})
    assert result.status_code == 201
    cached = db_session.get(Quotation, UUID(result.json()["id"]))
    assert cached.status == "PENDING"
    with TestingSessionLocal() as writer:
        user_id = writer.scalar(select(BuyerProfile.user_id).where(BuyerProfile.id == cached.buyer_id))
        quotation_service.reject_buyer_quotation(writer, writer.get(User, user_id), cached.id)
    response = client.post(f"/api/v1/buyer/quotations/{cached.id}/accept", headers=buyer)
    assert response.status_code == 409, response.text
    db_session.expire_all()
    assert cached.status == "REJECTED"
