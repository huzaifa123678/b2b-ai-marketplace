"""Hardening Step 5 — Red-to-Green deterministic regression tests for confirmed DB & migration defects:

1. S5-01 (GitHub Issue #3): Migration `0008_stage3b_multi_supplier` archive-before-lock downgrade race
   losing concurrently committed supplier invitations across `0008 -> 0007 -> 0008`, plus missing
   `READ COMMITTED` transaction isolation enforcement in `0008` upgrade and downgrade.
2. S5-02: Seven redundant Stage 1/2 `UniqueConstraint`s (`uq_buyer_profiles_user_id`,
   `uq_categories_slug`, `uq_inventory_records_product_id`, `uq_revoked_tokens_jti`,
   `uq_roles_name`, `uq_supplier_profiles_user_id`, `uq_users_email`) duplicating unique `ix_*`
   indexes and causing `alembic check` / `compare_metadata` drift.
3. S5-03: Migration `0010_stage3d_order_tracking` skipping `READ COMMITTED` validation and Stage 3C
   `order_status_events` audit backfill when executed via offline `--sql` generation.
4. S5-04: Unindexed foreign key `order_status_events.actor_user_id -> users.id (ON DELETE SET NULL)`
   forcing full-table sequential scans on `order_status_events` during user deletion or actor lookups.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, sleep
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID, uuid4

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from psycopg import Error as PostgreSQLError, connect
import pytest
from sqlalchemy import create_engine, inspect as sa_inspect, make_url, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import RFQInvitedSupplier
from tests.conftest import TEST_DB_URL
from tests.test_stage3a_rfq import _create_product, _register_buyer, _register_supplier
from tests.test_stage3b_quotations import _create_open_rfq

SEVEN_REDUNDANT_UQ_CONSTRAINTS = {
    ("buyer_profiles", "uq_buyer_profiles_user_id", "ix_buyer_profiles_user_id", "user_id"),
    ("categories", "uq_categories_slug", "ix_categories_slug", "slug"),
    ("inventory_records", "uq_inventory_records_product_id", "ix_inventory_records_product_id", "product_id"),
    ("revoked_tokens", "uq_revoked_tokens_jti", "ix_revoked_tokens_jti", "jti"),
    ("roles", "uq_roles_name", "ix_roles_name", "name"),
    ("supplier_profiles", "uq_supplier_profiles_user_id", "ix_supplier_profiles_user_id", "user_id"),
    ("users", "uq_users_email", "ix_users_email", "email"),
}


def _url_with_search_path(
    base_url: str,
    search_path: str,
    *,
    application_name: str | None = None,
) -> str:
    parts = urlsplit(base_url)
    params = dict(parse_qsl(parts.query))
    params["options"] = f"-csearch_path={search_path}"
    if application_name:
        params["application_name"] = application_name
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def _make_alembic_config(monkeypatch: pytest.MonkeyPatch, db_url: str) -> Config:
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    monkeypatch.setenv("DATABASE_URL", db_url)
    return cfg


def test_issue3_0008_concurrent_invitation_writer_preserved_across_downgrade_and_reupgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GitHub Issue #3: An in-flight supplier invitation committing during `0008 -> 0007` downgrade
    must serialize against `0008`'s table lock BEFORE the archive snapshot is read, so its exact
    UUID and timestamps survive `0008 -> 0007 -> 0008` without silent data loss.
    """
    assert "test" in TEST_DB_URL
    schema_name = "step5_issue3_race_schema"
    mig_app_name = "step5-0008-downgrade-worker"
    bootstrap_url = _url_with_search_path(TEST_DB_URL, f"{schema_name},public")
    strict_url = _url_with_search_path(TEST_DB_URL, schema_name, application_name=mig_app_name)
    raw_dsn = (
        make_url( _url_with_search_path(TEST_DB_URL, schema_name) )
        .set(drivername="postgresql")
        .render_as_string(hide_password=False)
    )

    admin_engine = create_engine(TEST_DB_URL, pool_pre_ping=True, future=True)
    with admin_engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))
        conn.execute(
            text(
                f'CREATE TABLE "{schema_name}".alembic_version '
                "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
            )
        )

    schema_engine = create_engine(_url_with_search_path(TEST_DB_URL, schema_name), pool_pre_ping=True, future=True)
    SchemaSessionLocal = sessionmaker(
        bind=schema_engine, autoflush=False, autocommit=False, expire_on_commit=False, class_=Session
    )

    def _override_schema_db():
        db = SchemaSessionLocal()
        try:
            yield db
        finally:
            db.close()

    original_overrides = dict(app.dependency_overrides)
    try:
        bootstrap_cfg = _make_alembic_config(monkeypatch, bootstrap_url)
        command.upgrade(bootstrap_cfg, "0008_stage3b_multi_supplier")

        app.dependency_overrides[get_db] = _override_schema_db
        with TestClient(app) as schema_client:
            primary_h, primary_id = _register_supplier(schema_client, "iss3.primary@example.com", "Issue3 Primary")
            _, existing_invitee_id = _register_supplier(schema_client, "iss3.existing@example.com", "Issue3 Existing")
            concurrent_h, concurrent_supplier_id = _register_supplier(
                schema_client, "iss3.concurrent@example.com", "Issue3 Concurrent"
            )
            buyer_h, _ = _register_buyer(schema_client, "iss3.buyer@example.com", "Issue3 Buyer")
            product = _create_product(schema_client, primary_h)
            rfq = _create_open_rfq(schema_client, buyer_h, product["id"])
            assert (
                schema_client.post(
                    f"/api/v1/buyer/rfqs/{rfq['id']}/invite-suppliers",
                    headers=buyer_h,
                    json={"supplier_ids": [existing_invitee_id]},
                ).status_code
                == 200
            )

        concurrent_inv_id = uuid4()
        concurrent_ts = datetime(2026, 11, 28, 3, 45, 12, tzinfo=timezone.utc)
        rfq_uuid = UUID(rfq["id"])
        concurrent_sup_uuid = UUID(concurrent_supplier_id)

        mig_cfg = _make_alembic_config(monkeypatch, strict_url)

        with connect(raw_dsn, autocommit=True) as observer, connect(raw_dsn) as writer, ThreadPoolExecutor(1) as pool:
            # Session W begins an in-flight invitation INSERT (holds RowExclusiveLock on rfq_invited_suppliers)
            writer.execute(
                "INSERT INTO rfq_invited_suppliers (id, rfq_id, supplier_id, created_at, updated_at) "
                "VALUES (%s, %s, %s, %s, %s)",
                (concurrent_inv_id, rfq_uuid, concurrent_sup_uuid, concurrent_ts, concurrent_ts),
            )

            downgrade_future = pool.submit(command.downgrade, mig_cfg, "0007_stage3b_quotations")
            try:
                deadline = monotonic() + 10.0
                while monotonic() < deadline and not downgrade_future.done():
                    blocked = observer.execute(
                        """
                        SELECT EXISTS (
                            SELECT 1
                            FROM pg_locks l
                            JOIN pg_stat_activity a ON a.pid = l.pid
                            WHERE NOT l.granted
                              AND a.application_name = %s
                              AND %s = ANY(pg_blocking_pids(a.pid))
                        )
                        """,
                        (mig_app_name, writer.info.backend_pid),
                    ).fetchone()[0]
                    if blocked:
                        break
                    sleep(0.02)
                else:
                    pytest.fail("0008 downgrade never waited on the concurrent rfq_invited_suppliers writer")

                # Commit the concurrent invitation while 0008 downgrade is waiting on the lock
                writer.commit()
            finally:
                writer.rollback()

            downgrade_future.result(timeout=15.0)

        # Re-upgrade 0007 -> 0008 and verify the concurrently committed invitation was NOT lost
        reupgrade_cfg = _make_alembic_config(monkeypatch, strict_url)
        command.upgrade(reupgrade_cfg, "0008_stage3b_multi_supplier")

        with SchemaSessionLocal() as db:
            restored_rows = {
                (row.rfq_id, row.supplier_id): (row.id, row.created_at, row.updated_at)
                for row in db.scalars(
                    select(RFQInvitedSupplier).where(RFQInvitedSupplier.rfq_id == rfq_uuid)
                ).all()
            }

        assert (rfq_uuid, concurrent_sup_uuid) in restored_rows, (
            "Concurrent supplier invitation committed before 0008 table drop was permanently lost!"
        )
        assert restored_rows[(rfq_uuid, concurrent_sup_uuid)] == (
            concurrent_inv_id,
            concurrent_ts,
            concurrent_ts,
        )
        assert set(restored_rows.keys()) == {
            (rfq_uuid, UUID(primary_id)),
            (rfq_uuid, UUID(existing_invitee_id)),
            (rfq_uuid, concurrent_sup_uuid),
        }

        with TestClient(app) as schema_client:
            assert schema_client.get(f"/api/v1/supplier/rfqs/{rfq['id']}", headers=concurrent_h).status_code == 200
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
        schema_engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        admin_engine.dispose()


