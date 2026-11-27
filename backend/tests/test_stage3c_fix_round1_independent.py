"""Stage 3C concurrency and integrity follow-up using the synthetic test database."""

from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from time import monotonic, sleep
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg import connect
import pytest
from sqlalchemy import make_url, text
from sqlalchemy.orm import Session

from tests.conftest import TEST_DB_URL
from tests.test_stage3a_rfq import _create_admin, _register_buyer, _register_supplier
from tests.test_stage3b_fix_round1_independent import migration_config  # noqa: F401
from tests.test_stage3b_quotations import _create_open_rfq
from tests.test_stage3c_independent_review import _setup
from tests.test_stage3c_orders import _create_accepted_quotation


def test_suspension_blocks_new_orders_but_allows_an_existing_replay(
    client: TestClient, db_session: Session
) -> None:
    supplier, buyer, product, quote = _setup(client)
    _, second = _create_accepted_quotation(client, supplier, buyer, product)
    admin = _create_admin(client, db_session)
    url = f"/api/v1/buyer/quotations/{quote}/orders"
    keyed_buyer = {**buyer, "Idempotency-Key": "before-moderation"}
    first = client.post(url, headers=keyed_buyer)
    assert first.status_code == 201
    assert client.patch(f"/api/v1/admin/products/{product}/status", headers=admin,
                        json={"is_suspended": True, "reason": "Synthetic moderation test"}).status_code == 200
    assert client.post(f"/api/v1/buyer/quotations/{second['id']}/orders", headers=buyer).status_code == 409
    replay = client.post(url, headers=keyed_buyer)
    assert replay.status_code == 200 and replay.json()["id"] == first.json()["id"]
    inv = client.get(f"/api/v1/supplier/products/{product}", headers=supplier).json()["inventory"]
    assert (inv["available_quantity"], inv["reserved_quantity"]) == (75, 25)


def test_order_detail_routes_distinguish_valid_missing_and_wrong_tenant(client: TestClient) -> None:
    supplier, buyer, _, quote = _setup(client)
    other_buyer, _ = _register_buyer(client, "fix1-detail-other-b@example.com")
    other_supplier, _ = _register_supplier(client, "fix1-detail-other-s@example.com")
    created = client.post(f"/api/v1/buyer/quotations/{quote}/orders", headers=buyer)
    assert created.status_code == 201
    for role, owner, other in (("buyer", buyer, other_buyer), ("supplier", supplier, other_supplier)):
        url = f"/api/v1/{role}/orders"
        assert client.get(f"{url}/{created.json()['id']}", headers=owner).json()["id"] == created.json()["id"]
        assert client.get(f"{url}/{created.json()['id']}", headers=other).status_code == 403
        assert client.get(f"{url}/{uuid4()}", headers=owner).status_code == 404
        assert client.get(f"{url}/not-a-uuid", headers=owner).status_code == 422


@pytest.mark.parametrize("inconsistency", ["missing_reference", "capacity"])
def test_cancellation_rejects_missing_inventory_and_capacity_overflow(
    client: TestClient, db_session: Session, inconsistency: str
) -> None:
    supplier, buyer, product, quote = _setup(client)
    order = client.post(f"/api/v1/buyer/quotations/{quote}/orders", headers=buyer)
    assert order.status_code == 201
    order_id = order.json()["id"]
    if inconsistency == "missing_reference":
        db_session.execute(text("UPDATE orders SET inventory_record_id=NULL WHERE id=:id"), {"id": order_id})
        expected_available = 75
    else:
        db_session.execute(text("UPDATE inventory_records SET available_quantity=99999999 WHERE product_id=:id"),
                           {"id": product})
        expected_available = 99_999_999
    db_session.commit()
    url = f"/api/v1/buyer/orders/{order_id}"
    assert client.post(url + "/cancel", headers=buyer).status_code == 409
    fetched = client.get(url, headers=buyer).json()
    assert (fetched["status"], fetched["reservation_status"]) == ("CONFIRMED", "RESERVED")
    inv = client.get(f"/api/v1/supplier/products/{product}", headers=supplier).json()["inventory"]
    assert (inv["available_quantity"], inv["reserved_quantity"]) == (expected_available, 25)


def test_cancellation_refuses_aggregate_reservation_shortfall(
    client: TestClient, db_session: Session
) -> None:
    supplier, buyer, product, first_quote = _setup(client)
    _, second = _create_accepted_quotation(client, supplier, buyer, product)
    responses = [
        client.post(f"/api/v1/buyer/quotations/{quote}/orders", headers=buyer)
        for quote in (first_quote, second["id"])
    ]
    assert [r.status_code for r in responses] == [201, 201]
    db_session.execute(text("UPDATE inventory_records SET reserved_quantity=25 WHERE product_id=:id"),
                       {"id": product})
    db_session.commit()
    urls = [f"/api/v1/buyer/orders/{r.json()['id']}" for r in responses]
    cancelled = client.post(urls[0] + "/cancel", headers=buyer)
    statuses = [client.get(url, headers=buyer).json()["status"] for url in urls]
    inv = client.get(f"/api/v1/supplier/products/{product}", headers=supplier).json()["inventory"]
    assert (cancelled.status_code, statuses, inv["available_quantity"], inv["reserved_quantity"]) == (
        409, ["CONFIRMED", "CONFIRMED"], 50, 25
    )


