"""Verify the fresh migration 0009 inventory check under concurrent writes."""

from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from time import monotonic, sleep
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg import Error, connect
from sqlalchemy import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from tests.conftest import TEST_DB_URL
from tests.test_stage3a_rfq import _create_product, _register_supplier
from tests.test_stage3b_fix_round1_independent import migration_config  # noqa: F401


@pytest.mark.parametrize("mode", ["online", "offline"])
@pytest.mark.parametrize("isolation", [r"read\ committed", r"repeatable\ read", "serializable"])
def test_fresh_upgrade_cannot_commit_with_a_concurrent_orphaned_reservation(
    client: TestClient, db_session: Session, migration_config: Config,
    monkeypatch: pytest.MonkeyPatch, mode: str, isolation: str,
) -> None:
    supplier, _ = _register_supplier(client, "fresh-migration-review@example.com")
    product = _create_product(client, supplier, available_quantity=100)["id"]
    db_session.rollback()
    parent = "0008_stage3b_multi_supplier"
    head = "0009_stage3c_orders"
    output = StringIO()
    migration_config.output_buffer = output
    command.upgrade(migration_config, f"{parent}:{head}", sql=True)
    command.downgrade(migration_config, parent)

    url = make_url(TEST_DB_URL)
    dsn = url.set(drivername="postgresql").render_as_string(hide_password=False)
    label = f"stage3c-fresh-review-{uuid4().hex[:12]}"
    options = f"{url.query.get('options', '')} -cdefault_transaction_isolation={isolation} -cstatement_timeout=12000"
    migration_url = url.update_query_dict({"options": options, "application_name": label})

    def upgrade() -> None:
        if mode == "offline":
            with connect(dsn, options=options, application_name=label, autocommit=True) as conn:
                conn.execute(output.getvalue())
        else:
            command.upgrade(migration_config, head)

    try:
        with connect(dsn, autocommit=True) as observer, connect(dsn) as writer, ThreadPoolExecutor(1) as pool:
            assert observer.execute("SELECT to_regclass('orders_0009_archive')").fetchone() == (None,)
            writer.execute("UPDATE inventory_records SET reserved_quantity=10 WHERE product_id=%s", (product,))
            with monkeypatch.context() as settings:
                settings.setenv("DATABASE_URL", migration_url.render_as_string(hide_password=False))
                pending = pool.submit(upgrade)
                try:
                    deadline = monotonic() + 8
                    while monotonic() < deadline and not pending.done():
                        if observer.execute(
                            "SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE application_name=%s "
                            "AND %s=ANY(pg_blocking_pids(pid)))", (label, writer.info.backend_pid),
                        ).fetchone()[0]:
                            break
                        sleep(0.05)
                    else:
                        assert pending.done(), "Upgrade did not reach the controlled lock or reject early"
                    writer.commit()
                finally:
                    writer.rollback()
                rejection = pending.exception(timeout=15)

            assert observer.execute("SELECT version_num FROM alembic_version").fetchone() == (parent,)
            assert observer.execute("SELECT to_regclass('orders')").fetchone() == (None,)
            assert observer.execute(
                "SELECT available_quantity, reserved_quantity FROM inventory_records WHERE product_id=%s", (product,)
            ).fetchone() == (100, 10)
            assert isinstance(rejection, (DBAPIError, Error))
            message = str(rejection).lower()
            assert "orphaned reserved_quantity" in message or "requires read committed" in message
    finally:
        with connect(dsn) as cleanup:
            cleanup.execute("UPDATE inventory_records SET reserved_quantity=0 WHERE product_id=%s", (product,))
        command.upgrade(migration_config, "head")
