"""Hardening Step 2 Fix Round 2 — Targeted TDD security regression suite.

Covers:
- F-01: Post-lock timestamp sampling across rate-limit window boundaries
- F-02: Off-event-loop rate limiting, auth DB tx release before blocking ops,
        read deadline (408), concurrency ceiling (503), incomplete multipart rejection (missing final boundary),
        staged atomic file writes & cleanup on failure, and pre-commit revalidation of role + token revocation
- F-03: Pillow 13.0.0 JPEG/MPO multi-frame rejection
- F-04: Reject example/placeholder/weak JWT secrets and unverified HSTS disable in production
- F-06: Real Uvicorn server proxy-trust enforcement (--no-proxy-headers / proxy_headers=False)
        and deadlock-free bounded scheduled PostgreSQL rate-limit cleanup
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
import socket
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
import httpx
from PIL import Image
from pydantic import ValidationError
import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session
import uvicorn

from app.core import rate_limit, uploads as uploads_module
from app.core.config import Settings, get_settings
from app.core.rate_limit import SlidingWindowRateLimiter
from app.core.security import decode_access_token
from app.db.session import get_db
from app.main import app, create_app
from app.models import Category, ProductImage, RateLimitEvent, RevokedToken, Role, RoleName, User
from tests.conftest import TestingSessionLocal


def _register_supplier(client: TestClient, email: str, company: str = "R2 Supplier Co") -> dict:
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


def _get_seeded_category_id(db_session: Session) -> str:
    cat = db_session.scalar(
        select(Category).where(Category.parent_id.is_(None), Category.is_active.is_(True)).limit(1)
    )
    assert cat is not None
    return str(cat.id)


def _create_product(client: TestClient, supplier_headers: dict[str, str], category_id: str, sku: str) -> dict:
    res = client.post(
        "/api/v1/supplier/products",
        headers=supplier_headers,
        json={
            "name": f"R2 Product {sku}",
            "description": "Industrial bulk product for Step 2 Fix Round 2 testing.",
            "category_id": category_id,
            "sku": sku,
            "unit_of_measure": "unit",
            "base_price_pkr": "1400.00",
            "min_order_quantity": 5,
            "available_quantity": 100,
            "low_stock_threshold": 5,
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _make_png_bytes(color: tuple[int, int, int] = (20, 100, 200)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", (40, 40), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _make_mpo_bytes() -> bytes:
    b1, b2 = BytesIO(), BytesIO()
    Image.new("RGB", (24, 24), color=(10, 20, 30)).save(b1, format="JPEG")
    Image.new("RGB", (24, 24), color=(40, 50, 60)).save(b2, format="JPEG")
    out = BytesIO()
    i1 = Image.open(BytesIO(b1.getvalue()))
    i2 = Image.open(BytesIO(b2.getvalue()))
    i1.save(out, format="MPO", save_all=True, append_images=[i2])
    return out.getvalue()


# ---------------------------------------------------------------------------
# F-01: Sample current time AFTER acquiring advisory lock across window boundary
# ---------------------------------------------------------------------------


def test_rate_limit_samples_time_after_waiting_on_advisory_lock_across_window_boundary(
    db_session: Session,
) -> None:
    """A request waiting on an advisory lock across a window expiry must use post-lock time and succeed."""
    bucket = f"boundary:{uuid4().hex[:8]}"
    lock_key = f"register:register:{bucket}"
    # Seed 1 active event expiring in 0.35 seconds
    now_utc = datetime.now(timezone.utc)
    db_session.add(
        RateLimitEvent(
            scope="register",
            bucket_key=f"register:{bucket}",
            reservation_id=None,
            is_in_flight=False,
            created_at=now_utc - timedelta(seconds=10),
            expires_at=now_utc + timedelta(milliseconds=350),
        )
    )
    db_session.commit()

    lock_acquired = threading.Event()
    release_lock = threading.Event()

    def _hold_advisory_lock() -> None:
        sess = TestingSessionLocal()
        try:
            sess.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                {"k": lock_key},
            )
            lock_acquired.set()
            release_lock.wait(timeout=5.0)
            sess.commit()
        finally:
            sess.close()

    holder = threading.Thread(target=_hold_advisory_lock, daemon=True)
    holder.start()
    assert lock_acquired.wait(timeout=3.0)

    limiter = SlidingWindowRateLimiter(prefix="register")
    result_box: dict[str, tuple[bool, int]] = {}

    def _waiter() -> None:
        result_box["res"] = limiter.consume(bucket, max_attempts=1, window_seconds=10)

    waiter = threading.Thread(target=_waiter, daemon=True)
    waiter.start()
    # Wait past the 350ms expiry while waiter is blocked on the advisory lock
    time.sleep(0.6)
    release_lock.set()
    holder.join(timeout=3.0)
    waiter.join(timeout=3.0)

    allowed, retry_after = result_box["res"]
    assert allowed is True, (
        f"Expected waiter to see expired entry using post-lock timestamp, got allowed={allowed}, retry_after={retry_after}"
    )


# ---------------------------------------------------------------------------
# F-02: Upload resource protection (off-loop limiter, auth tx release,
#       read deadline, concurrency cap, missing final boundary, staged writes,
#       and mid-upload token revocation / role change)
# ---------------------------------------------------------------------------


def test_upload_rate_limiter_runs_off_event_loop_and_releases_auth_tx_first(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """upload_rate_limiter.consume_multi must execute off the asyncio event loop after auth DB tx is released."""
    sup = _register_supplier(client, "r2.offloop@example.com", "OffLoop Co")
    sup_h = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_h, cat_id, sku="R2-OFF-01")

    observations: dict[str, object] = {}
    orig_consume = rate_limit.upload_rate_limiter.consume_multi

    def spy_consume(budgets):
        try:
            asyncio.get_running_loop()
            observations["on_event_loop"] = True
        except RuntimeError:
            observations["on_event_loop"] = False
        observations["db_in_tx_at_rate_limit"] = db_session.in_transaction()
        return orig_consume(budgets)

    monkeypatch.setattr(rate_limit.upload_rate_limiter, "consume_multi", spy_consume)

    res = client.post(
        f"/api/v1/supplier/products/{prod['id']}/images",
        headers=sup_h,
        files={"file": ("ok.png", _make_png_bytes(), "image/png")},
    )
    assert res.status_code == 201, res.text
    assert observations.get("on_event_loop") is False, "Sync DB rate limiter ran directly on the asyncio event loop!"
    assert observations.get("db_in_tx_at_rate_limit") is False, (
        "Authentication DB transaction remained open during rate-limit call!"
    )


def test_upload_rejects_stalled_stream_with_408_and_enforces_concurrency_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stalled upload stream exceeds UPLOAD_READ_TIMEOUT_SECONDS -> 408; concurrency cap rejects excess with 503."""
    monkeypatch.setenv("UPLOAD_READ_TIMEOUT_SECONDS", "0.2")
    get_settings.cache_clear()
    try:
        async def _slow_receive():
            await asyncio.sleep(1.5)
            return {"type": "http.request", "body": b"", "more_body": False}

        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/supplier/products/00000000-0000-0000-0000-000000000001/images",
            "headers": [(b"content-type", b"multipart/form-data; boundary=----SlowBoundary")],
        }
        req = Request(scope, _slow_receive)
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(uploads_module.parse_bounded_image_upload(req))
        assert exc_info.value.status_code == 408

        # Concurrency ceiling: UPLOAD_MAX_CONCURRENT_REQUESTS=1 rejects a concurrent second upload with 503 + Retry-After
        monkeypatch.setenv("UPLOAD_MAX_CONCURRENT_REQUESTS", "1")
        get_settings.cache_clear()

        async def _verify_concurrency_cap() -> None:
            async with uploads_module.upload_concurrency_slot():
                with pytest.raises(HTTPException) as cap_exc:
                    async with uploads_module.upload_concurrency_slot():
                        pass
                assert cap_exc.value.status_code == 503
                assert cap_exc.value.headers and cap_exc.value.headers.get("Retry-After")

        asyncio.run(_verify_concurrency_cap())
    finally:
        monkeypatch.delenv("UPLOAD_READ_TIMEOUT_SECONDS", raising=False)
        monkeypatch.delenv("UPLOAD_MAX_CONCURRENT_REQUESTS", raising=False)
        get_settings.cache_clear()


