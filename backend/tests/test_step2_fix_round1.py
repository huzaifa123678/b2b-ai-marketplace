"""Hardening Step 2 Fix Round 1 — Comprehensive security regression suite.

Covers:
- F-01: Independent per-user and per-IP upload rate limits + concurrency atomicity
- F-02: Early upload rejection before multipart parsing, Content-Length & streamed caps,
        ClientDisconnect handling, DB transaction release across I/O, and revalidation before commit
- F-03: Pillow format allowlist, metadata stripping, malformed/truncated/unsupported/oversized images
- F-04: Fail-closed APP_ENV allowlist and HSTS / production config invariants
- F-06: PostgreSQL shared multi-worker rate limiting, expired cleanup, fail-closed 503 policy,
        and trusted-proxy right-to-left X-Forwarded-For extraction
- P3:   revoked_tokens.expires_at index + migration 0011 round-trip, Cache-Control: no-store on
        sensitive authenticated routes, JWT iss/aud + finite claims + legacy rollover policy,
        inactive buyer count exclusion, and bounded admin pagination with X-Total-Count.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
import jwt
from PIL import Image, PngImagePlugin
from pydantic import ValidationError
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect, Request as StarletteRequest

from app.api.v1 import supplier as supplier_api
from app.core import rate_limit
from app.core.config import Settings, get_settings
from app.core.rate_limit import (
    LoginRateLimiter,
    SlidingWindowRateLimiter,
    get_client_ip,
)
from app.core.security import create_access_token, decode_access_token
from app.core.uploads import parse_bounded_image_upload
from app.db.session import get_db
from app.main import app, create_app
from app.models import Category, ProductImage, RateLimitEvent, User
from scripts.bootstrap_admin import bootstrap_admin_account
from tests.conftest import TEST_DB_URL, TestingSessionLocal


def _register_buyer(client: TestClient, email: str, company: str = "F1 Buyer Co") -> dict:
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


def _register_supplier(client: TestClient, email: str, company: str = "F1 Supplier Co") -> dict:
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


def _create_admin_headers(client: TestClient, db_session: Session, email: str) -> dict[str, str]:
    bootstrap_admin_account(
        db_session,
        email=email,
        password="AdminStrongPassword123",
        full_name="F1 Admin",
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


def _create_product(
    client: TestClient,
    supplier_headers: dict[str, str],
    category_id: str,
    *,
    sku: str,
) -> dict:
    res = client.post(
        "/api/v1/supplier/products",
        headers=supplier_headers,
        json={
            "name": f"Product {sku}",
            "description": "Industrial bulk product for Step 2 Fix Round 1 testing.",
            "category_id": category_id,
            "sku": sku,
            "unit_of_measure": "unit",
            "base_price_pkr": "1200.00",
            "min_order_quantity": 5,
            "available_quantity": 100,
            "low_stock_threshold": 5,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _make_image_bytes(fmt: str = "PNG", size: tuple[int, int] = (48, 48)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color=(40, 110, 190)).save(buf, format=fmt)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# F-01: Independent per-user & per-IP upload limits + concurrent burst safety
# ---------------------------------------------------------------------------


def test_upload_rate_limit_enforces_shared_ip_budget_across_multiple_suppliers(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Multiple supplier accounts sharing one IP cannot bypass UPLOAD_RATE_LIMIT_IP_MAX_ATTEMPTS."""
    s1 = _register_supplier(client, "multiip.sup1@example.com", "MultiIP One")
    s2 = _register_supplier(client, "multiip.sup2@example.com", "MultiIP Two")
    h1 = {"Authorization": f"Bearer {s1['access_token']}"}
    h2 = {"Authorization": f"Bearer {s2['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    p1 = _create_product(client, h1, cat_id, sku="MIP-01")
    p2 = _create_product(client, h2, cat_id, sku="MIP-02")

    settings = get_settings()
    patched = SimpleNamespace(
        UPLOAD_RATE_LIMIT_MAX_ATTEMPTS=5,
        UPLOAD_RATE_LIMIT_IP_MAX_ATTEMPTS=3,
        UPLOAD_RATE_LIMIT_WINDOW_SECONDS=900,
        LOGIN_RATE_LIMIT_MAX_ATTEMPTS=settings.LOGIN_RATE_LIMIT_MAX_ATTEMPTS,
        LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=settings.LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS,
        LOGIN_RATE_LIMIT_WINDOW_SECONDS=settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS,
        REGISTER_RATE_LIMIT_MAX_ATTEMPTS=30,
        REGISTER_RATE_LIMIT_WINDOW_SECONDS=900,
        trusted_proxy_networks=(),
        RATE_LIMIT_FAILURE_POLICY="fail_closed",
        is_production=False,
    )
    monkeypatch.setattr(rate_limit, "get_settings", lambda: patched)

    png = _make_image_bytes("PNG")
    # Supplier 1 uses 2 of IP budget (3)
    for idx in range(2):
        r = client.post(
            f"/api/v1/supplier/products/{p1['id']}/images",
            headers=h1,
            files={"file": (f"s1_{idx}.png", png, "image/png")},
        )
        assert r.status_code == 201, r.text

    # Supplier 2 uses 3rd IP slot -> succeeds
    r3 = client.post(
        f"/api/v1/supplier/products/{p2['id']}/images",
        headers=h2,
        files={"file": ("s2_0.png", png, "image/png")},
    )
    assert r3.status_code == 201, r3.text

    # Supplier 2's 2nd upload (4th on shared IP) MUST hit 429 even though s2's user budget (5) isn't full
    r4 = client.post(
        f"/api/v1/supplier/products/{p2['id']}/images",
        headers=h2,
        files={"file": ("s2_1.png", png, "image/png")},
    )
    assert r4.status_code == 429
    assert int(r4.headers["Retry-After"]) >= 1

    # Verify atomic rollback: rejected 4th attempt did NOT consume s2's user budget (still 1, not 2)
    monkeypatch.setattr(supplier_api, "get_client_ip", lambda _req: "198.51.100.77")
    r5 = client.post(
        f"/api/v1/supplier/products/{p2['id']}/images",
        headers=h2,
        files={"file": ("s2_newip.png", png, "image/png")},
    )
    assert r5.status_code == 201, r5.text


def test_concurrent_upload_burst_never_exceeds_atomic_limit(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simultaneous upload requests from one supplier respect exact per-user atomic budget."""
    sup = _register_supplier(client, "conc.upload@example.com", "Conc Upload Co")
    sup_h = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_h, cat_id, sku="CONC-UP-01")

    settings = get_settings()
    patched = SimpleNamespace(
        UPLOAD_RATE_LIMIT_MAX_ATTEMPTS=2,
        UPLOAD_RATE_LIMIT_IP_MAX_ATTEMPTS=10,
        UPLOAD_RATE_LIMIT_WINDOW_SECONDS=900,
        LOGIN_RATE_LIMIT_MAX_ATTEMPTS=settings.LOGIN_RATE_LIMIT_MAX_ATTEMPTS,
        LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=settings.LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS,
        LOGIN_RATE_LIMIT_WINDOW_SECONDS=settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS,
        REGISTER_RATE_LIMIT_MAX_ATTEMPTS=30,
        REGISTER_RATE_LIMIT_WINDOW_SECONDS=900,
        trusted_proxy_networks=(),
        RATE_LIMIT_FAILURE_POLICY="fail_closed",
        is_production=False,
    )
    monkeypatch.setattr(rate_limit, "get_settings", lambda: patched)
    png = _make_image_bytes("PNG")

    def _per_request_db():
        sess = TestingSessionLocal()
        try:
            yield sess
        finally:
            sess.close()

    def _upload(idx: int) -> int:
        with TestClient(app) as c:
            res = c.post(
                f"/api/v1/supplier/products/{prod['id']}/images",
                headers=sup_h,
                files={"file": (f"burst_{idx}.png", png, "image/png")},
            )
            return res.status_code

    previous_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _per_request_db
    try:
        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(_upload, range(6)))
    finally:
        if previous_override is not None:
            app.dependency_overrides[get_db] = previous_override
        else:
            app.dependency_overrides.pop(get_db, None)

    assert statuses.count(201) == 2, f"Expected exactly 2 uploads admitted, got {statuses}"
    assert statuses.count(429) == 4, f"Expected 4 uploads throttled, got {statuses}"


# ---------------------------------------------------------------------------
# F-02: Early upload rejection, Content-Length & streamed caps, ClientDisconnect,
#       DB transaction release, and revalidation before commit
# ---------------------------------------------------------------------------


def test_unauthorized_and_oversized_uploads_rejected_before_multipart_parsing(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unauthenticated, wrong-role, and oversized Content-Length uploads reject BEFORE form parsing."""
    buyer = _register_buyer(client, "early.buyer@example.com")
    sup = _register_supplier(client, "early.sup@example.com")
    buyer_h = {"Authorization": f"Bearer {buyer['access_token']}"}
    sup_h = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_h, cat_id, sku="EARLY-01")
    url = f"/api/v1/supplier/products/{prod['id']}/images"

    parse_calls = 0
    orig_form = StarletteRequest.form

    def spy_form(self, *args, **kwargs):
        nonlocal parse_calls
        parse_calls += 1
        return orig_form(self, *args, **kwargs)

    monkeypatch.setattr(StarletteRequest, "form", spy_form)

    # 1) Unauthenticated -> 401 with zero form parse calls
    assert client.post(url, files={"file": ("a.png", _make_image_bytes(), "image/png")}).status_code == 401
    # 2) Buyer role -> 403 with zero form parse calls
    assert client.post(url, headers=buyer_h, files={"file": ("a.png", _make_image_bytes(), "image/png")}).status_code == 403
    # 3) Oversized declared Content-Length (> 5MB + 128KB) -> 413 before reading stream
    oversized_res = client.post(
        url,
        headers={
            **sup_h,
            "Content-Type": "multipart/form-data; boundary=----TestBoundary",
            "Content-Length": str(10 * 1024 * 1024),
        },
        content=b"small",
    )
    assert oversized_res.status_code == 413
    assert parse_calls == 0


def test_chunked_oversized_upload_and_client_disconnect_handled_safely() -> None:
    """Bounded parser enforces streamed byte limit without Content-Length and handles ClientDisconnect."""
    import asyncio

    # 1) Oversized streamed multipart payload with NO Content-Length header -> HTTP 413
    first_chunk = True

    async def _oversized_receive():
        nonlocal first_chunk
        if first_chunk:
            first_chunk = False
            preamble = (
                b"------b\r\n"
                b'Content-Disposition: form-data; name="file"; filename="oversized.png"\r\n'
                b"Content-Type: image/png\r\n\r\n"
            )
            return {"type": "http.request", "body": preamble + (b"A" * (1024 * 1024)), "more_body": True}
        return {"type": "http.request", "body": b"A" * (1024 * 1024), "more_body": True}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/supplier/products/00000000-0000-0000-0000-000000000001/images",
        "headers": [(b"content-type", b"multipart/form-data; boundary=----b")],
    }
    req_oversized = Request(scope, _oversized_receive)
    with pytest.raises(HTTPException) as exc_info:
        asyncio.run(parse_bounded_image_upload(req_oversized))
    assert exc_info.value.status_code == 413

    # 2) Interrupted client upload (ClientDisconnect) -> HTTP 400 cleanly
    async def _disconnect_receive():
        return {"type": "http.disconnect"}

    req_disconnect = Request(scope, _disconnect_receive)
    with pytest.raises(HTTPException) as exc_disc:
        asyncio.run(parse_bounded_image_upload(req_disconnect))
    assert exc_disc.value.status_code == 400
    assert "interrupted" in exc_disc.value.detail.lower()


