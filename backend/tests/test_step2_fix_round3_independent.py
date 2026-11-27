"""Independent regressions for upload authorization, consistency, and resource lifetime."""

import asyncio
from datetime import datetime, timedelta, timezone
from threading import Event
from time import sleep
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from starlette import formparsers
from starlette.datastructures import UploadFile

from app.core import rate_limit, uploads
from app.core.config import get_settings
from app.models import ProductImage
from app.services import marketplace_service
from tests.conftest import TestingSessionLocal
from tests.test_step2_fix_round2 import (
    _create_product,
    _get_seeded_category_id,
    _make_png_bytes,
    _register_supplier,
)


@pytest.fixture
def persist_image(client, db_session):
    supplier = _register_supplier(client, "r3-independent@example.com", "Independent")
    product = _create_product(
        client,
        {"Authorization": f"Bearer {supplier['access_token']}"},
        _get_seeded_category_id(db_session),
        sku="R3-INDEPENDENT",
    )

    def persist(*, token_exp=None):
        return marketplace_service._persist_supplier_product_image_sync(
            UUID(supplier["user"]["id"]),
            UUID(product["id"]),
            token_jti=str(uuid4()),
            token_exp=token_exp,
            reencoded_bytes=_make_png_bytes(),
            original_name="independent.png",
            content_type="image/png",
            safe_ext=".png",
        )

    return persist, UUID(product["id"])


def test_expiry_is_checked_after_the_product_lock_wait(persist_image, db_session, monkeypatch):
    persist, product_id = persist_image
    original_lookup = marketplace_service._get_owned_product_or_error
    expires_at = datetime.now(timezone.utc).timestamp() + 0.75

    def finish_product_lookup_after_expiry(*args, **kwargs):
        remaining = expires_at - datetime.now(timezone.utc).timestamp()
        sleep(max(0, remaining) + 0.02)
        return original_lookup(*args, **kwargs)

    monkeypatch.setattr(
        marketplace_service, "_get_owned_product_or_error", finish_product_lookup_after_expiry
    )
    try:
        persist(token_exp=expires_at)
    except HTTPException as exc:
        assert exc.status_code == 401
    saved = db_session.scalar(select(ProductImage.id).where(ProductImage.product_id == product_id))
    assert saved is None, "Image committed after the product lock wait crossed the token expiry"


def test_unsettled_commit_keeps_the_file_until_the_outcome_is_known(
    persist_image, db_session, monkeypatch
):
    persist, product_id = persist_image
    upload_dir = uploads.get_upload_dir()
    with TestingSessionLocal() as writer:
        commit = writer.commit
        issued_writer = False

        def session_factory():
            nonlocal issued_writer
            if issued_writer:
                return TestingSessionLocal()
            issued_writer = True
            return writer

        def commit_outcome_unknown():
            writer.flush()
            raise OperationalError(None, None, RuntimeError("Commit acknowledgement unavailable"))

        def rollback_outcome_unknown():
            raise OperationalError(None, None, RuntimeError("Transaction outcome unavailable"))

        with monkeypatch.context() as patch:
            patch.setattr(marketplace_service, "get_worker_session_factory", lambda: session_factory)
            patch.setattr(writer, "commit", commit_outcome_unknown)
            patch.setattr(writer, "rollback", rollback_outcome_unknown)
            patch.setattr(writer, "close", lambda: None)
            with pytest.raises(OperationalError):
                persist()

        # Fault injection leaves a real PostgreSQL transaction unsettled during the probe.
        commit()

    saved = db_session.scalar(select(ProductImage).where(ProductImage.product_id == product_id))
    assert saved is not None
    assert (upload_dir / saved.storage_filename).is_file(), "An unsettled commit lost its file"


def image_request(*, complete=True):
    body = (
        b"--review\r\n"
        b'Content-Disposition: form-data; name="file"; filename="review.png"\r\n'
        b"Content-Type: image/png\r\n\r\n"
        + _make_png_bytes()
    )
    if complete:
        body += b"\r\n--review--\r\n"

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {"type": "http", "headers": [(b"content-type", b"multipart/form-data; boundary=review")]},
        receive,
    )