def test_0008_refuses_repeatable_read_isolation_on_upgrade_and_downgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both `0008.upgrade()` and `0008.downgrade()` must reject REPEATABLE READ isolation in SQL."""
    schema_name = "step5_0008_iso_schema"
    bootstrap_url = _url_with_search_path(TEST_DB_URL, f"{schema_name},public")
    strict_url = _url_with_search_path(TEST_DB_URL, schema_name)
    raw_dsn = (
        make_url(strict_url).set(drivername="postgresql").render_as_string(hide_password=False)
    )

    admin_engine = create_engine(TEST_DB_URL, pool_pre_ping=True, future=True)
    with admin_engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))
        conn.execute(
            text(
                f'CREATE TABLE "{schema_name}".alembic_version '
                "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
            )
        )

    try:
        bootstrap_cfg = _make_alembic_config(monkeypatch, bootstrap_url)
        command.upgrade(bootstrap_cfg, "0007_stage3b_quotations")

        up_buf = StringIO()
        sql_cfg = _make_alembic_config(monkeypatch, strict_url)
        sql_cfg.output_buffer = up_buf
        command.upgrade(sql_cfg, "0007_stage3b_quotations:0008_stage3b_multi_supplier", sql=True)
        up_body = up_buf.getvalue().split("BEGIN;", 1)[1].rsplit("COMMIT;", 1)[0]

        with connect(raw_dsn) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            with pytest.raises(PostgreSQLError, match="READ COMMITTED"):
                conn.execute(up_body)
            conn.rollback()

        command.upgrade(bootstrap_cfg, "0008_stage3b_multi_supplier")

        down_buf = StringIO()
        sql_cfg.output_buffer = down_buf
        command.downgrade(sql_cfg, "0008_stage3b_multi_supplier:0007_stage3b_quotations", sql=True)
        down_body = down_buf.getvalue().split("BEGIN;", 1)[1].rsplit("COMMIT;", 1)[0]

        with connect(raw_dsn) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            with pytest.raises(PostgreSQLError, match="READ COMMITTED"):
                conn.execute(down_body)
            conn.rollback()
    finally:
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        admin_engine.dispose()


def test_seven_schema_differences_resolved_and_alembic_check_zero_drift(
    db_session: Session,
) -> None:
    """All 7 Stage 1/2 duplicate `uq_*` constraints must be aligned so `compare_metadata` and
    `alembic check` report zero drift while preserving every `ix_*` unique index guarantee.
    """
    db_session.rollback()
    conn = db_session.connection()
    ctx = MigrationContext.configure(
        conn,
        opts={"compare_type": True, "compare_server_default": True},
    )
    diffs = compare_metadata(ctx, Base.metadata)
    assert diffs == [], f"Expected zero Alembic metadata drift across all tables, got: {diffs}"

    inspector = sa_inspect(conn)
    for table_name, redundant_uq, retained_ix, column_name in SEVEN_REDUNDANT_UQ_CONSTRAINTS:
        uq_names = {u["name"] for u in inspector.get_unique_constraints(table_name)}
        assert redundant_uq not in uq_names, (
            f"Redundant constraint {redundant_uq} still present on {table_name}"
        )
        indexes = {idx["name"]: idx for idx in inspector.get_indexes(table_name)}
        assert retained_ix in indexes, f"Expected unique index {retained_ix} on {table_name}"
        assert bool(indexes[retained_ix]["unique"]) is True
        assert indexes[retained_ix]["column_names"] == [column_name]

    backend_dir = Path(__file__).resolve().parents[1]
    alembic_exe = Path(sys.executable).with_name(
        "alembic.exe" if sys.platform == "win32" else "alembic"
    )
    env = os.environ.copy()
    env["DATABASE_URL"] = TEST_DB_URL
    env["TEST_DATABASE_URL"] = TEST_DB_URL
    result = subprocess.run(
        [str(alembic_exe), "check"],
        cwd=backend_dir,
        env=env,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, (
        f"`alembic check` failed (rc={result.returncode}):\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )


def test_0010_offline_sql_enforces_read_committed_and_backfills_stage3c_order_events(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Offline `--sql` upgrade `0009 -> 0010` must enforce READ COMMITTED and backfill
    `order_status_events` for pre-existing CONFIRMED and CANCELLED Stage 3C orders.
    """
    schema_name = "step5_0010_offline_schema"
    bootstrap_url = _url_with_search_path(TEST_DB_URL, f"{schema_name},public")
    strict_url = _url_with_search_path(TEST_DB_URL, schema_name)
    raw_dsn = (
        make_url(strict_url).set(drivername="postgresql").render_as_string(hide_password=False)
    )

    admin_engine = create_engine(TEST_DB_URL, pool_pre_ping=True, future=True)
    with admin_engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))
        conn.execute(
            text(
                f'CREATE TABLE "{schema_name}".alembic_version '
                "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
            )
        )

    schema_engine = create_engine(strict_url, pool_pre_ping=True, future=True)
    try:
        bootstrap_cfg = _make_alembic_config(monkeypatch, bootstrap_url)
        command.upgrade(bootstrap_cfg, "0009_stage3c_orders")

        confirmed_order_id = uuid4()
        cancelled_order_id = uuid4()
        t_conf = datetime(2026, 11, 22, 10, 0, 0, tzinfo=timezone.utc)
        t_canc = datetime(2026, 11, 22, 11, 30, 0, tzinfo=timezone.utc)

        with schema_engine.begin() as conn:
            roles = dict(conn.execute(text("SELECT name, id FROM roles")).fetchall())
            cat_id = conn.execute(
                text("SELECT id FROM categories WHERE parent_id IS NULL LIMIT 1")
            ).scalar_one()
            b_uid, b_pid = uuid4(), uuid4()
            s_uid, s_pid = uuid4(), uuid4()
            prod_id, inv_id = uuid4(), uuid4()
            rfq1, rfq2 = uuid4(), uuid4()
            qt1, qt2 = uuid4(), uuid4()

            conn.execute(
                text("INSERT INTO users (id, email, password_hash, full_name, role_id, is_active) VALUES (:id, 'b10@ex.com', 'h', 'B', :r, true)"),
                {"id": b_uid, "r": roles["BUYER"]},
            )
            conn.execute(
                text("INSERT INTO buyer_profiles (id, user_id, company_name) VALUES (:id, :u, 'Buyer 10')"),
                {"id": b_pid, "u": b_uid},
            )
            conn.execute(
                text("INSERT INTO users (id, email, password_hash, full_name, role_id, is_active) VALUES (:id, 's10@ex.com', 'h', 'S', :r, true)"),
                {"id": s_uid, "r": roles["SUPPLIER"]},
            )
            conn.execute(
                text("INSERT INTO supplier_profiles (id, user_id, company_name, verification_status) VALUES (:id, :u, 'Sup 10', 'VERIFIED')"),
                {"id": s_pid, "u": s_uid},
            )
            conn.execute(
                text(
                    "INSERT INTO products (id, supplier_id, category_id, name, description, unit_of_measure, currency, base_price_pkr, min_order_quantity, is_active, is_admin_suspended) "
                    "VALUES (:id, :s, :c, 'Steel Beam', 'Desc', 'ton', 'PKR', 5000.00, 1, true, false)"
                ),
                {"id": prod_id, "s": s_pid, "c": cat_id},
            )
            conn.execute(
                text("INSERT INTO inventory_records (id, product_id, available_quantity, reserved_quantity, low_stock_threshold) VALUES (:id, :p, 90, 10, 5)"),
                {"id": inv_id, "p": prod_id},
            )
            for idx, (rid, qid) in enumerate([(rfq1, qt1), (rfq2, qt2)], start=1):
                conn.execute(
                    text(
                        "INSERT INTO rfqs (id, rfq_number, buyer_id, supplier_id, product_id, product_name_snapshot, unit_of_measure_snapshot, requested_quantity, currency, requirements, status) "
                        "VALUES (:id, :rn, :b, :s, :p, 'Steel Beam', 'ton', 10, 'PKR', 'Req', 'ACCEPTED')"
                    ),
                    {"id": rid, "rn": f"RFQ-10-{idx}", "b": b_pid, "s": s_pid, "p": prod_id},
                )
                conn.execute(
                    text(
                        "INSERT INTO quotations (id, quotation_number, rfq_id, buyer_id, supplier_id, product_id, product_name_snapshot, unit_of_measure_snapshot, quoted_quantity, unit_price_pkr, total_price_pkr, currency, delivery_lead_time_days, status) "
                        "VALUES (:id, :qn, :r, :b, :s, :p, 'Steel Beam', 'ton', 10, 5000.00, 50000.00, 'PKR', 7, 'ACCEPTED')"
                    ),
                    {"id": qid, "qn": f"QT-10-{idx}", "r": rid, "b": b_pid, "s": s_pid, "p": prod_id},
                )

            conn.execute(
                text(
                    "INSERT INTO orders (id, order_number, quotation_id, rfq_id, buyer_id, supplier_id, product_id, inventory_record_id, product_name_snapshot, unit_of_measure_snapshot, ordered_quantity, unit_price_pkr, total_price_pkr, currency, delivery_lead_time_days, reserved_quantity, reservation_status, status, confirmed_at) "
                    "VALUES (:id, 'ORD-10-CONF', :q, :r, :b, :s, :p, :i, 'Steel Beam', 'ton', 10, 5000.00, 50000.00, 'PKR', 7, 10, 'RESERVED', 'CONFIRMED', :tc)"
                ),
                {"id": confirmed_order_id, "q": qt1, "r": rfq1, "b": b_pid, "s": s_pid, "p": prod_id, "i": inv_id, "tc": t_conf},
            )
            conn.execute(
                text(
                    "INSERT INTO orders (id, order_number, quotation_id, rfq_id, buyer_id, supplier_id, product_id, inventory_record_id, product_name_snapshot, unit_of_measure_snapshot, ordered_quantity, unit_price_pkr, total_price_pkr, currency, delivery_lead_time_days, reserved_quantity, reservation_status, status, confirmed_at, cancelled_at, cancelled_by_role, cancellation_reason) "
                    "VALUES (:id, 'ORD-10-CANC', :q, :r, :b, :s, :p, :i, 'Steel Beam', 'ton', 10, 5000.00, 50000.00, 'PKR', 7, 10, 'RELEASED', 'CANCELLED', :tc, :tx, 'BUYER', 'Schedule changed')"
                ),
                {"id": cancelled_order_id, "q": qt2, "r": rfq2, "b": b_pid, "s": s_pid, "p": prod_id, "i": inv_id, "tc": t_conf, "tx": t_canc},
            )

        up_buf = StringIO()
        sql_cfg = _make_alembic_config(monkeypatch, strict_url)
        sql_cfg.output_buffer = up_buf
        command.upgrade(sql_cfg, "0009_stage3c_orders:0010_stage3d_order_tracking", sql=True)
        full_sql = up_buf.getvalue()
        up_body = full_sql.split("BEGIN;", 1)[1].rsplit("COMMIT;", 1)[0]

        # 1) Offline SQL must reject REPEATABLE READ isolation
        with connect(raw_dsn) as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            with pytest.raises(PostgreSQLError, match="READ COMMITTED"):
                conn.execute(up_body)
            conn.rollback()

        # 2) Under READ COMMITTED, executing offline SQL must backfill Stage 3C order_status_events
        with connect(raw_dsn, autocommit=True) as conn:
            conn.execute(full_sql)

        with schema_engine.connect() as conn:
            conf_events = conn.execute(
                text(
                    "SELECT from_status, to_status, actor_role, created_at "
                    "FROM order_status_events WHERE order_id = :oid ORDER BY created_at ASC"
                ),
                {"oid": confirmed_order_id},
            ).fetchall()
            canc_events = conn.execute(
                text(
                    "SELECT from_status, to_status, actor_role, note, created_at "
                    "FROM order_status_events WHERE order_id = :oid ORDER BY created_at ASC"
                ),
                {"oid": cancelled_order_id},
            ).fetchall()

        assert conf_events == [(None, "CONFIRMED", "SYSTEM", t_conf)]
        assert canc_events == [
            (None, "CONFIRMED", "SYSTEM", "Order confirmed (backfilled from Stage 3C).", t_conf),
            ("CONFIRMED", "CANCELLED", "BUYER", "Schedule changed", t_canc),
        ]
    finally:
        schema_engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        admin_engine.dispose()


