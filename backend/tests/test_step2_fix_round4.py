"""Hardening Step 2 Fix Round 4 — Invariant-driven deterministic regression tests.

Maps every mandatory security invariant (R2-NEW-01 through R2-NEW-06) to deterministic
PostgreSQL concurrency, fault-injection, subprocess, and lifecycle cancellation tests:
- R2-NEW-01: Real PostgreSQL FOR UPDATE lock wait crossing token expiry & concurrent logout lock.
- R2-NEW-02: Explicit three-state transaction outcomes + safe, bounded, race-free orphan reconciliation.
- R2-NEW-03: Unified monotonic upload deadline across parse + spool read, preserving external cancellation.
- R2-NEW-04: Tracked temporary spool closure on truncation, timeout, disconnect, and cancellation.
- R2-NEW-06: Separate-process PostgreSQL liveness & crash recovery, lease-loss abort, DB failure during
             renewal/release, concurrent cleanup, and contention under capacity limits.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from starlette import formparsers
from starlette.datastructures import UploadFile
from starlette.requests import ClientDisconnect

from app.core import rate_limit, uploads
from app.core.config import get_settings
from app.models import Product, ProductImage, RateLimitEvent
from app.services import auth_service, marketplace_service
from tests.conftest import TEST_DB_URL, TestingSessionLocal
from tests.test_step2_fix_round2 import (
    _create_product,
    _get_seeded_category_id,
    _make_png_bytes,
    _register_supplier,
)


# ---------------------------------------------------------------------------
# R2-NEW-01: Authorization After Blocking PostgreSQL Lock Acquisition
# ---------------------------------------------------------------------------


def test_r4_real_pg_product_lock_wait_crossing_token_expiry_blocks_persistence(
    client,
    db_session,
) -> None:
    """Real PostgreSQL FOR UPDATE wait crossing token_exp must abort with 401 and zero side effects."""
    supplier = _register_supplier(client, "r4-lock-expiry@example.com", "Lock Expiry Co")
    headers = {"Authorization": f"Bearer {supplier['access_token']}"}
    product = _create_product(
        client,
        headers,
        _get_seeded_category_id(db_session),
        sku="R4-LOCK-EXP",
    )
    user_id = UUID(supplier["user"]["id"])
    product_id = UUID(product["id"])
    upload_dir = uploads.get_upload_dir()
    before_files = set(upload_dir.iterdir())

    lock_acquired = threading.Event()
    release_lock = threading.Event()
    lock_errors: list[Exception] = []

    def _hold_product_lock() -> None:
        locker = TestingSessionLocal()
        try:
            locker.execute(
                select(Product.id).where(Product.id == product_id).with_for_update()
            ).one()
            lock_acquired.set()
            release_lock.wait(timeout=5.0)
            locker.rollback()
        except Exception as exc:  # pragma: no cover
            lock_errors.append(exc)
        finally:
            locker.close()

    blocker = threading.Thread(target=_hold_product_lock, daemon=True)
    blocker.start()
    assert lock_acquired.wait(timeout=5.0)

    # Token is valid when the upload begins, but expires while blocked on Product FOR UPDATE.
    expires_at = datetime.now(timezone.utc).timestamp() + 0.35
    upload_result: list[Exception] = []

    def _run_upload() -> None:
        try:
            marketplace_service._persist_supplier_product_image_sync(
                user_id,
                product_id,
                token_jti=str(uuid4()),
                token_exp=expires_at,
                reencoded_bytes=_make_png_bytes(),
                original_name="locked.png",
                content_type="image/png",
                safe_ext=".png",
            )
        except Exception as exc:
            upload_result.append(exc)

    uploader = threading.Thread(target=_run_upload, daemon=True)
    uploader.start()

    # Wait deterministically until token_exp has passed, then release the PostgreSQL row lock.
    while datetime.now(timezone.utc).timestamp() <= expires_at + 0.05:
        time.sleep(0.02)
    release_lock.set()

    blocker.join(timeout=5.0)
    uploader.join(timeout=5.0)

    assert not lock_errors
    assert len(upload_result) == 1
    assert isinstance(upload_result[0], HTTPException)
    assert upload_result[0].status_code == 401
    assert db_session.scalar(select(ProductImage.id).where(ProductImage.product_id == product_id)) is None
    assert set(upload_dir.iterdir()) == before_files


def test_r4_logout_advisory_lock_serializes_with_upload_decision_point(
    client,
    db_session,
) -> None:
    """Concurrent logout holding exclusive auth_token:{jti} lock blocks upload with 401 after commit."""
    supplier = _register_supplier(client, "r4-logout-lock@example.com", "Logout Lock Co")
    headers = {"Authorization": f"Bearer {supplier['access_token']}"}
    product = _create_product(
        client,
        headers,
        _get_seeded_category_id(db_session),
        sku="R4-LOGOUT-LOCK",
    )
    user_id = UUID(supplier["user"]["id"])
    product_id = UUID(product["id"])
    jti = str(uuid4())
    exp_ts = int(datetime.now(timezone.utc).timestamp()) + 300

    logout_locked = threading.Event()
    finish_logout = threading.Event()

    def _run_logout() -> None:
        s = TestingSessionLocal()
        try:
            s.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                {"k": f"auth_token:{jti}"},
            )
            logout_locked.set()
            finish_logout.wait(timeout=5.0)
            from app.models import User

            u = s.scalar(select(User).where(User.id == user_id))
            assert u is not None
            auth_service.logout_user(s, {"jti": jti, "exp": exp_ts}, u)
        finally:
            s.close()

    t_logout = threading.Thread(target=_run_logout, daemon=True)
    t_logout.start()
    assert logout_locked.wait(timeout=5.0)

    upload_exc: list[Exception] = []

    def _run_upload() -> None:
        try:
            marketplace_service._persist_supplier_product_image_sync(
                user_id,
                product_id,
                token_jti=jti,
                token_exp=float(exp_ts),
                reencoded_bytes=_make_png_bytes(),
                original_name="revoked.png",
                content_type="image/png",
                safe_ext=".png",
            )
        except Exception as exc:
            upload_exc.append(exc)

    t_upload = threading.Thread(target=_run_upload, daemon=True)
    t_upload.start()
    time.sleep(0.05)
    finish_logout.set()
    t_logout.join(timeout=5.0)
    t_upload.join(timeout=5.0)

    assert len(upload_exc) == 1
    assert isinstance(upload_exc[0], HTTPException)
    assert upload_exc[0].status_code == 401
    assert db_session.scalar(select(ProductImage.id).where(ProductImage.product_id == product_id)) is None


# ---------------------------------------------------------------------------
# R2-NEW-02: Safe, Bounded, Race-Free Orphan Reconciliation
# ---------------------------------------------------------------------------


def test_r4_orphan_reconciliation_preserves_unsettled_transactions_and_deletes_safe_orphans(
    client,
    db_session,
) -> None:
    """Reconciliation never deletes files from active/unsettled transactions or referenced images,
    deletes truly aged unreferenced orphans, and is idempotent and fail-closed on DB errors."""
    supplier = _register_supplier(client, "r4-reconcile@example.com", "Reconcile Co")
    headers = {"Authorization": f"Bearer {supplier['access_token']}"}
    product = _create_product(
        client,
        headers,
        _get_seeded_category_id(db_session),
        sku="R4-RECONCILE",
    )
    upload_dir = uploads.get_upload_dir()

    # 1) Committed referenced image aged past cutoff -> MUST NOT be deleted
    res = client.post(
        f"/api/v1/supplier/products/{product['id']}/images",
        headers=headers,
        files={"file": ("kept.png", _make_png_bytes(), "image/png")},
    )
    assert res.status_code == 201
    committed_row = db_session.scalar(
        select(ProductImage).where(ProductImage.product_id == UUID(product["id"]))
    )
    assert committed_row is not None
    committed_path = upload_dir / committed_row.storage_filename
    old_ts = time.time() - 3600
    os.utime(committed_path, (old_ts, old_ts))

    # 2) Young unreferenced file -> MUST NOT be deleted
    young_orphan = upload_dir / f"{uuid4().hex}.png"
    young_orphan.write_bytes(_make_png_bytes())

    # 3) File created while another PostgreSQL transaction is open/unsettled -> MUST NOT be deleted
    unsettled_tx_session = TestingSessionLocal()
    try:
        # Start a real open PostgreSQL transaction on a second connection
        unsettled_tx_session.execute(text("SELECT 1"))
        unsettled_file = upload_dir / f"{uuid4().hex}.png"
        unsettled_file.write_bytes(_make_png_bytes())

        # 4) Truly old orphan created long before the unsettled transaction -> MUST be deleted
        old_orphan = upload_dir / f"{uuid4().hex}.png"
        old_orphan.write_bytes(_make_png_bytes())
        os.utime(old_orphan, (old_ts, old_ts))

        # Run reconciliation with min_age_seconds=0 so only xact_start & DB reference protect unsettled_file
        deleted = marketplace_service.reconcile_orphaned_upload_files(
            min_age_seconds=0,
            batch_size=100,
            clock_skew_margin_seconds=5.0,
        )
        assert deleted >= 1
        assert not old_orphan.exists(), "Safe aged orphan was not cleaned up"
        assert unsettled_file.exists(), "Reconciliation deleted file belonging to an unsettled transaction"
        assert committed_path.exists(), "Reconciliation deleted a committed ProductImage backing file"
    finally:
        unsettled_tx_session.rollback()
        unsettled_tx_session.close()

    # 5) Once unsettled transaction finishes and file ages past min_age_seconds, reconciliation cleans it
    assert young_orphan.exists()
    os.utime(unsettled_file, (old_ts, old_ts))
    deleted_after = marketplace_service.reconcile_orphaned_upload_files(
        min_age_seconds=60,
        batch_size=100,
    )
    assert deleted_after >= 1
    assert not unsettled_file.exists()
    assert young_orphan.exists(), "Young unreferenced file was deleted before grace window"
    assert committed_path.exists()

    # 6) Idempotent second run deletes 0
    assert marketplace_service.reconcile_orphaned_upload_files(min_age_seconds=60) == 0

    # 7) Concurrent worker holding reconciliation advisory lock -> returns 0 without blocking
    locker = TestingSessionLocal()
    try:
        assert locker.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": marketplace_service.ORPHAN_RECONCILE_LOCK_KEY},
        )
        os.utime(young_orphan, (old_ts, old_ts))
        assert marketplace_service.reconcile_orphaned_upload_files(min_age_seconds=60) == 0
        assert young_orphan.exists()
    finally:
        locker.rollback()
        locker.close()

    # 8) DB unavailability fails closed (deletes nothing)
    original_factory = marketplace_service.get_worker_session_factory
    try:
        marketplace_service.get_worker_session_factory = lambda: (_ for _ in ()).throw(
            OperationalError("SELECT 1", {}, RuntimeError("db down"))
        )
        assert marketplace_service.reconcile_orphaned_upload_files(min_age_seconds=60) == 0
        assert young_orphan.exists()
    finally:
        marketplace_service.get_worker_session_factory = original_factory
        young_orphan.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# R2-NEW-03 & R2-NEW-04: Unified Deadline + Spool Closure on Timeout/Disconnect/Cancel
# ---------------------------------------------------------------------------


def test_r4_spool_closed_on_timeout_disconnect_and_external_cancellation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every allocated SpooledTemporaryFile is closed on timeout (408), client disconnect (400),
    and external task cancellation (CancelledError)."""
    spools: list = []
    original_spool = formparsers.SpooledTemporaryFile

    def record_spool(*args, **kwargs):
        spool = original_spool(*args, **kwargs)
        spool.rollover()
        spools.append(spool)
        return spool

    monkeypatch.setattr(formparsers, "SpooledTemporaryFile", record_spool)
    header_chunk = (
        b"--r4bound\r\n"
        b'Content-Disposition: form-data; name="file"; filename="part.png"\r\n'
        b"Content-Type: image/png\r\n\r\n"
        + _make_png_bytes()[:20]
    )

    # 1) ClientDisconnect mid-file -> HTTP 400 + spool closed
    async def _disconnect_case() -> None:
        sent = False

        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": header_chunk, "more_body": True}
            raise ClientDisconnect()

        req = Request(
            {"type": "http", "headers": [(b"content-type", b"multipart/form-data; boundary=r4bound")]},
            receive,
        )
        with pytest.raises(HTTPException) as exc:
            await uploads.parse_bounded_image_upload(req)
        assert exc.value.status_code == 400

    asyncio.run(_disconnect_case())
    assert len(spools) == 1 and spools[-1].closed

    # 2) Timeout mid-file -> HTTP 408 + spool closed
    monkeypatch.setenv("UPLOAD_READ_TIMEOUT_SECONDS", "0.15")
    get_settings.cache_clear()
    try:
        async def _timeout_case() -> None:
            sent = False

            async def receive():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": header_chunk, "more_body": True}
                await asyncio.sleep(2.0)
                return {"type": "http.request", "body": b"", "more_body": False}

            req = Request(
                {"type": "http", "headers": [(b"content-type", b"multipart/form-data; boundary=r4bound")]},
                receive,
            )
            with pytest.raises(HTTPException) as exc:
                await uploads.parse_bounded_image_upload(req)
            assert exc.value.status_code == 408

        asyncio.run(_timeout_case())
        assert len(spools) == 2 and spools[-1].closed
    finally:
        monkeypatch.delenv("UPLOAD_READ_TIMEOUT_SECONDS", raising=False)
        get_settings.cache_clear()

    # 3) External cancellation mid-file -> CancelledError propagates + spool closed
    async def _cancel_case() -> None:
        chunk_sent = asyncio.Event()

        async def receive():
            if not chunk_sent.is_set():
                chunk_sent.set()
                return {"type": "http.request", "body": header_chunk, "more_body": True}
            await asyncio.sleep(10.0)
            return {"type": "http.request", "body": b"", "more_body": False}

        req = Request(
            {"type": "http", "headers": [(b"content-type", b"multipart/form-data; boundary=r4bound")]},
            receive,
        )
        task = asyncio.create_task(uploads.parse_bounded_image_upload(req))
        await chunk_sent.wait()
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_cancel_case())
    assert len(spools) == 3 and spools[-1].closed


