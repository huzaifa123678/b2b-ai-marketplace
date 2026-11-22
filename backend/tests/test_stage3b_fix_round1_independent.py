"""Independent multi-supplier RFQ checks using synthetic data in the pytest database."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from threading import Barrier
from uuid import UUID

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.main import app
from app.models import Quotation, RFQInvitedSupplier, SupplierProfile, User
from tests.conftest import TEST_DB_URL, TestingSessionLocal
from tests.test_stage3a_rfq import _create_product, _register_buyer, _register_supplier
from tests.test_stage3b_quotations import _create_open_rfq


@dataclass
class CompetingRfq:
    id: str
    buyer: dict[str, str]
    primary: dict[str, str]
    primary_id: str
    invitee: dict[str, str]
    invitee_id: str

    @property
    def quote_url(self) -> str:
        return f"/api/v1/supplier/rfqs/{self.id}/quotations"


@pytest.fixture
def competing_rfq(client: TestClient) -> CompetingRfq:
    primary, primary_id = _register_supplier(client, "fix1-primary@example.com")
    invitee, invitee_id = _register_supplier(client, "fix1-invitee@example.com")
    buyer, _ = _register_buyer(client, "fix1-buyer@example.com")
    product = _create_product(client, primary)
    rfq = _create_open_rfq(client, buyer, product["id"])
    return CompetingRfq(rfq["id"], buyer, primary, primary_id, invitee, invitee_id)


def invite(client: TestClient, rfq: CompetingRfq, supplier_ids: list[str], headers: dict[str, str]):
    return client.post(
        f"/api/v1/buyer/rfqs/{rfq.id}/invite-suppliers",
        headers=headers,
        json={"supplier_ids": supplier_ids},
    )


def quote(client: TestClient, rfq: CompetingRfq, headers: dict[str, str], price: str = "100.00"):
    return client.post(
        rfq.quote_url,
        headers=headers,
        json={
            "quoted_quantity": 25,
            "unit_price_pkr": price,
            "delivery_lead_time_days": 5,
            "valid_until": (date.today() + timedelta(days=2)).isoformat(),
        },
    )


def submit_competing_offers(client: TestClient, rfq: CompetingRfq) -> tuple[str, str]:
    invitation = invite(client, rfq, [rfq.invitee_id], rfq.buyer)
    assert invitation.status_code == 200, invitation.text
    offers = [quote(client, rfq, supplier) for supplier in (rfq.primary, rfq.invitee)]
    assert [offer.status_code for offer in offers] == [201, 201], [offer.text for offer in offers]
    return offers[0].json()["id"], offers[1].json()["id"]


def lapse_offer(db_session: Session, quotation_id: str) -> None:
    db_session.execute(
        update(Quotation)
        .where(Quotation.id == UUID(quotation_id))
        .values(valid_until=date.today() - timedelta(days=1))
    )
    db_session.commit()


def test_private_rfq_invitation_requires_the_owner_and_an_active_supplier(
    client: TestClient, db_session: Session, competing_rfq: CompetingRfq
) -> None:
    rfq = competing_rfq
    other_buyer, _ = _register_buyer(client, "fix1-other-buyer@example.com")
    assert invite(client, rfq, [rfq.invitee_id], other_buyer).status_code == 403
    assert client.get(f"/api/v1/buyer/rfqs/{rfq.id}", headers=other_buyer).status_code == 403
    assert client.get(
        "/api/v1/buyer/quotations", headers=other_buyer, params={"rfq_id": rfq.id}
    ).json()["items"] == []
    assert client.get(f"/api/v1/supplier/rfqs/{rfq.id}", headers=rfq.invitee).status_code == 403
    assert quote(client, rfq, rfq.invitee).status_code == 403

    invitee_user = select(SupplierProfile.user_id).where(SupplierProfile.id == UUID(rfq.invitee_id))
    db_session.execute(update(User).where(User.id.in_(invitee_user)).values(is_active=False))
    db_session.commit()
    rejected = invite(client, rfq, [rfq.invitee_id], rfq.buyer)
    assert rejected.status_code == 404, rejected.text
    mapping = set(db_session.scalars(
        select(RFQInvitedSupplier.supplier_id).where(RFQInvitedSupplier.rfq_id == UUID(rfq.id))
    ))
    assert mapping == {UUID(rfq.primary_id)}


def test_concurrent_api_submissions_and_cancel_preserve_both_competing_offers(
    client: TestClient, competing_rfq: CompetingRfq
) -> None:
    rfq = competing_rfq
    assert invite(client, rfq, [rfq.invitee_id], rfq.buyer).status_code == 200
    assert client.get(f"/api/v1/supplier/rfqs/{rfq.id}", headers=rfq.invitee).status_code == 200
    assert client.post(
        f"/api/v1/supplier/rfqs/{rfq.id}/decline", headers=rfq.invitee
    ).status_code == 403
    original_dependency = app.dependency_overrides[get_db]
    barrier = Barrier(2, timeout=10)

    def request_session():
        with TestingSessionLocal() as session:
            yield session

    def submit(headers: dict[str, str], price: str):
        with TestClient(app) as worker:
            barrier.wait()
            return quote(worker, rfq, headers, price)

    app.dependency_overrides[get_db] = request_session
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            primary = workers.submit(submit, rfq.primary, "1234.56")
            invitee = workers.submit(submit, rfq.invitee, "1234.55")
            offers = [primary.result(timeout=20), invitee.result(timeout=20)]
        assert [offer.status_code for offer in offers] == [201, 201], [offer.text for offer in offers]
        assert [offer.json()["total_price_pkr"] for offer in offers] == ["30864.00", "30863.75"]
        assert quote(client, rfq, rfq.invitee).status_code == 409
        cancelled = client.post(f"/api/v1/buyer/rfqs/{rfq.id}/cancel", headers=rfq.buyer)
        assert cancelled.status_code == 200, cancelled.text
        result = client.get("/api/v1/buyer/quotations", headers=rfq.buyer, params={"rfq_id": rfq.id})
        assert result.status_code == 200, result.text
        assert {row["id"]: row["status"] for row in result.json()["items"]} == {
            offer.json()["id"]: "WITHDRAWN" for offer in offers
        }
    finally:
        app.dependency_overrides[get_db] = original_dependency


def test_supplier_can_replace_a_lapsed_offer_after_rfq_reopens(
    client: TestClient, db_session: Session, competing_rfq: CompetingRfq
) -> None:
    rfq = competing_rfq
    expired, other = submit_competing_offers(client, rfq)
    lapse_offer(db_session, expired)
    rejected = client.post(f"/api/v1/buyer/quotations/{other}/reject", headers=rfq.buyer)
    assert rejected.status_code == 200, rejected.text
    parent = client.get(f"/api/v1/buyer/rfqs/{rfq.id}", headers=rfq.buyer)
    assert parent.json()["status"] == "OPEN"

    revised = quote(client, rfq, rfq.primary, "90.00")
    assert revised.status_code == 201, revised.text
    history = client.get(f"/api/v1/supplier/quotations/{expired}", headers=rfq.primary)
    assert history.status_code == 200
    assert history.json()["is_expired"] is True
    assert history.json()["unit_price_pkr"] == "100.00"


def test_cancelled_rfq_cannot_receive_a_late_decision_on_its_lapsed_offer(
    client: TestClient, db_session: Session, competing_rfq: CompetingRfq
) -> None:
    rfq = competing_rfq
    expired, other = submit_competing_offers(client, rfq)
    lapse_offer(db_session, expired)
    rejected = client.post(f"/api/v1/buyer/quotations/{other}/reject", headers=rfq.buyer)
    assert rejected.status_code == 200, rejected.text
    parent = client.get(f"/api/v1/buyer/rfqs/{rfq.id}", headers=rfq.buyer)
    assert parent.json()["status"] == "OPEN"
    cancelled = client.post(f"/api/v1/buyer/rfqs/{rfq.id}/cancel", headers=rfq.buyer)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "CANCELLED"

    before = client.get(f"/api/v1/buyer/quotations/{expired}", headers=rfq.buyer).json()
    late_rejection = client.post(f"/api/v1/buyer/quotations/{expired}/reject", headers=rfq.buyer)
    assert late_rejection.status_code == 409, (
        f"Offer status after cancellation: {before['status']}. "
        f"Late rejection returned {late_rejection.status_code}."
    )


def test_api_accepts_sub_rupee_price_without_a_leading_zero(
    client: TestClient, competing_rfq: CompetingRfq
) -> None:
    response = quote(client, competing_rfq, competing_rfq.primary, ".50")
    assert response.status_code == 201, response.text
    assert response.json()["unit_price_pkr"] == "0.50"
    assert response.json()["total_price_pkr"] == "12.50"


@pytest.fixture
def migration_config(monkeypatch: pytest.MonkeyPatch) -> Config:
    backend = Path(__file__).resolve().parents[1]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    monkeypatch.setenv("DATABASE_URL", TEST_DB_URL)
    return config


def test_0008_backfills_legacy_supplier_without_changing_accepted_agreement(
    client: TestClient, db_session: Session, competing_rfq: CompetingRfq, migration_config: Config
) -> None:
    rfq = competing_rfq
    submitted = quote(client, rfq, rfq.primary, "1234.56")
    assert submitted.status_code == 201, submitted.text
    quotation_id = submitted.json()["id"]
    url = f"/api/v1/buyer/quotations/{quotation_id}"
    accepted = client.post(f"{url}/accept", headers=rfq.buyer)
    assert accepted.status_code == 200, accepted.text
    # Release the SELECT transaction held by the HTTP test fixture before running DDL.
    db_session.rollback()
    try:
        command.downgrade(migration_config, "0007_stage3b_quotations")
    finally:
        command.upgrade(migration_config, "head")

    eligible = client.get(f"/api/v1/buyer/rfqs/{rfq.id}", headers=rfq.buyer)
    assert eligible.json()["eligible_supplier_ids"] == [rfq.primary_id]
    mapping = db_session.scalar(
        select(RFQInvitedSupplier.supplier_id).where(RFQInvitedSupplier.rfq_id == UUID(rfq.id))
    )
    assert mapping == UUID(rfq.primary_id)
    after = client.get(url, headers=rfq.buyer)
    assert after.status_code == 200, after.text
    assert after.json() == accepted.json()


def test_0008_downgrade_with_competing_offers_preserves_quotation_history(
    client: TestClient, db_session: Session, competing_rfq: CompetingRfq, migration_config: Config
) -> None:
    rfq = competing_rfq
    quote_ids = {UUID(quotation_id) for quotation_id in submit_competing_offers(client, rfq)}
    db_session.rollback()
    try:
        try:
            command.downgrade(migration_config, "0007_stage3b_quotations")
        except IntegrityError as error:
            revision = db_session.scalar(text("SELECT version_num FROM alembic_version"))
            pytest.fail(
                f"Downgrade rejected valid competing data: {error.orig.diag.constraint_name}. "
                f"Database remains at {revision}."
            )
        persisted = set(db_session.scalars(select(Quotation.id).where(Quotation.id.in_(quote_ids))))
        assert persisted == quote_ids
    finally:
        db_session.rollback()
        command.upgrade(migration_config, "head")
