"""Hardening Step 3 Fix Round 1 — Comprehensive Backend Regression Suite.

Covers:
- STEP3-IND-01:
  - Concurrent duplicate root category creation under READ COMMITTED and REPEATABLE READ
  - Concurrent duplicate subcategory creation under the same parent
  - Concurrent same-name subcategory creation under different parents under REPEATABLE READ (savepoint slug retry)
  - Migration 0012 pre-apply conflict detection (fails loudly without modifying/deleting existing rows)
- MKT-03 expanded:
  - Explicit `null` rejected (422) for ALL TEN non-nullable fields of `ProductUpdateRequest`
- Additional functional gaps:
  - Explicit `null` rejected (422) for required `SupplierProfileUpdateRequest` (`full_name`, `company_name`)
    and `CategoryUpdateRequest` (`name`, `is_active`), while optional fields clear cleanly and omitted fields persist.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import importlib.util
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import Category
from app.schemas.marketplace import CategoryCreateRequest
from app.services import marketplace_service
from tests.conftest import TestingSessionLocal
from tests.test_step3_marketplace_hardening import (
    _admin_headers,
    _create_product,
    _register_supplier,
    _seeded_category_pair,
)


def _load_migration_0012_module():
    mig_path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0012_step3_category_uniqueness.py"
    )
    spec = importlib.util.spec_from_file_location("mig_0012_step3", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_step3_r1_concurrent_duplicate_root_creation_read_committed_and_repeatable_read(
    client: TestClient,
    db_session: Session,
) -> None:
    """Exactly one concurrent root category creation succeeds; the other returns 409 at-level conflict."""
    for isolation, base_name in (
        ("READ COMMITTED", "Concurrent Root RC"),
        ("REPEATABLE READ", "Concurrent Root RR"),
    ):
        def _worker(name_variant: str, iso: str):
            sess = TestingSessionLocal()
            try:
                sess.connection(execution_options={"isolation_level": iso})
                sess.execute(select(Category.id).limit(1))
                return marketplace_service.create_category(
                    sess,
                    CategoryCreateRequest(name=name_variant, parent_id=None),
                )
            finally:
                sess.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_worker, base_name, isolation)
            f2 = pool.submit(_worker, f"  {base_name.lower()}  ", isolation)
            outcomes = []
            for fut in (f1, f2):
                try:
                    outcomes.append(("ok", fut.result()))
                except HTTPException as exc:
                    outcomes.append(("err", exc))

        oks = [o for o in outcomes if o[0] == "ok"]
        errs = [o for o in outcomes if o[0] == "err"]
        assert len(oks) == 1, f"[{isolation}] Expected 1 success, got {outcomes}"
        assert len(errs) == 1, f"[{isolation}] Expected 1 conflict, got {outcomes}"
        assert errs[0][1].status_code == 409
        assert "already exists at this level" in str(errs[0][1].detail).lower()

        db_session.expire_all()
        cnt = db_session.scalar(
            select(func.count(Category.id)).where(
                Category.parent_id.is_(None),
                func.lower(func.btrim(Category.name)) == base_name.lower(),
            )
        )
        assert cnt == 1


def test_step3_r1_concurrent_same_parent_subcategory_collision_and_cross_parent_repeatable_read(
    client: TestClient,
    db_session: Session,
) -> None:
    """Same-parent concurrent duplicate subcategories return 409; different-parent same-name
    subcategories under REPEATABLE READ both succeed with distinct slugs."""
    adm_h = _admin_headers(client, db_session)
    p1 = client.post("/api/v1/admin/categories", headers=adm_h, json={"name": "R1 Parent Alpha"})
    p2 = client.post("/api/v1/admin/categories", headers=adm_h, json={"name": "R1 Parent Beta"})
    assert p1.status_code == 201 and p2.status_code == 201
    p1_id = UUID(p1.json()["id"])
    p2_id = UUID(p2.json()["id"])

    # 1. Same parent collision under REPEATABLE READ -> 1 succeeds, 1 returns 409
    s1 = TestingSessionLocal()
    s2 = TestingSessionLocal()
    try:
        s1.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        s2.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        s1.execute(select(Category.id).limit(1))
        s2.execute(select(Category.id).limit(1))

        created = marketplace_service.create_category(
            s1, CategoryCreateRequest(name="Ball Bearings", parent_id=p1_id)
        )
        assert created.parent_id == p1_id

        with pytest.raises(HTTPException) as exc_info:
            marketplace_service.create_category(
                s2, CategoryCreateRequest(name="  ball bearings  ", parent_id=p1_id)
            )
        assert exc_info.value.status_code == 409
        assert "already exists at this level" in str(exc_info.value.detail).lower()
    finally:
        s1.close()
        s2.close()

    # 2. Cross-parent same name under REPEATABLE READ -> BOTH succeed with distinct slugs
    s3 = TestingSessionLocal()
    s4 = TestingSessionLocal()
    try:
        s3.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        s4.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        s3.execute(select(Category.id).limit(1))
        s4.execute(select(Category.id).limit(1))

        res_a = marketplace_service.create_category(
            s3, CategoryCreateRequest(name="Roller Chains", parent_id=p1_id)
        )
        res_b = marketplace_service.create_category(
            s4, CategoryCreateRequest(name="Roller Chains", parent_id=p2_id)
        )
        assert res_a.parent_id == p1_id
        assert res_b.parent_id == p2_id
        assert res_a.slug != res_b.slug
    finally:
        s3.close()
        s4.close()


def test_step3_r1_migration_0012_detects_existing_conflicts_without_mutating_data(
    db_session: Session,
) -> None:
    """Migration 0012 conflict detector must raise RuntimeError when duplicate normalized rows exist
    and must NEVER silently delete, rename, or merge existing categories."""
    mig_0012 = _load_migration_0012_module()
    sess = TestingSessionLocal()
    try:
        conn = sess.connection()
        # Temporarily drop the new index inside an uncommitted transaction to simulate legacy pre-0012 data
        conn.execute(text("DROP INDEX IF EXISTS uq_categories_root_normalized_name"))
        id1, id2 = uuid4(), uuid4()
        conn.execute(
            text(
                "INSERT INTO categories (id, name, slug, parent_id, is_active) VALUES "
                "(:id1, 'Legacy Valves', :s1, NULL, true), "
                "(:id2, '  legacy valves ', :s2, NULL, true)"
            ),
            {"id1": id1, "s1": f"legacy-valves-{id1.hex[:6]}", "id2": id2, "s2": f"legacy-valves-{id2.hex[:6]}"},
        )

        with pytest.raises(RuntimeError, match="conflicting category records already exist"):
            mig_0012._detect_existing_category_conflicts(conn)

        # Verify both conflicting rows remain completely untouched (no silent delete/rename/merge)
        remaining = conn.execute(
            text("SELECT name FROM categories WHERE id IN (:id1, :id2) ORDER BY name"),
            {"id1": id1, "id2": id2},
        ).scalars().all()
        assert remaining == ["  legacy valves ", "Legacy Valves"]
    finally:
        sess.rollback()
        sess.close()


def test_step3_r1_product_update_rejects_explicit_null_on_all_ten_non_nullable_fields(
    client: TestClient,
    db_session: Session,
) -> None:
    """MKT-03 complete coverage: every non-nullable field on ProductUpdateRequest rejects explicit null with 422."""
    sup = _register_supplier(client, "step3.r1.all10@example.com", "All Ten Nulls Co")
    headers = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id, sub_id = _seeded_category_pair(db_session)
    prod = _create_product(client, headers, cat_id, subcategory_id=sub_id, sku="ALL-TEN-01")
    url = f"/api/v1/supplier/products/{prod['id']}"

    all_ten_non_nullable = (
        "name",
        "description",
        "category_id",
        "unit_of_measure",
        "base_price_pkr",
        "min_order_quantity",
        "is_active",
        "available_quantity",
        "low_stock_threshold",
        "pricing_tiers",
    )
    for field_name in all_ten_non_nullable:
        res = client.put(url, headers=headers, json={field_name: None})
        assert res.status_code == 422, f"Expected 422 for {{{field_name!r}: None}}, got {res.status_code}: {res.text}"

    # Verify original product data was never partially modified
    fetched = client.get(url, headers=headers)
    assert fetched.status_code == 200
    assert fetched.json()["name"] == prod["name"]
    assert fetched.json()["sku"] == "ALL-TEN-01"


def test_step3_r1_explicit_null_guards_on_required_supplier_profile_and_category_fields(
    client: TestClient,
    db_session: Session,
) -> None:
    """Required supplier profile fields (full_name, company_name) and category fields (name, is_active)
    reject explicit null with 422 while preserving omitted fields and clearable optional fields."""
    sup = _register_supplier(client, "step3.r1.reqnull@example.com", "Required Null Co")
    sup_h = {"Authorization": f"Bearer {sup['access_token']}"}
    adm_h = _admin_headers(client, db_session)

    # Supplier profile required fields reject explicit null
    assert client.put("/api/v1/supplier/profile", headers=sup_h, json={"full_name": None}).status_code == 422
    assert client.put("/api/v1/supplier/profile", headers=sup_h, json={"company_name": None}).status_code == 422

    # Omitted required fields + explicit null on optional contact_email still succeed
    set_email = client.put("/api/v1/supplier/profile", headers=sup_h, json={"contact_email": "ops@reqnull.example.com"})
    assert set_email.status_code == 200
    clear_email = client.put("/api/v1/supplier/profile", headers=sup_h, json={"contact_email": None})
    assert clear_email.status_code == 200
    assert clear_email.json()["contact_email"] is None
    assert clear_email.json()["company_name"] == "Required Null Co"

    # Category required fields reject explicit null while description remains clearable
    cat = client.post(
        "/api/v1/admin/categories",
        headers=adm_h,
        json={"name": "R1 Null Check Cat", "description": "Initial desc"},
    )
    assert cat.status_code == 201
    cat_id = cat.json()["id"]

    assert client.put(f"/api/v1/admin/categories/{cat_id}", headers=adm_h, json={"name": None}).status_code == 422
    assert client.put(f"/api/v1/admin/categories/{cat_id}", headers=adm_h, json={"is_active": None}).status_code == 422

    clear_desc = client.put(f"/api/v1/admin/categories/{cat_id}", headers=adm_h, json={"description": None})
    assert clear_desc.status_code == 200
    assert clear_desc.json()["description"] is None
    assert clear_desc.json()["name"] == "R1 Null Check Cat"
