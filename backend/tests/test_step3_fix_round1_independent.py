"""Step 3 Fix Round 1 Independent Re-review — Regression Tests for Confirmed Uncovered Defects.

Reproduces defects confirmed during the focused independent re-review of
`cee926b11e91a1bc0241e76dfa4bdabab7d45f74` on `hardening-step3-marketplace`:

- R1-IND-01a (Category Name Normalization Mismatch Between Python and PostgreSQL):
  Application schemas (`value.strip().lower()`) strip all whitespace (`\\t`, `\\n`, `\\r`, NBSP, spaces),
  whereas migration `0012_step3_category_uniqueness`, `Category.__table_args__`, and
  `_assert_unique_category_name_at_level()` use single-argument PostgreSQL `btrim(name)`, which strips
  ONLY ASCII space `' '` (`0x20`). Consequently:
    1. `_detect_existing_category_conflicts()` misses existing rows differing by `\\t`/`\\n` whitespace,
    2. `uq_categories_root_normalized_name` / `uq_categories_child_parent_normalized_name` permit
       `E'\\tIndustrial Boilers\\n'` alongside `'Industrial Boilers'` in PostgreSQL, and
    3. `POST /api/v1/admin/categories` with `{"name": "Industrial Boilers"}` returns `201 Created`
       even when `E'\\tIndustrial Boilers\\n'` already exists at the same level.

- R1-IND-01b (Migration 0012 Conflict Detection Race Against In-Flight Concurrent Writes):
  `0012_step3_category_uniqueness.upgrade()` runs `_detect_existing_category_conflicts()` under a plain
  `SELECT` (`ACCESS SHARE`) without first acquiring `LOCK TABLE categories IN SHARE MODE`. An in-flight
  transaction inserting a conflicting category commits *after* `_detect_existing_category_conflicts()`
  returns 0 rows, bypassing the structured conflict-detection `RuntimeError`.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import importlib.util
import os
from pathlib import Path
import time
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg import connect
import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from tests.conftest import TEST_DB_URL, TestingSessionLocal
from tests.test_step3_marketplace_hardening import _admin_headers


def _load_migration_0012():
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0012_step3_category_uniqueness.py"
    )
    spec = importlib.util.spec_from_file_location("mig_0012_r1_ind", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_r1_ind_01a_application_and_database_category_normalization_match_on_non_space_whitespace(
    client: TestClient,
    db_session: Session,
) -> None:
    """Category uniqueness and conflict detection must normalize tabs/newlines identically to Python .strip()."""
    mig_0012 = _load_migration_0012()
    adm_h = _admin_headers(client, db_session)

    legacy_id = uuid4()
    db_session.execute(
        text(
            "INSERT INTO categories (id, name, slug, parent_id, is_active) "
            "VALUES (:id, :name, :slug, NULL, true)"
        ),
        {
            "id": legacy_id,
            "name": "\tIndustrial Boilers\n",
            "slug": f"industrial-boilers-legacy-{legacy_id.hex[:6]}",
        },
    )
    db_session.commit()

    # 1. API creation of "Industrial Boilers" must recognize "\tIndustrial Boilers\n" as a duplicate (409)
    dup_res = client.post(
        "/api/v1/admin/categories",
        headers=adm_h,
        json={"name": "Industrial Boilers", "parent_id": None},
    )
    assert dup_res.status_code == 409, (
        f"Expected 409 Conflict against existing '\\tIndustrial Boilers\\n', got {dup_res.status_code}: {dup_res.text}"
    )

    # 2. Migration 0012 conflict detector must also detect tab/newline-padded duplicates
    sess = TestingSessionLocal()
    try:
        conn = sess.connection()
        conn.execute(text("DROP INDEX IF EXISTS uq_categories_root_normalized_name"))
        second_id = uuid4()
        conn.execute(
            text(
                "INSERT INTO categories (id, name, slug, parent_id, is_active) "
                "VALUES (:id, 'Industrial Boilers', :slug, NULL, true)"
            ),
            {"id": second_id, "slug": f"industrial-boilers-clean-{second_id.hex[:6]}"},
        )
        with pytest.raises(RuntimeError, match="conflicting category records already exist"):
            mig_0012._detect_existing_category_conflicts(conn)
    finally:
        sess.rollback()
        sess.close()


def test_r1_ind_01b_migration_0012_locks_categories_before_conflict_detection_against_concurrent_writes(
    db_session: Session,
) -> None:
    """Migration 0012 must lock `categories` before running `_detect_existing_category_conflicts`
    so an in-flight concurrent duplicate insert cannot bypass structured conflict reporting."""
    db_session.rollback()
    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", TEST_DB_URL.replace("%", "%%"))

    dsn = make_url(TEST_DB_URL).set(drivername="postgresql").render_as_string(hide_password=False)
    id_existing = uuid4()
    id_inflight = uuid4()

    orig_db_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = TEST_DB_URL
    try:
        command.downgrade(cfg, "0011_step2_security_hardening")

        with connect(dsn, autocommit=True) as setup_conn:
            setup_conn.execute(
                "INSERT INTO categories (id, name, slug, parent_id, is_active) VALUES (%s, %s, %s, NULL, true)",
                (id_existing, "Concurrent Mig Turbines", f"conc-mig-turbines-1-{id_existing.hex[:6]}"),
            )

        with connect(dsn) as writer_conn, ThreadPoolExecutor(max_workers=1) as pool:
            # Start an uncommitted duplicate insert BEFORE migration 0012 begins
            writer_conn.execute(
                "INSERT INTO categories (id, name, slug, parent_id, is_active) VALUES (%s, %s, %s, NULL, true)",
                (id_inflight, "  concurrent mig turbines  ", f"conc-mig-turbines-2-{id_inflight.hex[:6]}"),
            )

            mig_future = pool.submit(command.upgrade, cfg, "head")
            time.sleep(0.25)
            writer_conn.commit()

            with pytest.raises(RuntimeError, match="conflicting category records already exist"):
                mig_future.result(timeout=15)

        with connect(dsn, autocommit=True) as check_conn:
            rev = check_conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            assert rev == "0011_step2_security_hardening"
            rows = check_conn.execute(
                "SELECT COUNT(*) FROM categories WHERE id IN (%s, %s)",
                (id_existing, id_inflight),
            ).fetchone()[0]
            assert rows == 2
    finally:
        with connect(dsn, autocommit=True) as cleanup_conn:
            cleanup_conn.execute(
                "DELETE FROM categories WHERE id IN (%s, %s)",
                (id_existing, id_inflight),
            )
        command.upgrade(cfg, "head")
        if orig_db_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = orig_db_url