def test_all_foreign_key_referencing_columns_are_indexed(db_session: Session) -> None:
    """Every foreign key across all application tables must have a supporting leading B-tree index
    so parent row updates/deletions (`ON DELETE CASCADE / SET NULL / RESTRICT`) never trigger
    full-table sequential scans on child tables.
    """
    conn = db_session.connection()
    inspector = sa_inspect(conn)
    unindexed_fks: list[str] = []

    for table_name in sorted(inspector.get_table_names()):
        if table_name == "alembic_version":
            continue
        indexed_prefixes: set[tuple[str, ...]] = set()
        pk_cols = tuple(inspector.get_pk_constraint(table_name).get("constrained_columns") or [])
        if pk_cols:
            for length in range(1, len(pk_cols) + 1):
                indexed_prefixes.add(pk_cols[:length])
        for idx in inspector.get_indexes(table_name):
            cols = tuple(idx.get("column_names") or [])
            for length in range(1, len(cols) + 1):
                indexed_prefixes.add(cols[:length])

        for fk in inspector.get_foreign_keys(table_name):
            fk_cols = tuple(fk.get("constrained_columns") or [])
            if fk_cols and fk_cols not in indexed_prefixes:
                unindexed_fks.append(
                    f"{table_name}.{fk_cols} -> {fk['referred_table']}.{fk['referred_columns']}"
                )

    assert unindexed_fks == [], f"Unindexed foreign key columns detected: {unindexed_fks}"
