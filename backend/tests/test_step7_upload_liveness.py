"""Exercise ownership transitions on a disposable PostgreSQL connection pool."""

from sqlalchemy import event
from sqlalchemy.orm import Session

from app.core.rate_limit import DistributedUploadConcurrencyLimiter


def test_graceful_close_preserves_reservation_during_commit(db_session):
    limiter = DistributedUploadConcurrencyLimiter()
    slot = None

    def close_if_idle(_session):
        limiter.close_liveness_connection(force=False)

    try:
        event.listen(Session, "after_commit", close_if_idle, once=True)
        acquired, slot = limiter.acquire(max_concurrent=1)
        assert acquired and slot is not None
        assert limiter.renew(slot)
        limiter.release(slot)
        assert limiter._liveness_conn is None
    finally:
        if event.contains(Session, "after_commit", close_if_idle):
            event.remove(Session, "after_commit", close_if_idle)
        limiter.release(slot)
        limiter.close_liveness_connection()


def test_acquire_does_not_handoff_reservation_after_its_owner_session_closes(db_session):
    limiter = DistributedUploadConcurrencyLimiter()
    slot = None

    def lose_owner_session(_session):
        limiter.close_liveness_connection()

    try:
        event.listen(Session, "after_commit", lose_owner_session, once=True)
        acquired, slot = limiter.acquire(max_concurrent=1)
        assert (acquired, slot) == (False, None)
    finally:
        if event.contains(Session, "after_commit", lose_owner_session):
            event.remove(Session, "after_commit", lose_owner_session)
        limiter.release(slot)
        limiter.close_liveness_connection()


def test_replacement_session_cannot_renew_previous_session_reservations(db_session):
    limiter = DistributedUploadConcurrencyLimiter()
    previous_slot = replacement_slot = None
    try:
        acquired, previous_slot = limiter.acquire(max_concurrent=2)
        assert acquired and previous_slot is not None
        with limiter._liveness_lock:
            previous_connection = limiter._liveness_conn
            assert previous_connection is not None
            previous_connection.invalidate()

        acquired, replacement_slot = limiter.acquire(max_concurrent=2)
        assert acquired and replacement_slot is not None
        assert limiter._liveness_conn is not previous_connection
        assert not limiter.renew(previous_slot)
        assert limiter.renew(replacement_slot)
    finally:
        limiter.release(previous_slot)
        limiter.release(replacement_slot)
        limiter.close_liveness_connection()
