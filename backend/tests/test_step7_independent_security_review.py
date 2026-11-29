"""Hardening Step 7 — Independent Security Review deterministic regression tests.

Reproduces confirmed defect S7-SEC-01 in `DistributedUploadConcurrencyLimiter`
(`backend/app/core/rate_limit.py:586-688`) without modifying application code:
- When multiple uploads execute concurrently inside the same worker process (production allows up
  to `UPLOAD_MAX_CONCURRENT_REQUESTS = 8` per worker sharing `rate_limit.upload_concurrency_limiter`),
  `_acquire_owner_liveness_lock()` acquires the PostgreSQL session advisory lock on `_liveness_conn`
  before registering the reservation in `_active_reservations`.
- Any sibling `release()` or over-capacity rejection in that window sees `not _active_reservations`
  and closes `_liveness_conn`, dropping the winning upload's PostgreSQL session advisory lock.
- Both tests verify BOTH concrete consequences simultaneously:
  (1) `worker1.renew(slot)` falsely returns `False` (false lease-loss HTTP 503 abort), and
  (2) `worker2.acquire(max_concurrent=1)` steals the active slot once initial lease time passes
      (deployment-wide upload concurrency cap bypass).
"""

from __future__ import annotations

import threading
import time

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.core import rate_limit
from tests.conftest import TestingSessionLocal


def test_s7_sec_01a_same_worker_sibling_release_preserves_concurrent_acquirer_liveness_and_slot_cap(
    db_session: Session,
) -> None:
    """Releasing a finishing upload in a worker must NOT close `_liveness_conn` or drop the
    PostgreSQL session advisory lock of a sibling upload concurrently acquiring a slot in the
    same worker."""
    worker1 = rate_limit.DistributedUploadConcurrencyLimiter()
    worker2 = rate_limit.DistributedUploadConcurrencyLimiter()

    bucket_lock_held = threading.Event()
    release_bucket_lock = threading.Event()
    acquire_b_result: list[tuple[bool, str | None]] = []

    try:
        # 1) Upload A in worker1 holds an active slot.
        ok_a, slot_a = worker1.acquire(max_concurrent=2, lease_seconds=0.35)
        assert ok_a and slot_a is not None

        # 2) Worker 2 briefly holds the transactional bucket lock (normal cross-worker contention)
        #    while Upload B in worker1 starts `acquire()`.
        def _hold_bucket_lock() -> None:
            with TestingSessionLocal() as locker:
                rate_limit._acquire_advisory_locks(locker, worker1.SCOPE, [worker1.BUCKET_KEY])
                bucket_lock_held.set()
                release_bucket_lock.wait(timeout=5.0)
                locker.rollback()

        t_locker = threading.Thread(target=_hold_bucket_lock, daemon=True)
        t_locker.start()
        assert bucket_lock_held.wait(timeout=5.0)

        def _acquire_upload_b() -> None:
            acquire_b_result.append(worker1.acquire(max_concurrent=1, lease_seconds=0.35))

        t_upload_b = threading.Thread(target=_acquire_upload_b, daemon=True)
        t_upload_b.start()

        # Allow Upload B to acquire its owner session advisory lock on worker1._liveness_conn
        # before blocking on the PostgreSQL bucket xact lock.
        time.sleep(0.05)

        # 3) Upload A finishes normally and releases its slot in worker1.
        worker1.release(slot_a)

        # 4) Release bucket contention so Upload B finishes `acquire()` as the sole slot holder.
        release_bucket_lock.set()
        t_locker.join(timeout=5.0)
        t_upload_b.join(timeout=5.0)

        assert len(acquire_b_result) == 1
        ok_b, slot_b = acquire_b_result[0]
        assert ok_b and slot_b is not None

        try:
            # Measure both invariants so a partial fix cannot mask either failure mode:
            # (1) Healthy live worker1 MUST still be able to renew slot_b's lease.
            renew_ok = worker1.renew(slot_b)

            # (2) Even if initial lease window elapses before renewal, neither cleanup nor
            #     another worker may steal slot_b while worker1 is alive and holding slot_b.
            time.sleep(0.40)
            rate_limit.cleanup_expired_rate_limit_events(batch_size=100)
            stolen, stolen_slot = worker2.acquire(max_concurrent=1, lease_seconds=10.0)
            try:
                assert renew_ok is True and not stolen, (
                    f"Sibling release() dropped Upload B's liveness lock: "
                    f"renew_ok={renew_ok} (expected True), stolen={stolen} (expected False)"
                )
            finally:
                worker2.release(stolen_slot)
        finally:
            worker1.release(slot_b)
    finally:
        release_bucket_lock.set()
        worker1.close_liveness_connection()
        worker2.close_liveness_connection()


