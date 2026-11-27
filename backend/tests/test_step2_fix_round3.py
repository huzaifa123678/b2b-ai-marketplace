"""Hardening Step 2 Fix Round 3 — Targeted regression tests for R2-NEW-01 through R2-NEW-06.

Covers:
- R2-NEW-02: Pre-commit DB failure deletes uncommitted file; post-commit serialization failure preserves committed file
- R2-NEW-03: Spool-read timeout returns 408; genuine external cancellation propagates CancelledError & releases slots
- R2-NEW-04: Valid RFC 2046 epilogue (>128 bytes) and split closing boundary chunks succeed
- R2-NEW-06: Deployment-wide PostgreSQL upload concurrency across independent workers, abandoned slot recovery,
             fail-closed 503, single-class JWT rejection, and `app.server` CLI flag parsing
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.core import rate_limit, uploads as uploads_module
from app.core.config import Settings, get_settings
from app.core.rate_limit import DistributedUploadConcurrencyLimiter, cleanup_expired_rate_limit_events
from app.models import ProductImage, RateLimitEvent
from app.server import parse_args
from tests.test_step2_fix_round2 import (
    _create_product,
    _get_seeded_category_id,
    _make_png_bytes,
    _register_supplier,
)


def test_r3_precommit_integrity_error_deletes_uncommitted_file_and_postcommit_serialization_preserves_file(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pre-commit DB failure deletes staged file; post-commit response failure preserves committed file."""
    from sqlalchemy.orm import Session as SASession
    from app.services import marketplace_service

    sup = _register_supplier(client, "r3.consistency@example.com", "Consistency Co")
    headers = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, headers, cat_id, sku="R3-CONS-01")
    url = f"/api/v1/supplier/products/{prod['id']}/images"
    upload_dir = uploads_module.get_upload_dir()

    # 1) Pre-commit IntegrityError -> file must be deleted and 0 rows committed
    before_files = set(upload_dir.iterdir())
    real_commit = SASession.commit

    def fail_commit(self):  # type: ignore[no-untyped-def]
        if any(isinstance(obj, ProductImage) for obj in self.new):
            raise IntegrityError("INSERT product_images", {}, Exception("simulated constraint error"))
        return real_commit(self)

    monkeypatch.setattr(SASession, "commit", fail_commit)
    try:
        client.post(url, headers=headers, files={"file": ("precommit.png", _make_png_bytes(), "image/png")})
    except IntegrityError:
        pass
    finally:
        monkeypatch.setattr(SASession, "commit", real_commit)

    assert set(upload_dir.iterdir()) == before_files, "Uncommitted file leaked after pre-commit IntegrityError"
    assert db_session.scalar(select(ProductImage).where(ProductImage.product_id == prod["id"])) is None

    # 2) Post-commit response serialization failure -> committed row AND file must both survive intact
    def fail_response_url(_image_id):  # type: ignore[no-untyped-def]
        raise RuntimeError("Simulated post-commit response serialization failure")

    monkeypatch.setattr(marketplace_service, "_image_url", fail_response_url)
    try:
        client.post(url, headers=headers, files={"file": ("postcommit.png", _make_png_bytes(), "image/png")})
    except RuntimeError:
        pass

    db_session.expire_all()
    saved = list(db_session.scalars(select(ProductImage).where(ProductImage.product_id == prod["id"])).all())
    assert len(saved) == 1
    assert (upload_dir / saved[0].storage_filename).is_file()


