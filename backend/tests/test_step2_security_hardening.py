"""Hardening Step 2 — Authentication, Authorization & API Security regression suite.

Written strictly TDD-first to reproduce every confirmed Step 2 security defect
before applying minimal safe fixes.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
import logging
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import jwt
from PIL import Image
import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core import rate_limit
from app.core.config import get_settings
from app.core.security import create_access_token
from app.main import create_app
from app.models import (
    Category,
    Product,
    RevokedToken,
    Role,
    RoleName,
    SupplierProfile,
    User,
)
from app.services import auth_service
from scripts.bootstrap_admin import bootstrap_admin_account
from tests.conftest import TestingSessionLocal


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _register_buyer(client: TestClient, email: str, company: str = "Buyer Corp") -> dict:
    res = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": email,
            "password": "BuyerPassword123",
            "full_name": f"Buyer {company}",
            "company_name": company,
            "city": "Lahore",
            "country": "Pakistan",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _register_supplier(
    client: TestClient,
    email: str,
    company: str = "Supplier Corp",
    reg_no: str | None = None,
) -> dict:
    payload = {
        "email": email,
        "password": "SupplierPassword123",
        "full_name": f"Supplier {company}",
        "company_name": company,
        "business_type": "Manufacturer",
        "city": "Karachi",
        "country": "Pakistan",
    }
    if reg_no:
        payload["registration_number"] = reg_no
    res = client.post("/api/v1/auth/register/supplier", json=payload)
    assert res.status_code == 201, res.text
    return res.json()


def _create_admin_headers(client: TestClient, db_session: Session, email: str = "admin.sec2@nexusb2b.com") -> dict[str, str]:
    bootstrap_admin_account(
        db_session,
        email=email,
        password="AdminStrongPassword123",
        full_name="Security Admin",
        app_env="test",
    )
    res = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "AdminStrongPassword123"},
    )
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _get_seeded_category_id(db_session: Session) -> str:
    cat = db_session.scalar(
        select(Category).where(Category.parent_id.is_(None), Category.is_active.is_(True)).limit(1)
    )
    assert cat is not None
    return str(cat.id)


def _make_png_bytes(color: tuple[int, int, int] = (20, 90, 180)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (64, 64), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _create_product(
    client: TestClient,
    supplier_headers: dict[str, str],
    category_id: str,
    *,
    name: str = "Industrial Steel Coil",
    sku: str = "SKU-SEC-001",
    base_price: str = "2500.00",
    moq: int = 10,
    available_quantity: int = 100,
) -> dict:
    res = client.post(
        "/api/v1/supplier/products",
        headers=supplier_headers,
        json={
            "name": name,
            "description": "High-grade industrial bulk product for B2B testing.",
            "category_id": category_id,
            "sku": sku,
            "unit_of_measure": "unit",
            "base_price_pkr": base_price,
            "min_order_quantity": moq,
            "available_quantity": available_quantity,
            "low_stock_threshold": 5,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


# ---------------------------------------------------------------------------
# Phase 2 — Authentication & Session Security Regressions
# ---------------------------------------------------------------------------


def test_inactive_account_login_is_rate_limited_and_blocks_argon2_dos(
    client: TestClient,
    db_session: Session,
) -> None:
    """Deactivated-account login attempts must consume rate-limit budget (no unlimited Argon2id DoS)."""
    _register_buyer(client, "inactive.dos@example.com", "Inactive Co")
    user = db_session.scalar(select(User).where(User.email == "inactive.dos@example.com"))
    assert user is not None
    user.is_active = False
    db_session.commit()

    # 5 attempts with valid password return 403; 6th attempt MUST be throttled with 429
    for _ in range(5):
        res = client.post(
            "/api/v1/auth/login",
            json={"email": "inactive.dos@example.com", "password": "BuyerPassword123"},
        )
        assert res.status_code == 403

    throttled = client.post(
        "/api/v1/auth/login",
        json={"email": "inactive.dos@example.com", "password": "BuyerPassword123"},
    )
    assert throttled.status_code == 429
    assert int(throttled.headers["Retry-After"]) >= 1


def test_unknown_email_login_executes_constant_work_password_verification(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown-email login must still run Argon2id verify_password to mitigate timing enumeration."""
    verify_calls: list[bool] = []
    original_verify = auth_service.verify_password

    def tracked_verify(plain_password: str, password_hash: str) -> bool:
        result = original_verify(plain_password, password_hash)
        verify_calls.append(result)
        return result

    monkeypatch.setattr(auth_service, "verify_password", tracked_verify)

    res = client.post(
        "/api/v1/auth/login",
        json={"email": "nonexistent.timing@example.com", "password": "AnyPassword123"},
    )
    assert res.status_code == 401
    assert res.json()["detail"] == "Invalid email or password."
    assert len(verify_calls) == 1
    assert verify_calls[0] is False