def test_upload_rejects_incomplete_multipart_missing_final_boundary(
    client: TestClient,
    db_session: Session,
) -> None:
    """Truncated multipart body missing closing `--boundary--` must be rejected with HTTP 400."""
    sup = _register_supplier(client, "r2.boundary@example.com", "Boundary Co")
    sup_h = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_h, cat_id, sku="R2-BND-01")

    boundary = "----TruncatedBoundary12345"
    png = _make_png_bytes()
    # Deliberately omit closing `\r\n------TruncatedBoundary12345--\r\n`
    incomplete_body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="trunc_multipart.png"\r\n'
        f"Content-Type: image/png\r\n\r\n"
    ).encode("utf-8") + png

    res = client.post(
        f"/api/v1/supplier/products/{prod['id']}/images",
        headers={
            **sup_h,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        content=incomplete_body,
    )
    assert res.status_code == 400, f"Expected 400 for incomplete multipart missing final boundary, got {res.status_code}: {res.text}"
    assert db_session.scalar(select(ProductImage).where(ProductImage.product_id == prod["id"])) is None


def test_upload_staged_write_cleans_up_partial_tmp_file_on_write_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failure mid-write during image persistence must never leave partial or .tmp files in UPLOAD_DIR."""
    upload_dir = uploads_module.get_upload_dir()
    before_files = set(upload_dir.iterdir())

    def failing_fsync(_fd: int) -> None:
        raise OSError("Simulated disk I/O failure")

    monkeypatch.setattr("os.fsync", failing_fsync)
    with pytest.raises(OSError):
        uploads_module.write_validated_image_bytes(_make_png_bytes(), ".png")

    after_files = set(upload_dir.iterdir())
    assert after_files == before_files, f"Orphan/partial files left in UPLOAD_DIR: {after_files - before_files}"


def test_upload_revalidates_token_revocation_and_role_demotion_before_commit(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mid-upload token revocation (401) and supplier role demotion (403) must block persistence with 0 saved images."""
    from app.services import marketplace_service

    sup = _register_supplier(client, "r2.revoke@example.com", "Revoke MidUpload Co")
    token = sup["access_token"]
    sup_h = {"Authorization": f"Bearer {token}"}
    jti = decode_access_token(token)["jti"]
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_h, cat_id, sku="R2-REV-01")
    url = f"/api/v1/supplier/products/{prod['id']}/images"

    real_validate = marketplace_service.validate_and_reencode_product_image

    # 1) Token revoked while upload is mid-decode -> 401 and 0 images saved
    async def revoke_during_decode(upload):
        result = await real_validate(upload)
        sess = TestingSessionLocal()
        try:
            sess.add(
                RevokedToken(
                    jti=jti,
                    user_id=sup["user"]["id"],
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                )
            )
            sess.commit()
        finally:
            sess.close()
        return result

    monkeypatch.setattr(marketplace_service, "validate_and_reencode_product_image", revoke_during_decode)
    revoked_res = client.post(url, headers=sup_h, files={"file": ("revoked.png", _make_png_bytes(), "image/png")})
    assert revoked_res.status_code == 401, f"Expected 401 on mid-upload token revocation, got {revoked_res.status_code}"
    assert db_session.scalar(select(ProductImage).where(ProductImage.product_id == prod["id"])) is None

    # 2) New supplier whose role is changed to BUYER mid-decode -> 403 and 0 images saved
    sup2 = _register_supplier(client, "r2.demote@example.com", "Demote MidUpload Co")
    sup2_h = {"Authorization": f"Bearer {sup2['access_token']}"}
    prod2 = _create_product(client, sup2_h, cat_id, sku="R2-DEM-01")
    url2 = f"/api/v1/supplier/products/{prod2['id']}/images"

    async def demote_during_decode(upload):
        result = await real_validate(upload)
        sess = TestingSessionLocal()
        try:
            buyer_role = sess.scalar(select(Role).where(Role.name == RoleName.BUYER.value))
            u = sess.scalar(select(User).where(User.id == sup2["user"]["id"]))
            assert buyer_role is not None and u is not None
            u.role_id = buyer_role.id
            sess.commit()
        finally:
            sess.close()
        return result

    monkeypatch.setattr(marketplace_service, "validate_and_reencode_product_image", demote_during_decode)
    demoted_res = client.post(url2, headers=sup2_h, files={"file": ("demoted.png", _make_png_bytes(), "image/png")})
    assert demoted_res.status_code in (401, 403), f"Expected 401/403 on mid-upload role demotion, got {demoted_res.status_code}"
    assert db_session.scalar(select(ProductImage).where(ProductImage.product_id == prod2["id"])) is None