def test_parse_and_spool_reads_share_one_deadline(monkeypatch):
    original_write = UploadFile.write
    original_read = UploadFile.read

    async def slow_write(self, data):
        await asyncio.sleep(0.20)
        return await original_write(self, data)

    async def slow_read(self, size=-1):
        if self.file.tell() == 0:
            await asyncio.sleep(0.20)
        return await original_read(self, size)

    async def read_image():
        upload = await uploads.parse_bounded_image_upload(image_request())
        try:
            await uploads.validate_and_reencode_product_image(upload)
        finally:
            await upload.close()

    try:
        with monkeypatch.context() as patch:
            patch.setenv("UPLOAD_READ_TIMEOUT_SECONDS", "0.30")
            patch.setattr(UploadFile, "write", slow_write)
            patch.setattr(UploadFile, "read", slow_read)
            get_settings.cache_clear()
            with pytest.raises(HTTPException) as exc:
                asyncio.run(read_image())
            assert exc.value.status_code == 408
    finally:
        get_settings.cache_clear()


def test_truncated_file_closes_the_incomplete_spool(monkeypatch):
    spools = []
    original_spool = formparsers.SpooledTemporaryFile

    def record_spool(*args, **kwargs):
        spool = original_spool(*args, **kwargs)
        spool.rollover()
        spools.append(spool)
        return spool

    monkeypatch.setattr(formparsers, "SpooledTemporaryFile", record_spool)

    async def parse_truncated_file():
        with pytest.raises(HTTPException) as exc:
            await uploads.parse_bounded_image_upload(image_request(complete=False))
        assert exc.value.status_code == 400
        assert len(spools) == 1
        assert spools[0].closed, "The incomplete part's spool was left open after HTTP 400"

    try:
        asyncio.run(parse_truncated_file())
    finally:
        for spool in spools:
            spool.close()


def test_cleanup_and_acquisition_preserve_a_slot_while_its_upload_is_active(monkeypatch):
    active_limiter = rate_limit.DistributedUploadConcurrencyLimiter()
    other_limiter = rate_limit.DistributedUploadConcurrencyLimiter()
    now = datetime.now(timezone.utc)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(rate_limit, "datetime", Clock)
    acquired, slot = active_limiter.acquire(max_concurrent=1, lease_seconds=10)
    assert acquired and slot
    try:
        now += timedelta(seconds=11)
        rate_limit.cleanup_expired_rate_limit_events()
        replacement, new_slot = other_limiter.acquire(max_concurrent=1, lease_seconds=10)
        try:
            assert not replacement, "A second worker acquired the only slot while it was still held"
        finally:
            other_limiter.release(new_slot)
    finally:
        active_limiter.release(slot)


def test_cancellation_during_slot_release_frees_the_local_semaphore(monkeypatch):
    semaphore = asyncio.Semaphore(1)
    release_started = Event()
    finish_release = Event()
    release_finished = Event()
    limiter = uploads.upload_concurrency_limiter

    def release(_slot):
        release_started.set()
        finish_release.wait(timeout=5)
        release_finished.set()

    monkeypatch.setattr(uploads, "_get_upload_semaphore", lambda: semaphore)
    monkeypatch.setattr(limiter, "acquire", lambda: (True, "review-slot"))
    monkeypatch.setattr(limiter, "release", release)

    async def use_slot():
        async with uploads.upload_concurrency_slot():
            pass

    async def cancel_during_release():
        task = asyncio.create_task(use_slot())
        try:
            assert await asyncio.to_thread(release_started.wait, 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            finish_release.set()
            await asyncio.to_thread(release_finished.wait, 5)
        assert not semaphore.locked(), "Cancellation during global release leaked a local permit"

    asyncio.run(cancel_during_release())


def test_cancellation_during_acquisition_settles_a_late_reservation(monkeypatch):
    acquire_started = Event()
    finish_acquire = Event()
    released = Event()
    limiter = uploads.upload_concurrency_limiter

    def acquire():
        acquire_started.set()
        finish_acquire.wait(timeout=5)
        return True, "late-review-slot"

    def release(slot):
        assert slot == "late-review-slot"
        released.set()

    monkeypatch.setattr(limiter, "acquire", acquire)
    monkeypatch.setattr(limiter, "release", release)

    async def use_slot():
        async with uploads.upload_concurrency_slot():
            pytest.fail("Cancelled acquisition must not enter the upload")

    async def cancel_during_acquisition():
        task = asyncio.create_task(use_slot())
        try:
            assert await asyncio.to_thread(acquire_started.wait, 5)
            task.cancel()
            await asyncio.sleep(0)
        finally:
            finish_acquire.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await asyncio.to_thread(released.wait, 1), "A completed reservation was never released"

    asyncio.run(cancel_during_acquisition())
