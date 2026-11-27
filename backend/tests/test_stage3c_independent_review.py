"""Independent Stage 3C checks against the dedicated synthetic pytest database."""

from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier, Event

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg import Error as PostgreSQLError
import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.main import app
from app.services import order_service
from tests.conftest import TestingSessionLocal
from tests.test_stage3a_rfq import _create_product, _register_buyer, _register_supplier
from tests.test_stage3b_quotations import _create_open_rfq
from tests.test_stage3b_fix_round1_independent import migration_config  # noqa: F401
from tests.test_stage3c_orders import _create_accepted_quotation


def _setup(client: TestClient):
    supplier, _ = _register_supplier(client, "3c-independent-supplier@example.com")
    buyer, _ = _register_buyer(client, "3c-independent-buyer@example.com")
    product = _create_product(client, supplier, available_quantity=100)
    _, quote = _create_accepted_quotation(client, supplier, buyer, product["id"])
    return supplier, buyer, product["id"], quote["id"]


@pytest.mark.parametrize("edit_suffix", ["/inventory", ""])
def test_supplier_stock_update_and_order_placement_do_not_deadlock(
    client: TestClient, edit_suffix: str
) -> None:
    supplier, buyer, product_id, quote_id = _setup(client)
    product_locked = Event()
    inventory_locked = Event()
    states = []
    engine = TestingSessionLocal.kw["bind"]

    def after_query(conn, cursor, statement, parameters, context, executemany):
        if "FOR UPDATE" not in statement and "FOR NO KEY UPDATE" not in statement:
            return
        if "FROM products" in statement:
            product_locked.set()
            inventory_locked.wait(timeout=3)
        elif "FROM inventory_records" in statement:
            inventory_locked.set()

    def capture_db_error(context):
        states.append(getattr(context.original_exception, "sqlstate", None))

    def request_db():
        with TestingSessionLocal() as session:
            yield session

    def edit_stock():
        with TestClient(app, raise_server_exceptions=False) as worker:
            return worker.put(f"/api/v1/supplier/products/{product_id}{edit_suffix}", headers=supplier,
                              json={"available_quantity": 90}).status_code

    def place_order():
        with TestClient(app, raise_server_exceptions=False) as worker:
            return worker.post(f"/api/v1/buyer/quotations/{quote_id}/orders", headers=buyer).status_code

    original = app.dependency_overrides[get_db]
    app.dependency_overrides[get_db] = request_db
    event.listen(engine, "after_cursor_execute", after_query)
    event.listen(engine, "handle_error", capture_db_error)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            edit = workers.submit(edit_stock)
            assert product_locked.wait(timeout=5)
            order = workers.submit(place_order)
            result = edit.result(timeout=15), order.result(timeout=15)
    finally:
        event.remove(engine, "after_cursor_execute", after_query)
        event.remove(engine, "handle_error", capture_db_error)
        app.dependency_overrides[get_db] = original

    assert result == (200, 201), f"Inventory update/order: {result}; PostgreSQL SQLSTATEs: {states}"


def test_concurrent_same_key_replays_one_order(client: TestClient) -> None:
    _, buyer, _, quote_id = _setup(client)
    original = app.dependency_overrides[get_db]
    barrier = Barrier(2, timeout=10)

    def request_db():
        with TestingSessionLocal() as session:
            yield session

    def place_order():
        with TestClient(app) as worker:
            barrier.wait()
            return worker.post(
                f"/api/v1/buyer/quotations/{quote_id}/orders",
                headers={**buyer, "Idempotency-Key": "independent-concurrent-key"},
            )

    app.dependency_overrides[get_db] = request_db
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            a, b = workers.submit(place_order), workers.submit(place_order)
            first, second = a.result(timeout=15), b.result(timeout=15)
    finally:
        app.dependency_overrides[get_db] = original
    assert sorted([first.status_code, second.status_code]) == [200, 201]
    assert first.json()["id"] == second.json()["id"]


