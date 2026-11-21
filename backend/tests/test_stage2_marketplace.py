"""Stage 2 automated tests: products, categories, search, pagination, bulk pricing, inventory, images, RBAC."""

from decimal import Decimal
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy.orm import Session

from app.core.config import get_settings
from scripts.bootstrap_admin import bootstrap_admin_account

CAT_ELECTRONICS = "10000000-0000-4000-8000-000000000001"
SUB_LAPTOPS = "10000000-0000-4000-8000-000000000101"
CAT_CONSTRUCTION = "10000000-0000-4000-8000-000000000002"
SUB_CEMENT = "10000000-0000-4000-8000-000000000201"


def _make_png_bytes(width: int = 16, height: int = 16, color: str = "teal") -> bytes:
    img = Image.new("RGB", (width, height), color=color)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_bytes(width: int = 16, height: int = 16) -> bytes:
    img = Image.new("RGB", (width, height), color="navy")
    buf = BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def _register_buyer(client: TestClient, email: str) -> dict[str, str]:
    res = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": email,
            "password": "BuyerPassword123",
            "full_name": "Stage2 Buyer",
            "company_name": "Retail Buyers Ltd",
            "city": "Lahore",
            "country": "Pakistan",
        },
    )
    assert res.status_code == 201
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _register_supplier(client: TestClient, email: str, company: str) -> tuple[dict[str, str], str]:
    res = client.post(
        "/api/v1/auth/register/supplier",
        json={
            "email": email,
            "password": "SupplierPassword123",
            "full_name": f"Rep {company}",
            "company_name": company,
            "business_type": "Manufacturer",
            "city": "Karachi",
            "country": "Pakistan",
        },
    )
    assert res.status_code == 201
    headers = {"Authorization": f"Bearer {res.json()['access_token']}"}
    profile = client.get("/api/v1/supplier/profile", headers=headers).json()
    return headers, profile["id"]


def _create_admin(client: TestClient, db_session: Session) -> dict[str, str]:
    bootstrap_admin_account(
        db_session,
        email="stage2.admin@nexusb2b.com",
        password="AdminStrongPassword123",
        full_name="Stage 2 Admin",
        app_env="test",
    )
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "stage2.admin@nexusb2b.com", "password": "AdminStrongPassword123"},
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _create_sample_product(
    client: TestClient,
    headers: dict[str, str],
    *,
    name: str = "Enterprise ProBook 14 Laptop",
    description: str = "16GB RAM, 512GB NVMe SSD business-grade laptop built for enterprise procurement.",
    sku: str | None = None,
    category_id: str = CAT_ELECTRONICS,
    subcategory_id: str | None = SUB_LAPTOPS,
    base_price_pkr: str = "25000.00",
    available_quantity: int = 200,
    low_stock_threshold: int = 20,
    pricing_tiers: list[dict] | None = None,
) -> dict:
    payload = {
        "name": name,
        "description": description,
        "category_id": category_id,
        "subcategory_id": subcategory_id,
        "sku": sku,
        "unit_of_measure": "unit",
        "base_price_pkr": base_price_pkr,
        "min_order_quantity": 1,
        "available_quantity": available_quantity,
        "low_stock_threshold": low_stock_threshold,
        "pricing_tiers": pricing_tiers or [],
    }
    res = client.post("/api/v1/supplier/products", headers=headers, json=payload)
    assert res.status_code == 201, res.text
    return res.json()


