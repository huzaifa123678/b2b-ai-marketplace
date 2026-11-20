"""Regression tests reproducing every Stage 2 and Stage 1 Codex review finding."""

from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import logging

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy.orm import Session

from app.core.logging_config import SensitiveDataFilter, redact_sensitive_text
from scripts.bootstrap_admin import bootstrap_admin_account

CAT_ELECTRONICS = "10000000-0000-4000-8000-000000000001"
SUB_LAPTOPS = "10000000-0000-4000-8000-000000000101"


def _make_png(width: int = 16, height: int = 16, color: str = "teal") -> bytes:
    img = Image.new("RGB", (width, height), color=color)
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_webp(width: int = 16, height: int = 16) -> bytes:
    img = Image.new("RGB", (width, height), color="green")
    buf = BytesIO()
    img.save(buf, format="WEBP")
    return buf.getvalue()


def _register_buyer(client: TestClient, email: str) -> dict[str, str]:
    res = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": email,
            "password": "BuyerPassword123",
            "full_name": "Review Buyer",
            "company_name": "Buyer Corp",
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
        },
    )
    assert res.status_code == 201
    headers = {"Authorization": f"Bearer {res.json()['access_token']}"}
    profile = client.get("/api/v1/supplier/profile", headers=headers).json()
    return headers, profile["id"]