def test_registration_endpoints_enforce_ip_rate_limiting(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Buyer and supplier self-registration endpoints must enforce IP sliding-window rate limits."""
    settings = get_settings()
    patched = SimpleNamespace(
        REGISTER_RATE_LIMIT_MAX_ATTEMPTS=3,
        REGISTER_RATE_LIMIT_WINDOW_SECONDS=900,
        LOGIN_RATE_LIMIT_MAX_ATTEMPTS=settings.LOGIN_RATE_LIMIT_MAX_ATTEMPTS,
        LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=settings.LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS,
        LOGIN_RATE_LIMIT_WINDOW_SECONDS=settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS,
        UPLOAD_RATE_LIMIT_MAX_ATTEMPTS=30,
        UPLOAD_RATE_LIMIT_WINDOW_SECONDS=900,
    )
    monkeypatch.setattr(rate_limit, "get_settings", lambda: patched)

    with caplog.at_level(logging.WARNING):
        for idx in range(3):
            endpoint = "/api/v1/auth/register/buyer" if idx % 2 == 0 else "/api/v1/auth/register/supplier"
            res = client.post(
                endpoint,
                json={
                    "email": f"reg.limit.{idx}@example.com",
                    "password": "RegLimitPass123",
                    "full_name": f"User {idx}",
                    "company_name": f"Company {idx}",
                },
            )
            assert res.status_code == 201

        blocked_buyer = client.post(
            "/api/v1/auth/register/buyer",
            json={
                "email": "reg.limit.blocked.buyer@example.com",
                "password": "RegLimitSecretPassword999",
                "full_name": "Blocked Buyer",
                "company_name": "Blocked Corp",
            },
        )
        assert blocked_buyer.status_code == 429
        assert int(blocked_buyer.headers["Retry-After"]) >= 1

        blocked_supplier = client.post(
            "/api/v1/auth/register/supplier",
            json={
                "email": "reg.limit.blocked.supplier@example.com",
                "password": "RegLimitSecretPassword999",
                "full_name": "Blocked Supplier",
                "company_name": "Blocked Supply",
            },
        )
        assert blocked_supplier.status_code == 429
        assert int(blocked_supplier.headers["Retry-After"]) >= 1

    assert "RegLimitSecretPassword999" not in caplog.text
    assert "reg.limit.blocked.buyer@example.com" not in caplog.text
    assert "auth_register_rate_limited" in caplog.text


def test_concurrent_logout_is_idempotent_and_purges_expired_revoked_tokens(
    client: TestClient,
    db_session: Session,
) -> None:
    """Simultaneous identical-token logouts must never raise HTTP 500 and must purge expired jtis."""
    buyer = _register_buyer(client, "concurrent.logout@example.com", "Logout Race Co")
    user_id = buyer["user"]["id"]
    token = buyer["access_token"]
    payload = jwt.decode(
        token,
        get_settings().JWT_SECRET_KEY,
        algorithms=[get_settings().JWT_ALGORITHM],
    )

    # Seed an already-expired revoked token row to verify cleanup
    expired_jti = str(uuid4())
    db_session.add(
        RevokedToken(
            jti=expired_jti,
            user_id=user_id,
            expires_at=datetime.now(timezone.utc) - timedelta(hours=2),
        )
    )
    db_session.commit()

    user_row = db_session.scalar(select(User).where(User.id == user_id))
    assert user_row is not None

    # Execute 6 concurrent logout_user calls on independent DB sessions against the exact same jti
    def run_logout() -> str:
        sess = TestingSessionLocal()
        try:
            u = sess.scalar(select(User).where(User.id == user_id))
            assert u is not None
            auth_service.logout_user(sess, payload, u)
            return "ok"
        finally:
            sess.close()

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = [fut.result(timeout=10) for fut in [pool.submit(run_logout) for _ in range(6)]]

    assert results == ["ok"] * 6

    db_session.expire_all()
    revoked_current = db_session.scalar(
        select(RevokedToken).where(RevokedToken.jti == payload["jti"])
    )
    assert revoked_current is not None

    # Expired row should have been purged
    revoked_expired = db_session.scalar(
        select(RevokedToken).where(RevokedToken.jti == expired_jti)
    )
    assert revoked_expired is None

    # Token must now be rejected on protected endpoints
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_jwt_forged_alg_none_wrong_alg_tampered_and_malformed_tokens(
    client: TestClient,
) -> None:
    """All forged, unsigned, wrong-alg, wrong-type, missing-claim, and NUL-byte tokens return 401."""
    buyer = _register_buyer(client, "jwt.hardening@example.com", "JWT Co")
    user_id = buyer["user"]["id"]
    settings = get_settings()
    now = datetime.now(timezone.utc)
    base_claims = {
        "sub": user_id,
        "role": "BUYER",
        "jti": str(uuid4()),
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=30)).timestamp()),
    }

    forged_tokens = [
        # alg=none unsigned token
        jwt.encode(base_claims, "", algorithm="none"),
        # Wrong HMAC algorithm (HS512 instead of configured HS256)
        jwt.encode(base_claims, settings.JWT_SECRET_KEY, algorithm="HS512"),
        # Wrong secret
        jwt.encode(base_claims, "wrong-secret-key-that-is-32-chars-long!!", algorithm="HS256"),
        # Wrong token type
        jwt.encode({**base_claims, "type": "refresh"}, settings.JWT_SECRET_KEY, algorithm="HS256"),
        # Missing jti claim
        jwt.encode(
            {k: v for k, v in base_claims.items() if k != "jti"},
            settings.JWT_SECRET_KEY,
            algorithm="HS256",
        ),
        # NUL-byte in jti (would trigger PostgreSQL 500 DataError if passed to SQL!)
        jwt.encode(
            {**base_claims, "jti": "forged\x00jti"},
            settings.JWT_SECRET_KEY,
            algorithm="HS256",
        ),
        # Non-UUID / empty jti
        jwt.encode({**base_claims, "jti": ""}, settings.JWT_SECRET_KEY, algorithm="HS256"),
        # Non-string sub
        jwt.encode({**base_claims, "sub": 12345}, settings.JWT_SECRET_KEY, algorithm="HS256"),
        # Tampered signature on valid token
        buyer["access_token"][:-4] + "AAAA",
    ]

    for tok in forged_tokens:
        res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
        assert res.status_code == 401, f"Expected 401 for token, got {res.status_code}: {res.text}"

    # Non-Bearer scheme rejected with 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": "Basic dXNlcjpwYXNz"}).status_code == 401


def test_mid_session_deactivation_and_role_mismatch_rejected(
    client: TestClient,
    db_session: Session,
) -> None:
    """Mid-session account deactivation (403) and role drift (401) must take effect immediately."""
    buyer = _register_buyer(client, "midsession@example.com", "Session Guard Co")
    headers = {"Authorization": f"Bearer {buyer['access_token']}"}
    user = db_session.scalar(select(User).where(User.id == buyer["user"]["id"]))
    assert user is not None

    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200

    # Deactivate account mid-session -> immediate 403
    user.is_active = False
    db_session.commit()
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 403
    assert client.get("/api/v1/buyer/dashboard", headers=headers).status_code == 403

    # Reactivate, then change role in DB -> stale token with BUYER role must be rejected with 401
    supplier_role = db_session.scalar(select(Role).where(Role.name == RoleName.SUPPLIER.value))
    assert supplier_role is not None
    user.is_active = True
    user.role_id = supplier_role.id
    db_session.commit()
    db_session.expire_all()

    mismatch = client.get("/api/v1/auth/me", headers=headers)
    assert mismatch.status_code == 401


# ---------------------------------------------------------------------------
# Phase 3 — Authorization, RBAC & Tenant Lifecycle Isolation Regressions
# ---------------------------------------------------------------------------


def test_deactivated_supplier_hidden_from_marketplace_storefront_images_rfq_and_orders(
    client: TestClient,
    db_session: Session,
) -> None:
    """Deactivating a supplier user must immediately hide listings, storefront, images, RFQs, quotes & orders."""
    supplier = _register_supplier(client, "deact.sup@example.com", "Soon Inactive Supply")
    buyer = _register_buyer(client, "deact.buyer@example.com", "Active Buyer")
    sup_headers = {"Authorization": f"Bearer {supplier['access_token']}"}
    buyer_headers = {"Authorization": f"Bearer {buyer['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)

    product = _create_product(client, sup_headers, cat_id, name="Deactivatable Steel", sku="DEACT-01")
    product_id = product["id"]
    supplier_profile_id = product["supplier_id"]

    # Upload an image
    img_res = client.post(
        f"/api/v1/supplier/products/{product_id}/images",
        headers=sup_headers,
        files={"file": ("steel.png", _make_png_bytes(), "image/png")},
    )
    assert img_res.status_code == 201
    image_id = img_res.json()["id"]

    # Create two RFQs & quotes: one accepted (ready to order), one pending (ready to accept)
    rfq1 = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": product_id,
            "requested_quantity": 10,
            "requirements": "Standard industrial specification for bulk procurement.",
            "delivery_city": "Lahore",
        },
    )
    assert rfq1.status_code == 201
    q1 = client.post(
        f"/api/v1/supplier/rfqs/{rfq1.json()['id']}/quotations",
        headers=sup_headers,
        json={
            "quoted_quantity": 10,
            "unit_price_pkr": "2400.00",
            "delivery_lead_time_days": 5,
            "valid_until": (date.today() + timedelta(days=7)).isoformat(),
        },
    )
    assert q1.status_code == 201
    assert (
        client.post(f"/api/v1/buyer/quotations/{q1.json()['id']}/accept", headers=buyer_headers).status_code
        == 200
    )

    rfq2 = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_headers,
        json={
            "product_id": product_id,
            "requested_quantity": 10,
            "requirements": "Secondary industrial specification for bulk procurement.",
            "delivery_city": "Lahore",
        },
    )
    assert rfq2.status_code == 201
    q2 = client.post(
        f"/api/v1/supplier/rfqs/{rfq2.json()['id']}/quotations",
        headers=sup_headers,
        json={
            "quoted_quantity": 10,
            "unit_price_pkr": "2450.00",
            "delivery_lead_time_days": 5,
            "valid_until": (date.today() + timedelta(days=7)).isoformat(),
        },
    )
    assert q2.status_code == 201

    # Confirm visible BEFORE deactivation
    assert client.get(f"/api/v1/marketplace/products/{product_id}", headers=buyer_headers).status_code == 200
    assert client.get(f"/api/v1/marketplace/suppliers/{supplier_profile_id}", headers=buyer_headers).status_code == 200
    assert client.get(f"/api/v1/marketplace/images/{image_id}").status_code == 200
    assert client.get("/api/v1/buyer/dashboard", headers=buyer_headers).json()["metrics"]["available_suppliers_count"] == 1

    # Deactivate supplier user
    sup_user = db_session.scalar(select(User).where(User.id == supplier["user"]["id"]))
    assert sup_user is not None
    sup_user.is_active = False
    db_session.commit()

    # Every buyer-facing surface must now exclude / block the deactivated supplier
    catalog = client.get("/api/v1/marketplace/products", headers=buyer_headers)
    assert catalog.status_code == 200
    assert catalog.json()["total"] == 0

    assert client.get(f"/api/v1/marketplace/products/{product_id}", headers=buyer_headers).status_code == 404
    assert (
        client.post(
            f"/api/v1/marketplace/products/{product_id}/calculate-price",
            headers=buyer_headers,
            json={"quantity": 10},
        ).status_code
        == 404
    )
    assert client.get("/api/v1/marketplace/suppliers", headers=buyer_headers).json() == []
    assert client.get(f"/api/v1/marketplace/suppliers/{supplier_profile_id}", headers=buyer_headers).status_code == 404
    assert client.get(f"/api/v1/marketplace/images/{image_id}").status_code == 404
    assert (
        client.post(
            "/api/v1/buyer/rfqs",
            headers=buyer_headers,
            json={
                "product_id": product_id,
                "requested_quantity": 10,
                "requirements": "Attempt to create RFQ after supplier deactivation.",
                "delivery_city": "Lahore",
            },
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/buyer/quotations/{q1.json()['id']}/orders",
            headers=buyer_headers,
            json={},
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/v1/buyer/quotations/{q2.json()['id']}/accept",
            headers=buyer_headers,
            json={},
        ).status_code
        == 409
    )
    assert client.get("/api/v1/buyer/dashboard", headers=buyer_headers).json()["metrics"]["available_suppliers_count"] == 0


def test_direct_rbac_and_cross_tenant_matrix_for_all_step1_gap_endpoints(
    client: TestClient,
    db_session: Session,
) -> None:
    """Direct 401/403 RBAC & cross-tenant isolation coverage for every Step 1 untested route."""
    buyer = _register_buyer(client, "rbac.buyer@example.com", "RBAC Buyer")
    sup_a = _register_supplier(client, "rbac.supa@example.com", "RBAC Supplier A")
    sup_b = _register_supplier(client, "rbac.supb@example.com", "RBAC Supplier B")
    admin_headers = _create_admin_headers(client, db_session, "admin.matrix@nexusb2b.com")

    buyer_h = {"Authorization": f"Bearer {buyer['access_token']}"}
    sup_a_h = {"Authorization": f"Bearer {sup_a['access_token']}"}
    sup_b_h = {"Authorization": f"Bearer {sup_b['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)

    # Supplier A creates product + image + shipped order
    prod = _create_product(client, sup_a_h, cat_id, name="Protected Asset", sku="PROT-1")
    prod_id = prod["id"]
    sup_a_profile_id = prod["supplier_id"]

    img_res = client.post(
        f"/api/v1/supplier/products/{prod_id}/images",
        headers=sup_a_h,
        files={"file": ("prot.png", _make_png_bytes(), "image/png")},
    )
    assert img_res.status_code == 201
    img_id = img_res.json()["id"]

    rfq = client.post(
        "/api/v1/buyer/rfqs",
        headers=buyer_h,
        json={
            "product_id": prod_id,
            "requested_quantity": 10,
            "requirements": "Protected RBAC asset quotation specifications.",
            "delivery_city": "Lahore",
        },
    ).json()
    quo = client.post(
        f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
        headers=sup_a_h,
        json={"quoted_quantity": 10, "unit_price_pkr": "2400.00", "delivery_lead_time_days": 3},
    ).json()
    assert client.post(f"/api/v1/buyer/quotations/{quo['id']}/accept", headers=buyer_h).status_code == 200
    order = client.post(f"/api/v1/buyer/quotations/{quo['id']}/orders", headers=buyer_h, json={}).json()
    assert client.post(f"/api/v1/supplier/orders/{order['id']}/process", headers=sup_a_h, json={}).status_code == 200
    assert (
        client.post(
            f"/api/v1/supplier/orders/{order['id']}/ship",
            headers=sup_a_h,
            json={"carrier_name": "TCS", "tracking_number": "TCS-12345"},
        ).status_code
        == 200
    )

    # 1) Unauthenticated checks (401)
    assert client.get("/api/v1/categories").status_code == 401
    assert client.get("/api/v1/marketplace/suppliers").status_code == 401
    assert client.get(f"/api/v1/marketplace/suppliers/{sup_a_profile_id}").status_code == 401
    assert client.post(f"/api/v1/marketplace/products/{prod_id}/calculate-price", json={"quantity": 10}).status_code == 401

    # 2) Role isolation (403)
    assert client.put("/api/v1/buyer/profile", headers=sup_a_h, json={"city": "Multan"}).status_code == 403
    assert client.put("/api/v1/buyer/profile", headers=admin_headers, json={"city": "Multan"}).status_code == 403
    assert client.put("/api/v1/supplier/profile", headers=buyer_h, json={"city": "Multan"}).status_code == 403
    assert client.put("/api/v1/supplier/profile", headers=admin_headers, json={"city": "Multan"}).status_code == 403
    assert client.get("/api/v1/supplier/inventory", headers=buyer_h).status_code == 403
    assert client.get("/api/v1/supplier/inventory", headers=admin_headers).status_code == 403

    # 3) Admin-only endpoints denied to buyer & supplier (403)
    for non_admin_h in (buyer_h, sup_a_h):
        assert client.get("/api/v1/admin/suppliers", headers=non_admin_h).status_code == 403
        assert client.get("/api/v1/admin/products", headers=non_admin_h).status_code == 403
        assert (
            client.get(f"/api/v1/admin/products/{prod_id}/images/{img_id}/content", headers=non_admin_h).status_code
            == 403
        )
        assert client.get("/api/v1/admin/categories", headers=non_admin_h).status_code == 403
        assert (
            client.put(f"/api/v1/admin/categories/{cat_id}", headers=non_admin_h, json={"description": "hack"}).status_code
            == 403
        )

    # 4) Cross-supplier object isolation (403)
    assert client.get(f"/api/v1/supplier/products/{prod_id}", headers=sup_b_h).status_code == 403
    assert client.delete(f"/api/v1/supplier/products/{prod_id}/images/{img_id}", headers=sup_b_h).status_code == 403
    assert client.post(f"/api/v1/supplier/orders/{order['id']}/deliver", headers=sup_b_h, json={}).status_code == 403


def test_foreign_supplier_product_mutation_does_not_lock_victim_row(
    client: TestClient,
    db_session: Session,
) -> None:
    """Rival supplier write attempts must reject with 403 immediately without waiting on victim's row lock."""
    sup_a = _register_supplier(client, "lock.supa@example.com", "Lock Owner Supply")
    sup_b = _register_supplier(client, "lock.supb@example.com", "Lock Rival Supply")
    sup_a_h = {"Authorization": f"Bearer {sup_a['access_token']}"}
    sup_b_h = {"Authorization": f"Bearer {sup_b['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)

    prod = _create_product(client, sup_a_h, cat_id, name="Locked Product", sku="LOCK-01")
    prod_id = prod["id"]

    # Hold an exclusive FOR UPDATE lock on Supplier A's product from an independent session
    locker = TestingSessionLocal()
    try:
        locked = locker.scalar(select(Product).where(Product.id == prod_id).with_for_update())
        assert locked is not None

        # Set a tight lock_timeout on the request session so attempting to lock a foreign row fails fast
        db_session.execute(text("SET LOCAL lock_timeout = '150ms'"))
        res_put = client.put(
            f"/api/v1/supplier/products/{prod_id}",
            headers=sup_b_h,
            json={"name": "Hijacked Name"},
        )
        assert res_put.status_code == 403

        db_session.execute(text("SET LOCAL lock_timeout = '150ms'"))
        res_del = client.delete(f"/api/v1/supplier/products/{prod_id}", headers=sup_b_h)
        assert res_del.status_code == 403

        db_session.execute(text("SET LOCAL lock_timeout = '150ms'"))
        res_inv = client.put(
            f"/api/v1/supplier/products/{prod_id}/inventory",
            headers=sup_b_h,
            json={"available_quantity": 0},
        )
        assert res_inv.status_code == 403

        db_session.execute(text("SET LOCAL lock_timeout = '150ms'"))
        res_tier = client.put(
            f"/api/v1/supplier/products/{prod_id}/pricing-tiers",
            headers=sup_b_h,
            json={"tiers": [{"min_quantity": 10, "max_quantity": 50, "unit_price_pkr": "100.00"}]},
        )
        assert res_tier.status_code == 403
    finally:
        locker.rollback()
        locker.close()


# ---------------------------------------------------------------------------
# Phase 4 — API Security Hardening Regressions
# ---------------------------------------------------------------------------


def test_nul_bytes_rejected_with_422_across_stage1_stage2_schemas_and_search_queries(
    client: TestClient,
    db_session: Session,
) -> None:
    """NUL bytes (\\x00) in any Stage 1/2 body or search query must return 422, never 500."""
    buyer = _register_buyer(client, "nul.buyer@example.com", "Nul Buyer")
    supplier = _register_supplier(client, "nul.supplier@example.com", "Nul Supplier")
    admin_h = _create_admin_headers(client, db_session, "admin.nul@nexusb2b.com")
    buyer_h = {"Authorization": f"Bearer {buyer['access_token']}"}
    sup_h = {"Authorization": f"Bearer {supplier['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_h, cat_id, name="Clean Product", sku="CLEAN-01")
    prod_id = prod["id"]

    # Stage 1 & 2 JSON body payloads containing NUL bytes
    assert (
        client.post(
            "/api/v1/auth/register/buyer",
            json={
                "email": "nul.new.buyer@example.com",
                "password": "ValidPassword123",
                "full_name": "Bad\x00Name",
                "company_name": "Good Co",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/auth/register/supplier",
            json={
                "email": "nul.new.sup@example.com",
                "password": "ValidPassword123",
                "full_name": "Good Name",
                "company_name": "Bad\x00Supply",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": "nul.buyer@example.com", "password": "Bad\x00Password1"},
        ).status_code
        == 422
    )
    assert (
        client.put("/api/v1/buyer/profile", headers=buyer_h, json={"city": "Lahore\x00"}).status_code
        == 422
    )
    assert (
        client.put("/api/v1/supplier/profile", headers=sup_h, json={"description": "Desc\x00"}).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/supplier/products",
            headers=sup_h,
            json={
                "name": "Steel\x00Pipe",
                "description": "Valid description text here.",
                "category_id": cat_id,
                "base_price_pkr": "500.00",
                "min_order_quantity": 1,
                "available_quantity": 10,
            },
        ).status_code
        == 422
    )
    assert (
        client.put(f"/api/v1/supplier/products/{prod_id}", headers=sup_h, json={"sku": "SKU\x001"}).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/v1/admin/products/{prod_id}/status",
            headers=admin_h,
            json={"is_suspended": True, "reason": "Policy\x00Violation"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/admin/categories",
            headers=admin_h,
            json={"name": "Bad\x00Category"},
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/admin/categories/{cat_id}",
            headers=admin_h,
            json={"description": "Bad\x00Desc"},
        ).status_code
        == 422
    )

    # All 7 search query parameters with URL-encoded %00
    assert client.get("/api/v1/marketplace/products?q=steel%00", headers=buyer_h).status_code == 422
    assert client.get("/api/v1/supplier/products?q=steel%00", headers=sup_h).status_code == 422
    assert client.get("/api/v1/admin/products?q=steel%00", headers=admin_h).status_code == 422
    assert client.get("/api/v1/admin/buyers?search=abc%00", headers=admin_h).status_code == 422
    assert client.get("/api/v1/admin/suppliers?search=abc%00", headers=admin_h).status_code == 422
    assert client.get("/api/v1/buyer/orders?q=ORD%00", headers=buyer_h).status_code == 422
    assert client.get("/api/v1/supplier/orders?q=ORD%00", headers=sup_h).status_code == 422


def test_catalog_pagination_overflow_non_finite_prices_and_invalid_utf8_json(
    client: TestClient,
    db_session: Session,
) -> None:
    """Extreme page overflow, Infinity/NaN price filters, and invalid UTF-8 JSON must return 422 (never 500)."""
    buyer = _register_buyer(client, "bounds.buyer@example.com", "Bounds Buyer")
    supplier = _register_supplier(client, "bounds.supplier@example.com", "Bounds Supplier")
    admin_h = _create_admin_headers(client, db_session, "admin.bounds@nexusb2b.com")
    buyer_h = {"Authorization": f"Bearer {buyer['access_token']}"}
    sup_h = {"Authorization": f"Bearer {supplier['access_token']}"}

    # Extreme page overflow -> 422
    assert client.get("/api/v1/marketplace/products?page=10000000000000000000", headers=buyer_h).status_code == 422
    assert client.get("/api/v1/supplier/products?page=10000000000000000000", headers=sup_h).status_code == 422
    assert client.get("/api/v1/admin/products?page=10000000000000000000", headers=admin_h).status_code == 422

    # Valid high page beyond total_pages -> clean 200 empty items
    high_page = client.get("/api/v1/marketplace/products?page=5000", headers=buyer_h)
    assert high_page.status_code == 200
    assert high_page.json()["items"] == []

    # Non-finite / overflowing price filters -> 422
    for qs in ("min_price=Infinity", "max_price=Infinity", "min_price=NaN", "max_price=999999999999999"):
        res = client.get(f"/api/v1/marketplace/products?{qs}", headers=buyer_h)
        assert res.status_code == 422, f"Expected 422 for {qs}, got {res.status_code}"

    # Invalid UTF-8 bytes on ExactDecimalAPIRoute endpoints -> sanitized 422 (never 500)
    bad_utf8_buyer = client.post(
        "/api/v1/buyer/rfqs",
        headers={**buyer_h, "Content-Type": "application/json"},
        content=b"\xff\xfe{\"invalid\": true}",
    )
    assert bad_utf8_buyer.status_code == 422
    assert bad_utf8_buyer.json()["detail"][0]["msg"] == "Request body must be valid JSON."

    bad_utf8_sup = client.post(
        "/api/v1/supplier/products",
        headers={**sup_h, "Content-Type": "application/json"},
        content=b"\x80\x81\x82",
    )
    assert bad_utf8_sup.status_code == 422
    assert bad_utf8_sup.json()["detail"][0]["msg"] == "Request body must be valid JSON."


def test_http_security_headers_and_production_openapi_disabled(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """API responses emit defensive security headers and production disables /docs, /redoc, and /openapi.json."""
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.headers.get("x-content-type-options") == "nosniff"
    assert health.headers.get("x-frame-options") == "DENY"
    assert health.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert "camera=()" in (health.headers.get("permissions-policy") or "")
    assert "frame-ancestors 'none'" in (health.headers.get("content-security-policy") or "")

    # Auth endpoints must also emit Cache-Control: no-store
    reg = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": "headers.buyer@example.com",
            "password": "ValidPassword123",
            "full_name": "Header Buyer",
            "company_name": "Header Corp",
        },
    )
    assert reg.status_code == 201
    assert "no-store" in (reg.headers.get("cache-control") or "").lower()
    assert (reg.headers.get("pragma") or "").lower() == "no-cache"

    # Production environment disables /docs, /redoc, AND /openapi.json, and emits HSTS
    monkeypatch.setenv("APP_ENV", "production")
    get_settings.cache_clear()
    try:
        prod_app = create_app()
        with TestClient(prod_app) as prod_client:
            assert prod_client.get("/docs").status_code == 404
            assert prod_client.get("/redoc").status_code == 404
            assert prod_client.get("/openapi.json").status_code == 404
            prod_root = prod_client.get("/")
            assert prod_root.status_code == 200
            assert "max-age=" in (prod_root.headers.get("strict-transport-security") or "")
    finally:
        monkeypatch.delenv("APP_ENV", raising=False)
        get_settings.cache_clear()


def test_image_upload_rate_limiting(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Product image upload endpoint enforces sliding-window rate limiting."""
    supplier = _register_supplier(client, "upload.limit@example.com", "Upload Limit Co")
    sup_h = {"Authorization": f"Bearer {supplier['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_h, cat_id, name="Upload Rate Product", sku="UP-01")
    prod_id = prod["id"]

    settings = get_settings()
    patched = SimpleNamespace(
        UPLOAD_RATE_LIMIT_MAX_ATTEMPTS=2,
        UPLOAD_RATE_LIMIT_WINDOW_SECONDS=900,
        LOGIN_RATE_LIMIT_MAX_ATTEMPTS=settings.LOGIN_RATE_LIMIT_MAX_ATTEMPTS,
        LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=settings.LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS,
        LOGIN_RATE_LIMIT_WINDOW_SECONDS=settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS,
        REGISTER_RATE_LIMIT_MAX_ATTEMPTS=30,
        REGISTER_RATE_LIMIT_WINDOW_SECONDS=900,
    )
    monkeypatch.setattr(rate_limit, "get_settings", lambda: patched)

    png = _make_png_bytes()
    for idx in range(2):
        res = client.post(
            f"/api/v1/supplier/products/{prod_id}/images",
            headers=sup_h,
            files={"file": (f"img{idx}.png", png, "image/png")},
        )
        assert res.status_code == 201

    throttled = client.post(
        f"/api/v1/supplier/products/{prod_id}/images",
        headers=sup_h,
        files={"file": ("img2.png", png, "image/png")},
    )
    assert throttled.status_code == 429
    assert int(throttled.headers["Retry-After"]) >= 1


def test_search_ilike_wildcards_escaped_and_sql_injection_neutralized(
    client: TestClient,
    db_session: Session,
) -> None:
    """ILIKE wildcards (% and _) are escaped literally and SQLi payloads never broaden results."""
    buyer = _register_buyer(client, "sqli.buyer@example.com", "Alpha Buyer")
    supplier = _register_supplier(client, "sqli.supplier@example.com", "Alpha Supply")
    admin_h = _create_admin_headers(client, db_session, "admin.sqli@nexusb2b.com")
    buyer_h = {"Authorization": f"Bearer {buyer['access_token']}"}
    sup_h = {"Authorization": f"Bearer {supplier['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)

    _create_product(client, sup_h, cat_id, name="Standard Copper Wire", sku="COP-100")
    _create_product(client, sup_h, cat_id, name="Discount 50% Copper", sku="COP-50PCT")

    # Searching literal "%" must ONLY match the product containing "%", NOT all products
    mkt_pct = client.get("/api/v1/marketplace/products", params={"q": "%"}, headers=buyer_h)
    assert mkt_pct.status_code == 200
    assert mkt_pct.json()["total"] == 1
    assert mkt_pct.json()["items"][0]["sku"] == "COP-50PCT"

    sup_pct = client.get("/api/v1/supplier/products", params={"q": "%"}, headers=sup_h)
    assert sup_pct.status_code == 200
    assert sup_pct.json()["total"] == 1

    adm_pct = client.get("/api/v1/admin/products", params={"q": "%"}, headers=admin_h)
    assert adm_pct.status_code == 200
    assert adm_pct.json()["products"]["total"] == 1

    adm_buyers_pct = client.get("/api/v1/admin/buyers", params={"search": "%"}, headers=admin_h)
    assert adm_buyers_pct.status_code == 200
    assert adm_buyers_pct.json() == []

    adm_sup_pct = client.get("/api/v1/admin/suppliers", params={"search": "%"}, headers=admin_h)
    assert adm_sup_pct.status_code == 200
    assert adm_sup_pct.json() == []

    # Classic SQLi payloads return 0 results safely (parameterized)
    for sqli in ("' OR '1'='1", "'; DROP TABLE users; --", "\" OR 1=1 --"):
        r = client.get("/api/v1/marketplace/products", params={"q": sqli}, headers=buyer_h)
        assert r.status_code == 200
        assert r.json()["total"] == 0