def test_idempotent_placement_replay_returns_the_cancelled_catalog_order(client: TestClient) -> None:
    supplier, buyer, product, quote = _setup(client)
    url = f"/api/v1/buyer/quotations/{quote}/orders"
    keyed_buyer = {**buyer, "Idempotency-Key": "catalog-placement-retry-after-cancellation"}
    placement = client.post(url, headers=keyed_buyer)
    assert placement.status_code == 201
    order_id = placement.json()["id"]
    assert client.post(f"/api/v1/supplier/orders/{order_id}/cancel", headers=supplier).status_code == 200

    replay = client.post(url, headers=keyed_buyer)
    assert replay.status_code == 200
    result = replay.json()
    assert (result["id"], result["status"], result["reservation_status"]) == (order_id, "CANCELLED", "RELEASED")
    inventory = client.get(f"/api/v1/supplier/products/{product}", headers=supplier).json()["inventory"]
    assert (inventory["available_quantity"], inventory["reserved_quantity"]) == (100, 0)


@pytest.mark.parametrize("isolation", ["READ COMMITTED", "REPEATABLE READ"])
def test_downgrade_preserves_an_external_order_committed_while_waiting_for_lock(
    client: TestClient, db_session: Session, migration_config: Config, isolation: str,
) -> None:
    _, buyer, product, _ = _setup(client)
    invitee, invitee_id = _register_supplier(client, "fix1-archive-race-invitee@example.com")
    rfq = _create_open_rfq(client, buyer, product)
    assert client.post(f"/api/v1/buyer/rfqs/{rfq['id']}/invite-suppliers", headers=buyer,
                       json={"supplier_ids": [invitee_id]}).status_code == 200
    result = client.post(f"/api/v1/supplier/rfqs/{rfq['id']}/quotations", headers=invitee,
                         json={"quoted_quantity": 25, "unit_price_pkr": "25.00", "delivery_lead_time_days": 3})
    assert result.status_code == 201
    quote = result.json()["id"]
    assert client.post(f"/api/v1/buyer/quotations/{quote}/accept", headers=buyer).status_code == 200
    db_session.rollback()
    dsn = make_url(TEST_DB_URL).set(drivername="postgresql").render_as_string(hide_password=False)
    head = "0012_step3_category_uniqueness"
    parent = "0008_stage3b_multi_supplier"
    output = StringIO()
    migration_config.output_buffer = output
    command.downgrade(migration_config, f"{head}:{parent}", sql=True)
    body = output.getvalue().split("BEGIN;", 1)[1].rsplit("COMMIT;", 1)[0]
    order_id = uuid4()
    label = f"stage3c-review-{order_id.hex[:12]}"

    def downgrade() -> None:
        with connect(dsn, application_name=label) as conn:
            conn.execute(f"SET TRANSACTION ISOLATION LEVEL {isolation}")
            conn.execute("SET LOCAL statement_timeout = '12s'")
            assert conn.execute("SELECT version_num FROM alembic_version").fetchone()[0] == head
            conn.execute(body)

    try:
        with connect(dsn, autocommit=True) as observer, connect(dsn) as writer, ThreadPoolExecutor(max_workers=1) as pool:
            writer.execute("""
                INSERT INTO orders (
                    id, order_number, quotation_id, rfq_id, buyer_id, supplier_id, product_id,
                    product_name_snapshot, unit_of_measure_snapshot, ordered_quantity, unit_price_pkr,
                    total_price_pkr, delivery_lead_time_days, reservation_status, confirmed_at, idempotency_key
                ) SELECT %s, %s, id, rfq_id, buyer_id, supplier_id, product_id,
                    product_name_snapshot, unit_of_measure_snapshot, quoted_quantity, unit_price_pkr,
                    total_price_pkr, delivery_lead_time_days, 'NOT_APPLICABLE', now(), %s
                FROM quotations WHERE id=%s
            """, (order_id, f"ORD-REVIEW-{order_id.hex[:8]}", label, quote))
            future = pool.submit(downgrade)
            try:
                deadline = monotonic() + 8
                while monotonic() < deadline:
                    if observer.execute("""
                        SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE application_name=%s
                            AND %s=ANY(pg_blocking_pids(pid)))
                    """, (label, writer.info.backend_pid)).fetchone()[0]:
                        break
                    if future.done():
                        break
                    sleep(0.05)
                else:
                    raise AssertionError("Downgrade did not reach the controlled lock")
                writer.commit()
            finally:
                writer.rollback()
            migration_error = future.exception(timeout=15)
            if migration_error is not None:
                assert isolation == "REPEATABLE READ"
                assert observer.execute("SELECT version_num FROM alembic_version").fetchone()[0] == head
    finally:
        command.upgrade(migration_config, "head")

    row = client.get(f"/api/v1/buyer/orders/{order_id}", headers=buyer)
    assert row.status_code == 200, (
        f"{isolation}: writer committed before archive, but the restored order lookup returned {row.status_code}"
    )