def test_upload_releases_db_transaction_during_decode_and_revalidates_before_commit(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DB transaction is released before image decode and deactivated supplier is blocked before commit."""
    from app.services import marketplace_service

    sup = _register_supplier(client, "txrelease.sup@example.com", "TxRelease Co")
    sup_h = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_h, cat_id, sku="TXREL-01")

    observed_in_tx: list[bool] = []
    real_validate = marketplace_service.validate_and_reencode_product_image

    async def spy_validate(upload):
        # Verify the precheck read transaction was released before decoding untrusted bytes
        observed_in_tx.append(db_session.in_transaction())
        return await real_validate(upload)

    monkeypatch.setattr(marketplace_service, "validate_and_reencode_product_image", spy_validate)
    res = client.post(
        f"/api/v1/supplier/products/{prod['id']}/images",
        headers=sup_h,
        files={"file": ("clean.png", _make_image_bytes("PNG"), "image/png")},
    )
    assert res.status_code == 201, res.text
    assert observed_in_tx == [False], "DB transaction remained open during async image decoding!"

    # Now simulate supplier account deactivation mid-upload (after precheck, during decode)
    async def deactivate_during_decode(upload):
        result = await real_validate(upload)
        user = db_session.scalar(select(User).where(User.id == sup["user"]["id"]))
        assert user is not None
        user.is_active = False
        db_session.commit()
        return result

    monkeypatch.setattr(
        marketplace_service, "validate_and_reencode_product_image", deactivate_during_decode
    )
    blocked = client.post(
        f"/api/v1/supplier/products/{prod['id']}/images",
        headers=sup_h,
        files={"file": ("after_deact.png", _make_image_bytes("PNG"), "image/png")},
    )
    assert blocked.status_code == 403
    # Ensure only the 1st image exists in DB (nothing committed from blocked upload)
    img_count = len(
        list(db_session.scalars(select(ProductImage).where(ProductImage.product_id == prod["id"])).all())
    )
    assert img_count == 1


# ---------------------------------------------------------------------------
# F-03: Pillow hardening — formats allowlist, metadata stripping, malformed images
# ---------------------------------------------------------------------------


def test_pillow_strips_metadata_and_rejects_unsupported_truncated_and_malformed_images(
    client: TestClient,
    db_session: Session,
) -> None:
    """Legitimate JPEG/PNG/WEBP succeed with metadata stripped; GIF/TIFF/truncated/garbage rejected 400."""
    sup = _register_supplier(client, "pillow.sec@example.com", "Pillow Sec Co")
    sup_h = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_h, cat_id, sku="PILSEC-01")
    url = f"/api/v1/supplier/products/{prod['id']}/images"

    # 1) PNG carrying sensitive text metadata chunk -> stored image must strip it completely
    meta = PngImagePlugin.PngInfo()
    meta.add_text("SecretComment", "TOP_SECRET_EXIF_PAYLOAD_12345")
    png_with_meta = BytesIO()
    Image.new("RGB", (40, 40), color=(10, 20, 30)).save(png_with_meta, format="PNG", pnginfo=meta)
    assert b"TOP_SECRET_EXIF_PAYLOAD_12345" in png_with_meta.getvalue()

    up_png = client.post(url, headers=sup_h, files={"file": ("meta.png", png_with_meta.getvalue(), "image/png")})
    assert up_png.status_code == 201, up_png.text
    stored_row = db_session.scalar(select(ProductImage).where(ProductImage.id == up_png.json()["id"]))
    assert stored_row is not None
    stored_path = Path(get_settings().UPLOAD_DIR) / stored_row.storage_filename
    assert b"TOP_SECRET_EXIF_PAYLOAD_12345" not in stored_path.read_bytes()

    # 2) Legitimate JPEG & WEBP succeed
    assert client.post(url, headers=sup_h, files={"file": ("ok.jpg", _make_image_bytes("JPEG"), "image/jpeg")}).status_code == 201
    assert client.post(url, headers=sup_h, files={"file": ("ok.webp", _make_image_bytes("WEBP"), "image/webp")}).status_code == 201

    # 3) Unsupported formats disguised with image/png header (GIF, TIFF, BMP) -> 400
    for fmt in ("GIF", "TIFF", "BMP"):
        bad = client.post(url, headers=sup_h, files={"file": (f"fake.{fmt.lower()}", _make_image_bytes(fmt), "image/png")})
        assert bad.status_code == 400, f"Expected 400 for disguised {fmt}, got {bad.status_code}"

    # 4) Truncated PNG & random garbage bytes -> 400
    truncated = _make_image_bytes("PNG")[:35]
    assert client.post(url, headers=sup_h, files={"file": ("trunc.png", truncated, "image/png")}).status_code == 400
    assert client.post(url, headers=sup_h, files={"file": ("junk.png", b"not-an-image-at-all", "image/png")}).status_code == 400


# ---------------------------------------------------------------------------
# F-04: Fail-closed APP_ENV allowlist & production invariants
# ---------------------------------------------------------------------------


def test_app_env_validation_rejects_unknown_values_and_enforces_prod_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unknown APP_ENV values or fail_open rate limit in production must fail startup validation."""
    base_kwargs = {
        "DATABASE_URL": "postgresql+psycopg://u:p@localhost:5432/db",
        "JWT_SECRET_KEY": "K9x2!vP7#mQ4@nR8$tW3%zY6^bC1&fH5*jL0(dG2",
    }
    for bad_env in ("prod", "qa", "unknown", "", "   "):
        with pytest.raises(ValidationError):
            Settings(APP_ENV=bad_env, **base_kwargs)

    # Valid normalized envs accepted
    s_prod = Settings(APP_ENV="  PrOdUcTiOn  ", **base_kwargs)
    assert s_prod.APP_ENV == "production"
    assert s_prod.is_production is True

    # fail_open forbidden in production
    with pytest.raises(ValidationError):
        Settings(APP_ENV="production", RATE_LIMIT_FAILURE_POLICY="fail_open", **base_kwargs)

    # ENABLE_HSTS=false suppresses HSTS header cleanly ONLY when explicitly paired with verified HTTPS edge proxy
    monkeypatch.setenv("APP_ENV", "PRODUCTION")
    monkeypatch.setenv("JWT_SECRET_KEY", "K9x2!vP7#mQ4@nR8$tW3%zY6^bC1&fH5*jL0(dG2")
    monkeypatch.setenv("ENABLE_HSTS", "false")
    monkeypatch.setenv("TRUSTED_HTTPS_EDGE", "true")
    monkeypatch.setenv("TRUSTED_PROXY_IPS", "10.0.0.0/8")
    get_settings.cache_clear()
    try:
        prod_app = create_app()
        with TestClient(prod_app) as prod_client:
            assert prod_client.get("/docs").status_code == 404
            assert "strict-transport-security" not in prod_client.get("/").headers
    finally:
        monkeypatch.delenv("APP_ENV", raising=False)
        monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
        monkeypatch.delenv("ENABLE_HSTS", raising=False)
        monkeypatch.delenv("TRUSTED_HTTPS_EDGE", raising=False)
        monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# F-06: Distributed PostgreSQL rate limiting, expiry cleanup, fail-closed 503,
#       and trusted-proxy X-Forwarded-For extraction
# ---------------------------------------------------------------------------


def test_distributed_rate_limiters_share_state_across_independent_worker_instances(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Independent limiter instances (simulating separate workers) share PostgreSQL budgets and purge expired entries."""
    worker_a_reg = SlidingWindowRateLimiter(prefix="register")
    worker_b_reg = SlidingWindowRateLimiter(prefix="register")

    allowed_1, _ = worker_a_reg.consume("203.0.113.10", max_attempts=2, window_seconds=60)
    allowed_2, _ = worker_b_reg.consume("203.0.113.10", max_attempts=2, window_seconds=60)
    allowed_3, retry_after = worker_a_reg.consume("203.0.113.10", max_attempts=2, window_seconds=60)
    assert (allowed_1, allowed_2, allowed_3) == (True, True, False)
    assert retry_after >= 1

    # Simulate expiry of those shared rows -> next attempt cleans them up and succeeds
    db_session.execute(
        text("UPDATE rate_limit_events SET expires_at = now() - interval '5 seconds' WHERE scope = 'register'")
    )
    db_session.commit()
    allowed_after_expiry, _ = worker_b_reg.consume("203.0.113.10", max_attempts=2, window_seconds=60)
    assert allowed_after_expiry is True

    # Two independent LoginRateLimiter instances also share PostgreSQL state
    settings = get_settings()
    patched = SimpleNamespace(
        LOGIN_RATE_LIMIT_MAX_ATTEMPTS=1,
        LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=5,
        LOGIN_RATE_LIMIT_WINDOW_SECONDS=60,
        RATE_LIMIT_FAILURE_POLICY="fail_closed",
        is_production=False,
    )
    monkeypatch.setattr(rate_limit, "get_settings", lambda: patched)
    login_worker_a = LoginRateLimiter()
    login_worker_b = LoginRateLimiter()
    ok1, _, res_id = login_worker_a.acquire("203.0.113.11", "worker@example.com")
    assert ok1 is True and res_id is not None
    login_worker_a.settle_failure("203.0.113.11", "worker@example.com", res_id)
    ok2, retry2, _ = login_worker_b.acquire("203.0.113.11", "worker@example.com")
    assert ok2 is False and retry2 >= 1


def test_rate_limiter_fails_closed_with_503_when_shared_store_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When PostgreSQL rate-limit store is unreachable, fail_closed returns HTTP 503 (no silent bypass)."""
    class BrokenSession:
        def execute(self, *args, **kwargs):
            raise OperationalError("SELECT 1", {}, Exception("db down"))

        def close(self) -> None:
            pass

    monkeypatch.setattr(rate_limit, "_session_factory", lambda: BrokenSession())
    limiter = SlidingWindowRateLimiter(prefix="register")
    with pytest.raises(HTTPException) as exc_info:
        limiter.consume("203.0.113.55", max_attempts=5, window_seconds=60)
    assert exc_info.value.status_code == 503


def test_trusted_proxy_ip_extraction_prevents_spoofing_and_handles_proxy_chains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Untrusted clients cannot spoof XFF; trusted proxy chains resolve rightmost untrusted client IP."""
    # Invalid CIDR rejected at startup
    with pytest.raises(ValidationError):
        Settings(
            DATABASE_URL="postgresql+psycopg://u:p@localhost:5432/db",
            JWT_SECRET_KEY="a" * 40,
            TRUSTED_PROXY_IPS="not-a-cidr",
        )

    # Configure trusted proxy CIDR 10.0.0.0/8
    trusted_settings = Settings(
        DATABASE_URL="postgresql+psycopg://u:p@localhost:5432/db",
        JWT_SECRET_KEY="a" * 40,
        TRUSTED_PROXY_IPS="10.0.0.0/8, 127.0.0.1/32",
    )
    monkeypatch.setattr(rate_limit, "get_settings", lambda: trusted_settings)

    # 1) Direct untrusted peer spoofing X-Forwarded-For -> ignored
    req_untrusted = Request(
        {
            "type": "http",
            "client": ("198.51.100.42", 12345),
            "headers": [(b"x-forwarded-for", b"1.2.3.4")],
        }
    )
    assert get_client_ip(req_untrusted) == "198.51.100.42"

    # 2) Legitimate proxy chain with client-injected spoofed left IP -> picks rightmost untrusted IP
    req_chain = Request(
        {
            "type": "http",
            "client": ("10.0.0.1", 443),
            "headers": [(b"x-forwarded-for", b"1.2.3.4, 203.0.113.99, 10.0.0.2")],
        }
    )
    assert get_client_ip(req_chain) == "203.0.113.99"

    # 3) Malformed hop right before trusted proxy -> falls back safely to direct peer IP
    req_malformed = Request(
        {
            "type": "http",
            "client": ("10.0.0.1", 443),
            "headers": [(b"x-forwarded-for", b"203.0.113.99, garbage-ip, 10.0.0.2")],
        }
    )
    assert get_client_ip(req_malformed) == "10.0.0.1"


# ---------------------------------------------------------------------------
# P3 Defense-in-Depth: Index, Cache-Control, JWT iss/aud, inactive buyers, admin bounds
# ---------------------------------------------------------------------------


def test_p3_revoked_tokens_index_and_migration_0011_round_trip(db_session: Session) -> None:
    """Migration 0011 creates ix_revoked_tokens_expires_at and rate_limit_events and downgrades/upgrades cleanly."""
    idx_exists = db_session.scalar(
        text(
            "SELECT 1 FROM pg_indexes WHERE tablename = 'revoked_tokens' "
            "AND indexname = 'ix_revoked_tokens_expires_at'"
        )
    )
    assert idx_exists == 1
    db_session.rollback()

    backend_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", TEST_DB_URL.replace("%", "%%"))

    import os

    orig = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = TEST_DB_URL
    try:
        command.downgrade(cfg, "0010_stage3d_order_tracking")
        assert db_session.scalar(text("SELECT version_num FROM alembic_version")) == "0010_stage3d_order_tracking"
        assert db_session.scalar(text("SELECT to_regclass('rate_limit_events')")) is None
        command.upgrade(cfg, "head")
        assert db_session.scalar(text("SELECT version_num FROM alembic_version")) == "0012_step3_category_uniqueness"
        assert db_session.scalar(text("SELECT to_regclass('rate_limit_events')")) is not None
    finally:
        if orig is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = orig


def test_p3_jwt_issuer_audience_finite_claims_and_legacy_migration_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Tokens enforce iss/aud and finite timestamps by default, with explicit legacy rollover flag."""
    settings = get_settings()
    sub = str(uuid4())
    tok, _, _ = create_access_token(subject=sub, role="BUYER")
    decoded = decode_access_token(tok)
    assert decoded["iss"] == settings.JWT_ISSUER
    assert decoded["aud"] == settings.JWT_AUDIENCE

    now_ts = int(datetime.now(timezone.utc).timestamp())
    exp_ts = int((datetime.now(timezone.utc) + timedelta(minutes=30)).timestamp())

    # Legacy token missing iss/aud -> rejected by default
    legacy_payload = {
        "sub": sub,
        "role": "BUYER",
        "jti": str(uuid4()),
        "type": "access",
        "iat": now_ts,
        "exp": exp_ts,
    }
    legacy_token = jwt.encode(legacy_payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(legacy_token)

    # Wrong issuer / audience -> rejected
    wrong_iss = jwt.encode(
        {**legacy_payload, "iss": "evil-issuer", "aud": settings.JWT_AUDIENCE},
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    wrong_aud = jwt.encode(
        {**legacy_payload, "iss": settings.JWT_ISSUER, "aud": "evil-audience"},
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(wrong_iss)
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(wrong_aud)

    # Non-finite float iat (Infinity) -> rejected
    inf_token = jwt.encode(
        {**legacy_payload, "iss": settings.JWT_ISSUER, "aud": settings.JWT_AUDIENCE, "iat": float("inf")},
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(inf_token)

    # Explicit temporary rollout flag accepts unscoped legacy token, while STILL rejecting wrong iss/aud
    monkeypatch.setenv("JWT_ALLOW_LEGACY_UNSCOPED_TOKENS", "true")
    get_settings.cache_clear()
    try:
        assert decode_access_token(legacy_token)["sub"] == sub
        with pytest.raises(jwt.InvalidTokenError):
            decode_access_token(wrong_iss)
        with pytest.raises(jwt.InvalidTokenError):
            decode_access_token(wrong_aud)
    finally:
        monkeypatch.delenv("JWT_ALLOW_LEGACY_UNSCOPED_TOKENS", raising=False)
        get_settings.cache_clear()


def test_p3_sensitive_cache_headers_inactive_buyer_dashboard_count_and_bounded_admin_lists(
    client: TestClient,
    db_session: Session,
) -> None:
    """Sensitive routes emit no-store; supplier dashboard excludes inactive buyers; admin lists support bounds + X-Total-Count."""
    b1 = _register_buyer(client, "p3.buyer1@example.com", "Active Buyer One")
    b2 = _register_buyer(client, "p3.buyer2@example.com", "Inactive Buyer Two")
    sup = _register_supplier(client, "p3.sup@example.com", "P3 Supplier")
    admin_h = _create_admin_headers(client, db_session, "admin.p3@nexusb2b.com")
    buyer_h = {"Authorization": f"Bearer {b1['access_token']}"}
    sup_h = {"Authorization": f"Bearer {sup['access_token']}"}

    # Deactivate buyer 2
    u2 = db_session.scalar(select(User).where(User.id == b2["user"]["id"]))
    assert u2 is not None
    u2.is_active = False
    db_session.commit()

    # 1) Cache-Control: no-store on buyer, supplier, admin authenticated endpoints
    b_dash = client.get("/api/v1/buyer/dashboard", headers=buyer_h)
    s_dash = client.get("/api/v1/supplier/dashboard", headers=sup_h)
    a_dash = client.get("/api/v1/admin/dashboard", headers=admin_h)
    for res in (b_dash, s_dash, a_dash):
        assert res.status_code == 200
        assert "no-store" in (res.headers.get("cache-control") or "").lower()
        assert (res.headers.get("pragma") or "").lower() == "no-cache"

    # 2) Supplier dashboard counts ONLY active buyers (1, not 2)
    assert s_dash.json()["metrics"]["registered_buyers_count"] == 1

    # 3) Bounded admin buyer/supplier directories preserve array shape + emit X-Total-Count
    bounded_buyers = client.get("/api/v1/admin/buyers?limit=1&offset=0", headers=admin_h)
    assert bounded_buyers.status_code == 200
    assert len(bounded_buyers.json()) == 1
    assert bounded_buyers.headers.get("x-total-count") == "2"

    # Oversized limit rejected cleanly with 422
    assert client.get("/api/v1/admin/buyers?limit=1000", headers=admin_h).status_code == 422
    assert client.get("/api/v1/admin/suppliers?limit=1000", headers=admin_h).status_code == 422