# ---------------------------------------------------------------------------
# F-03: Pillow 13.0.0 JPEG/MPO multi-frame rejection
# ---------------------------------------------------------------------------


def test_mpo_multi_frame_jpeg_is_safely_rejected_with_400(
    client: TestClient,
    db_session: Session,
) -> None:
    """Multi-frame MPO image uploaded as image/jpeg must be rejected cleanly with HTTP 400."""
    sup = _register_supplier(client, "r2.mpo@example.com", "MPO Guard Co")
    sup_h = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_h, cat_id, sku="R2-MPO-01")

    res = client.post(
        f"/api/v1/supplier/products/{prod['id']}/images",
        headers=sup_h,
        files={"file": ("stereo.jpg", _make_mpo_bytes(), "image/jpeg")},
    )
    assert res.status_code == 400, f"Expected 400 for multi-frame MPO image, got {res.status_code}: {res.text}"
    assert db_session.scalar(select(ProductImage).where(ProductImage.product_id == prod["id"])) is None


# ---------------------------------------------------------------------------
# F-04: Production JWT secret & HSTS startup guardrails
# ---------------------------------------------------------------------------


def test_production_rejects_example_placeholder_weak_jwt_secrets_and_unverified_hsts_disable() -> None:
    """Production startup must reject example/placeholder/low-entropy JWT secrets and unverified HSTS disable."""
    base_db = "postgresql+psycopg://u:p@localhost:5432/db"
    strong_secret = "K9x2!vP7#mQ4@nR8$tW3%zY6^bC1&fH5*jL0(dG2"

    # Checked-in .env.example secret, placeholder tokens, and low-entropy strings must fail in production
    unsafe_secrets = [
        "CHANGE_ME_TO_A_LONG_RANDOM_SECRET_KEY_AT_LEAST_32_CHARS",
        "my-example-placeholder-jwt-secret-key-0001",
        "dev_secret_key_for_local_testing_only_1234",
        "a" * 48,
        "1234567890" * 4,
    ]
    for bad_secret in unsafe_secrets:
        with pytest.raises(ValidationError):
            Settings(APP_ENV="production", DATABASE_URL=base_db, JWT_SECRET_KEY=bad_secret)

    # Disabling HSTS in production without explicitly verified TRUSTED_HTTPS_EDGE + TRUSTED_PROXY_IPS must fail
    with pytest.raises(ValidationError):
        Settings(
            APP_ENV="production",
            DATABASE_URL=base_db,
            JWT_SECRET_KEY=strong_secret,
            ENABLE_HSTS=False,
        )

    # Valid production with strong secret and ENABLE_HSTS=True succeeds
    ok_prod = Settings(APP_ENV="production", DATABASE_URL=base_db, JWT_SECRET_KEY=strong_secret)
    assert ok_prod.is_production and ok_prod.ENABLE_HSTS is True

    # Valid production with HSTS offloaded to explicitly verified trusted HTTPS edge succeeds
    ok_edge = Settings(
        APP_ENV="production",
        DATABASE_URL=base_db,
        JWT_SECRET_KEY=strong_secret,
        ENABLE_HSTS=False,
        TRUSTED_HTTPS_EDGE=True,
        TRUSTED_PROXY_IPS="10.0.0.0/8",
    )
    assert ok_edge.TRUSTED_HTTPS_EDGE is True

    # Development/test remain functional with test secrets
    ok_dev = Settings(
        APP_ENV="development",
        DATABASE_URL=base_db,
        JWT_SECRET_KEY="CHANGE_ME_TO_A_LONG_RANDOM_SECRET_KEY_AT_LEAST_32_CHARS",
    )
    assert ok_dev.APP_ENV == "development"