def test_s7_sec_01b_same_worker_over_capacity_rejection_preserves_winner_liveness(
    db_session: Session,
) -> None:
    """When two concurrent uploads in the same idle worker contend for the last global slot,
    the rejected contender's cleanup must NOT drop the winning upload's session advisory lock."""
    worker1 = rate_limit.DistributedUploadConcurrencyLimiter()
    worker2 = rate_limit.DistributedUploadConcurrencyLimiter()

    loser_released_lock = threading.Event()
    commit_count = 0
    commit_guard = threading.Lock()

    def _on_after_commit(_session: Session) -> None:
        nonlocal commit_count
        if threading.current_thread().name not in {"s7-contender-1", "s7-contender-2"}:
            return
        with commit_guard:
            commit_count += 1
            current = commit_count
        if current == 1:
            # Winner just committed `RateLimitEvent` at rate_limit.py:685 (before reaching L686);
            # wait briefly until the rejected contender finishes `_release_owner_liveness_lock()`.
            loser_released_lock.wait(timeout=2.0)

    orig_release_owner = worker1._release_owner_liveness_lock

    def _observed_release_owner(reservation_id: str) -> None:
        try:
            orig_release_owner(reservation_id)
        finally:
            if threading.current_thread().name in {"s7-contender-1", "s7-contender-2"}:
                loser_released_lock.set()

    worker1._release_owner_liveness_lock = _observed_release_owner  # type: ignore[method-assign]
    event.listen(Session, "after_commit", _on_after_commit)

    results: list[tuple[bool, str | None]] = []
    results_lock = threading.Lock()
    start_barrier = threading.Barrier(2)

    def _contend() -> None:
        start_barrier.wait(timeout=5.0)
        outcome = worker1.acquire(max_concurrent=1, lease_seconds=0.35)
        with results_lock:
            results.append(outcome)

    try:
        t1 = threading.Thread(target=_contend, name="s7-contender-1", daemon=True)
        t2 = threading.Thread(target=_contend, name="s7-contender-2", daemon=True)
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)

        assert len(results) == 2
        winners = [slot for ok, slot in results if ok and slot is not None]
        losers = [ok for ok, _slot in results if not ok]
        assert len(winners) == 1 and len(losers) == 1
        winner_slot = winners[0]

        try:
            renew_ok = worker1.renew(winner_slot)
            time.sleep(0.40)
            rate_limit.cleanup_expired_rate_limit_events(batch_size=100)
            stolen, stolen_slot = worker2.acquire(max_concurrent=1, lease_seconds=10.0)
            try:
                assert renew_ok is True and not stolen, (
                    f"Over-capacity contender in same worker dropped winner's liveness lock: "
                    f"renew_ok={renew_ok} (expected True), stolen={stolen} (expected False)"
                )
            finally:
                worker2.release(stolen_slot)
        finally:
            worker1.release(winner_slot)
    finally:
        event.remove(Session, "after_commit", _on_after_commit)
        loser_released_lock.set()
        worker1.close_liveness_connection()
        worker2.close_liveness_connection()
