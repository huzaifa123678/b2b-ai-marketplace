"""Hardening Step 5 — Direct PostgreSQL integrity, concurrency, migration safety, index plan,
and `pg_dump` / `pg_restore` backup-and-recovery verification suite.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from urllib.parse import parse_qsl, quote, quote_plus, urlencode, urlsplit, urlunsplit
from uuid import UUID, uuid4

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict, make_conninfo
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
from app.models import (
    InventoryRecord,
    Order,
    OrderStatusEvent,
    Product,
    Quotation,
    RFQ,
)
from tests.conftest import ALEMBIC_HEAD, TEST_DB_URL, test_engine
from tests.test_stage3a_rfq import _create_product, _register_buyer, _register_supplier
from tests.test_stage3b_quotations import _create_open_rfq


def _url_with_search_path(base_url: str, search_path: str) -> str:
    parts = urlsplit(base_url)
    params = dict(parse_qsl(parts.query))
    params["options"] = f"-csearch_path={search_path}"
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def _make_alembic_config(monkeypatch: pytest.MonkeyPatch, db_url: str) -> Config:
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    monkeypatch.setenv("DATABASE_URL", db_url)
    return cfg


def _find_pg_tool(tool_name: str, server_major: int | None = None) -> str:
    if server_major is not None:
        linux_exact = Path(f"/usr/lib/postgresql/{server_major}/bin/{tool_name}")
        if linux_exact.exists():
            return str(linux_exact)
        win_exact = Path(f"C:/Program Files/PostgreSQL/{server_major}/bin/{tool_name}.exe")
        if win_exact.exists():
            return str(win_exact)
    found = shutil.which(tool_name)
    if found:
        return found
    win_pg_root = Path("C:/Program Files/PostgreSQL")
    if win_pg_root.exists():
        candidates = sorted(win_pg_root.glob(f"*/bin/{tool_name}.exe"), reverse=True)
        if candidates:
            return str(candidates[0])
    pytest.fail(f"PostgreSQL client tool '{tool_name}' not found on PATH or standard install path")


def _pg_tool_major_version(tool_path: str) -> int | None:
    res = subprocess.run([tool_path, "--version"], capture_output=True, text=True, check=True)
    # e.g. "pg_restore (PostgreSQL) 17.4 (Ubuntu 17.4-1.pgdg24.04+2)"
    for token in res.stdout.strip().split():
        head = token.split(".", 1)[0]
        if head.isdigit():
            return int(head)
    return None


def _run_pg_backup_tool(tool: str, db_url: str, *args: str) -> None:
    try:
        connection = conninfo_to_dict(db_url.replace("postgresql+psycopg://", "postgresql://", 1))
    except ProgrammingError:
        raise RuntimeError("Invalid PostgreSQL backup connection settings") from None
    child_env = os.environ.copy()
    password = connection.pop("password", None)
    if "sslpassword" in connection:
        raise RuntimeError("Use a PostgreSQL service definition for encrypted client key credentials")
    if password is not None:
        child_env["PGPASSWORD"] = password
    secret = child_env.get("PGPASSWORD")

    try:
        subprocess.run(
            [tool, "--dbname", make_conninfo(**connection), *args],
            env=child_env, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
    except subprocess.CalledProcessError as failure:
        diagnostic = (failure.stderr or failure.stdout or "No diagnostic output").strip()
        if secret:
            for value in (secret, quote(secret, safe=""), quote_plus(secret, safe="")):
                diagnostic = diagnostic.replace(value, "[redacted]")
        raise RuntimeError(f"{Path(tool).stem} exited with status {failure.returncode}: {diagnostic}") from None


def _category_index_definitions(connection) -> list:
    return connection.execute(text(
        "SELECT index_class.relname, pg_get_indexdef(index_class.oid) FROM pg_index i "
        "JOIN pg_class index_class ON index_class.oid = i.indexrelid "
        "WHERE i.indrelid = 'categories'::regclass AND index_class.relname IN "
        "('uq_categories_root_normalized_name', 'uq_categories_child_parent_normalized_name') "
        "ORDER BY index_class.relname"
    )).all()


def test_db_uniqueness_enforced_across_all_seven_reconciled_columns(db_session: Session) -> None:
    """After dropping the 7 redundant `uq_*` constraints in migration 0014, every retained
    `ix_*` unique B-tree index must continue to reject duplicate values at the PostgreSQL level.
    """
    conn = db_session.connection()
    roles = dict(conn.execute(text("SELECT name, id FROM roles")).fetchall())
    root_cat = conn.execute(
        text("SELECT id FROM categories WHERE slug = 'electronics-it'")
    ).scalar_one()

    b_uid, b_pid = uuid4(), uuid4()
    s_uid, s_pid = uuid4(), uuid4()
    prod_id, inv_id = uuid4(), uuid4()
    now = datetime.now(timezone.utc)

    conn.execute(
        text(
            "INSERT INTO users (id, email, password_hash, full_name, role_id, is_active) "
            "VALUES (:u1, 'uniq.b@ex.com', 'h', 'B', :br, true), (:u2, 'uniq.s@ex.com', 'h', 'S', :sr, true)"
        ),
        {"u1": b_uid, "u2": s_uid, "br": roles["BUYER"], "sr": roles["SUPPLIER"]},
    )
    conn.execute(
        text("INSERT INTO buyer_profiles (id, user_id, company_name) VALUES (:id, :u, 'Uniq Buyer')"),
        {"id": b_pid, "u": b_uid},
    )
    conn.execute(
        text(
            "INSERT INTO supplier_profiles (id, user_id, company_name, verification_status) "
            "VALUES (:id, :u, 'Uniq Sup', 'VERIFIED')"
        ),
        {"id": s_pid, "u": s_uid},
    )
    conn.execute(
        text(
            "INSERT INTO revoked_tokens (id, jti, user_id, expires_at) "
            "VALUES (:id, 'dup-jti-check', :u, :ex)"
        ),
        {"id": uuid4(), "u": b_uid, "ex": now + timedelta(hours=1)},
    )
    conn.execute(
        text(
            "INSERT INTO products (id, supplier_id, category_id, name, description, unit_of_measure, currency, base_price_pkr, min_order_quantity, is_active, is_admin_suspended) "
            "VALUES (:id, :s, :c, 'Item', 'Desc', 'unit', 'PKR', 100.00, 1, true, false)"
        ),
        {"id": prod_id, "s": s_pid, "c": root_cat},
    )
    conn.execute(
        text(
            "INSERT INTO inventory_records (id, product_id, available_quantity, reserved_quantity, low_stock_threshold) "
            "VALUES (:id, :p, 50, 0, 5)"
        ),
        {"id": inv_id, "p": prod_id},
    )

    duplicate_statements = [
        ("roles.name", "INSERT INTO roles (name) VALUES ('BUYER')", {}),
        (
            "users.email",
            "INSERT INTO users (id, email, password_hash, full_name, role_id, is_active) VALUES (:id, 'uniq.b@ex.com', 'h', 'Dup', :r, true)",
            {"id": uuid4(), "r": roles["BUYER"]},
        ),
        (
            "buyer_profiles.user_id",
            "INSERT INTO buyer_profiles (id, user_id, company_name) VALUES (:id, :u, 'Dup Buyer')",
            {"id": uuid4(), "u": b_uid},
        ),
        (
            "supplier_profiles.user_id",
            "INSERT INTO supplier_profiles (id, user_id, company_name, verification_status) VALUES (:id, :u, 'Dup Sup', 'PENDING')",
            {"id": uuid4(), "u": s_uid},
        ),
        (
            "revoked_tokens.jti",
            "INSERT INTO revoked_tokens (id, jti, user_id, expires_at) VALUES (:id, 'dup-jti-check', :u, :ex)",
            {"id": uuid4(), "u": b_uid, "ex": now + timedelta(hours=2)},
        ),
        (
            "categories.slug",
            "INSERT INTO categories (id, name, slug, is_active) VALUES (:id, 'Unique Root Name', 'electronics-it', true)",
            {"id": uuid4()},
        ),
        (
            "inventory_records.product_id",
            "INSERT INTO inventory_records (id, product_id, available_quantity, reserved_quantity, low_stock_threshold) VALUES (:id, :p, 10, 0, 1)",
            {"id": uuid4(), "p": prod_id},
        ),
    ]

    for label, sql, params in duplicate_statements:
        with pytest.raises(IntegrityError) as exc_info:
            with conn.begin_nested():
                conn.execute(text(sql), params)
        assert "unique" in str(exc_info.value).lower(), f"Expected unique violation for {label}"

    db_session.rollback()


def test_db_check_not_null_exclusion_and_monetary_precision_constraints(
    db_session: Session,
) -> None:
    """Verify PostgreSQL CHECK, NOT NULL, GiST exclusion, normalized category uniqueness,
    and exact two-decimal PKR monetary precision directly at the database layer.
    """
    conn = db_session.connection()
    roles = dict(conn.execute(text("SELECT name, id FROM roles")).fetchall())
    cat_id = conn.execute(
        text("SELECT id FROM categories WHERE slug = 'electronics-it'")
    ).scalar_one()

    b_uid, b_pid = uuid4(), uuid4()
    s_uid, s_pid = uuid4(), uuid4()
    prod_id, inv_id = uuid4(), uuid4()
    rfq_id, qt_id, ord_id = uuid4(), uuid4(), uuid4()
    now = datetime.now(timezone.utc)

    conn.execute(
        text(
            "INSERT INTO users (id, email, password_hash, full_name, role_id, is_active) "
            "VALUES (:u1, 'chk.b@ex.com', 'h', 'B', :br, true), (:u2, 'chk.s@ex.com', 'h', 'S', :sr, true)"
        ),
        {"u1": b_uid, "u2": s_uid, "br": roles["BUYER"], "sr": roles["SUPPLIER"]},
    )
    conn.execute(
        text("INSERT INTO buyer_profiles (id, user_id, company_name) VALUES (:id, :u, 'Chk Buyer')"),
        {"id": b_pid, "u": b_uid},
    )
    conn.execute(
        text("INSERT INTO supplier_profiles (id, user_id, company_name, verification_status) VALUES (:id, :u, 'Chk Sup', 'VERIFIED')"),
        {"id": s_pid, "u": s_uid},
    )
    conn.execute(
        text(
            "INSERT INTO products (id, supplier_id, category_id, name, description, unit_of_measure, currency, base_price_pkr, min_order_quantity, is_active, is_admin_suspended) "
            "VALUES (:id, :s, :c, 'Precision Cable', 'Desc', 'roll', 'PKR', 1234.56, 5, true, false)"
        ),
        {"id": prod_id, "s": s_pid, "c": cat_id},
    )
    conn.execute(
        text(
            "INSERT INTO inventory_records (id, product_id, available_quantity, reserved_quantity, low_stock_threshold) "
            "VALUES (:id, :p, 100, 10, 5)"
        ),
        {"id": inv_id, "p": prod_id},
    )

    # 1) Inventory bounds CHECK constraints
    for bad_col in ("available_quantity = -1", "reserved_quantity = -1", "low_stock_threshold = -1"):
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(text(f"UPDATE inventory_records SET {bad_col} WHERE id = :id"), {"id": inv_id})

    # 2) Pricing tier GiST exclusion constraint: adjacent [5, 49] and [50, 99] succeed; overlapping [25, 60] or [80, NULL) fail
    conn.execute(
        text(
            "INSERT INTO product_pricing_tiers (id, product_id, min_quantity, max_quantity, unit_price_pkr) "
            "VALUES (:id1, :p, 5, 49, 1200.00), (:id2, :p, 50, 99, 1100.00)"
        ),
        {"id1": uuid4(), "id2": uuid4(), "p": prod_id},
    )
    for min_q, max_q in [(25, 60), (80, None)]:
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(
                    text(
                        "INSERT INTO product_pricing_tiers (id, product_id, min_quantity, max_quantity, unit_price_pkr) "
                        "VALUES (:id, :p, :mn, :mx, 1050.00)"
                    ),
                    {"id": uuid4(), "p": prod_id, "mn": min_q, "mx": max_q},
                )

    # 3) Category normalized-name root & child uniqueness at DB level
    with pytest.raises(IntegrityError):
        with conn.begin_nested():
            conn.execute(
                text("INSERT INTO categories (id, name, slug, parent_id, is_active) VALUES (:id, '  ELECTRONICS & it\u00a0', 'dup-elec-norm', NULL, true)"),
                {"id": uuid4()},
            )

    # 4) Order CHECK constraints, NOT NULL constraints, and Numeric(12,2)/Numeric(14,2) precision
    conn.execute(
        text(
            "INSERT INTO rfqs (id, rfq_number, buyer_id, supplier_id, product_id, product_name_snapshot, unit_of_measure_snapshot, requested_quantity, currency, requirements, status) "
            "VALUES (:id, 'RFQ-CHK-1', :b, :s, :p, 'Precision Cable', 'roll', 10, 'PKR', 'Req', 'ACCEPTED')"
        ),
        {"id": rfq_id, "b": b_pid, "s": s_pid, "p": prod_id},
    )
    conn.execute(
        text(
            "INSERT INTO quotations (id, quotation_number, rfq_id, buyer_id, supplier_id, product_id, product_name_snapshot, unit_of_measure_snapshot, quoted_quantity, unit_price_pkr, total_price_pkr, currency, delivery_lead_time_days, status) "
            "VALUES (:id, 'QT-CHK-1', :r, :b, :s, :p, 'Precision Cable', 'roll', 10, 1234.56, 12345.60, 'PKR', 7, 'ACCEPTED')"
        ),
        {"id": qt_id, "r": rfq_id, "b": b_pid, "s": s_pid, "p": prod_id},
    )
    conn.execute(
        text(
            "INSERT INTO orders (id, order_number, quotation_id, rfq_id, buyer_id, supplier_id, product_id, inventory_record_id, product_name_snapshot, unit_of_measure_snapshot, ordered_quantity, unit_price_pkr, total_price_pkr, currency, delivery_lead_time_days, reserved_quantity, reservation_status, status, confirmed_at) "
            "VALUES (:id, 'ORD-CHK-1', :q, :r, :b, :s, :p, :i, 'Precision Cable', 'roll', 10, 1234.56, 12345.60, 'PKR', 7, 10, 'RESERVED', 'CONFIRMED', :ca)"
        ),
        {"id": ord_id, "q": qt_id, "r": rfq_id, "b": b_pid, "s": s_pid, "p": prod_id, "i": inv_id, "ca": now},
    )

    row = conn.execute(
        text("SELECT unit_price_pkr, total_price_pkr FROM orders WHERE id = :id"),
        {"id": ord_id},
    ).one()
    assert row == (Decimal("1234.56"), Decimal("12345.60"))

    invalid_order_updates = [
        "ordered_quantity = 0",
        "reserved_quantity = 11",
        "unit_price_pkr = 0",
        "currency = 'USD'",
        "status = 'REFUNDED'",
        "confirmed_at = NULL",
    ]
    for bad_set in invalid_order_updates:
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(text(f"UPDATE orders SET {bad_set} WHERE id = :id"), {"id": ord_id})

    db_session.rollback()


def test_referential_integrity_cascade_restrict_set_null_and_historical_snapshots(
    client: TestClient,
    db_session: Session,
) -> None:
    """Verify RESTRICT protection on commercial records, CASCADE on unreferenced entities,
    SET NULL on `order_status_events.actor_user_id`, immutable historical snapshots after
    product edits, and preservation of delivered-stock reservations.
    """
    supplier_h, _ = _register_supplier(client, "snap.sup@example.com", "Snap Supplier")
    buyer_h, _ = _register_buyer(client, "snap.buy@example.com", "Snap Buyer")

    product = _create_product(
        client,
        supplier_h,
        name="Original Industrial Generator",
        sku="GEN-ORIG-01",
        base_price_pkr="25000.00",
        min_order_quantity=2,
        available_quantity=20,
    )
    rfq_resp = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_h,
        json={
            "product_id": product["id"],
            "requested_quantity": 4,
            "requirements": "Deliver industrial generator with test certificate.",
        },
    )
    assert rfq_resp.status_code == 201
    rfq = rfq_resp.json()
    qt_resp = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=supplier_h,
        json={"quoted_quantity": 4, "unit_price_pkr": "24000.00", "delivery_lead_time_days": 6},
    )
    assert qt_resp.status_code == 201
    qt_id = qt_resp.json()["id"]
    assert client.post(f"/api/v1/buyer/quotations/{qt_id}/accept", headers=buyer_h, json={}).status_code == 200

    ord_resp = client.post(
        f"/api/v1/buyer/quotations/{qt_id}/orders",
        headers=buyer_h,
        headers_extra=None,
        json={"delivery_city": "Lahore"},
    ) if False else client.post(
        f"/api/v1/buyer/quotations/{qt_id}/orders",
        headers={**buyer_h, "Idempotency-Key": "step5-snap-order-1"},
        json={"delivery_city": "Lahore"},
    )
    assert ord_resp.status_code == 201
    ord_id = UUID(ord_resp.json()["id"])

    # Advance to DELIVERED and verify delivered-stock reservation policy remains preserved
    assert client.post(f"/api/v1/supplier/orders/{ord_id}/process", headers=supplier_h, json={}).status_code == 200
    assert (
        client.post(
            f"/api/v1/supplier/orders/{ord_id}/ship",
            headers=supplier_h,
            json={"carrier_name": "TCS Cargo", "tracking_number": "TCS-555111"},
        ).status_code
        == 200
    )
    assert client.post(f"/api/v1/supplier/orders/{ord_id}/deliver", headers=supplier_h, json={}).status_code == 200

    # Edit live product name, SKU, UOM, and base price
    edit_resp = client.put(
        f"/api/v1/supplier/products/{product['id']}",
        headers=supplier_h,
        json={
            "name": "Renamed Generator v2",
            "sku": "GEN-NEW-99",
            "unit_of_measure": "crate",
            "base_price_pkr": "99999.00",
        },
    )
    assert edit_resp.status_code == 200

    db_session.expire_all()
    order_row = db_session.get(Order, ord_id)
    rfq_row = db_session.get(RFQ, UUID(rfq["id"]))
    qt_row = db_session.get(Quotation, UUID(qt_id))
    inv_row = db_session.scalar(
        select(InventoryRecord).where(InventoryRecord.product_id == UUID(product["id"]))
    )
    assert order_row is not None and rfq_row is not None and qt_row is not None and inv_row is not None

    # Historical snapshots remain frozen at agreement time
    assert order_row.product_name_snapshot == "Original Industrial Generator"
    assert order_row.product_sku_snapshot == "GEN-ORIG-01"
    assert order_row.unit_price_pkr == Decimal("24000.00")
    assert order_row.total_price_pkr == Decimal("96000.00")
    assert rfq_row.product_name_snapshot == "Original Industrial Generator"
    assert qt_row.product_name_snapshot == "Original Industrial Generator"

    # Delivered catalog order retains RESERVED stock (16 available, 4 reserved)
    assert order_row.status == "DELIVERED"
    assert order_row.reservation_status == "RESERVED"
    assert (inv_row.available_quantity, inv_row.reserved_quantity) == (16, 4)

    # RESTRICT prevents deleting referenced product, quotation, or order
    conn = db_session.connection()
    for sql, pid in [
        ("DELETE FROM products WHERE id = :id", UUID(product["id"])),
        ("DELETE FROM quotations WHERE id = :id", UUID(qt_id)),
        ("DELETE FROM orders WHERE id = :id", ord_id),
    ]:
        with pytest.raises(IntegrityError):
            with conn.begin_nested():
                conn.execute(text(sql), {"id": pid})

    # SET NULL on order_status_events.actor_user_id when an unreferenced actor user is deleted
    temp_actor_id = uuid4()
    admin_role_id = conn.execute(text("SELECT id FROM roles WHERE name = 'ADMIN'")).scalar_one()
    conn.execute(
        text(
            "INSERT INTO users (id, email, password_hash, full_name, role_id, is_active) "
            "VALUES (:id, 'temp.actor@example.com', 'h', 'Temp Actor', :r, true)"
        ),
        {"id": temp_actor_id, "r": admin_role_id},
    )
    ev_id = uuid4()
    conn.execute(
        text(
            "INSERT INTO order_status_events (id, order_id, from_status, to_status, actor_role, actor_user_id) "
            "VALUES (:id, :oid, 'DELIVERED', 'DELIVERED', 'SYSTEM', :au)"
        ),
        {"id": ev_id, "oid": ord_id, "au": temp_actor_id},
    )
    conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": temp_actor_id})
    db_session.expire_all()
    ev_row = db_session.get(OrderStatusEvent, ev_id)
    assert ev_row is not None
    assert ev_row.actor_user_id is None

    # CASCADE on unreferenced product deletes its inventory, tiers, and images
    db_session.commit()
    unreferenced_prod = _create_product(
        client, supplier_h, name="Disposable Product", sku="DISP-01", available_quantity=10
    )
    unref_pid = UUID(unreferenced_prod["id"])
    db_session.execute(text("DELETE FROM products WHERE id = :id"), {"id": unref_pid})
    assert (
        db_session.execute(
            text("SELECT count(*) FROM inventory_records WHERE product_id = :id"),
            {"id": unref_pid},
        ).scalar_one()
        == 0
    )
    db_session.commit()


def test_concurrent_pricing_tier_updates_and_failed_transaction_cleanup(
    client: TestClient,
    db_session: Session,
) -> None:
    """Concurrent pricing tier replacements serialize cleanly under `Product FOR UPDATE` +
    GiST exclusion without overlapping tiers or connection leaks after rollback.
    """
    supplier_h, _ = _register_supplier(client, "conc.tier@example.com", "Conc Tier Supplier")
    product = _create_product(
        client,
        supplier_h,
        sku="CONC-TIER-1",
        base_price_pkr="1000.00",
        min_order_quantity=1,
        available_quantity=100,
    )
    prod_id = product["id"]

    payload_a = {
        "tiers": [
            {"min_quantity": 1, "max_quantity": 24, "unit_price_pkr": "980.00"},
            {"min_quantity": 25, "max_quantity": None, "unit_price_pkr": "920.00"},
        ]
    }
    payload_b = {
        "tiers": [
            {"min_quantity": 1, "max_quantity": 49, "unit_price_pkr": "970.00"},
            {"min_quantity": 50, "max_quantity": None, "unit_price_pkr": "890.00"},
        ]
    }

    SessionFactory = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def _update_tiers(payload: dict) -> int:
        from app.schemas.marketplace import PricingTiersReplaceRequest
        from app.services.marketplace_service import replace_product_pricing_tiers

        with SessionFactory() as worker_db:
            prod_obj = worker_db.get(Product, UUID(prod_id))
            assert prod_obj is not None
            sup_user = prod_obj.supplier.user
            req = PricingTiersReplaceRequest(**payload)
            res = replace_product_pricing_tiers(worker_db, sup_user, UUID(prod_id), req.tiers)
            return len(res.pricing_tiers)

    db_session.commit()
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_update_tiers, payload_a)
        f2 = pool.submit(_update_tiers, payload_b)
        assert (f1.result(timeout=15), f2.result(timeout=15)) == (2, 2)

    with SessionFactory() as check_db:
        tiers = check_db.execute(
            text(
                "SELECT min_quantity, max_quantity, unit_price_pkr "
                "FROM product_pricing_tiers WHERE product_id = :p ORDER BY min_quantity ASC"
            ),
            {"p": UUID(prod_id)},
        ).fetchall()
        assert len(tiers) == 2
        assert tiers[0][0] == 1
        assert tiers[1][0] in (25, 50)
        assert tiers[0][1] + 1 == tiers[1][0]

    # Verify failed transaction rollback releases session/connection cleanly
    checked_out_before = test_engine.pool.checkedout()
    with SessionFactory() as failing_db:
        with pytest.raises(IntegrityError):
            failing_db.execute(
                text(
                    "INSERT INTO product_pricing_tiers (id, product_id, min_quantity, max_quantity, unit_price_pkr) "
                    "VALUES (:id, :p, 0, 10, -5.00)"
                ),
                {"id": uuid4(), "p": UUID(prod_id)},
            )
            failing_db.commit()
        failing_db.rollback()
    assert test_engine.pool.checkedout() == checked_out_before


def test_migration_0014_populated_round_trip_and_missing_index_guard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify `0014 -> 0013 -> 0014` populated round-trip and confirm `0014.upgrade()` aborts
    atomically if any retained `ix_*` unique index is missing.
    """
    schema_name = "step5_0014_roundtrip_schema"
    boot_url = _url_with_search_path(TEST_DB_URL, f"{schema_name},public")
    strict_url = _url_with_search_path(TEST_DB_URL, schema_name)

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
        boot_cfg = _make_alembic_config(monkeypatch, boot_url)
        command.upgrade(boot_cfg, "head")

        strict_cfg = _make_alembic_config(monkeypatch, strict_url)
        command.downgrade(strict_cfg, "0013_step3_category_collation")

        # Simulate missing retained index at 0013 -> 0014 must refuse atomically without dropping uq_users_email
        with schema_engine.begin() as conn:
            conn.execute(text("DROP INDEX ix_users_email"))

        with pytest.raises(DBAPIError, match="ix_users_email is missing or invalid"):
            command.upgrade(strict_cfg, "0014_step5_db_schema_hardening")

        with schema_engine.connect() as conn:
            rev = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            assert rev == "0013_step3_category_collation"

        # Restore ix_users_email and verify clean upgrade to head with zero metadata drift
        with schema_engine.begin() as conn:
            conn.execute(text("CREATE UNIQUE INDEX ix_users_email ON users (email)"))

        command.upgrade(strict_cfg, "head")
        with schema_engine.connect() as conn:
            rev = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            assert rev == ALEMBIC_HEAD
            ctx = MigrationContext.configure(
                conn, opts={"compare_type": True, "compare_server_default": True}
            )
            assert compare_metadata(ctx, Base.metadata) == []
    finally:
        schema_engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        admin_engine.dispose()


