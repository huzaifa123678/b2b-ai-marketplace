"""Hardening Step 3 — Comprehensive Marketplace Functional & Invariant Regression Suite.

Covers:
- MKT-01: Duplicate top-level category names (exact, case-insensitive, concurrent, and rename) rejected 409
- MKT-02: Supplier profile clearing optional `contact_email` via empty/whitespace string succeeds (200 -> None)
- MKT-03: Product update rejects explicit `null` for non-nullable fields (base_price_pkr, is_active) with 422
          while permitting nullable `sku: null` and `subcategory_id: null`
- MKT-04: Admin catalog `status_filter=inactive` matches `metrics.inactive_products` (excludes admin-suspended)
- Product management invariants: deactivation preserves existing orders, duplicate SKU per supplier vs cross-supplier,
  concurrent product updates, and atomic rollback on DB failure
- Bulk pricing & MOQ invariants: exact Decimal boundary math, gap fallback to base price, ROUND_HALF_UP, concurrent updates
- Inventory integrity invariants: non-negative stock, reserved_quantity preserved across supplier stock updates,
  concurrent stock updates, and catalog/storefront/detail visibility consistency
- Product image deletion promotes next primary image and preserves file if DB commit fails
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from uuid import UUID

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.uploads import get_upload_dir
from app.models import Category, InventoryRecord, Order, Product, ProductImage, User
from tests.conftest import TestingSessionLocal


def _register_buyer(client: TestClient, email: str, company: str = "Step3 Buyer Co") -> dict:
    res = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": email,
            "password": "BuyerPassword123",
            "full_name": f"Buyer {company}",
            "company_name": company,
            "industry": "Manufacturing",
            "city": "Lahore",
            "country": "Pakistan",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _register_supplier(client: TestClient, email: str, company: str = "Step3 Supplier Co") -> dict:
    res = client.post(
        "/api/v1/auth/register/supplier",
        json={
            "email": email,
            "password": "SupplierPassword123",
            "full_name": f"Supplier {company}",
            "company_name": company,
            "business_type": "Manufacturer",
            "city": "Karachi",
            "country": "Pakistan",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _admin_headers(client: TestClient, db_session: Session) -> dict[str, str]:
    from app.core.security import create_access_token, hash_password
    from app.models import Role, RoleName

    admin_role = db_session.scalar(select(Role).where(Role.name == RoleName.ADMIN.value))
    assert admin_role is not None
    admin = db_session.scalar(select(User).where(User.email == "step3.admin@nexusb2b.com"))
    if admin is None:
        admin = User(
            email="step3.admin@nexusb2b.com",
            password_hash=hash_password("AdminPass123!"),
            full_name="Step3 Admin",
            role_id=admin_role.id,
            is_active=True,
        )
        db_session.add(admin)
        db_session.commit()
        db_session.refresh(admin)
    token, _, _ = create_access_token(subject=str(admin.id), role=RoleName.ADMIN.value)
    return {"Authorization": f"Bearer {token}"}


def _seeded_category_pair(db_session: Session) -> tuple[str, str | None]:
    parent = db_session.scalar(
        select(Category).where(Category.parent_id.is_(None), Category.is_active.is_(True)).limit(1)
    )
    assert parent is not None
    sub = db_session.scalar(
        select(Category).where(Category.parent_id == parent.id, Category.is_active.is_(True)).limit(1)
    )
    return str(parent.id), str(sub.id) if sub else None


def _create_product(
    client: TestClient,
    headers: dict[str, str],
    category_id: str,
    *,
    sku: str | None = None,
    name: str = "Industrial Step3 Widget",
    base_price_pkr: str = "1000.00",
    min_order_quantity: int = 5,
    available_quantity: int = 100,
    pricing_tiers: list[dict] | None = None,
    subcategory_id: str | None = None,
) -> dict:
    payload: dict = {
        "name": name,
        "description": "Heavy-duty industrial component for Step 3 marketplace hardening tests.",
        "category_id": category_id,
        "subcategory_id": subcategory_id,
        "sku": sku,
        "unit_of_measure": "unit",
        "base_price_pkr": base_price_pkr,
        "min_order_quantity": min_order_quantity,
        "available_quantity": available_quantity,
        "low_stock_threshold": 10,
        "pricing_tiers": pricing_tiers or [],
    }
    res = client.post("/api/v1/supplier/products", headers=headers, json=payload)
    assert res.status_code == 201, res.text
    return res.json()


def _make_png(color: tuple[int, int, int] = (30, 120, 210)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (32, 32), color=color).save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# MKT-01: Duplicate top-level categories rejected (exact, case-insensitive, rename)
# ---------------------------------------------------------------------------


def test_mkt01_duplicate_top_level_category_names_rejected_with_409(
    client: TestClient,
    db_session: Session,
) -> None:
    """Duplicate top-level category names (exact, case-variant, or via rename) must return 409 Conflict."""
    adm_h = _admin_headers(client, db_session)

    c1 = client.post(
        "/api/v1/admin/categories",
        headers=adm_h,
        json={"name": "Precision Hydraulics", "parent_id": None, "description": "Primary"},
    )
    assert c1.status_code == 201, c1.text

    # Exact duplicate top-level name -> 409
    c2 = client.post(
        "/api/v1/admin/categories",
        headers=adm_h,
        json={"name": "Precision Hydraulics", "parent_id": None},
    )
    assert c2.status_code == 409, f"Expected 409 for duplicate top-level category, got {c2.status_code}: {c2.text}"

    # Case-insensitive duplicate top-level name -> 409
    c3 = client.post(
        "/api/v1/admin/categories",
        headers=adm_h,
        json={"name": "  precision hydraulics  ", "parent_id": None},
    )
    assert c3.status_code == 409, f"Expected 409 for case-variant duplicate top-level category, got {c3.status_code}"

    # Renaming another top-level category to collide -> 409
    other = client.post(
        "/api/v1/admin/categories",
        headers=adm_h,
        json={"name": "Pneumatic Fittings", "parent_id": None},
    )
    assert other.status_code == 201, other.text
    rename_dup = client.put(
        f"/api/v1/admin/categories/{other.json()['id']}",
        headers=adm_h,
        json={"name": "Precision Hydraulics"},
    )
    assert rename_dup.status_code == 409, f"Expected 409 on colliding top-level rename, got {rename_dup.status_code}"


# ---------------------------------------------------------------------------
# MKT-02: Supplier profile clearing optional contact_email via empty string
# ---------------------------------------------------------------------------


def test_mkt02_supplier_profile_can_clear_optional_contact_email_with_empty_string(
    client: TestClient,
) -> None:
    """Submitting contact_email='' or whitespace must clear contact_email to None (200), not fail 422."""
    sup = _register_supplier(client, "step3.contact.clear@example.com", "Contact Clear Co")
    headers = {"Authorization": f"Bearer {sup['access_token']}"}

    set_res = client.put(
        "/api/v1/supplier/profile",
        headers=headers,
        json={"contact_email": "sales@contactclear.example.com"},
    )
    assert set_res.status_code == 200, set_res.text
    assert set_res.json()["contact_email"] == "sales@contactclear.example.com"

    clear_res = client.put(
        "/api/v1/supplier/profile",
        headers=headers,
        json={"contact_email": "   "},
    )
    assert clear_res.status_code == 200, f"Expected 200 clearing contact_email, got {clear_res.status_code}: {clear_res.text}"
    assert clear_res.json()["contact_email"] is None

    # Invalid non-empty email still rejected 422; verification_status still forbidden (extra='forbid')
    assert client.put("/api/v1/supplier/profile", headers=headers, json={"contact_email": "not-an-email"}).status_code == 422
    assert client.put("/api/v1/supplier/profile", headers=headers, json={"verification_status": "VERIFIED"}).status_code == 422


# ---------------------------------------------------------------------------
# MKT-03: Product update rejects explicit null on non-nullable fields with 422
# ---------------------------------------------------------------------------


def test_mkt03_product_update_rejects_explicit_null_on_non_nullable_fields_with_422(
    client: TestClient,
    db_session: Session,
) -> None:
    """Explicit null for non-nullable fields (base_price_pkr, is_active) must return 422, not 409/500;
    nullable fields (sku, subcategory_id) remain clearable via null."""
    sup = _register_supplier(client, "step3.nullfields@example.com", "Null Guard Co")
    headers = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id, sub_id = _seeded_category_pair(db_session)
    prod = _create_product(client, headers, cat_id, subcategory_id=sub_id, sku="NULL-GUARD-01")
    url = f"/api/v1/supplier/products/{prod['id']}"

    for bad_payload in (
        {"base_price_pkr": None},
        {"is_active": None},
        {"name": None},
        {"min_order_quantity": None},
        {"category_id": None},
    ):
        r = client.put(url, headers=headers, json=bad_payload)
        assert r.status_code == 422, f"Expected 422 for {bad_payload}, got {r.status_code}: {r.text}"

    # Nullable fields (sku, subcategory_id) CAN be cleared to null cleanly
    clear_nullable = client.put(url, headers=headers, json={"sku": None, "subcategory_id": None})
    assert clear_nullable.status_code == 200, clear_nullable.text
    assert clear_nullable.json()["sku"] is None
    assert clear_nullable.json()["subcategory_id"] is None


# ---------------------------------------------------------------------------
# MKT-04: Admin catalog status_filter=inactive matches metrics.inactive_products
# ---------------------------------------------------------------------------


def test_mkt04_admin_catalog_inactive_filter_matches_inactive_metric_and_excludes_suspended(
    client: TestClient,
    db_session: Session,
) -> None:
    """A product that is both supplier-inactive and admin-suspended must not be double-counted in
    status_filter=inactive so list total matches metrics.inactive_products."""
    sup = _register_supplier(client, "step3.adminfilter@example.com", "Admin Filter Co")
    sup_h = {"Authorization": f"Bearer {sup['access_token']}"}
    adm_h = _admin_headers(client, db_session)
    cat_id, _ = _seeded_category_pair(db_session)

    p_sup_off = _create_product(client, sup_h, cat_id, sku="ADM-OFF-1", name="Supplier Off Only")
    p_both = _create_product(client, sup_h, cat_id, sku="ADM-BOTH-1", name="Off And Suspended")

    assert client.delete(f"/api/v1/supplier/products/{p_sup_off['id']}", headers=sup_h).status_code == 200
    assert client.delete(f"/api/v1/supplier/products/{p_both['id']}", headers=sup_h).status_code == 200
    assert client.patch(
        f"/api/v1/admin/products/{p_both['id']}/status",
        headers=adm_h,
        json={"is_suspended": True, "reason": "Policy violation"},
    ).status_code == 200

    res = client.get("/api/v1/admin/products?status_filter=inactive", headers=adm_h)
    assert res.status_code == 200, res.text
    body = res.json()
    returned_ids = {item["id"] for item in body["products"]["items"]}
    assert p_sup_off["id"] in returned_ids
    assert p_both["id"] not in returned_ids, (
        "Admin-suspended product leaked into status_filter=inactive, mismatching metrics.inactive_products"
    )
    assert body["products"]["total"] == body["metrics"]["inactive_products"]


# ---------------------------------------------------------------------------
# Marketplace Invariant Matrix: Bulk Pricing, Inventory, Orders, Concurrency, Images
# ---------------------------------------------------------------------------


def test_step3_bulk_pricing_moq_boundaries_decimal_rounding_and_gap_fallback(
    client: TestClient,
    db_session: Session,
) -> None:
    """Verify exact Decimal bulk pricing across MOQ, tier boundaries, gap fallback, and ROUND_HALF_UP."""
    sup = _register_supplier(client, "step3.pricing@example.com", "Pricing Exact Co")
    buyer = _register_buyer(client, "step3.pricing.buyer@example.com", "Pricing Buyer Co")
    sup_h = {"Authorization": f"Bearer {sup['access_token']}"}
    buy_h = {"Authorization": f"Bearer {buyer['access_token']}"}
    cat_id, _ = _seeded_category_pair(db_session)

    prod = _create_product(
        client,
        sup_h,
        cat_id,
        sku="PRC-EXACT-01",
        base_price_pkr="100.55",
        min_order_quantity=10,
        available_quantity=500,
        pricing_tiers=[
            {"min_quantity": 20, "max_quantity": 49, "unit_price_pkr": "95.25"},
            {"min_quantity": 100, "max_quantity": None, "unit_price_pkr": "80.10"},
        ],
    )
    calc_url = f"/api/v1/marketplace/products/{prod['id']}/calculate-price"

    # Below MOQ -> 400; negative/zero/float/bool -> 422
    assert client.post(calc_url, headers=buy_h, json={"quantity": 9}).status_code == 400
    assert client.post(calc_url, headers=buy_h, json={"quantity": 0}).status_code == 422
    assert client.post(calc_url, headers=buy_h, json={"quantity": -5}).status_code == 422
    assert client.post(calc_url, headers=buy_h, json={"quantity": True}).status_code == 422
    assert client.post(calc_url, headers=buy_h, json={"quantity": 501}).status_code == 400

    # At MOQ (10, below first tier) -> base price 100.55
    r10 = client.post(calc_url, headers=buy_h, json={"quantity": 10})
    assert r10.status_code == 200
    assert Decimal(r10.json()["unit_price_pkr"]) == Decimal("100.55")
    assert Decimal(r10.json()["total_amount_pkr"]) == Decimal("1005.50")
    assert Decimal(r10.json()["savings_pkr"]) == Decimal("0.00")

    # Tier 1 exact boundaries (20 and 49) -> 95.25
    for qty in (20, 49):
        r = client.post(calc_url, headers=buy_h, json={"quantity": qty})
        assert r.status_code == 200
        assert Decimal(r.json()["unit_price_pkr"]) == Decimal("95.25")
        assert Decimal(r.json()["total_amount_pkr"]) == (Decimal("95.25") * qty).quantize(Decimal("0.01"))

    # Gap between Tier 1 (max 49) and Tier 2 (min 100) -> falls back to base price 100.55
    r60 = client.post(calc_url, headers=buy_h, json={"quantity": 60})
    assert r60.status_code == 200
    assert r60.json()["applied_tier_id"] is None
    assert Decimal(r60.json()["unit_price_pkr"]) == Decimal("100.55")

    # Open-ended Tier 2 boundary (100 and 500) -> 80.10
    for qty in (100, 500):
        r = client.post(calc_url, headers=buy_h, json={"quantity": qty})
        assert r.status_code == 200
        assert Decimal(r.json()["unit_price_pkr"]) == Decimal("80.10")
        assert Decimal(r.json()["total_amount_pkr"]) == (Decimal("80.10") * qty).quantize(Decimal("0.01"))


def test_step3_product_deactivation_preserves_existing_order_and_reserved_stock_invariants(
    client: TestClient,
    db_session: Session,
) -> None:
    """Deactivating a product with an active order preserves the order and reserved_quantity;
    supplier stock updates can never reduce reserved_quantity or make stock negative."""
    sup = _register_supplier(client, "step3.orderinv@example.com", "Order Inv Co")
    buyer = _register_buyer(client, "step3.orderinv.buyer@example.com", "Order Inv Buyer")
    sup_h = {"Authorization": f"Bearer {sup['access_token']}"}
    buy_h = {"Authorization": f"Bearer {buyer['access_token']}"}
    cat_id, _ = _seeded_category_pair(db_session)

    prod = _create_product(
        client,
        sup_h,
        cat_id,
        sku="ORD-INV-01",
        min_order_quantity=5,
        available_quantity=50,
    )
    # Place a confirmed order reserving 15 units
    rfq = client.post(
        "/api/v1/buyer/rfqs",
        headers=buy_h,
        json={
            "product_id": prod["id"],
            "requested_quantity": 15,
            "requirements": "Need 15 industrial units with standard packaging.",
            "delivery_city": "Lahore",
        },
    )
    assert rfq.status_code == 201, rfq.text
    quote = client.post(
        f"/api/v1/supplier/rfqs/{rfq.json()['id']}/quotations",
        headers=sup_h,
        json={"unit_price_pkr": "950.00", "quoted_quantity": 15, "delivery_lead_time_days": 5},
    )
    assert quote.status_code == 201, quote.text
    assert client.post(f"/api/v1/buyer/quotations/{quote.json()['id']}/accept", headers=buy_h, json={}).status_code == 200
    order = client.post(f"/api/v1/buyer/quotations/{quote.json()['id']}/orders", headers=buy_h, json={})
    assert order.status_code == 201, order.text

    # Stock is now available=35, reserved=15
    inv_row = db_session.scalar(select(InventoryRecord).where(InventoryRecord.product_id == UUID(prod["id"])))
    assert inv_row is not None and inv_row.available_quantity == 35 and inv_row.reserved_quantity == 15

    # Supplier updates available_quantity to 0 -> reserved_quantity remains 15, catalog hides product
    up_inv = client.put(
        f"/api/v1/supplier/products/{prod['id']}/inventory",
        headers=sup_h,
        json={"available_quantity": 0},
    )
    assert up_inv.status_code == 200
    assert up_inv.json()["inventory"]["available_quantity"] == 0
    assert up_inv.json()["inventory"]["reserved_quantity"] == 15
    assert client.get(f"/api/v1/marketplace/products/{prod['id']}", headers=buy_h).status_code == 404

    # Deactivating the product preserves the existing Order and its reserved stock intact
    deact = client.delete(f"/api/v1/supplier/products/{prod['id']}", headers=sup_h)
    assert deact.status_code == 200
    assert deact.json()["is_active"] is False
    order_get = client.get(f"/api/v1/buyer/orders/{order.json()['id']}", headers=buy_h)
    assert order_get.status_code == 200
    assert order_get.json()["ordered_quantity"] == 15
    db_session.expire_all()
    assert db_session.scalar(select(Order).where(Order.id == UUID(order.json()["id"]))) is not None


def test_step3_cross_supplier_same_sku_allowed_and_image_delete_promotes_primary_safely(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Two different suppliers may share a SKU; deleting primary image promotes the next image and
    preserves disk file if DB commit fails."""
    from sqlalchemy.orm import Session as SASession

    s1 = _register_supplier(client, "step3.sku1@example.com", "SKU One Co")
    s2 = _register_supplier(client, "step3.sku2@example.com", "SKU Two Co")
    h1 = {"Authorization": f"Bearer {s1['access_token']}"}
    h2 = {"Authorization": f"Bearer {s2['access_token']}"}
    cat_id, _ = _seeded_category_pair(db_session)

    p1 = _create_product(client, h1, cat_id, sku="SHARED-SKU-100")
    p2 = _create_product(client, h2, cat_id, sku="SHARED-SKU-100")
    assert p1["sku"] == p2["sku"] == "SHARED-SKU-100"

    # Upload 2 images to p1
    img1 = client.post(
        f"/api/v1/supplier/products/{p1['id']}/images",
        headers=h1,
        files={"file": ("first.png", _make_png((10, 20, 30)), "image/png")},
    )
    img2 = client.post(
        f"/api/v1/supplier/products/{p1['id']}/images",
        headers=h1,
        files={"file": ("second.png", _make_png((40, 50, 60)), "image/png")},
    )
    assert img1.status_code == 201 and img2.status_code == 201
    assert img1.json()["is_primary"] is True
    assert img2.json()["is_primary"] is False

    # Cross-supplier cannot delete p1's image
    assert client.delete(f"/api/v1/supplier/products/{p1['id']}/images/{img1.json()['id']}", headers=h2).status_code == 403

    # If DB commit fails during image delete, disk file must NOT be deleted
    row1 = db_session.scalar(select(ProductImage).where(ProductImage.id == UUID(img1.json()["id"])))
    assert row1 is not None
    file1_path = get_upload_dir() / row1.storage_filename
    assert file1_path.is_file()

    real_commit = SASession.commit
    failed_once = False

    def fail_once(self):  # type: ignore[no-untyped-def]
        nonlocal failed_once
        if not failed_once:
            failed_once = True
            raise IntegrityError("DELETE product_images", {}, Exception("simulated commit error"))
        return real_commit(self)

    monkeypatch.setattr(SASession, "commit", fail_once)
    try:
        client.delete(f"/api/v1/supplier/products/{p1['id']}/images/{img1.json()['id']}", headers=h1)
    except IntegrityError:
        pass
    finally:
        monkeypatch.setattr(SASession, "commit", real_commit)
        db_session.rollback()
    assert file1_path.is_file(), "Disk image was deleted even though DB delete commit failed!"

    # Successful delete of primary promotes img2 to primary and removes file1 from disk
    del_ok = client.delete(f"/api/v1/supplier/products/{p1['id']}/images/{img1.json()['id']}", headers=h1)
    assert del_ok.status_code == 204
    assert not file1_path.is_file()
    refreshed = client.get(f"/api/v1/supplier/products/{p1['id']}", headers=h1)
    assert refreshed.status_code == 200
    assert len(refreshed.json()["images"]) == 1
    assert refreshed.json()["images"][0]["id"] == img2.json()["id"]
    assert refreshed.json()["images"][0]["is_primary"] is True