def test_r3_spool_read_timeout_returns_408_and_external_cancellation_propagates_and_releases_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Timeout during spool reading returns 408; external task cancellation propagates CancelledError and frees slots."""
    monkeypatch.setenv("UPLOAD_READ_TIMEOUT_SECONDS", "0.2")
    monkeypatch.setenv("UPLOAD_MAX_CONCURRENT_REQUESTS", "1")
    monkeypatch.setenv("UPLOAD_MAX_GLOBAL_CONCURRENT_REQUESTS", "1")
    get_settings.cache_clear()

    try:
        # 1) Spool-read timeout in validate_and_reencode_product_image -> HTTP 408
        class _SlowSpoolUpload:
            filename = "slow.png"
            content_type = "image/png"

            async def read(self, _size: int = -1) -> bytes:
                await asyncio.sleep(1.0)
                return b""

        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(uploads_module.validate_and_reencode_product_image(_SlowSpoolUpload()))  # type: ignore[arg-type]
        assert exc_info.value.status_code == 408

        # 2) Genuine external cancellation propagates CancelledError AND releases both worker & global slots
        async def _verify_external_cancel() -> None:
            started = asyncio.Event()

            async def _worker() -> None:
                async with uploads_module.upload_concurrency_slot():
                    started.set()
                    await asyncio.sleep(10)

            task = asyncio.create_task(_worker())
            await started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

            # Immediately re-acquiring slot proves both per-worker semaphore & PostgreSQL slot were released
            async with uploads_module.upload_concurrency_slot():
                pass

        asyncio.run(_verify_external_cancel())
    finally:
        monkeypatch.delenv("UPLOAD_READ_TIMEOUT_SECONDS", raising=False)
        monkeypatch.delenv("UPLOAD_MAX_CONCURRENT_REQUESTS", raising=False)
        monkeypatch.delenv("UPLOAD_MAX_GLOBAL_CONCURRENT_REQUESTS", raising=False)
        get_settings.cache_clear()


def test_r3_valid_multipart_epilogue_and_split_closing_boundary_are_accepted(
    client: TestClient,
    db_session: Session,
) -> None:
    """Valid RFC 2046 epilogue (>128 bytes) and split closing boundary chunks must both succeed cleanly."""
    sup = _register_supplier(client, "r3.multipart@example.com", "Multipart Valid Co")
    headers = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, headers, cat_id, sku="R3-MP-01")

    # 1) Valid multipart upload with a 500-byte RFC 2046 epilogue after `--boundary--\r\n`
    boundary = "----ValidEpilogueBoundary123"
    body_with_epilogue = (
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="epilogue.png"\r\n'
            f"Content-Type: image/png\r\n\r\n"
        ).encode("ascii")
        + _make_png_bytes()
        + f"\r\n--{boundary}--\r\n".encode("ascii")
        + (b"RFC2046 epilogue padding " * 25)
    )
    res = client.post(
        f"/api/v1/supplier/products/{prod['id']}/images",
        headers={**headers, "Content-Type": f"multipart/form-data; boundary={boundary}"},
        content=body_with_epilogue,
    )
    assert res.status_code == 201, res.text

    # 2) Valid multipart stream whose closing `--boundary--` is split across two network chunks
    full_body = (
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="split.png"\r\n'
            f"Content-Type: image/png\r\n\r\n"
        ).encode("ascii")
        + _make_png_bytes()
        + f"\r\n--{boundary}--\r\n".encode("ascii")
    )
    split_idx = len(full_body) - 10  # Cuts right through the middle of `--boundary--`
    chunks = [full_body[:split_idx], full_body[split_idx:]]
    idx = 0

    async def _split_receive():
        nonlocal idx
        if idx < len(chunks):
            chunk = chunks[idx]
            idx += 1
            return {"type": "http.request", "body": chunk, "more_body": idx < len(chunks)}
        return {"type": "http.request", "body": b"", "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/supplier/products/00000000-0000-0000-0000-000000000001/images",
        "headers": [(b"content-type", f"multipart/form-data; boundary={boundary}".encode("ascii"))],
    }

    async def _parse_split() -> str | None:
        upload = await uploads_module.parse_bounded_image_upload(Request(scope, _split_receive))
        try:
            return upload.filename
        finally:
            await upload.close()

    assert asyncio.run(_parse_split()) == "split.png"


def test_r3_distributed_upload_concurrency_slots_recover_abandoned_and_fail_closed(
    db_session: Session,
) -> None:
    """Two independent worker limiters enforce deployment-wide cap, recover expired leases without
    evicting active uploads, and fail closed with HTTP 503 when PostgreSQL is unavailable."""
    worker_a = DistributedUploadConcurrencyLimiter()
    worker_b = DistributedUploadConcurrencyLimiter()

    ok1, slot1 = worker_a.acquire(max_concurrent=1, lease_seconds=60.0)
    assert ok1 is True and slot1 is not None

    # Independent worker B is rejected while worker A holds the single global slot
    ok2, slot2 = worker_b.acquire(max_concurrent=1, lease_seconds=60.0)
    assert ok2 is False and slot2 is None

    # Running background cleanup must NOT evict the active unexpired upload slot
    cleanup_expired_rate_limit_events(batch_size=100)
    ok3, _ = worker_b.acquire(max_concurrent=1, lease_seconds=60.0)
    assert ok3 is False

    # Simulate an abandoned/expired slot (worker crash drops liveness connection) -> worker B recovers it
    worker_a.close_liveness_connection()
    row = db_session.scalar(select(RateLimitEvent).where(RateLimitEvent.reservation_id == slot1))
    assert row is not None
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.commit()

    ok4, slot4 = worker_b.acquire(max_concurrent=1, lease_seconds=60.0)
    assert ok4 is True and slot4 is not None
    worker_b.release(slot4)

    # DB outage must fail closed with HTTP 503
    with patch.object(rate_limit, "_rate_limit_session", side_effect=OperationalError("SELECT 1", {}, Exception("down"))):
        with pytest.raises(HTTPException) as exc_info:
            worker_a.acquire(max_concurrent=1)
        assert exc_info.value.status_code == 503


def test_r3_production_rejects_single_class_repeated_jwt_and_server_parses_cli_args() -> None:
    """Production rejects single-class low-entropy JWT keys; app.server parses documented CLI arguments."""
    base_db = "postgresql+psycopg://u:p@localhost:5432/db"
    with pytest.raises(ValidationError):
        Settings(APP_ENV="production", DATABASE_URL=base_db, JWT_SECRET_KEY="abcdefghijkl" * 3)

    # Valid high-entropy random key succeeds
    ok = Settings(
        APP_ENV="production",
        DATABASE_URL=base_db,
        JWT_SECRET_KEY="K9x2!vP7#mQ4@nR8$tW3%zY6^bC1&fH5*jL0(dG2",
    )
    assert ok.is_production

    # Documented `python -m app.server --host ... --port ... --workers ... --reload` flags parse accurately
    parsed = parse_args(["--host", "0.0.0.0", "--port", "9001", "--workers", "4", "--reload"])
    assert parsed.host == "0.0.0.0"
    assert parsed.port == 9001
    assert parsed.workers == 4
    assert parsed.reload is True