def test_order_events_actor_fk_index_used_by_planner(db_session: Session) -> None:
    """Verify PostgreSQL uses `ix_order_status_events_actor_user_id` for actor_user_id lookups."""
    conn = db_session.connection()
    conn.execute(text("SET LOCAL enable_seqscan = off"))
    plan_rows = [
        r[0]
        for r in conn.execute(
            text(
                "EXPLAIN SELECT id FROM order_status_events "
                "WHERE actor_user_id = '00000000-0000-4000-8000-000000000001'::uuid"
            )
        ).fetchall()
    ]
    plan_text = "\n".join(plan_rows)
    assert "ix_order_status_events_actor_user_id" in plan_text
    db_session.rollback()


def test_postgresql_pg_dump_and_pg_restore_preserves_schema_counts_revision_and_invariants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end PostgreSQL `pg_dump` (-Fc) and `pg_restore` verification on an isolated schema:
    confirms schema restoration, exact row counts across all 16 tables, revision consistency,
    zero ORM metadata drift, and preservation of reservation & uniqueness business invariants.
    """
    schema_name = "step5_backup_restore_schema"
    boot_url = _url_with_search_path(TEST_DB_URL, f"{schema_name},public")
    strict_url = _url_with_search_path(TEST_DB_URL, schema_name)
    admin_engine = create_engine(TEST_DB_URL, pool_pre_ping=True, future=True)
    with admin_engine.begin() as conn:
        server_version_num = int(conn.execute(text("SHOW server_version_num")).scalar_one())
        server_major = server_version_num // 10000
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))
        conn.execute(
            text(
                f'CREATE TABLE "{schema_name}".alembic_version '
                "(version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
            )
        )

    schema_engine = create_engine(strict_url, pool_pre_ping=True, future=True)
    all_tables = (
        "alembic_version",
        "roles",
        "users",
        "buyer_profiles",
        "supplier_profiles",
        "revoked_tokens",
        "categories",
        "products",
        "inventory_records",
        "product_pricing_tiers",
        "product_images",
        "rfqs",
        "rfq_invited_suppliers",
        "quotations",
        "orders",
        "order_status_events",
        "rate_limit_events",
    )

    try:
        pg_dump_bin = _find_pg_tool("pg_dump", server_major=server_major)
        pg_restore_bin = _find_pg_tool("pg_restore", server_major=server_major)
        for tool in (pg_dump_bin, pg_restore_bin):
            major = _pg_tool_major_version(tool)
            assert major == server_major, f"{Path(tool).stem} major {major} must match server major {server_major}"
        boot_cfg = _make_alembic_config(monkeypatch, boot_url)
        command.upgrade(boot_cfg, "head")

        now = datetime.now(timezone.utc)
        b_uid, b_pid = uuid4(), uuid4()
        s_uid, s_pid = uuid4(), uuid4()
        prod_id, inv_id = uuid4(), uuid4()
        rfq_id, qt_id, ord_id = uuid4(), uuid4(), uuid4()

        with schema_engine.begin() as conn:
            roles = dict(conn.execute(text("SELECT name, id FROM roles")).fetchall())
            cat_id = conn.execute(
                text("SELECT id FROM categories WHERE slug = 'electronics-it'")
            ).scalar_one()

            conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, full_name, role_id, is_active) "
                    "VALUES (:u1, 'bk.buyer@example.com', 'h', 'Bk Buyer', :br, true), "
                    "       (:u2, 'bk.sup@example.com', 'h', 'Bk Sup', :sr, true)"
                ),
                {"u1": b_uid, "u2": s_uid, "br": roles["BUYER"], "sr": roles["SUPPLIER"]},
            )
            conn.execute(
                text("INSERT INTO buyer_profiles (id, user_id, company_name) VALUES (:id, :u, 'Backup Buyer Ltd')"),
                {"id": b_pid, "u": b_uid},
            )
            conn.execute(
                text("INSERT INTO supplier_profiles (id, user_id, company_name, verification_status) VALUES (:id, :u, 'Backup Supplier Ltd', 'VERIFIED')"),
                {"id": s_pid, "u": s_uid},
            )
            conn.execute(
                text("INSERT INTO revoked_tokens (id, jti, user_id, expires_at) VALUES (:id, 'bk-jti-1', :u, :ex)"),
                {"id": uuid4(), "u": b_uid, "ex": now + timedelta(hours=1)},
            )
            conn.execute(
                text(
                    "INSERT INTO products (id, supplier_id, category_id, sku, name, description, unit_of_measure, currency, base_price_pkr, min_order_quantity, is_active, is_admin_suspended) "
                    "VALUES (:id, :s, :c, 'BK-SKU-1', 'Backup Transformer', 'Desc', 'unit', 'PKR', 15000.00, 1, true, false)"
                ),
                {"id": prod_id, "s": s_pid, "c": cat_id},
            )
            conn.execute(
                text(
                    "INSERT INTO inventory_records (id, product_id, available_quantity, reserved_quantity, low_stock_threshold) "
                    "VALUES (:id, :p, 85, 15, 10)"
                ),
                {"id": inv_id, "p": prod_id},
            )
            conn.execute(
                text(
                    "INSERT INTO product_pricing_tiers (id, product_id, min_quantity, max_quantity, unit_price_pkr) "
                    "VALUES (:id, :p, 10, 50, 14000.00)"
                ),
                {"id": uuid4(), "p": prod_id},
            )
            conn.execute(
                text(
                    "INSERT INTO product_images (id, product_id, storage_filename, original_filename, content_type, file_size_bytes, is_primary, sort_order) "
                    "VALUES (:id, :p, 'bk-img-1.png', 'orig.png', 'image/png', 2048, true, 0)"
                ),
                {"id": uuid4(), "p": prod_id},
            )
            conn.execute(
                text(
                    "INSERT INTO rfqs (id, rfq_number, buyer_id, supplier_id, product_id, product_name_snapshot, unit_of_measure_snapshot, requested_quantity, currency, requirements, status) "
                    "VALUES (:id, 'RFQ-BK-0001', :b, :s, :p, 'Backup Transformer', 'unit', 15, 'PKR', 'Need urgent delivery', 'ACCEPTED')"
                ),
                {"id": rfq_id, "b": b_pid, "s": s_pid, "p": prod_id},
            )
            conn.execute(
                text("INSERT INTO rfq_invited_suppliers (id, rfq_id, supplier_id) VALUES (:id, :r, :s)"),
                {"id": uuid4(), "r": rfq_id, "s": s_pid},
            )
            conn.execute(
                text(
                    "INSERT INTO quotations (id, quotation_number, rfq_id, buyer_id, supplier_id, product_id, product_name_snapshot, unit_of_measure_snapshot, quoted_quantity, unit_price_pkr, total_price_pkr, currency, delivery_lead_time_days, status) "
                    "VALUES (:id, 'QT-BK-0001', :r, :b, :s, :p, 'Backup Transformer', 'unit', 15, 14000.00, 210000.00, 'PKR', 5, 'ACCEPTED')"
                ),
                {"id": qt_id, "r": rfq_id, "b": b_pid, "s": s_pid, "p": prod_id},
            )
            conn.execute(
                text(
                    "INSERT INTO orders (id, order_number, quotation_id, rfq_id, buyer_id, supplier_id, product_id, inventory_record_id, product_name_snapshot, unit_of_measure_snapshot, ordered_quantity, unit_price_pkr, total_price_pkr, currency, delivery_lead_time_days, reserved_quantity, reservation_status, status, confirmed_at, idempotency_key) "
                    "VALUES (:id, 'ORD-BK-0001', :q, :r, :b, :s, :p, :i, 'Backup Transformer', 'unit', 15, 14000.00, 210000.00, 'PKR', 5, 15, 'RESERVED', 'CONFIRMED', :ca, 'bk-idem-1')"
                ),
                {"id": ord_id, "q": qt_id, "r": rfq_id, "b": b_pid, "s": s_pid, "p": prod_id, "i": inv_id, "ca": now},
            )
            conn.execute(
                text(
                    "INSERT INTO order_status_events (id, order_id, from_status, to_status, actor_role, actor_user_id, created_at) "
                    "VALUES (:id, :o, NULL, 'CONFIRMED', 'BUYER', :au, :ca)"
                ),
                {"id": uuid4(), "o": ord_id, "au": b_uid, "ca": now},
            )
            conn.execute(
                text(
                    "INSERT INTO rate_limit_events (scope, bucket_key, is_in_flight, expires_at) "
                    "VALUES ('login', 'ip:127.0.0.1', false, :ex)"
                ),
                {"ex": now + timedelta(minutes=15)},
            )

            before_counts = {
                tbl: conn.execute(text(f'SELECT count(*) FROM "{tbl}"')).scalar_one()
                for tbl in all_tables
            }
            category_indexes = _category_index_definitions(conn)
            assert len(category_indexes) == 2

        schema_engine.dispose()

        with tempfile.TemporaryDirectory(prefix="b2b_step5_backup_") as tmpdir:
            dump_path = Path(tmpdir) / "step5_backup.dump"
            _run_pg_backup_tool(
                pg_dump_bin, TEST_DB_URL, "--schema", schema_name, "--format=custom",
                "--no-owner", "--no-privileges", "--file", str(dump_path),
            )
            assert dump_path.exists() and dump_path.stat().st_size > 0

            # Simulate disaster loss of the schema and restore cleanly from backup archive
            with admin_engine.begin() as conn:
                conn.execute(text(f'DROP SCHEMA "{schema_name}" CASCADE'))

            _run_pg_backup_tool(
                pg_restore_bin, TEST_DB_URL, "--no-owner", "--no-privileges", "--exit-on-error", str(dump_path),
            )

        restored_engine = create_engine(strict_url, pool_pre_ping=True, future=True)
        try:
            with restored_engine.connect() as conn:
                after_counts = {
                    tbl: conn.execute(text(f'SELECT count(*) FROM "{tbl}"')).scalar_one()
                    for tbl in all_tables
                }
                assert after_counts == before_counts
                assert _category_index_definitions(conn) == category_indexes

                # Migration revision consistency
                rev = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
                assert rev == ALEMBIC_HEAD

                # Zero schema drift after restore
                ctx = MigrationContext.configure(
                    conn, opts={"compare_type": True, "compare_server_default": True}
                )
                assert compare_metadata(ctx, Base.metadata) == []

                # Business invariant: active reserved stock matches restored inventory_records
                inv_bal = conn.execute(
                    text("SELECT available_quantity, reserved_quantity FROM inventory_records WHERE id = :id"),
                    {"id": inv_id},
                ).one()
                active_sum = conn.execute(
                    text(
                        "SELECT COALESCE(SUM(reserved_quantity), 0) FROM orders "
                        "WHERE inventory_record_id = :id AND status <> 'CANCELLED' AND reservation_status = 'RESERVED'"
                    ),
                    {"id": inv_id},
                ).scalar_one()
                assert inv_bal == (85, 15)
                assert active_sum == 15

                # Uniqueness & GiST exclusion constraints remain active after restore
                with pytest.raises(IntegrityError) as duplicate_category:
                    with conn.begin_nested():
                        conn.execute(text(
                            "INSERT INTO categories (id, slug, name) "
                            "SELECT gen_random_uuid(), 'restore-test-duplicate', chr(8232) || name || chr(160) "
                            "FROM categories WHERE id = :category_id"
                        ), {"category_id": cat_id})
                assert duplicate_category.value.orig.diag.constraint_name == "uq_categories_root_normalized_name"
                with pytest.raises(IntegrityError):
                    with conn.begin_nested():
                        conn.execute(
                            text(
                                "INSERT INTO product_pricing_tiers (id, product_id, min_quantity, max_quantity, unit_price_pkr) "
                                "VALUES (:id, :p, 25, 60, 13500.00)"
                            ),
                            {"id": uuid4(), "p": prod_id},
                        )
                conn.rollback()
        finally:
            restored_engine.dispose()
    finally:
        schema_engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        admin_engine.dispose()