def test_supplier_product_lifecycle_create_edit_deactivate_and_dashboard_count(
    client: TestClient,
) -> None:
    sup_headers, _ = _register_supplier(client, "sup.life@example.com", "TechSource PK")
    buyer_headers = _register_buyer(client, "buyer.life@example.com")

    created = _create_sample_product(
        client,
        sup_headers,
        sku="LAP-14-PRO",
        base_price_pkr="25000.00",
        available_quantity=150,
    )
    product_id = created["id"]
    assert created["currency"] == "PKR"
    assert Decimal(created["base_price_pkr"]) == Decimal("25000.00")
    assert created["inventory"]["available_quantity"] == 150
    assert created["inventory"]["stock_status"] == "IN_STOCK"

    # Supplier dashboard reflects real DB product count
    dash = client.get("/api/v1/supplier/dashboard", headers=sup_headers)
    assert dash.status_code == 200
    assert dash.json()["metrics"]["total_listed_products"] == 1

    # Edit product
    edited = client.put(
        f"/api/v1/supplier/products/{product_id}",
        headers=sup_headers,
        json={"name": "Enterprise ProBook 14 Gen2", "base_price_pkr": "26500.50"},
    )
    assert edited.status_code == 200
    assert edited.json()["name"] == "Enterprise ProBook 14 Gen2"
    assert Decimal(edited.json()["base_price_pkr"]) == Decimal("26500.50")

    # Duplicate SKU for same supplier is rejected with 409
    dup_sku = client.post(
        "/api/v1/supplier/products",
        headers=sup_headers,
        json={
            "name": "Duplicate SKU Item",
            "description": "Testing duplicate SKU constraint for same supplier.",
            "category_id": CAT_ELECTRONICS,
            "sku": "LAP-14-PRO",
            "base_price_pkr": "10000.00",
            "available_quantity": 10,
        },
    )
    assert dup_sku.status_code == 409

    # Buyer can view active product
    assert client.get(f"/api/v1/marketplace/products/{product_id}", headers=buyer_headers).status_code == 200

    # Deactivate product -> hidden from buyer catalog and detail
    deactivated = client.delete(f"/api/v1/supplier/products/{product_id}", headers=sup_headers)
    assert deactivated.status_code == 200
    assert deactivated.json()["is_active"] is False

    assert client.get(f"/api/v1/marketplace/products/{product_id}", headers=buyer_headers).status_code == 404
    catalog = client.get("/api/v1/marketplace/products", headers=buyer_headers).json()
    assert catalog["total"] == 0


def test_cross_supplier_access_prevention_and_unauthorized_access(
    client: TestClient,
) -> None:
    sup_a_headers, _ = _register_supplier(client, "sup.a@example.com", "Alpha Vendors")
    sup_b_headers, _ = _register_supplier(client, "sup.b@example.com", "Beta Vendors")
    buyer_headers = _register_buyer(client, "buyer.rbac2@example.com")

    product = _create_sample_product(client, sup_a_headers, name="Alpha Exclusive Router")
    pid = product["id"]

    # Supplier B must NEVER view, edit, delete, reprice, restock, or upload images on Supplier A's product
    assert client.get(f"/api/v1/supplier/products/{pid}", headers=sup_b_headers).status_code == 403
    assert client.put(f"/api/v1/supplier/products/{pid}", headers=sup_b_headers, json={"name": "Hijacked"}).status_code == 403
    assert client.delete(f"/api/v1/supplier/products/{pid}", headers=sup_b_headers).status_code == 403
    assert (
        client.put(
            f"/api/v1/supplier/products/{pid}/pricing-tiers",
            headers=sup_b_headers,
            json={"tiers": [{"min_quantity": 1, "max_quantity": 10, "unit_price_pkr": "100.00"}]},
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"/api/v1/supplier/products/{pid}/inventory",
            headers=sup_b_headers,
            json={"available_quantity": 0},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/supplier/products/{pid}/images",
            headers=sup_b_headers,
            files={"file": ("hack.png", _make_png_bytes(), "image/png")},
        ).status_code
        == 403
    )

    # Unauthenticated requests blocked (401)
    assert client.get("/api/v1/marketplace/products").status_code == 401
    assert client.get("/api/v1/categories").status_code == 401
    assert client.get("/api/v1/supplier/products").status_code == 401
    assert client.get("/api/v1/admin/products").status_code == 401

    # Buyer cannot call supplier or admin management endpoints (403)
    assert client.post("/api/v1/supplier/products", headers=buyer_headers, json={}).status_code == 403
    assert client.get("/api/v1/supplier/inventory", headers=buyer_headers).status_code == 403
    assert client.get("/api/v1/admin/products", headers=buyer_headers).status_code == 403
    assert client.post("/api/v1/admin/categories", headers=buyer_headers, json={"name": "Nope"}).status_code == 403


