"""Independent checks for Stage 3C migration restoration invariants."""

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg import connect
from sqlalchemy import make_url, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from tests.conftest import TEST_DB_URL
from tests.test_stage3a_rfq import _create_product
from tests.test_stage3b_fix_round1_independent import migration_config  # noqa: F401
from tests.test_stage3c_independent_review import _setup


def test_archive_restoration_rejects_reserved_stock_without_active_orders(
    client: TestClient, db_session: Session, migration_config: Config
) -> None:
    supplier, buyer, product, quote = _setup(client)
    unrelated = _create_product(client, supplier, available_quantity=80)["id"]
    created = client.post(f"/api/v1/buyer/quotations/{quote}/orders", headers=buyer)
    assert created.status_code == 201
    order_id = created.json()["id"]
    db_session.rollback()

    inventory = text(
        "SELECT available_quantity, reserved_quantity FROM inventory_records WHERE product_id = :product"
    )
    adjust = text("UPDATE inventory_records SET reserved_quantity = :quantity WHERE product_id = :product")
    revision = text("SELECT version_num FROM alembic_version")
    command.downgrade(migration_config, "0008_stage3b_multi_supplier")
    try:
        db_session.execute(adjust, {"quantity": 10, "product": unrelated})
        db_session.commit()
        try:
            command.upgrade(migration_config, "head")
        except DBAPIError as error:
            assert "reserved" in str(error.orig).lower()

        assert db_session.scalar(revision) == "0008_stage3b_multi_supplier"
        assert db_session.scalar(text("SELECT to_regclass('orders')")) is None
        assert db_session.scalar(text("SELECT id::text FROM orders_0009_archive")) == order_id
        assert db_session.execute(inventory, {"product": product}).one() == (100, 0)
        assert db_session.execute(inventory, {"product": unrelated}).one() == (80, 10)
    finally:
        db_session.rollback()
        db_session.execute(adjust, {"quantity": 0, "product": unrelated})
        db_session.commit()
        command.upgrade(migration_config, "head")


def test_archive_restoration_refuses_unsafe_isolation_before_table_ddl(
    client: TestClient, db_session: Session, migration_config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, buyer, _, quote = _setup(client)
    created = client.post(f"/api/v1/buyer/quotations/{quote}/orders", headers=buyer)
    assert created.status_code == 201
    db_session.rollback()

    url = make_url(TEST_DB_URL)
    dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
    existing_options = url.query.get("options", "")
    unsafe = url.update_query_dict({
        "options": rf"{existing_options} -cdefault_transaction_isolation=repeatable\ read -clock_timeout=1000"
    })
    command.downgrade(migration_config, "0008_stage3b_multi_supplier")
    try:
        with connect(dsn) as holder, monkeypatch.context() as isolation:
            # CREATE TABLE orders requires a conflicting lock for its quotation foreign key.
            holder.execute("LOCK TABLE quotations IN ACCESS EXCLUSIVE MODE")
            isolation.setenv("DATABASE_URL", unsafe.render_as_string(hide_password=False))
            with pytest.raises(DBAPIError) as failure:
                command.upgrade(migration_config, "head")

        assert db_session.scalar(text("SELECT version_num FROM alembic_version")) == "0008_stage3b_multi_supplier"
        assert db_session.scalar(text("SELECT to_regclass('orders')")) is None
        assert db_session.scalar(text("SELECT id::text FROM orders_0009_archive")) == created.json()["id"]
        assert "requires READ COMMITTED" in str(failure.value.orig)
    finally:
        db_session.rollback()
        command.upgrade(migration_config, "head")
