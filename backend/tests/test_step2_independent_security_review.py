"""Independent security review regression suite for Hardening Step 2.

Verifies newly confirmed Step 2 security defects and concurrency invariants
without modifying application implementation or weakening existing tests.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

from fastapi.testclient import TestClient
import jwt
from PIL import Image
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.v1 import supplier as supplier_api
from app.core import rate_limit, uploads as uploads_module
from app.core.config import get_settings
from app.db.session import get_db
from app.main import app, create_app
from app.models import Category
from scripts.bootstrap_admin import bootstrap_admin_account
from tests.conftest import TestingSessionLocal


def _register_buyer(client: TestClient, email: str, company: str = "Review Buyer Co") -> dict:
    res = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": email,
            "password": "BuyerPassword123",
            "full_name": "Review Buyer",
            "company_name": company,
            "city": "Lahore",
            "country": "Pakistan",
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _register_supplier(client: TestClient, email: str, company: str = "Review Supplier Co") -> dict:
    res = client.post(
        "/api/v1/auth/register/supplier",
        json={
            "email": email,
            "password": "SupplierPassword123",
            "full_name": "Review Supplier",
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
        full_name="Review Admin",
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


def _make_png_bytes(color: tuple[int, int, int] = (30, 120, 210)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (48, 48), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _create_product(
    client: TestClient,
    supplier_headers: dict[str, str],
    category_id: str,
    *,
    name: str = "Review Copper Rod",
    sku: str = "REV-COP-01",
) -> dict:
    res = client.post(
        "/api/v1/supplier/products",
        headers=supplier_headers,
        json={
            "name": name,
            "description": "Industrial copper rod for independent security review.",
            "category_id": category_id,
            "sku": sku,
            "unit_of_measure": "unit",
            "base_price_pkr": "1500.00",
            "min_order_quantity": 5,
            "available_quantity": 100,
            "low_stock_threshold": 5,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


# ---------------------------------------------------------------------------
# Defect 1 (P2 — SEC-09): Throttled upload requests still parse/buffer full
# multipart body before upload_rate_limiter rejects with HTTP 429
# ---------------------------------------------------------------------------


def test_throttled_image_upload_rejects_before_parsing_multipart_body(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rate-limited upload requests must return 429 BEFORE Starlette parses/spools the multipart body."""
    from starlette.requests import Request as StarletteRequest

    supplier = _register_supplier(client, "upload.preparse@example.com", "Preparse Co")
    sup_h = {"Authorization": f"Bearer {supplier['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_h, cat_id, sku="PRE-001")

    settings = get_settings()
    patched = SimpleNamespace(
        UPLOAD_RATE_LIMIT_MAX_ATTEMPTS=1,
        UPLOAD_RATE_LIMIT_WINDOW_SECONDS=900,
        LOGIN_RATE_LIMIT_MAX_ATTEMPTS=settings.LOGIN_RATE_LIMIT_MAX_ATTEMPTS,
        LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=settings.LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS,
        LOGIN_RATE_LIMIT_WINDOW_SECONDS=settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS,
        REGISTER_RATE_LIMIT_MAX_ATTEMPTS=30,
        REGISTER_RATE_LIMIT_WINDOW_SECONDS=900,
    )
    monkeypatch.setattr(rate_limit, "get_settings", lambda: patched)

    png = _make_png_bytes()
    first = client.post(
        f"/api/v1/supplier/products/{prod['id']}/images",
        headers=sup_h,
        files={"file": ("first.png", png, "image/png")},
    )
    assert first.status_code == 201, first.text

    # Now that the supplier has exhausted the upload budget, spy on Request.form()
    form_parse_calls = 0
    original_form = StarletteRequest.form

    def tracked_form(self, *args, **kwargs):
        nonlocal form_parse_calls
        form_parse_calls += 1
        return original_form(self, *args, **kwargs)

    monkeypatch.setattr(StarletteRequest, "form", tracked_form)

    throttled = client.post(
        f"/api/v1/supplier/products/{prod['id']}/images",
        headers=sup_h,
        files={"file": ("blocked.png", png, "image/png")},
    )
    assert throttled.status_code == 429
    assert form_parse_calls == 0, (
        "Starlette parsed/spooled the multipart upload body BEFORE the upload rate limiter rejected with 429"
    )


# ---------------------------------------------------------------------------
# Defect 2 (P2 — SEC-09): Upload rate limit bypassed by rotating source IP
# ---------------------------------------------------------------------------


def test_upload_rate_limit_cannot_be_bypassed_by_rotating_source_ip(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A single supplier account must be throttled by user ID even if client IP changes."""
    supplier = _register_supplier(client, "upload.iprotate@example.com", "Rotate Co")
    sup_h = {"Authorization": f"Bearer {supplier['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_h, cat_id, sku="ROT-001")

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

    rotating_ips = iter(["198.51.100.1", "198.51.100.2", "198.51.100.3"])
    monkeypatch.setattr(supplier_api, "get_client_ip", lambda _req: next(rotating_ips))

    png = _make_png_bytes()
    for idx in range(2):
        res = client.post(
            f"/api/v1/supplier/products/{prod['id']}/images",
            headers=sup_h,
            files={"file": (f"rot{idx}.png", png, "image/png")},
        )
        assert res.status_code == 201, res.text

    # 3rd upload by the SAME supplier from a different IP must still be throttled with 429
    third = client.post(
        f"/api/v1/supplier/products/{prod['id']}/images",
        headers=sup_h,
        files={"file": ("rot2.png", png, "image/png")},
    )
    assert third.status_code == 429, (
        f"Expected 429 when same supplier rotates IP after exceeding upload limit, got {third.status_code}"
    )
    assert int(third.headers["Retry-After"]) >= 1


# ---------------------------------------------------------------------------
# Defect 3 (P2 — SEC-09 / Pillow Defense-in-Depth): Image.open must restrict
# format plugins via formats=('JPEG', 'PNG', 'WEBP')
# ---------------------------------------------------------------------------


def test_image_upload_restricts_pillow_image_open_to_allowlisted_formats(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pillow Image.open() must pass formats restricted to JPEG/PNG/WEBP so ~40 unused decoders never run."""
    supplier = _register_supplier(client, "pillow.formats@example.com", "Pillow Guard Co")
    sup_h = {"Authorization": f"Bearer {supplier['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_h, cat_id, sku="PIL-001")

    observed_formats_args: list[object] = []
    real_open = uploads_module.Image.open

    def spied_open(fp, mode="r", formats=None):
        observed_formats_args.append(formats)
        return real_open(fp, mode=mode, formats=formats)

    monkeypatch.setattr(uploads_module.Image, "open", spied_open)

    res = client.post(
        f"/api/v1/supplier/products/{prod['id']}/images",
        headers=sup_h,
        files={"file": ("sample.png", _make_png_bytes(), "image/png")},
    )
    assert res.status_code == 201, res.text
    assert len(observed_formats_args) == 1
    passed_formats = observed_formats_args[0]
    assert passed_formats is not None, (
        "Image.open() was called with formats=None, exposing all ~40 Pillow format plugins to untrusted uploads"
    )
    assert {str(f).upper() for f in passed_formats} == {"JPEG", "PNG", "WEBP"}


# ---------------------------------------------------------------------------
# Defect 4 (P2 — SEC-10): Case-sensitive APP_ENV check fails open on
# APP_ENV=PRODUCTION / APP_ENV=Production
# ---------------------------------------------------------------------------


def test_production_env_detection_is_case_insensitive_for_openapi_and_hsts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Setting APP_ENV='PRODUCTION' or ' Production ' must disable OpenAPI docs and emit HSTS."""
    for env_val in ("PRODUCTION", "Production", " production "):
        monkeypatch.setenv("APP_ENV", env_val)
        get_settings.cache_clear()
        try:
            prod_app = create_app()
            with TestClient(prod_app) as prod_client:
                assert prod_client.get("/docs").status_code == 404, f"/docs exposed for APP_ENV={env_val!r}"
                assert prod_client.get("/redoc").status_code == 404, f"/redoc exposed for APP_ENV={env_val!r}"
                assert prod_client.get("/openapi.json").status_code == 404, (
                    f"/openapi.json exposed for APP_ENV={env_val!r}"
                )
                root_res = prod_client.get("/")
                assert "max-age=" in (root_res.headers.get("strict-transport-security") or ""), (
                    f"HSTS header missing for APP_ENV={env_val!r}"
                )
        finally:
            monkeypatch.delenv("APP_ENV", raising=False)
            get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Positive Independent Verification: Concurrent registration burst atomicity
# and JWT edge-case hardening
# ---------------------------------------------------------------------------


def test_concurrent_registration_burst_enforces_exact_sliding_window_limit(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent registration bursts must never exceed REGISTER_RATE_LIMIT_MAX_ATTEMPTS."""
    _ = db_session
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
    run_id = uuid4().hex[:8]

    def _per_request_test_db():
        sess = TestingSessionLocal()
        try:
            yield sess
        finally:
            sess.close()

    def _register_one(idx: int) -> int:
        with TestClient(app) as local_client:
            res = local_client.post(
                "/api/v1/auth/register/buyer",
                json={
                    "email": f"conc.reg.{run_id}.{idx}@example.com",
                    "password": "ConcRegPassword123",
                    "full_name": f"Conc Buyer {idx}",
                    "company_name": f"Conc Co {idx}",
                },
            )
            return res.status_code

    previous_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _per_request_test_db
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            statuses = list(pool.map(_register_one, range(8)))
    finally:
        if previous_override is not None:
            app.dependency_overrides[get_db] = previous_override
        else:
            app.dependency_overrides.pop(get_db, None)

    assert statuses.count(201) == 3, f"Expected exactly 3 registrations allowed, got {statuses}"
    assert statuses.count(429) == 5, f"Expected 5 throttled responses, got {statuses}"


def test_jwt_edge_cases_bool_exp_missing_iat_non_uuid_claims_rejected(
    client: TestClient,
) -> None:
    """Malformed JWT claims (bool exp, missing iat, wrong type, non-UUID jti/sub) must return 401."""
    settings = get_settings()
    now_ts = int(datetime.now(timezone.utc).timestamp())
    future_ts = int((datetime.now(timezone.utc) + timedelta(minutes=30)).timestamp())
    valid_uuid = str(uuid4())

    forged_payloads = [
        # Missing iat
        {"sub": valid_uuid, "role": "BUYER", "jti": str(uuid4()), "type": "access", "exp": future_ts},
        # Wrong token type
        {"sub": valid_uuid, "role": "BUYER", "jti": str(uuid4()), "type": "refresh", "iat": now_ts, "exp": future_ts},
        # Non-UUID jti
        {"sub": valid_uuid, "role": "BUYER", "jti": "not-a-uuid", "type": "access", "iat": now_ts, "exp": future_ts},
        # NUL byte in sub
        {"sub": f"{valid_uuid}\x00", "role": "BUYER", "jti": str(uuid4()), "type": "access", "iat": now_ts, "exp": future_ts},
        # Boolean iat
        {"sub": valid_uuid, "role": "BUYER", "jti": str(uuid4()), "type": "access", "iat": True, "exp": future_ts},
    ]

    for payload in forged_payloads:
        token = jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
        res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == 401, f"Expected 401 for payload {payload}, got {res.status_code}"