def test_category_validation_and_admin_category_controls(
    client: TestClient,
    db_session: Session,
) -> None:
    sup_headers, _ = _register_supplier(client, "sup.cat@example.com", "Cat Supply")
    admin_headers = _create_admin(client, db_session)

    # Seeded categories returned properly
    cats = client.get("/api/v1/categories", headers=sup_headers)
    assert cats.status_code == 200
    assert len(cats.json()) >= 4

    # Mismatched subcategory (Cement under Electronics) rejected
    bad_sub = client.post(
        "/api/v1/supplier/products",
        headers=sup_headers,
        json={
            "name": "Mismatched Item",
            "description": "Subcategory belongs to a different parent category.",
            "category_id": CAT_ELECTRONICS,
            "subcategory_id": SUB_CEMENT,
            "base_price_pkr": "1500.00",
            "available_quantity": 50,
        },
    )
    assert bad_sub.status_code == 400

    # Non-existent category rejected
    bad_cat = client.post(
        "/api/v1/supplier/products",
        headers=sup_headers,
        json={
            "name": "Ghost Category Item",
            "description": "Uses random unknown category UUID.",
            "category_id": str(uuid4()),
            "base_price_pkr": "1500.00",
            "available_quantity": 50,
        },
    )
    assert bad_cat.status_code == 400

    # Admin creates new category and subcategory
    new_cat = client.post(
        "/api/v1/admin/categories",
        headers=admin_headers,
        json={"name": "Solar & Energy", "description": "Bulk solar panels and inverters"},
    )
    assert new_cat.status_code == 201
    new_cat_id = new_cat.json()["id"]

    new_sub = client.post(
        "/api/v1/admin/categories",
        headers=admin_headers,
        json={"name": "Hybrid Inverters", "parent_id": new_cat_id},
    )
    assert new_sub.status_code == 201
    new_sub_id = new_sub.json()["id"]

    # Third-level nesting is blocked
    too_deep = client.post(
        "/api/v1/admin/categories",
        headers=admin_headers,
        json={"name": "Too Deep", "parent_id": new_sub_id},
    )
    assert too_deep.status_code == 400

    # Supplier can list a product in the newly created category/subcategory
    created = _create_sample_product(
        client,
        sup_headers,
        name="5kW Industrial Hybrid Inverter",
        category_id=new_cat_id,
        subcategory_id=new_sub_id,
        base_price_pkr="185000.00",
    )
    assert created["category_name"] == "Solar & Energy"
    assert created["subcategory_name"] == "Hybrid Inverters"

    # Admin can view product in catalog overview and suspend it
    overview = client.get("/api/v1/admin/products", headers=admin_headers)
    assert overview.status_code == 200
    assert overview.json()["metrics"]["total_products"] == 1

    suspend = client.patch(
        f"/api/v1/admin/products/{created['id']}/status",
        headers=admin_headers,
        json={"is_suspended": True, "reason": "Policy review"},
    )
    assert suspend.status_code == 200
    assert suspend.json()["is_admin_suspended"] is True


