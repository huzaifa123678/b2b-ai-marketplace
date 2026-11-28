"""Regression coverage for historical Step 5 upgrades and backup failures."""

import subprocess
from urllib.parse import quote

from alembic import command
import pytest
from sqlalchemy import make_url, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from tests import test_step5_integrity_and_recovery as recovery
from tests.conftest import TEST_DB_URL
from tests.test_stage3a_rfq import _create_product, _register_buyer, _register_supplier
from tests.test_stage3c_orders import _create_accepted_quotation
from tests.test_step5_independent_review import schema_at_0013


def test_0014_refuses_to_drop_a_constraint_backing_a_foreign_key(schema_at_0013):
    isolated, config = schema_at_0013
    with isolated.begin() as connection:
        connection.execute(text("DROP INDEX ix_users_email"))
        connection.execute(text("CREATE TABLE user_email_fk (email VARCHAR(255) REFERENCES users(email))"))
        connection.execute(text("CREATE UNIQUE INDEX ix_users_email ON users(email)"))

    with pytest.raises(DBAPIError, match="uq_users_email.*dependencies differ"):
        command.upgrade(config, "0014_step5_db_schema_hardening")

    with isolated.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0013_step3_category_collation"
        assert connection.scalar(text(
            "SELECT count(*) FROM pg_constraint WHERE conrelid='user_email_fk'::regclass AND contype='f'"
        )) == 1


@pytest.mark.parametrize("duplicates", [False, True], ids=["repair", "atomic-conflict"])
def test_0015_reconciles_missing_legacy_indexes_without_mutating_rows(schema_at_0013, duplicates):
    isolated, config = schema_at_0013
    command.upgrade(config, "0014_step5_db_schema_hardening")
    seed = text(
        "INSERT INTO users (id, email, password_hash, full_name, role_id, is_active) "
        "SELECT gen_random_uuid(), 'legacy-index@example.com', 'fixture', 'Fixture', id, false "
        "FROM roles WHERE name = 'BUYER'"
    )
    with isolated.begin() as connection:
        connection.execute(text("DROP INDEX ix_roles_name"))
        connection.execute(text("DROP INDEX ix_users_email"))
        connection.execute(seed)
        if duplicates:
            connection.execute(seed)

    if duplicates:
        with pytest.raises(IntegrityError, match="ix_users_email"):
            command.upgrade(config, "head")
        with isolated.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0014_step5_db_schema_hardening"
            assert connection.scalar(text("SELECT to_regclass('ix_roles_name')")) is None
            assert connection.scalar(text("SELECT count(*) FROM users WHERE email='legacy-index@example.com'")) == 2
    else:
        command.upgrade(config, "head")
        with isolated.connect() as connection:
            assert connection.scalar(text("SELECT to_regclass('ix_roles_name')")) is not None
            assert connection.scalar(text("SELECT count(*) FROM users WHERE email='legacy-index@example.com'")) == 1
            with pytest.raises(IntegrityError, match="ix_users_email"):
                connection.execute(seed)