# ---------------------------------------------------------------------------
# F-06: Real Uvicorn HTTP server proxy trust + deadlock-free bounded cleanup
# ---------------------------------------------------------------------------


def test_real_uvicorn_server_enforces_single_authoritative_proxy_trust_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Real Uvicorn server with proxy_headers=False ignores spoofed XFF when untrusted and resolves right-to-left when trusted."""
    from fastapi import FastAPI

    probe_app = FastAPI()

    @probe_app.get("/whoami")
    def whoami(request: Request) -> dict[str, str]:
        return {"client_ip": rate_limit.get_client_ip(request)}

    # Allocate ephemeral free localhost port
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    # Authoritative server config matches scripts (proxy_headers=False)
    config = uvicorn.Config(
        probe_app,
        host="127.0.0.1",
        port=port,
        log_level="error",
        proxy_headers=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        base_url = f"http://127.0.0.1:{port}"
        for _ in range(50):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started

        with httpx.Client(timeout=5.0) as http:
            # 1) TRUSTED_PROXY_IPS="" -> spoofed X-Forwarded-For MUST be ignored even from 127.0.0.1!
            monkeypatch.setenv("TRUSTED_PROXY_IPS", "")
            get_settings.cache_clear()
            r1 = http.get(f"{base_url}/whoami", headers={"X-Forwarded-For": "1.2.3.4"})
            assert r1.status_code == 200
            assert r1.json()["client_ip"] == "127.0.0.1"

            # 2) TRUSTED_PROXY_IPS="127.0.0.1/32,10.0.0.0/8" -> right-to-left resolves 203.0.113.88, ignoring spoofed 1.2.3.4
            monkeypatch.setenv("TRUSTED_PROXY_IPS", "127.0.0.1/32,10.0.0.0/8")
            get_settings.cache_clear()
            r2 = http.get(
                f"{base_url}/whoami",
                headers={"X-Forwarded-For": "1.2.3.4, 203.0.113.88, 10.0.0.5"},
            )
            assert r2.status_code == 200
            assert r2.json()["client_ip"] == "203.0.113.88"
    finally:
        server.should_exit = True
        thread.join(timeout=5.0)
        monkeypatch.delenv("TRUSTED_PROXY_IPS", raising=False)
        get_settings.cache_clear()


def test_concurrent_rate_limit_requests_and_bounded_cleanup_never_deadlock(
    db_session: Session,
) -> None:
    """Bounded scheduled cleanup runs concurrently with active limiters across independent connections with zero deadlocks."""
    # Seed 40 expired rows across 20 buckets + 1 active in-flight reservation
    now_utc = datetime.now(timezone.utc)
    rows = [
        RateLimitEvent(
            scope="upload",
            bucket_key=f"upload:expired:{i % 20}",
            reservation_id=None,
            is_in_flight=False,
            created_at=now_utc - timedelta(hours=2),
            expires_at=now_utc - timedelta(minutes=10),
        )
        for i in range(40)
    ]
    active_res_id = f"active-{uuid4().hex[:8]}"
    rows.append(
        RateLimitEvent(
            scope="login",
            bucket_key="acct:127.0.0.1:active",
            reservation_id=active_res_id,
            is_in_flight=True,
            created_at=now_utc,
            expires_at=now_utc + timedelta(minutes=15),
        )
    )
    db_session.add_all(rows)
    db_session.commit()

    limiter = SlidingWindowRateLimiter(prefix="upload")

    def _worker_task(idx: int) -> str:
        if idx % 2 == 0:
            rate_limit.cleanup_expired_rate_limit_events(batch_size=10)
            return "cleanup"
        allowed, _ = limiter.consume_multi(
            [(f"user:u{idx}", 50, 900), (f"ip:198.51.100.{idx}", 50, 900)]
        )
        assert allowed is True
        return "consume"

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(_worker_task, range(24)))

    assert outcomes.count("cleanup") == 12
    assert outcomes.count("consume") == 12

    # Drain any remaining expired rows and verify active in-flight reservation survived intact
    while rate_limit.cleanup_expired_rate_limit_events(batch_size=25) > 0:
        pass

    db_session.expire_all()
    remaining_expired = db_session.scalar(
        text("SELECT count(*) FROM rate_limit_events WHERE bucket_key LIKE 'upload:expired:%'")
    )
    assert remaining_expired == 0
    preserved = db_session.scalar(
        select(RateLimitEvent).where(RateLimitEvent.reservation_id == active_res_id)
    )
    assert preserved is not None and preserved.is_in_flight is True