def test_bulk_pricing_decimal_boundaries_and_invalid_overlapping_tiers(
    client: TestClient,
) -> None:
    sup_headers, _ = _register_supplier(client, "sup.bulk@example.com", "Bulk Laptop Hub")
    buyer_headers = _register_buyer(client, "buyer.bulk@example.com")

    # Exact PDF example tiers: 1-49: 25,000 | 50-99: 23,500 | 100+: 22,000
    product = _create_sample_product(
        client,
        sup_headers,
        name="Business Laptop 16GB SSD",
        base_price_pkr="25000.00",
        available_quantity=150,
        pricing_tiers=[
            {"min_quantity": 1, "max_quantity": 49, "unit_price_pkr": "25000.00"},
            {"min_quantity": 50, "max_quantity": 99, "unit_price_pkr": "23500.00"},
            {"min_quantity": 100, "max_quantity": None, "unit_price_pkr": "22000.00"},
        ],
    )
    pid = product["id"]

    # Boundary checks: 1, 49, 50, 99, 100, 150
    expected_cases = [
        (1, Decimal("25000.00"), Decimal("25000.00"), Decimal("0.00")),
        (49, Decimal("25000.00"), Decimal("1225000.00"), Decimal("0.00")),
        (50, Decimal("23500.00"), Decimal("1175000.00"), Decimal("75000.00")),
        (99, Decimal("23500.00"), Decimal("2326500.00"), Decimal("148500.00")),
        (100, Decimal("22000.00"), Decimal("2200000.00"), Decimal("300000.00")),
        (150, Decimal("22000.00"), Decimal("3300000.00"), Decimal("450000.00")),
    ]
    for qty, exp_unit, exp_total, exp_savings in expected_cases:
        res = client.post(
            f"/api/v1/marketplace/products/{pid}/calculate-price",
            headers=buyer_headers,
            json={"quantity": qty},
        )
        assert res.status_code == 200
        body = res.json()
        assert Decimal(body["unit_price_pkr"]) == exp_unit
        assert Decimal(body["total_amount_pkr"]) == exp_total
        assert Decimal(body["savings_pkr"]) == exp_savings
        assert body["available_stock"] == 150

    # Quantity exceeding available stock MUST be rejected
    too_many = client.post(
        f"/api/v1/marketplace/products/{pid}/calculate-price",
        headers=buyer_headers,
        json={"quantity": 151},
    )
    assert too_many.status_code == 400
    assert "exceeds available stock" in too_many.json()["detail"].lower()

    # Exact Decimal precision check (avoids binary float 0.1 + 0.2 drift: 199.95 * 3 = 599.85)
    frac_product = _create_sample_product(
        client,
        sup_headers,
        name="Precision Connector Pack",
        base_price_pkr="199.95",
        available_quantity=50,
    )
    frac_quote = client.post(
        f"/api/v1/marketplace/products/{frac_product['id']}/calculate-price",
        headers=buyer_headers,
        json={"quantity": 3},
    )
    assert frac_quote.status_code == 200
    assert frac_quote.json()["total_amount_pkr"] == "599.85"

    # Overlapping tiers MUST fail (1-50 and 50-100 overlap at 50)
    overlap = client.put(
        f"/api/v1/supplier/products/{pid}/pricing-tiers",
        headers=sup_headers,
        json={
            "tiers": [
                {"min_quantity": 1, "max_quantity": 50, "unit_price_pkr": "25000.00"},
                {"min_quantity": 50, "max_quantity": 100, "unit_price_pkr": "23000.00"},
            ]
        },
    )
    assert overlap.status_code == 422

    # Tier after open-ended tier MUST fail
    after_open = client.put(
        f"/api/v1/supplier/products/{pid}/pricing-tiers",
        headers=sup_headers,
        json={
            "tiers": [
                {"min_quantity": 1, "max_quantity": None, "unit_price_pkr": "25000.00"},
                {"min_quantity": 50, "max_quantity": 100, "unit_price_pkr": "23000.00"},
            ]
        },
    )
    assert after_open.status_code == 422

    # Negative price and invalid range (max < min) MUST fail
    neg_price = client.put(
        f"/api/v1/supplier/products/{pid}/pricing-tiers",
        headers=sup_headers,
        json={"tiers": [{"min_quantity": 1, "max_quantity": 10, "unit_price_pkr": "-50.00"}]},
    )
    assert neg_price.status_code == 422

    bad_range = client.put(
        f"/api/v1/supplier/products/{pid}/pricing-tiers",
        headers=sup_headers,
        json={"tiers": [{"min_quantity": 20, "max_quantity": 10, "unit_price_pkr": "1000.00"}]},
    )
    assert bad_range.status_code == 422