def test_deactivated_catalog_product_cannot_be_ordered(client: TestClient) -> None:
    supplier, buyer, product_id, quote_id = _setup(client)
    deactivated = client.delete(f"/api/v1/supplier/products/{product_id}", headers=supplier)
    assert deactivated.status_code == 200 and not deactivated.json()["is_active"]
    result = client.post(f"/api/v1/buyer/quotations/{quote_id}/orders", headers=buyer)
    inventory = client.get(f"/api/v1/supplier/products/{product_id}", headers=supplier).json()["inventory"]
    assert (result.status_code, inventory["available_quantity"], inventory["reserved_quantity"]) == (409, 100, 0)


def test_order_insert_failure_rolls_back_the_inventory_mutation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    supplier, buyer, product_id, quote_id = _setup(client)
    first = client.post(f"/api/v1/buyer/quotations/{quote_id}/orders", headers=buyer)
    assert first.status_code == 201
    _, second = _create_accepted_quotation(client, supplier, buyer, product_id)
    monkeypatch.setattr(order_service, "_generate_order_number", lambda: first.json()["order_number"])

    url = f"/api/v1/buyer/quotations/{second['id']}"
    assert client.post(f"{url}/orders", headers=buyer).status_code == 503
    assert client.get(url, headers=buyer).json()["order_id"] is None
    inventory = client.get(f"/api/v1/supplier/products/{product_id}", headers=supplier).json()["inventory"]
    assert (inventory["available_quantity"], inventory["reserved_quantity"]) == (75, 25)


def test_external_order_identifies_the_responsible_supplier_without_catalog_stock(client: TestClient) -> None:
    owner, _ = _register_supplier(client, "3c-external-owner@example.com")
    invited, invited_id = _register_supplier(client, "3c-external-invited@example.com")
    buyer, _ = _register_buyer(client, "3c-external-buyer@example.com")
    product = _create_product(client, owner, available_quantity=25)
    rfq = _create_open_rfq(client, buyer, product["id"])
    assert client.post(f"/api/v1/buyer/rfqs/{rfq['id']}/invite-suppliers", headers=buyer,
                       json={"supplier_ids": [invited_id]}).status_code == 200
    response = client.post(f"/api/v1/supplier/rfqs/{rfq['id']}/quotations", headers=invited,
                           json={"quoted_quantity": 25, "unit_price_pkr": "75.10", "delivery_lead_time_days": 4})
    assert response.status_code == 201
    quote_id = response.json()["id"]
    assert client.post(f"/api/v1/buyer/quotations/{quote_id}/accept", headers=buyer).status_code == 200
    inventory_url = f"/api/v1/supplier/products/{product['id']}/inventory"
    assert client.put(inventory_url, headers=owner, json={"available_quantity": 0}).status_code == 200
    created = client.post(f"/api/v1/buyer/quotations/{quote_id}/orders", headers=buyer)
    assert created.status_code == 201
    order = created.json()
    assert (order["supplier_id"], order["inventory_record_id"], order["reservation_status"],
            order["reserved_quantity"], order["total_price_pkr"]) == (invited_id, None, "NOT_APPLICABLE", 0, "1877.50")
    order_url = f"/api/v1/supplier/orders/{order['id']}"
    assert client.get(order_url, headers=invited).status_code == 200
    assert client.post(f"{order_url}/cancel", headers=owner).status_code == 403
    assert client.post(f"{order_url}/cancel", headers=invited).status_code == 200
    inventory = client.get(f"/api/v1/supplier/products/{product['id']}", headers=owner).json()["inventory"]
    assert (inventory["available_quantity"], inventory["reserved_quantity"]) == (0, 0)


def test_downgrade_late_ddl_failure_rolls_back_inventory_restoration(
    client: TestClient, db_session: Session, migration_config: Config
) -> None:
    supplier, buyer, product_id, quote_id = _setup(client)
    order = client.post(f"/api/v1/buyer/quotations/{quote_id}/orders", headers=buyer)
    assert order.status_code == 201
    db_session.execute(text("CREATE VIEW independent_order_dependency AS SELECT id FROM orders"))
    db_session.commit()
    try:
        try:
            command.downgrade(migration_config, "0008_stage3b_multi_supplier")
        except DBAPIError as error:
            assert error.orig.sqlstate == "2BP01"
        else:
            raise AssertionError("Expected PostgreSQL to refuse DROP with a dependent view")
        assert db_session.scalar(text("SELECT version_num FROM alembic_version")) == "0012_step3_category_uniqueness"
        assert db_session.scalar(text("SELECT to_regclass('ix_orders_quotation_id')")) is not None
        assert client.get(f"/api/v1/buyer/orders/{order.json()['id']}", headers=buyer).status_code == 200
        inventory = client.get(f"/api/v1/supplier/products/{product_id}", headers=supplier).json()["inventory"]
        assert (inventory["available_quantity"], inventory["reserved_quantity"]) == (75, 25)
    finally:
        db_session.rollback()
        db_session.execute(text("DROP VIEW IF EXISTS independent_order_dependency"))
        db_session.commit()
        command.upgrade(migration_config, "head")