def test_legacy_0014_repairs_missing_history_and_preserves_original_events(
    client, db_session, monkeypatch,
):
    supplier, _ = _register_supplier(client, "history-supplier@example.com", "History Supplier")
    buyer, _ = _register_buyer(client, "history-buyer@example.com", "History Buyer")
    product = _create_product(client, supplier, sku="S5-HIST", min_order_quantity=1, available_quantity=100)
    order_ids = []
    for _ in range(3):
        _, quote_result = _create_accepted_quotation(client, supplier, buyer, product["id"], quantity=5)
        result = client.post(f"/api/v1/buyer/quotations/{quote_result['id']}/orders", headers=buyer)
        assert result.status_code == 201, result.text
        order_ids.append(result.json()["id"])

    confirmed, cancelled, original = order_ids
    cancelled_result = client.post(
        f"/api/v1/buyer/orders/{cancelled}/cancel", headers=buyer, json={"reason": "Changed plans"},
    )
    assert cancelled_result.status_code == 200, cancelled_result.text

    config = recovery._make_alembic_config(monkeypatch, TEST_DB_URL)
    db_session.rollback()
    command.downgrade(config, "0014_step5_db_schema_hardening")
    # Original offline 0010 created the table without backfilling any existing orders.
    db_session.execute(text("DELETE FROM order_status_events WHERE order_id IN (:confirmed, :cancelled)"),
                       {"confirmed": confirmed, "cancelled": cancelled})
    db_session.commit()
    history = text(
        "SELECT id, from_status, to_status, actor_role, actor_user_id, note, created_at "
        "FROM order_status_events WHERE order_id = :id ORDER BY created_at, id"
    )
    order_query = text("SELECT status, confirmed_at, cancelled_at, reservation_status FROM orders WHERE id = :id")
    inventory = text("SELECT available_quantity, reserved_quantity FROM inventory_records WHERE product_id = :id")
    original_events = db_session.execute(history, {"id": original}).all()
    before = [db_session.execute(order_query, {"id": order_id}).one() for order_id in order_ids]
    stock = db_session.execute(inventory, {"id": product["id"]}).one()
    db_session.rollback()

    command.upgrade(config, "head")
    confirmed_events = db_session.execute(history, {"id": confirmed}).all()
    cancelled_events = db_session.execute(history, {"id": cancelled}).all()
    assert [event[1:5] for event in confirmed_events] == [(None, "CONFIRMED", "SYSTEM", None)]
    assert [event[1:5] for event in cancelled_events] == [
        (None, "CONFIRMED", "SYSTEM", None), ("CONFIRMED", "CANCELLED", "BUYER", None),
    ]
    assert confirmed_events[0].created_at == before[0].confirmed_at
    assert [event.created_at for event in cancelled_events] == [before[1].confirmed_at, before[1].cancelled_at]
    assert all("reconstructed" in event.note.lower() for event in confirmed_events + cancelled_events)
    assert "Changed plans" in cancelled_events[1].note
    assert db_session.execute(history, {"id": original}).all() == original_events
    assert [db_session.execute(order_query, {"id": order_id}).one() for order_id in order_ids] == before
    assert db_session.execute(inventory, {"id": product["id"]}).one() == stock
    db_session.rollback()

    command.downgrade(config, "0014_step5_db_schema_hardening")
    command.upgrade(config, "head")
    assert db_session.execute(history, {"id": confirmed}).all() == confirmed_events
    assert db_session.execute(history, {"id": cancelled}).all() == cancelled_events


def test_backup_failure_keeps_synthetic_password_out_of_command_and_diagnostics(monkeypatch):
    password = "synthetic!step5@failure"
    encoded = quote(password, safe="")
    actual_url = make_url(TEST_DB_URL)
    synthetic_url = actual_url.set(password=password).render_as_string(hide_password=False)
    monkeypatch.setattr(recovery, "TEST_DB_URL", synthetic_url)
    original_engine = recovery.create_engine
    original_config = recovery._make_alembic_config

    def actual_database_url(url):
        return actual_url.set(query=make_url(url).query)

    monkeypatch.setattr(recovery, "create_engine", lambda url, **kw: original_engine(
        actual_database_url(url), **kw,
    ))
    monkeypatch.setattr(recovery, "_make_alembic_config", lambda patch, url: original_config(
        patch, actual_database_url(url).render_as_string(hide_password=False),
    ))
    original_run = subprocess.run
    calls = []

    def fail_backup(args, **kwargs):
        if "--format=custom" not in args:
            return original_run(args, **kwargs)
        calls.append(args)
        raise subprocess.CalledProcessError(
            1, args, stderr=f"pg_dump: synthetic backup failure ({password}, {encoded})",
        )

    monkeypatch.setattr(recovery.subprocess, "run", fail_backup)
    with pytest.raises(Exception) as failure:
        recovery.test_postgresql_pg_dump_and_pg_restore_preserves_schema_counts_revision_and_invariants(monkeypatch)

    assert len(calls) == 1
    assert all(password not in arg and encoded not in arg for arg in calls[0])
    assert "synthetic backup failure" in str(failure.value)
    assert password not in str(failure.value) and encoded not in str(failure.value)