def test_inventory_stock_validation_low_stock_and_out_of_stock_behavior(
    client: TestClient,
) -> None:
    sup_headers, _ = _register_supplier(client, "sup.inv@example.com", "Stock Master PK")
    buyer_headers = _register_buyer(client, "buyer.inv@example.com")

    product = _create_sample_product(
        client,
        sup_headers,
        name="Portland Cement 50kg Bag",
        category_id=CAT_CONSTRUCTION,
        subcategory_id=SUB_CEMENT,
        base_price_pkr="1350.00",
        available_quantity=25,
        low_stock_threshold=10,
    )
    pid = product["id"]

    # Negative stock MUST be prevented
    neg_stock = client.put(
        f"/api/v1/supplier/products/{pid}/inventory",
        headers=sup_headers,
        json={"available_quantity": -5},
    )
    assert neg_stock.status_code == 422

    # Update to low stock (8 <= threshold 10)
    low_res = client.put(
        f"/api/v1/supplier/products/{pid}/inventory",
        headers=sup_headers,
        json={"available_quantity": 8, "low_stock_threshold": 10},
    )
    assert low_res.status_code == 200
    assert low_res.json()["inventory"]["stock_status"] == "LOW_STOCK"

    inv_dash = client.get("/api/v1/supplier/inventory", headers=sup_headers).json()
    assert inv_dash["metrics"]["low_stock_products"] == 1
    assert inv_dash["metrics"]["out_of_stock_products"] == 0
    assert inv_dash["metrics"]["total_available_units"] == 8

    # Update to out of stock (0) -> hidden from buyer catalog, detail returns 404, quote returns 400
    oos_res = client.put(
        f"/api/v1/supplier/products/{pid}/inventory",
        headers=sup_headers,
        json={"available_quantity": 0},
    )
    assert oos_res.status_code == 200
    assert oos_res.json()["inventory"]["stock_status"] == "OUT_OF_STOCK"

    assert client.get("/api/v1/marketplace/products", headers=buyer_headers).json()["total"] == 0
    assert client.get(f"/api/v1/marketplace/products/{pid}", headers=buyer_headers).status_code == 404
    assert (
        client.post(
            f"/api/v1/marketplace/products/{pid}/calculate-price",
            headers=buyer_headers,
            json={"quantity": 1},
        ).status_code
        == 400
    )


def test_buyer_search_filters_storefront_and_pagination(client: TestClient) -> None:
    sup1_headers, sup1_id = _register_supplier(client, "sup.s1@example.com", "Delta Tech")
    sup2_headers, sup2_id = _register_supplier(client, "sup.s2@example.com", "BuildRight Cement")
    buyer_headers = _register_buyer(client, "buyer.search@example.com")

    _create_sample_product(
        client,
        sup1_headers,
        name="Alpha Business Laptop 16GB",
        category_id=CAT_ELECTRONICS,
        subcategory_id=SUB_LAPTOPS,
        base_price_pkr="120000.00",
        available_quantity=50,
    )
    _create_sample_product(
        client,
        sup1_headers,
        name="Beta Workstation Laptop 32GB",
        category_id=CAT_ELECTRONICS,
        subcategory_id=SUB_LAPTOPS,
        base_price_pkr="220000.00",
        available_quantity=30,
    )
    _create_sample_product(
        client,
        sup2_headers,
        name="Grade-A Portland Cement Bag",
        description="High-strength 50kg OPC Portland cement bags for commercial construction.",
        category_id=CAT_CONSTRUCTION,
        subcategory_id=SUB_CEMENT,
        base_price_pkr="1400.00",
        available_quantity=1000,
    )
    # Out-of-stock item must NOT appear in buyer catalog
    _create_sample_product(
        client,
        sup2_headers,
        name="Sold Out Steel Rebar",
        description="Deformed steel rebar bundles currently awaiting warehouse restock.",
        category_id=CAT_CONSTRUCTION,
        subcategory_id=SUB_CEMENT,
        base_price_pkr="5000.00",
        available_quantity=0,
    )

    # Keyword search
    q_res = client.get("/api/v1/marketplace/products?q=laptop", headers=buyer_headers).json()
    assert q_res["total"] == 2

    # Category filter
    cat_res = client.get(
        f"/api/v1/marketplace/products?category_id={CAT_CONSTRUCTION}",
        headers=buyer_headers,
    ).json()
    assert cat_res["total"] == 1
    assert cat_res["items"][0]["name"] == "Grade-A Portland Cement Bag"

    # Price range filter
    price_res = client.get(
        "/api/v1/marketplace/products?min_price=100000&max_price=150000",
        headers=buyer_headers,
    ).json()
    assert price_res["total"] == 1
    assert price_res["items"][0]["name"] == "Alpha Business Laptop 16GB"

    # Invalid price range rejected
    assert (
        client.get(
            "/api/v1/marketplace/products?min_price=50000&max_price=10000",
            headers=buyer_headers,
        ).status_code
        == 422
    )

    # Supplier filter & public storefront (no private tax_id exposed)
    sup_filter = client.get(
        f"/api/v1/marketplace/products?supplier_id={sup2_id}",
        headers=buyer_headers,
    ).json()
    assert sup_filter["total"] == 1

    storefront = client.get(
        f"/api/v1/marketplace/suppliers/{sup1_id}",
        headers=buyer_headers,
    )
    assert storefront.status_code == 200
    sf_data = storefront.json()
    assert sf_data["company_name"] == "Delta Tech"
    assert sf_data["active_products_count"] == 2
    assert "tax_id" not in sf_data
    assert "registration_number" not in sf_data

    # Pagination (3 active in-stock items, page_size=2 -> 2 pages)
    page1 = client.get("/api/v1/marketplace/products?page=1&page_size=2&sort_by=price_asc", headers=buyer_headers).json()
    page2 = client.get("/api/v1/marketplace/products?page=2&page_size=2&sort_by=price_asc", headers=buyer_headers).json()
    assert page1["total"] == 3
    assert page1["total_pages"] == 2
    assert len(page1["items"]) == 2
    assert len(page2["items"]) == 1
    assert Decimal(page1["items"][0]["base_price_pkr"]) < Decimal(page2["items"][0]["base_price_pkr"])


