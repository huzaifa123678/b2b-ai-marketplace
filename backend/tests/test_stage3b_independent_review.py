"""Independent regressions exercised only against the migrated pytest database."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from uuid import UUID

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Quotation
from app.services import quotation_service
from tests.conftest import TestingSessionLocal
from tests.test_stage3a_rfq import _create_admin, _create_product, _register_buyer, _register_supplier
from tests.test_stage3b_quotations import _create_open_rfq


QUOTE_PAYLOAD = {
    "quoted_quantity": 25,
    "unit_price_pkr": "250.00",
    "delivery_lead_time_days": 7,
}


@pytest.fixture
def quotation_request(client: TestClient) -> tuple[dict, dict, dict, dict]:
    supplier, _ = _register_supplier(client, "quotation-audit-supplier@example.com")
    buyer, _ = _register_buyer(client, "quotation-audit-buyer@example.com")
    product = _create_product(client, supplier)
    rfq = _create_open_rfq(client, buyer, product["id"])
    return supplier, buyer, product, rfq


def test_distinct_suppliers_can_store_concurrent_pending_offers_for_comparison(
    client: TestClient,
    quotation_request: tuple[dict, dict, dict, dict],
) -> None:
    _, buyer, _, rfq = quotation_request
    _, second_supplier = _register_supplier(client, "quotation-audit-competitor@example.com")
    suppliers = [rfq["supplier_id"], second_supplier]
    barrier = Barrier(2, timeout=10)

    def store_offer(supplier_id: str, number: str, price: Decimal) -> tuple[str, str | None]:
        # Isolate PostgreSQL's constraint because the current RFQ API only assigns one supplier.
        with TestingSessionLocal() as session:
            session.add(
                Quotation(
                    quotation_number=number,
                    rfq_id=UUID(rfq["id"]),
                    buyer_id=UUID(rfq["buyer_id"]),
                    supplier_id=UUID(supplier_id),
                    product_id=UUID(rfq["product_id"]),
                    product_name_snapshot=rfq["product_name_snapshot"],
                    unit_of_measure_snapshot=rfq["unit_of_measure_snapshot"],
                    quoted_quantity=25,
                    unit_price_pkr=price,
                    total_price_pkr=price * 25,
                    delivery_lead_time_days=7,
                    status="PENDING",
                )
            )
            barrier.wait()
            try:
                session.commit()
            except IntegrityError as error:
                session.rollback()
                return "rejected", error.orig.diag.constraint_name
            return "stored", None

    with ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(store_offer, suppliers[0], "QUO-AUDIT-COMPARE-1", Decimal("250.00"))
        second = executor.submit(store_offer, suppliers[1], "QUO-AUDIT-COMPARE-2", Decimal("235.00"))
        results = [first.result(timeout=15), second.result(timeout=15)]

    listed = client.get(
        "/api/v1/buyer/quotations", headers=buyer,
        params={"rfq_id": rfq["id"], "status": "PENDING"},
    )
    assert listed.status_code == 200, listed.text
    offers = listed.json()
    assert results == [("stored", None), ("stored", None)], (
        f"Concurrent inserts: {results}. Buyer sees {offers['total']} pending offer(s)."
    )
    assert {offer["supplier_id"] for offer in offers["items"]} == set(suppliers)
    assert {offer["total_price_pkr"] for offer in offers["items"]} == {"6250.00", "5875.00"}


@pytest.mark.parametrize("role", ["buyer", "supplier", "admin"])
def test_expired_filter_includes_lapsed_pending_offers_and_pending_excludes_them(
    client: TestClient,
    db_session: Session,
    quotation_request: tuple[dict, dict, dict, dict],
    role: str,
) -> None:
    supplier, buyer, product, rfq = quotation_request
    headers = {"supplier": supplier, "buyer": buyer}
    if role == "admin":
        headers["admin"] = _create_admin(client, db_session)

    def submit(rfq_id: str) -> str:
        response = client.post(
            f"/api/v1/supplier/rfqs/{rfq_id}/quotations", headers=supplier, json=QUOTE_PAYLOAD
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    expired_id = submit(rfq["id"])
    active_id = submit(_create_open_rfq(client, buyer, product["id"])["id"])
    db_session.execute(
        update(Quotation).where(Quotation.id == UUID(expired_id))
        .values(valid_until=date.today() - timedelta(days=1))
    )
    db_session.commit()
    endpoint = f"/api/v1/{role}/quotations"

    unfiltered = client.get(endpoint, headers=headers[role])
    assert unfiltered.status_code == 200, unfiltered.text
    assert {row["id"]: row["is_expired"] for row in unfiltered.json()["items"]} == {
        expired_id: True,
        active_id: False,
    }
    expired = client.get(endpoint, headers=headers[role], params={"status": "EXPIRED", "page_size": 1})
    pending = client.get(endpoint, headers=headers[role], params={"status": "PENDING", "page_size": 1})
    assert expired.status_code == pending.status_code == 200
    assert (expired.json()["total"], pending.json()["total"]) == (1, 1)
    assert expired.json()["items"][0]["id"] == expired_id
    assert pending.json()["items"][0]["id"] == active_id


def test_quotation_number_collision_retries_for_a_different_rfq(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    quotation_request: tuple[dict, dict, dict, dict],
) -> None:
    supplier, buyer, product, rfq = quotation_request
    first_number = "QUO-AUDIT-COLLISION"
    second_number = "QUO-AUDIT-RETRY"
    numbers = iter([first_number, first_number, second_number])
    monkeypatch.setattr(quotation_service, "_generate_quotation_number", lambda: next(numbers))
    first = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations", headers=supplier, json=QUOTE_PAYLOAD
    )
    assert first.status_code == 201, first.text

    another = _create_open_rfq(client, buyer, product["id"])
    second = client.post(
        f"/api/v1/supplier/rfqs/{another['id']}/quotations", headers=supplier, json=QUOTE_PAYLOAD
    )
    persisted = client.get(f"/api/v1/buyer/rfqs/{another['id']}", headers=buyer)
    assert second.status_code == 201, f"{second.status_code}: {second.text}; RFQ={persisted.json()['status']}"
    assert second.json()["quotation_number"] == second_number
    assert persisted.json()["status"] == "QUOTED"


def test_price_validation_checks_original_json_precision(
    client: TestClient,
    quotation_request: tuple[dict, dict, dict, dict],
) -> None:
    supplier, buyer, _, rfq = quotation_request
    response = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers={**supplier, "Content-Type": "application/json"},
        content='{"quoted_quantity":25,"unit_price_pkr":999999999.9900000001,"delivery_lead_time_days":7}',
    )
    assert response.status_code == 422, (
        f"Over-precision JSON price returned {response.status_code} "
        f"and price {response.json().get('unit_price_pkr')}"
    )
    persisted = client.get(f"/api/v1/buyer/rfqs/{rfq['id']}", headers=buyer)
    assert persisted.json()["status"] == "OPEN"


def test_buyer_pagination_returns_each_quotation_once_when_timestamps_tie(
    client: TestClient,
    db_session: Session,
    quotation_request: tuple[dict, dict, dict, dict],
) -> None:
    _, buyer, _, rfq = quotation_request
    same_timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    numbers = {f"QUO-AUDIT-PAGE-{index}" for index in range(12)}
    db_session.add_all(
        Quotation(
            quotation_number=number,
            rfq_id=UUID(rfq["id"]),
            buyer_id=UUID(rfq["buyer_id"]),
            supplier_id=UUID(rfq["supplier_id"]),
            product_id=UUID(rfq["product_id"]),
            product_name_snapshot=rfq["product_name_snapshot"],
            unit_of_measure_snapshot=rfq["unit_of_measure_snapshot"],
            quoted_quantity=25,
            unit_price_pkr=Decimal("250.00"),
            total_price_pkr=Decimal("6250.00"),
            delivery_lead_time_days=7,
            status="REJECTED",
            rejected_at=same_timestamp,
            created_at=same_timestamp,
        )
        for number in sorted(numbers)
    )
    db_session.commit()

    seen = []
    for page in range(1, len(numbers) + 1):
        response = client.get(
            "/api/v1/buyer/quotations", headers=buyer,
            params={"rfq_id": rfq["id"], "page_size": 1, "page": page},
        )
        assert response.status_code == 200, response.text
        assert response.json()["total"] == len(numbers)
        seen.append(response.json()["items"][0]["quotation_number"])
    assert set(seen) == numbers, f"Quotation numbers in page order: {seen}"