# ---------------------------------------------------------------------------
# R2-NEW-06: Separate-Process Distributed Capacity, Crash Recovery, Lease Loss & Contention
# ---------------------------------------------------------------------------


def test_r4_separate_process_holds_slot_past_lease_and_crash_recovers_slot(
    db_session,
) -> None:
    """A real separate OS process holding an active upload slot keeps it past lease expiry and
    across cleanup; when that process is killed (crash), another worker recovers the slot."""
    backend_dir = Path(__file__).resolve().parents[1]
    worker_script = (
        "import json, sys, time\n"
        "from sqlalchemy import create_engine\n"
        "from sqlalchemy.orm import Session, sessionmaker\n"
        "from app.core.rate_limit import DistributedUploadConcurrencyLimiter, set_rate_limit_session_factory\n"
        "engine = create_engine(sys.argv[1], pool_pre_ping=True, future=True)\n"
        "factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False, class_=Session)\n"
        "set_rate_limit_session_factory(factory)\n"
        "limiter = DistributedUploadConcurrencyLimiter()\n"
        "ok, slot = limiter.acquire(max_concurrent=1, lease_seconds=0.3)\n"
        "print(json.dumps({'ok': ok, 'slot': slot}), flush=True)\n"
        "time.sleep(30)\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-c", worker_script, TEST_DB_URL],
        cwd=str(backend_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        line = proc.stdout.readline()
        assert line, f"Worker process exited early: {proc.stderr.read() if proc.stderr else ''}"
        payload = json.loads(line)
        assert payload["ok"] is True and payload["slot"]

        # Wait past the initial 0.3s lease duration while the worker process is STILL alive.
        time.sleep(0.45)

        # Background cleanup and a second worker MUST NOT steal the live process's slot!
        rate_limit.cleanup_expired_rate_limit_events(batch_size=100)
        other_limiter = rate_limit.DistributedUploadConcurrencyLimiter()
        try:
            acquired, other_slot = other_limiter.acquire(max_concurrent=1, lease_seconds=10.0)
            assert not acquired and other_slot is None

            # Now simulate an abrupt worker crash (SIGKILL / TerminateProcess).
            proc.kill()
            proc.wait(timeout=5.0)

            # PostgreSQL releases the crashed process's session advisory lock -> recovery succeeds!
            recovered = False
            recovered_slot = None
            for _ in range(20):
                recovered, recovered_slot = other_limiter.acquire(max_concurrent=1, lease_seconds=10.0)
                if recovered:
                    break
                time.sleep(0.05)
            assert recovered and recovered_slot is not None
            other_limiter.release(recovered_slot)
        finally:
            other_limiter.close_liveness_connection()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5.0)