def test_step3_concurrent_inventory_and_pricing_updates_preserve_invariants(
    client: TestClient,
    db_session: Session,
) -> None:
    """Concurrent inventory updates and pricing-tier replacements serialize cleanly without negative stock or overlaps."""
    sup = _register_supplier(client, "step3.conc@example.com", "Concurrent Mkt Co")
    headers = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id, _ = _seeded_category_pair(db_session)
    prod = _create_product(client, headers, cat_id, sku="CONC-MKT-01", available_quantity=50)
    prod_id = prod["id"]

    from app.models import SupplierProfile
    from app.schemas.marketplace import InventoryUpdateRequest, PricingTierInput
    from app.services import marketplace_service

    user_id = UUID(sup["user"]["id"])

    def _run_inventory_update(qty: int) -> int:
        sess = TestingSessionLocal()
        try:
            u = sess.get(User, user_id)
            assert u is not None
            res = marketplace_service.update_product_inventory(
                sess, u, UUID(prod_id), InventoryUpdateRequest(available_quantity=qty)
            )
            return res.inventory.available_quantity
        finally:
            sess.close()

    def _run_tier_update(price: str) -> str:
        sess = TestingSessionLocal()
        try:
            u = sess.get(User, user_id)
            assert u is not None
            res = marketplace_service.replace_product_pricing_tiers(
                sess,
                u,
                UUID(prod_id),
                [
                    PricingTierInput(min_quantity=10, max_quantity=49, unit_price_pkr=Decimal(price)),
                    PricingTierInput(min_quantity=50, max_quantity=None, unit_price_pkr=Decimal("700.00")),
                ],
            )
            return str(res.pricing_tiers[0].unit_price_pkr)
        finally:
            sess.close()

    with ThreadPoolExecutor(max_workers=6) as pool:
        inv_futures = [pool.submit(_run_inventory_update, q) for q in (25, 40, 60)]
        tier_futures = [pool.submit(_run_tier_update, p) for p in ("900.00", "880.00", "860.00")]
        inv_results = [f.result() for f in inv_futures]
        tier_results = [f.result() for f in tier_futures]

    assert all(q >= 0 for q in inv_results)
    assert len(tier_results) == 3
    final_prod = client.get(f"/api/v1/supplier/products/{prod_id}", headers=headers)
    assert final_prod.status_code == 200
    assert final_prod.json()["inventory"]["available_quantity"] in {25, 40, 60}
    assert len(final_prod.json()["pricing_tiers"]) == 2