def _create_admin(client: TestClient, db_session: Session) -> dict[str, str]:
    bootstrap_admin_account(
        db_session,
        email="codex.fix.admin@nexusb2b.com",
        password="AdminStrongPassword123",
        full_name="Review Admin",
        app_env="test",
    )
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "codex.fix.admin@nexusb2b.com", "password": "AdminStrongPassword123"},
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _create_product(
    client: TestClient,
    headers: dict[str, str],
    *,
    name: str = "Moderated Business Laptop",
    min_order_quantity: int = 1,
    available_quantity: int = 100,
    subcategory_id: str | None = SUB_LAPTOPS,
) -> dict:
    res = client.post(
        "/api/v1/supplier/products",
        headers=headers,
        json={
            "name": name,
            "description": "High-reliability enterprise laptop for B2B wholesale buyers.",
            "category_id": CAT_ELECTRONICS,
            "subcategory_id": subcategory_id,
            "base_price_pkr": "25000.00",
            "min_order_quantity": min_order_quantity,
            "available_quantity": available_quantity,
            "low_stock_threshold": 10,
            "pricing_tiers": [
                {"min_quantity": 1, "max_quantity": 49, "unit_price_pkr": "25000.00"},
                {"min_quantity": 50, "max_quantity": None, "unit_price_pkr": "23000.00"},
            ],
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


# ---------------------------------------------------------------------------
# 1. P1: Admin Moderation Bypass Prevention
# ---------------------------------------------------------------------------


def test_p1_supplier_cannot_reactivate_admin_suspended_product(
    client: TestClient,
    db_session: Session,
) -> None:
    sup_headers, sup_id = _register_supplier(client, "sup.mod@example.com", "Mod Supply")
    buyer_headers = _register_buyer(client, "buyer.mod@example.com")
    admin_headers = _create_admin(client, db_session)

    product = _create_product(client, sup_headers)
    pid = product["id"]
    assert product["is_admin_suspended"] is False

    # Admin suspends the product
    suspend_res = client.patch(
        f"/api/v1/admin/products/{pid}/status",
        headers=admin_headers,
        json={"is_suspended": True, "reason": "Compliance review pending"},
    )
    assert suspend_res.status_code == 200
    assert suspend_res.json()["is_admin_suspended"] is True

    # Hidden from buyer catalog, detail, storefront, and quote calculator
    assert client.get("/api/v1/marketplace/products", headers=buyer_headers).json()["total"] == 0
    assert client.get(f"/api/v1/marketplace/products/{pid}", headers=buyer_headers).status_code == 404
    assert (
        client.post(
            f"/api/v1/marketplace/products/{pid}/calculate-price",
            headers=buyer_headers,
            json={"quantity": 1},
        ).status_code
        == 404
    )
    sf = client.get(f"/api/v1/marketplace/suppliers/{sup_id}", headers=buyer_headers).json()
    assert sf["active_products_count"] == 0

    # Supplier attempts to reactivate via PUT is_active=True -> MUST be rejected (403)
    bypass_attempt = client.put(
        f"/api/v1/supplier/products/{pid}",
        headers=sup_headers,
        json={"is_active": True},
    )
    assert bypass_attempt.status_code == 403

    # Supplier attempts to inject is_admin_suspended=False -> rejected (422 extra_forbidden)
    inject_attempt = client.put(
        f"/api/v1/supplier/products/{pid}",
        headers=sup_headers,
        json={"is_admin_suspended": False},
    )
    assert inject_attempt.status_code == 422

    # Product remains suspended and invisible to buyers
    assert client.get(f"/api/v1/marketplace/products/{pid}", headers=buyer_headers).status_code == 404

    # Only Admin can lift suspension
    lift_res = client.patch(
        f"/api/v1/admin/products/{pid}/status",
        headers=admin_headers,
        json={"is_suspended": False},
    )
    assert lift_res.status_code == 200
    assert lift_res.json()["is_admin_suspended"] is False
    assert client.get(f"/api/v1/marketplace/products/{pid}", headers=buyer_headers).status_code == 200


# ---------------------------------------------------------------------------
# 2. P2 & P3: Unified Category, Subcategory, MOQ, and Image Visibility
# ---------------------------------------------------------------------------


def test_p2_inactive_category_and_subcategory_hidden_consistently_across_all_buyer_paths(
    client: TestClient,
    db_session: Session,
) -> None:
    sup_headers, sup_id = _register_supplier(client, "sup.catvis@example.com", "CatVis Supply")
    buyer_headers = _register_buyer(client, "buyer.catvis@example.com")
    admin_headers = _create_admin(client, db_session)

    # Create a custom parent + child so we don't deactivate seeded categories
    parent_id = client.post(
        "/api/v1/admin/categories",
        headers=admin_headers,
        json={"name": "Custom Visibility Parent"},
    ).json()["id"]
    child_id = client.post(
        "/api/v1/admin/categories",
        headers=admin_headers,
        json={"name": "Custom Visibility Child", "parent_id": parent_id},
    ).json()["id"]

    res = client.post(
        "/api/v1/supplier/products",
        headers=sup_headers,
        json={
            "name": "Category Visibility Item",
            "description": "Tests unified visibility across parent and child deactivation.",
            "category_id": parent_id,
            "subcategory_id": child_id,
            "base_price_pkr": "5000.00",
            "available_quantity": 50,
        },
    )
    assert res.status_code == 201
    pid = res.json()["id"]

    # Deactivate ONLY the subcategory
    assert (
        client.put(
            f"/api/v1/admin/categories/{child_id}",
            headers=admin_headers,
            json={"is_active": False},
        ).status_code
        == 200
    )

    # Catalog, detail, quote, storefront, and supplier counts MUST all hide it
    assert client.get("/api/v1/marketplace/products", headers=buyer_headers).json()["total"] == 0
    assert client.get(f"/api/v1/marketplace/products/{pid}", headers=buyer_headers).status_code == 404
    assert (
        client.post(
            f"/api/v1/marketplace/products/{pid}/calculate-price",
            headers=buyer_headers,
            json={"quantity": 1},
        ).status_code
        == 404
    )
    sf = client.get(f"/api/v1/marketplace/suppliers/{sup_id}", headers=buyer_headers).json()
    assert sf["active_products_count"] == 0
    sup_list = client.get("/api/v1/marketplace/suppliers", headers=buyer_headers).json()
    sup_entry = next(s for s in sup_list if s["id"] == sup_id)
    assert sup_entry["active_products_count"] == 0

    # Reactivate child, deactivate parent -> still hidden everywhere including quote
    client.put(f"/api/v1/admin/categories/{child_id}", headers=admin_headers, json={"is_active": True})
    client.put(f"/api/v1/admin/categories/{parent_id}", headers=admin_headers, json={"is_active": False})
    assert (
        client.post(
            f"/api/v1/marketplace/products/{pid}/calculate-price",
            headers=buyer_headers,
            json={"quantity": 1},
        ).status_code
        == 404
    )


def test_p2_image_visibility_enforces_takedown_and_protected_owner_admin_preview(
    client: TestClient,
    db_session: Session,
) -> None:
    sup_a_headers, _ = _register_supplier(client, "sup.imgvis.a@example.com", "ImgVis A")
    sup_b_headers, _ = _register_supplier(client, "sup.imgvis.b@example.com", "ImgVis B")
    admin_headers = _create_admin(client, db_session)

    product = _create_product(client, sup_a_headers, name="Takedown Photo Product")
    pid = product["id"]

    upload = client.post(
        f"/api/v1/supplier/products/{pid}/images",
        headers=sup_a_headers,
        files={"file": ("photo.png", _make_png(), "image/png")},
    )
    assert upload.status_code == 201
    img_id = upload.json()["id"]
    public_url = upload.json()["url"]

    # Visible while active & in stock, with no-store cache header for takedown enforcement
    pub_ok = client.get(public_url)
    assert pub_ok.status_code == 200
    assert "no-store" in pub_ok.headers.get("cache-control", "").lower()

    # Admin suspends product -> public image URL MUST return 404
    client.patch(
        f"/api/v1/admin/products/{pid}/status",
        headers=admin_headers,
        json={"is_suspended": True},
    )
    assert client.get(public_url).status_code == 404

    # Owning supplier and admin can still preview via protected endpoints; Supplier B gets 403
    assert (
        client.get(
            f"/api/v1/supplier/products/{pid}/images/{img_id}/content",
            headers=sup_a_headers,
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/supplier/products/{pid}/images/{img_id}/content",
            headers=sup_b_headers,
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/v1/admin/products/{pid}/images/{img_id}/content",
            headers=admin_headers,
        ).status_code
        == 200
    )

    # Lift suspension, then supplier deactivates -> public image URL MUST also return 404
    client.patch(
        f"/api/v1/admin/products/{pid}/status",
        headers=admin_headers,
        json={"is_suspended": False},
    )
    assert client.get(public_url).status_code == 200
    client.delete(f"/api/v1/supplier/products/{pid}", headers=sup_a_headers)
    assert client.get(public_url).status_code == 404


def test_p3_product_with_stock_below_moq_is_not_advertised_as_available(
    client: TestClient,
) -> None:
    sup_headers, sup_id = _register_supplier(client, "sup.moq@example.com", "MOQ Supply")
    buyer_headers = _register_buyer(client, "buyer.moq@example.com")

    # MOQ = 20, available = 5 -> cannot fulfill minimum order
    product = _create_product(
        client,
        sup_headers,
        name="High MOQ Pallet",
        min_order_quantity=20,
        available_quantity=5,
    )
    pid = product["id"]

    assert client.get("/api/v1/marketplace/products", headers=buyer_headers).json()["total"] == 0
    assert client.get(f"/api/v1/marketplace/products/{pid}", headers=buyer_headers).status_code == 404
    assert (
        client.get(f"/api/v1/marketplace/suppliers/{sup_id}", headers=buyer_headers).json()[
            "active_products_count"
        ]
        == 0
    )


# ---------------------------------------------------------------------------
# 3. P2: Image Decode/Dimension/Truncation Validation & Atomic Updates & Strict Int
# ---------------------------------------------------------------------------


def test_p2_image_upload_rejects_truncated_and_oversized_dimensions_and_accepts_webp(
    client: TestClient,
) -> None:
    sup_headers, _ = _register_supplier(client, "sup.imgval@example.com", "ImgVal Co")
    pid = _create_product(client, sup_headers, name="Image Validation Item")["id"]

    # Valid WebP accepted & re-encoded cleanly
    webp_res = client.post(
        f"/api/v1/supplier/products/{pid}/images",
        headers=sup_headers,
        files={"file": ("sample.webp", _make_webp(), "image/webp")},
    )
    assert webp_res.status_code == 201
    assert webp_res.json()["content_type"] == "image/webp"

    # Truncated PNG (valid header, cut-off body) MUST return 400 (not 201 or 500)
    full_png = _make_png(64, 64)
    truncated_png = full_png[: len(full_png) // 2]
    trunc_res = client.post(
        f"/api/v1/supplier/products/{pid}/images",
        headers=sup_headers,
        files={"file": ("truncated.png", truncated_png, "image/png")},
    )
    assert trunc_res.status_code == 400

    # Excessive pixel dimensions (e.g., 5000x5000 solid PNG compresses small, exceeds 4096px/16MP cap) -> 400 (never 500)
    huge_dim_png = _make_png(5000, 5000, color="white")
    assert len(huge_dim_png) < 5 * 1024 * 1024  # small compressed byte size, huge decoded pixels!
    bomb_res = client.post(
        f"/api/v1/supplier/products/{pid}/images",
        headers=sup_headers,
        files={"file": ("huge_dims.png", huge_dim_png, "image/png")},
    )
    assert bomb_res.status_code == 400


def test_p2_concurrent_image_uploads_preserve_primary_and_cap_invariants(
    client: TestClient,
) -> None:
    from app.db.session import get_db
    from app.main import app
    from tests.conftest import TestingSessionLocal

    sup_headers, _ = _register_supplier(client, "sup.conc@example.com", "Concurrent Supply")
    pid = _create_product(client, sup_headers, name="Concurrent Image Product")["id"]
    png_bytes = _make_png()

    # Give each concurrent worker thread its own independent PostgreSQL session
    def _per_request_db():
        s = TestingSessionLocal()
        try:
            yield s
        finally:
            s.close()

    prev_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _per_request_db
    try:
        def _upload(idx: int) -> int:
            with TestClient(app) as thread_client:
                r = thread_client.post(
                    f"/api/v1/supplier/products/{pid}/images",
                    headers=sup_headers,
                    files={"file": (f"img_{idx}.png", png_bytes, "image/png")},
                )
                return r.status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(_upload, range(8)))
    finally:
        if prev_override is not None:
            app.dependency_overrides[get_db] = prev_override

    assert statuses.count(201) == 6
    assert statuses.count(400) == 2

    product = client.get(f"/api/v1/supplier/products/{pid}", headers=sup_headers).json()
    imgs = product["images"]
    assert len(imgs) == 6
    assert sum(1 for i in imgs if i["is_primary"]) == 1
    assert len({i["sort_order"] for i in imgs}) == 6


def test_p2_atomic_product_update_rolls_back_all_fields_when_tiers_invalid(
    client: TestClient,
) -> None:
    sup_headers, _ = _register_supplier(client, "sup.atomic@example.com", "Atomic Supply")
    product = _create_product(client, sup_headers, name="Original Atomic Name", available_quantity=100)
    pid = product["id"]

    # 1) Atomic update with invalid overlapping pricing tiers -> fails 422 and changes NOTHING
    failed = client.put(
        f"/api/v1/supplier/products/{pid}",
        headers=sup_headers,
        json={
            "name": "Should Not Persist",
            "available_quantity": 5,
            "pricing_tiers": [
                {"min_quantity": 1, "max_quantity": 50, "unit_price_pkr": "25000.00"},
                {"min_quantity": 50, "max_quantity": 100, "unit_price_pkr": "22000.00"},
            ],
        },
    )
    assert failed.status_code == 422

    after_fail = client.get(f"/api/v1/supplier/products/{pid}", headers=sup_headers).json()
    assert after_fail["name"] == "Original Atomic Name"
    assert after_fail["inventory"]["available_quantity"] == 100
    assert len(after_fail["pricing_tiers"]) == 2

    # 2) Valid atomic update updates details, stock, and tiers together in one transaction
    ok = client.put(
        f"/api/v1/supplier/products/{pid}",
        headers=sup_headers,
        json={
            "name": "Updated Atomic Name",
            "available_quantity": 75,
            "low_stock_threshold": 15,
            "pricing_tiers": [
                {"min_quantity": 1, "max_quantity": 24, "unit_price_pkr": "24000.00"},
                {"min_quantity": 25, "max_quantity": None, "unit_price_pkr": "21500.00"},
            ],
        },
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["name"] == "Updated Atomic Name"
    assert body["inventory"]["available_quantity"] == 75
    assert body["inventory"]["low_stock_threshold"] == 15
    assert len(body["pricing_tiers"]) == 2
    assert body["pricing_tiers"][1]["unit_price_pkr"] == "21500.00"


def test_p3_quantity_and_stock_fields_reject_booleans_and_floats(
    client: TestClient,
) -> None:
    sup_headers, _ = _register_supplier(client, "sup.strict@example.com", "Strict Int Co")
    buyer_headers = _register_buyer(client, "buyer.strict@example.com")
    pid = _create_product(client, sup_headers, available_quantity=100)["id"]

    # Boolean false must NOT silently zero out stock
    assert (
        client.put(
            f"/api/v1/supplier/products/{pid}/inventory",
            headers=sup_headers,
            json={"available_quantity": False},
        ).status_code
        == 422
    )
    # Boolean true must NOT coerce to quantity 1 on quote
    assert (
        client.post(
            f"/api/v1/marketplace/products/{pid}/calculate-price",
            headers=buyer_headers,
            json={"quantity": True},
        ).status_code
        == 422
    )
    # Fractional float must be rejected on quantity & pricing tier bounds
    assert (
        client.post(
            f"/api/v1/marketplace/products/{pid}/calculate-price",
            headers=buyer_headers,
            json={"quantity": 2.5},
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/supplier/products/{pid}/pricing-tiers",
            headers=sup_headers,
            json={"tiers": [{"min_quantity": True, "max_quantity": 10, "unit_price_pkr": "20000.00"}]},
        ).status_code
        == 422
    )


# ---------------------------------------------------------------------------
# 4. Stage 1 Security Gaps: Untrusted Validation Locations & Quoted Whitespace Logs
# ---------------------------------------------------------------------------


def test_stage1_untrusted_identifier_location_never_echoed_in_response_or_logs(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    synthetic_key = "client_secret_identifier_7741"
    with caplog.at_level(logging.WARNING):
        res = client.post(
            "/api/v1/auth/login",
            json={
                "email": "user@example.com",
                "password": "ValidPassword123",
                synthetic_key: "some_value",
            },
        )
    assert res.status_code == 422
    assert synthetic_key not in res.text
    assert synthetic_key not in caplog.text


def test_stage1_log_filter_redacts_quoted_passwords_with_whitespace() -> None:
    secret_with_spaces = "My Super Secret Pass 2026!"
    sample = f'login payload password="{secret_with_spaces}" token="Bearer abc.def.ghi"'
    scrubbed = redact_sensitive_text(sample)
    assert secret_with_spaces not in scrubbed
    assert "abc.def.ghi" not in scrubbed

    single_quoted = f"auth failed password='{secret_with_spaces}'"
    assert secret_with_spaces not in redact_sensitive_text(single_quoted)

    # Verify against a real logging handler configured with SensitiveDataFilter
    stream_records: list[str] = []

    class _ListHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            stream_records.append(self.format(record))

    handler = _ListHandler()
    handler.addFilter(SensitiveDataFilter())
    test_logger = logging.getLogger("test.redaction.sink")
    test_logger.setLevel(logging.INFO)
    test_logger.propagate = False
    test_logger.addHandler(handler)
    try:
        test_logger.warning('Failed auth: password="%s" Authorization="Bearer %s"', secret_with_spaces, "jwt.token.value")
    finally:
        test_logger.removeHandler(handler)

    assert len(stream_records) == 1
    assert secret_with_spaces not in stream_records[0]
    assert "jwt.token.value" not in stream_records[0]