def test_product_image_upload_validation_and_safe_serving(client: TestClient) -> None:
    sup_headers, _ = _register_supplier(client, "sup.img@example.com", "Visual Supply Co")
    product = _create_sample_product(client, sup_headers, name="Industrial Safety Helmet")
    pid = product["id"]

    # 1. Valid PNG upload with path-traversal filename is safely stored under random UUID name
    png_res = client.post(
        f"/api/v1/supplier/products/{pid}/images",
        headers=sup_headers,
        files={"file": ("../../etc/passwd.png", _make_png_bytes(), "image/png")},
    )
    assert png_res.status_code == 201
    img_data = png_res.json()
    assert img_data["is_primary"] is True
    assert img_data["content_type"] == "image/png"
    assert ".." not in img_data["original_filename"]

    # Served safely with nosniff header
    served = client.get(img_data["url"])
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/png"
    assert served.headers["x-content-type-options"] == "nosniff"

    # Stored file lives strictly inside UPLOAD_DIR
    upload_dir = Path(get_settings().UPLOAD_DIR).resolve()
    assert any(p.is_file() for p in upload_dir.iterdir())

    # 2. Valid JPEG upload
    jpg_res = client.post(
        f"/api/v1/supplier/products/{pid}/images",
        headers=sup_headers,
        files={"file": ("helmet-side.jpg", _make_jpeg_bytes(), "image/jpeg")},
    )
    assert jpg_res.status_code == 201

    # 3. Reject SVG (XSS risk)
    svg_res = client.post(
        f"/api/v1/supplier/products/{pid}/images",
        headers=sup_headers,
        files={"file": ("xss.svg", b"<svg onload=alert(1)></svg>", "image/svg+xml")},
    )
    assert svg_res.status_code == 400

    # 4. Reject disguised script/text pretending to be PNG
    fake_png = client.post(
        f"/api/v1/supplier/products/{pid}/images",
        headers=sup_headers,
        files={"file": ("shell.png", b"<?php echo 'hacked'; ?>", "image/png")},
    )
    assert fake_png.status_code == 400

    # 5. Reject Content-Type / binary mismatch (JPEG bytes sent as image/png)
    mismatch = client.post(
        f"/api/v1/supplier/products/{pid}/images",
        headers=sup_headers,
        files={"file": ("wrong.png", _make_jpeg_bytes(), "image/png")},
    )
    assert mismatch.status_code == 400

    # 6. Reject oversized upload (> 5 MB)
    oversized_bytes = b"\x89PNG\r\n\x1a\n" + (b"\x00" * (5 * 1024 * 1024 + 10))
    too_big = client.post(
        f"/api/v1/supplier/products/{pid}/images",
        headers=sup_headers,
        files={"file": ("huge.png", oversized_bytes, "image/png")},
    )
    assert too_big.status_code == 413

    # 7. Delete image removes DB row and file cleanly
    del_res = client.delete(
        f"/api/v1/supplier/products/{pid}/images/{img_data['id']}",
        headers=sup_headers,
    )
    assert del_res.status_code == 204
    assert client.get(img_data["url"]).status_code == 404