def test_r4_lease_loss_aborts_protected_work_and_db_release_failure_frees_semaphore(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If renewal fails (lease loss), protected upload work aborts with HTTP 503; if release()
    raises a DB error, the local semaphore is still freed."""
    semaphore = asyncio.Semaphore(1)
    limiter = uploads.upload_concurrency_limiter
    renew_called = threading.Event()

    def _fail_renew(_slot: str, **_kwargs) -> bool:
        renew_called.set()
        return False

    def _fail_release(_slot: str | None) -> None:
        raise OperationalError("DELETE", {}, RuntimeError("DB down during release"))

    monkeypatch.setattr(uploads, "_get_upload_semaphore", lambda: semaphore)
    monkeypatch.setattr(limiter, "acquire", lambda: (True, "lease-loss-slot"))
    monkeypatch.setattr(limiter, "get_lease_seconds", lambda _slot: 0.15)
    monkeypatch.setattr(limiter, "renew", _fail_renew)
    monkeypatch.setattr(limiter, "release", _fail_release)

    async def _run() -> None:
        with pytest.raises(HTTPException) as exc:
            async with uploads.upload_concurrency_slot():
                assert await asyncio.to_thread(renew_called.wait, 2.0)
                # Give renewal task one event-loop turn to set lease_lost_event
                await asyncio.sleep(0.02)
                uploads.assert_upload_lease_active()
        assert exc.value.status_code == 503
        assert not semaphore.locked(), "Local semaphore leaked after DB failure during release"

    asyncio.run(_run())


def test_r4_distributed_capacity_limit_under_concurrent_contention_and_cleanup() -> None:
    """Under concurrent contention with simultaneous cleanup, active reservations never exceed cap."""
    cap = 2
    num_workers = 6
    barrier = threading.Barrier(num_workers)
    limiters = [rate_limit.DistributedUploadConcurrencyLimiter() for _ in range(num_workers)]
    active_slots: list[tuple[rate_limit.DistributedUploadConcurrencyLimiter, str]] = []
    slots_lock = threading.Lock()
    peak_active = 0

    def _contend(idx: int) -> None:
        nonlocal peak_active
        limiter = limiters[idx]
        barrier.wait(timeout=5.0)
        ok, slot = limiter.acquire(max_concurrent=cap, lease_seconds=10.0)
        if ok and slot is not None:
            with slots_lock:
                active_slots.append((limiter, slot))
                peak_active = max(peak_active, len(active_slots))
        # Run concurrent cleanup while slots are held
        rate_limit.cleanup_expired_rate_limit_events(batch_size=50)

    threads = [threading.Thread(target=_contend, args=(i,), daemon=True) for i in range(num_workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)

    try:
        assert peak_active == cap
        assert len(active_slots) == cap
        # Release idempotently (calling release twice must succeed without error)
        for limiter, slot in active_slots:
            limiter.release(slot)
            limiter.release(slot)
    finally:
        for limiter in limiters:
            limiter.close_liveness_connection()
