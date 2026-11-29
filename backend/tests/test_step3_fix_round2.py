"""Hardening Step 3 Fix Round 2 — Category Normalization Parity & Migration Isolation Tests."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.conftest import TestingSessionLocal
from tests.test_step3_marketplace_hardening import _admin_headers


def _load_migration_0012():
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0012_step3_category_uniqueness.py"
    )
    spec = importlib.util.spec_from_file_location("mig_0012_r2", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_step3_r2_unicode_and_control_whitespace_variants_enforced_in_api_and_db(
    client: TestClient,
    db_session: Session,
) -> None:
    """Spaces, tabs, newlines, NBSP (U+00A0), and ideographic space (U+3000) normalize identically
    in both Python API validation and PostgreSQL unique indexes (root & child), while allowing
    same-name subcategories under different parents."""
    adm_h = _admin_headers(client, db_session)

    p1 = client.post("/api/v1/admin/categories", headers=adm_h, json={"name": "R2 Thermal Systems"})
    p2 = client.post("/api/v1/admin/categories", headers=adm_h, json={"name": "R2 Cooling Systems"})
    assert p1.status_code == 201 and p2.status_code == 201

    # API rejects Unicode/control whitespace duplicates on root
    for variant in (
        "\tR2 Thermal Systems\n",
        "\u00a0r2 thermal systems\u3000",
        " \r\n R2 THERMAL SYSTEMS \t ",
    ):
        res = client.post("/api/v1/admin/categories", headers=adm_h, json={"name": variant})
        assert res.status_code == 409, f"Expected 409 for {variant!r}, got {res.status_code}"

    # Direct DB insert of NBSP/tab-padded duplicate root is rejected by uq_categories_root_normalized_name
    sess = TestingSessionLocal()
    try:
        with pytest.raises(IntegrityError):
            sess.execute(
                text(
                    "INSERT INTO categories (id, name, slug, parent_id, is_active) "
                    "VALUES (:id, :name, :slug, NULL, true)"
                ),
                {"id": uuid4(), "name": "\u00a0\tR2 Thermal Systems\n\u3000", "slug": f"r2-dup-{uuid4().hex[:6]}"},
            )
            sess.commit()
    finally:
        sess.rollback()
        sess.close()

    # Same-name subcategories under different parents succeed, while whitespace variant under same parent fails 409
    c1 = client.post(
        "/api/v1/admin/categories",
        headers=adm_h,
        json={"name": "Heat Exchangers", "parent_id": p1.json()["id"]},
    )
    c2 = client.post(
        "/api/v1/admin/categories",
        headers=adm_h,
        json={"name": "Heat Exchangers", "parent_id": p2.json()["id"]},
    )
    assert c1.status_code == 201 and c2.status_code == 201
    dup_child = client.post(
        "/api/v1/admin/categories",
        headers=adm_h,
        json={"name": "\u00a0heat exchangers\t\n", "parent_id": p1.json()["id"]},
    )
    assert dup_child.status_code == 409


def test_step3_r2_migration_0012_requires_read_committed_isolation() -> None:
    """Migration 0012 refuses non-READ COMMITTED isolation so snapshots after LOCK TABLE stay current."""
    mig_0012 = _load_migration_0012()
    sess = TestingSessionLocal()
    try:
        conn = sess.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        with pytest.raises(RuntimeError, match="requires READ COMMITTED isolation"):
            mig_0012._assert_read_committed_isolation(conn)
    finally:
        sess.rollback()
        sess.close()