def test_migration_cannot_silently_forget_order_and_idempotency_history(
    client: TestClient, db_session: Session, migration_config: Config
) -> None:
    _, buyer, _, quote_id = _setup(client)
    url = f"/api/v1/buyer/quotations/{quote_id}/orders"
    headers = {**buyer, "Idempotency-Key": "independent-migration-history"}
    created = client.post(url, headers=headers)
    assert created.status_code == 201
    assert client.post(f"/api/v1/buyer/orders/{created.json()['id']}/cancel", headers=buyer).status_code == 200
    db_session.rollback()
    try:
        try:
            command.downgrade(migration_config, "0008_stage3b_multi_supplier")
        except DBAPIError:
            assert db_session.scalar(text("SELECT version_num FROM alembic_version")) == "0012_step3_category_uniqueness"
    finally:
        db_session.rollback()
        command.upgrade(migration_config, "head")
    agreement = client.get(f"/api/v1/buyer/quotations/{quote_id}", headers=buyer).json()
    assert agreement["status"] == "ACCEPTED"
    replay = client.post(url, headers=headers)
    assert (replay.status_code, replay.json().get("id"), replay.json().get("status")) == (
        200, created.json()["id"], "CANCELLED"
    )


def test_offline_downgrade_rejects_inconsistent_reservations_atomically(
    client: TestClient, db_session: Session, migration_config: Config
) -> None:
    _, buyer, product_id, quote_id = _setup(client)
    assert client.post(f"/api/v1/buyer/quotations/{quote_id}/orders", headers=buyer).status_code == 201
    db_session.execute(text("UPDATE inventory_records SET reserved_quantity = 1 WHERE product_id = :id"),
                       {"id": product_id})
    db_session.commit()
    output = StringIO()
    migration_config.output_buffer = output
    command.downgrade(migration_config, "0012_step3_category_uniqueness:0008_stage3b_multi_supplier", sql=True)
    raw = TestingSessionLocal.kw["bind"].raw_connection()
    try:
        raw.autocommit = True
        with raw.cursor() as cursor:
            try:
                cursor.execute(output.getvalue())
            except PostgreSQLError:
                cursor.execute("ROLLBACK")
            cursor.execute("SELECT version_num FROM alembic_version")
            revision = cursor.fetchone()[0]
            cursor.execute("SELECT available_quantity, reserved_quantity FROM inventory_records WHERE product_id = %s",
                           (product_id,))
            stock = cursor.fetchone()
    finally:
        raw.close()
        command.upgrade(migration_config, "head")
    assert (revision, stock) == ("0012_step3_category_uniqueness", (75, 1))


def test_cancellation_does_not_mark_a_short_reservation_as_fully_released(
    client: TestClient, db_session: Session
) -> None:
    supplier, buyer, product_id, quote_id = _setup(client)
    created = client.post(f"/api/v1/buyer/quotations/{quote_id}/orders", headers=buyer)
    assert created.status_code == 201
    order_url = f"/api/v1/buyer/orders/{created.json()['id']}"
    db_session.execute(text("UPDATE inventory_records SET reserved_quantity = 1 WHERE product_id = :id"),
                       {"id": product_id})
    db_session.commit()

    result = client.post(f"{order_url}/cancel", headers=buyer)
    order = client.get(order_url, headers=buyer).json()
    inventory = client.get(f"/api/v1/supplier/products/{product_id}", headers=supplier).json()["inventory"]
    assert (result.status_code, order["status"], order["reservation_status"],
            inventory["available_quantity"], inventory["reserved_quantity"]) == (409, "CONFIRMED", "RESERVED", 75, 1)
