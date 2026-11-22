"""Verify Stage 3B migrations and expiry with synthetic records only."""

from datetime import datetime, timedelta, timezone
from io import StringIO
from uuid import UUID

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.models import Quotation
from tests.test_stage3a_rfq import _register_supplier
from tests.test_stage3b_fix_round1_independent import (
    CompetingRfq,
    competing_rfq,  # noqa: F401
    invite,
    lapse_offer,
    migration_config,  # noqa: F401
    quote,
    submit_competing_offers,
)


def test_0008_preserves_a_retained_invitee_and_unquoted_invitation_after_round_trip(
    client: TestClient,
    db_session: Session,
    competing_rfq: CompetingRfq,
    migration_config: Config,
) -> None:
    rfq = competing_rfq
    primary_id, invitee_id = submit_competing_offers(client, rfq)
    unquoted_headers, unquoted_id = _register_supplier(client, "fix2-unquoted@example.com")
    invited = invite(client, rfq, [unquoted_id], rfq.buyer)
    assert invited.status_code == 200, invited.text
    rejected = client.post(f"/api/v1/buyer/quotations/{primary_id}/reject", headers=rfq.buyer)
    assert rejected.status_code == 200, rejected.text
    supplier_rfq = f"/api/v1/supplier/rfqs/{rfq.id}"
    assert client.get(supplier_rfq, headers=rfq.invitee).status_code == 200
    assert client.get(supplier_rfq, headers=unquoted_headers).status_code == 200

    db_session.rollback()
    try:
        command.downgrade(migration_config, "0007_stage3b_quotations")
    finally:
        command.upgrade(migration_config, "head")

    retained = client.get(f"/api/v1/supplier/quotations/{invitee_id}", headers=rfq.invitee)
    assert retained.status_code == 200, retained.text
    assert retained.json()["status"] == "PENDING"
    owner_view = client.get(f"/api/v1/buyer/rfqs/{rfq.id}", headers=rfq.buyer)
    expected_eligibility = {rfq.primary_id, rfq.invitee_id, unquoted_id}
    supplier_access = [
        client.get(supplier_rfq, headers=headers).status_code
        for headers in (rfq.invitee, unquoted_headers)
    ]
    assert (set(owner_view.json()["eligible_supplier_ids"]), supplier_access) == (
        expected_eligibility, [200, 200]
    )


def test_0008_downgrade_keeps_primary_offer_and_audits_competing_withdrawal(
    client: TestClient,
    db_session: Session,
    competing_rfq: CompetingRfq,
    migration_config: Config,
) -> None:
    rfq = competing_rfq
    primary_id, invitee_id = (
        UUID(quotation_id) for quotation_id in submit_competing_offers(client, rfq)
    )
    db_session.execute(
        update(Quotation).where(Quotation.id == invitee_id)
        .values(created_at=datetime.now(timezone.utc) - timedelta(days=1))
    )
    db_session.commit()

    try:
        command.downgrade(migration_config, "0007_stage3b_quotations")
        rows = {
            row.id: (row.status, row.decision_reason, row.total_price_pkr)
            for row in db_session.scalars(
                select(Quotation).where(Quotation.id.in_([primary_id, invitee_id]))
            )
        }
        assert rows[primary_id][0] == "PENDING"
        assert rows[invitee_id][0] == "WITHDRAWN"
        assert "rollback" in rows[invitee_id][1].lower()
        assert rows[primary_id][2] == rows[invitee_id][2]
    finally:
        db_session.rollback()
        command.upgrade(migration_config, "head")

    restored = client.get(
        f"/api/v1/buyer/quotations/{invitee_id}", headers=rfq.buyer
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["status"] == "WITHDRAWN"


def test_0008_supports_offline_downgrade_sql(migration_config: Config) -> None:
    sql = StringIO()
    migration_config.output_buffer = sql
    command.downgrade(
        migration_config,
        "0008_stage3b_multi_supplier:0007_stage3b_quotations",
        sql=True,
    )
    assert "ix_quotations_one_active_per_rfq" in sql.getvalue()
    assert "COMMIT;" in sql.getvalue()


def test_rejecting_a_lapsed_quote_does_not_rewrite_its_expiry_history(
    client: TestClient, db_session: Session, competing_rfq: CompetingRfq
) -> None:
    rfq = competing_rfq
    submitted = quote(client, rfq, rfq.primary, ".50")
    assert submitted.status_code == 201, submitted.text
    quote_id = submitted.json()["id"]
    lapse_offer(db_session, quote_id)
    url = f"/api/v1/buyer/quotations/{quote_id}"
    before = client.get(url, headers=rfq.buyer)
    assert before.json()["is_expired"] is True

    decision = client.post(f"{url}/reject", headers=rfq.buyer, json={"reason": "Late test decision"})
    after = client.get(url, headers=rfq.buyer)
    assert (decision.status_code, after.json()["is_expired"], after.json()["rejected_at"]) == (
        409, True, None
    )
