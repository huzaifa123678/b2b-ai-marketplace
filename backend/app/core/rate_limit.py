"""PostgreSQL-backed distributed sliding-window rate limiters, bounded cleanup, and trusted-proxy IP extraction.

Uses PostgreSQL transactional advisory locks (`pg_advisory_xact_lock`) in deterministic sorted
key order over the shared `rate_limit_events` table so rate limits remain atomic and consistent
across multiple workers and application instances without requiring separate Redis infrastructure.

Timestamp sampling occurs strictly AFTER advisory locks are acquired so requests waiting across
a window boundary evaluate expiry and `Retry-After` against live post-lock timestamps.
Global expired-row pruning runs strictly outside request transactions via `cleanup_expired_rate_limit_events()`
using `pg_try_advisory_xact_lock` + `FOR UPDATE SKIP LOCKED` to eliminate cleanup deadlocks.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import logging
import math
import threading
from uuid import uuid4

from fastapi import HTTPException, Request, status
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging_config import log_structured_event
from app.db.session import SessionLocal
from app.models.rate_limit_event import RateLimitEvent

rate_limit_logger = logging.getLogger("app.security")

# Safety ceiling so an unexpectedly crashed worker cannot hold an in-flight login slot forever.
STALE_IN_FLIGHT_SECONDS = 120
GLOBAL_CLEANUP_LOCK_KEY = "rate_limit:global_cleanup"

_session_factory: Callable[[], Session] = SessionLocal


def set_rate_limit_session_factory(factory: Callable[[], Session]) -> None:
    """Configure the SQLAlchemy sessionmaker used by the shared rate-limit store (e.g., tests)."""
    global _session_factory
    _session_factory = factory


def get_rate_limit_session_factory() -> Callable[[], Session]:
    return _session_factory


@contextmanager
def _rate_limit_session():
    """Open an independent short-lived DB session so business rollbacks never erase rate limits."""
    db = _session_factory()
    try:
        yield db
    finally:
        db.close()


def _parse_ip(raw: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return ipaddress.ip_address(cleaned)
    except ValueError:
        return None


def _is_trusted_proxy(
    ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address | None,
    trusted_networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...],
) -> bool:
    if ip_obj is None or not trusted_networks:
        return False
    return any(ip_obj in net for net in trusted_networks)


def _extract_xff_hops(request: Request) -> list[str]:
    if "headers" not in request.scope:
        return []
    raw_values = request.headers.getlist("x-forwarded-for")
    hops: list[str] = []
    for header_val in raw_values:
        for part in header_val.split(","):
            part_clean = part.strip()
            if part_clean:
                hops.append(part_clean)
    return hops


def get_client_ip(request: Request) -> str:
    """Single authoritative client IP extractor, trusting X-Forwarded-For ONLY from TRUSTED_PROXY_IPS.

    All supported server launch scripts run Uvicorn with `--no-proxy-headers` (`proxy_headers=False`)
    so Uvicorn never independently rewrites `request.client.host`. When the direct peer is listed in
    `TRUSTED_PROXY_IPS`, walks the `X-Forwarded-For` chain right-to-left, skipping trusted proxy hops
    and returning the rightmost untrusted valid IP.
    """
    peer_ip = str(request.client.host) if (request.client and request.client.host) else "unknown"
    settings = get_settings()
    trusted_networks = getattr(settings, "trusted_proxy_networks", ())
    if not trusted_networks:
        return peer_ip

    peer_addr = _parse_ip(peer_ip)
    if not _is_trusted_proxy(peer_addr, trusted_networks):
        return peer_ip

    hops = _extract_xff_hops(request)
    if not hops:
        return peer_ip

    for hop in reversed(hops):
        hop_addr = _parse_ip(hop)
        if hop_addr is None:
            return peer_ip
        if _is_trusted_proxy(hop_addr, trusted_networks):
            continue
        return str(hop_addr)

    return str(peer_addr) if peer_addr is not None else peer_ip


def _account_key(client_ip: str, email: str) -> str:
    normalized = email.strip().lower().encode("utf-8")
    digest = hashlib.sha256(normalized).hexdigest()[:24]
    return f"acct:{client_ip}:{digest}"


def _ip_key(client_ip: str) -> str:
    return f"ip:{client_ip}"


def _acquire_advisory_locks(db: Session, scope: str, bucket_keys: list[str]) -> None:
    """Acquire PostgreSQL transaction-scoped advisory locks in deterministic sorted order."""
    for lock_key in sorted({f"{scope}:{k}" for k in bucket_keys}):
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
            {"lock_key": lock_key},
        )


def _purge_expired_for_buckets(
    db: Session,
    scope: str,
    bucket_keys: list[str],
    now_utc: datetime,
) -> None:
    """Purge expired rows ONLY for the advisory-locked buckets (zero cross-bucket row locks)."""
    stale_in_flight_cutoff = now_utc - timedelta(seconds=STALE_IN_FLIGHT_SECONDS)
    db.execute(
        delete(RateLimitEvent).where(
            RateLimitEvent.scope == scope,
            RateLimitEvent.bucket_key.in_(bucket_keys),
            or_(
                (RateLimitEvent.is_in_flight.is_(False)) & (RateLimitEvent.expires_at <= now_utc),
                (RateLimitEvent.is_in_flight.is_(True))
                & (RateLimitEvent.created_at <= stale_in_flight_cutoff),
            ),
        )
    )


def cleanup_expired_rate_limit_events(*, batch_size: int = 1000) -> int:
    """Bounded, deadlock-free global cleanup intended for periodic background/cron execution.

    Uses a non-blocking advisory lock (`pg_try_advisory_xact_lock`) so at most one worker runs
    cleanup at a time, and selects expired rows via `ORDER BY id LIMIT :batch_size FOR UPDATE SKIP LOCKED`
    so active request transactions and active in-flight reservations are never blocked or deadlocked.
    """
    if batch_size < 1:
        return 0
    try:
        with _rate_limit_session() as db:
            acquired = db.scalar(
                text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k, 0))"),
                {"k": GLOBAL_CLEANUP_LOCK_KEY},
            )
            if not acquired:
                db.rollback()
                return 0

            now_utc = datetime.now(timezone.utc)
            stale_in_flight_cutoff = now_utc - timedelta(seconds=STALE_IN_FLIGHT_SECONDS)

            expired_ids = list(
                db.scalars(
                    select(RateLimitEvent.id)
                    .where(
                        or_(
                            (RateLimitEvent.is_in_flight.is_(False))
                            & (RateLimitEvent.expires_at <= now_utc),
                            (RateLimitEvent.scope == "upload_slot")
                            & (RateLimitEvent.expires_at <= now_utc)
                            & (RateLimitEvent.reservation_id.is_not(None))
                            & text(
                                "pg_try_advisory_xact_lock("
                                "hashtextextended('upload_slot_owner:' || rate_limit_events.reservation_id, 0)"
                                ")"
                            ),
                            (RateLimitEvent.scope != "upload_slot")
                            & (RateLimitEvent.is_in_flight.is_(True))
                            & (RateLimitEvent.created_at <= stale_in_flight_cutoff),
                        )
                    )
                    .order_by(RateLimitEvent.id.asc())
                    .limit(batch_size)
                    .with_for_update(skip_locked=True)
                ).all()
            )
            if not expired_ids:
                db.commit()
                return 0

            result = db.execute(
                delete(RateLimitEvent).where(RateLimitEvent.id.in_(expired_ids))
            )
            db.commit()
            return int(result.rowcount or 0)
    except SQLAlchemyError as exc:
        log_structured_event(
            rate_limit_logger,
            logging.WARNING,
            "rate_limit_cleanup_failed",
            error_type=type(exc).__name__,
        )
        return 0


def _handle_store_failure(operation: str, scope: str, exc: Exception) -> None:
    settings = get_settings()
    policy = str(getattr(settings, "RATE_LIMIT_FAILURE_POLICY", "fail_closed")).strip().lower()
    is_prod = bool(getattr(settings, "is_production", False))
    log_structured_event(
        rate_limit_logger,
        logging.ERROR,
        "rate_limit_store_unavailable",
        scope=scope,
        operation=operation,
        policy="fail_closed" if is_prod else policy,
        error_type=type(exc).__name__,
    )
    if is_prod or policy != "fail_open":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Rate limiting service is temporarily unavailable. Please try again shortly.",
        ) from exc


class LoginRateLimiter:
    """PostgreSQL-backed atomic reserve-and-settle login rate limiter shared across workers."""

    SCOPE = "login"

    def acquire(self, client_ip: str, email: str) -> tuple[bool, int, str | None]:
        """Atomically lock (ip, email) and ip budgets, sample post-lock time, and reserve a slot."""
        settings = get_settings()
        window = settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS
        max_acct = settings.LOGIN_RATE_LIMIT_MAX_ATTEMPTS
        max_ip = settings.LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS

        acct_key = _account_key(client_ip, email)
        ip_key = _ip_key(client_ip)
        keys = [acct_key, ip_key]

        try:
            with _rate_limit_session() as db:
                _acquire_advisory_locks(db, self.SCOPE, keys)
                # Sample fresh timestamp strictly AFTER acquiring advisory locks
                now_utc = datetime.now(timezone.utc)
                expires_at = now_utc + timedelta(seconds=window)
                _purge_expired_for_buckets(db, self.SCOPE, keys, now_utc)

                blocked = False
                retry_after = 0
                for key, limit in ((acct_key, max_acct), (ip_key, max_ip)):
                    cnt, oldest_exp = db.execute(
                        select(func.count(RateLimitEvent.id), func.min(RateLimitEvent.expires_at)).where(
                            RateLimitEvent.scope == self.SCOPE,
                            RateLimitEvent.bucket_key == key,
                        )
                    ).one()
                    if int(cnt or 0) >= limit:
                        blocked = True
                        if oldest_exp is not None:
                            delta = math.ceil((oldest_exp - now_utc).total_seconds())
                            retry_after = max(retry_after, delta)
                        else:
                            retry_after = max(retry_after, 1)

                if blocked:
                    db.commit()
                    return False, max(1, retry_after), None

                reservation_id = uuid4().hex
                db.add_all(
                    [
                        RateLimitEvent(
                            scope=self.SCOPE,
                            bucket_key=acct_key,
                            reservation_id=reservation_id,
                            is_in_flight=True,
                            created_at=now_utc,
                            expires_at=expires_at,
                        ),
                        RateLimitEvent(
                            scope=self.SCOPE,
                            bucket_key=ip_key,
                            reservation_id=reservation_id,
                            is_in_flight=True,
                            created_at=now_utc,
                            expires_at=expires_at,
                        ),
                    ]
                )
                db.commit()
                return True, 0, reservation_id
        except SQLAlchemyError as exc:
            _handle_store_failure("acquire", self.SCOPE, exc)
            return True, 0, f"failopen-{uuid4().hex}"

    def settle_failure(self, client_ip: str, email: str, reservation_id: str) -> None:
        """Finalize a failed authentication attempt (keeps the reserved slot counted until expiry)."""
        if reservation_id.startswith("failopen-"):
            return
        acct_key = _account_key(client_ip, email)
        ip_key = _ip_key(client_ip)
        try:
            with _rate_limit_session() as db:
                _acquire_advisory_locks(db, self.SCOPE, [acct_key, ip_key])
                db.execute(
                    update(RateLimitEvent)
                    .where(
                        RateLimitEvent.scope == self.SCOPE,
                        RateLimitEvent.reservation_id == reservation_id,
                    )
                    .values(is_in_flight=False)
                )
                db.commit()
        except SQLAlchemyError as exc:
            log_structured_event(
                rate_limit_logger,
                logging.ERROR,
                "rate_limit_settle_failed",
                scope=self.SCOPE,
                operation="settle_failure",
                error_type=type(exc).__name__,
            )

    def settle_success(self, client_ip: str, email: str, reservation_id: str) -> None:
        """Clear prior settled account failures while preserving other active in-flight attempts."""
        if reservation_id.startswith("failopen-"):
            return
        acct_key = _account_key(client_ip, email)
        ip_key = _ip_key(client_ip)
        try:
            with _rate_limit_session() as db:
                _acquire_advisory_locks(db, self.SCOPE, [acct_key, ip_key])
                db.execute(
                    delete(RateLimitEvent).where(
                        RateLimitEvent.scope == self.SCOPE,
                        RateLimitEvent.bucket_key == acct_key,
                        or_(
                            RateLimitEvent.is_in_flight.is_(False),
                            RateLimitEvent.reservation_id == reservation_id,
                        ),
                    )
                )
                db.execute(
                    delete(RateLimitEvent).where(
                        RateLimitEvent.scope == self.SCOPE,
                        RateLimitEvent.bucket_key == ip_key,
                        RateLimitEvent.reservation_id == reservation_id,
                    )
                )
                db.commit()
        except SQLAlchemyError as exc:
            log_structured_event(
                rate_limit_logger,
                logging.ERROR,
                "rate_limit_settle_failed",
                scope=self.SCOPE,
                operation="settle_success",
                error_type=type(exc).__name__,
            )

    def settle_release(self, client_ip: str, email: str, reservation_id: str) -> None:
        """Release an in-flight reservation when verification aborted due to an unexpected error."""
        if reservation_id.startswith("failopen-"):
            return
        acct_key = _account_key(client_ip, email)
        ip_key = _ip_key(client_ip)
        try:
            with _rate_limit_session() as db:
                _acquire_advisory_locks(db, self.SCOPE, [acct_key, ip_key])
                db.execute(
                    delete(RateLimitEvent).where(
                        RateLimitEvent.scope == self.SCOPE,
                        RateLimitEvent.reservation_id == reservation_id,
                    )
                )
                db.commit()
        except SQLAlchemyError as exc:
            log_structured_event(
                rate_limit_logger,
                logging.ERROR,
                "rate_limit_settle_failed",
                scope=self.SCOPE,
                operation="settle_release",
                error_type=type(exc).__name__,
            )

    def reset(self) -> None:
        """Reset tracked login rate-limit rows in the shared store (used by test fixtures)."""
        try:
            with _rate_limit_session() as db:
                db.execute(delete(RateLimitEvent).where(RateLimitEvent.scope == self.SCOPE))
                db.commit()
        except SQLAlchemyError:
            pass


class SlidingWindowRateLimiter:
    """PostgreSQL-backed multi-bucket atomic sliding-window rate limiter shared across workers."""

    def __init__(self, *, prefix: str) -> None:
        self._prefix = prefix

    def consume_multi(
        self,
        budgets: list[tuple[str, int, int]],
    ) -> tuple[bool, int]:
        """Atomically verify and consume one slot across ALL `(identifier, max_attempts, window_seconds)` budgets.

        Samples post-lock timestamps and purges ONLY locked buckets (no global cross-bucket deletes).
        """
        if not budgets:
            return True, 0

        normalized = [
            (f"{self._prefix}:{identifier}", max_attempts, window_seconds)
            for identifier, max_attempts, window_seconds in budgets
        ]
        bucket_keys = [b[0] for b in normalized]

        try:
            with _rate_limit_session() as db:
                _acquire_advisory_locks(db, self._prefix, bucket_keys)
                # Sample fresh timestamp strictly AFTER acquiring advisory locks
                now_utc = datetime.now(timezone.utc)
                _purge_expired_for_buckets(db, self._prefix, bucket_keys, now_utc)

                blocked = False
                retry_after = 0
                for key, max_attempts, _window in normalized:
                    cnt, oldest_exp = db.execute(
                        select(func.count(RateLimitEvent.id), func.min(RateLimitEvent.expires_at)).where(
                            RateLimitEvent.scope == self._prefix,
                            RateLimitEvent.bucket_key == key,
                        )
                    ).one()
                    if int(cnt or 0) >= max_attempts:
                        blocked = True
                        if oldest_exp is not None:
                            delta = math.ceil((oldest_exp - now_utc).total_seconds())
                            retry_after = max(retry_after, delta)
                        else:
                            retry_after = max(retry_after, 1)

                if blocked:
                    db.commit()
                    return False, max(1, retry_after)

                db.add_all(
                    [
                        RateLimitEvent(
                            scope=self._prefix,
                            bucket_key=key,
                            reservation_id=None,
                            is_in_flight=False,
                            created_at=now_utc,
                            expires_at=now_utc + timedelta(seconds=window_seconds),
                        )
                        for key, _max_attempts, window_seconds in normalized
                    ]
                )
                db.commit()
                return True, 0
        except SQLAlchemyError as exc:
            _handle_store_failure("consume_multi", self._prefix, exc)
            return True, 0

    def consume(
        self,
        identifier: str,
        *,
        max_attempts: int,
        window_seconds: int,
    ) -> tuple[bool, int]:
        """Atomically record an attempt for a single identifier if within budget."""
        return self.consume_multi([(identifier, max_attempts, window_seconds)])

    def reset(self) -> None:
        try:
            with _rate_limit_session() as db:
                db.execute(delete(RateLimitEvent).where(RateLimitEvent.scope == self._prefix))
                db.commit()
        except SQLAlchemyError:
            pass


class DistributedUploadConcurrencyLimiter:
    """PostgreSQL-backed deployment-wide upload concurrency slot manager.

    Combines durable `rate_limit_events` rows (`scope='upload_slot'`, `is_in_flight=True`) with
    per-worker autocommit PostgreSQL session-level advisory locks (`upload_slot_owner:{reservation_id}`)
    and periodic lease renewal:
    - Pending and active reservations retain their advisory locks while the owning PostgreSQL
      session is healthy, even if an upload outlasts its lease or background cleanup runs.
    - The liveness connection uses `AUTOCOMMIT` (no open database transactions, zero snapshot pinning).
    - If a worker crashes or drops its DB connection, PostgreSQL automatically releases the session
      advisory lock so expired reservations are safely and non-blockingly reclaimed via
      `pg_try_advisory_xact_lock`.
    - `renew()` verifies ownership and extends `expires_at`; lease loss is surfaced to callers so
      stale owners cannot continue protected work.
    - `release()` is idempotent and ownership-specific.
    """

    SCOPE = "upload_slot"
    BUCKET_KEY = "upload_slot:global"
    OWNER_LOCK_PREFIX = "upload_slot_owner:"

    def __init__(self) -> None:
        self._liveness_lock = threading.Lock()
        self._liveness_conn: Connection | None = None
        # Every entry belongs to the current PostgreSQL session. None means the
        # lock is held while the reservation is being acquired or released.
        self._owned_reservations: dict[str, float | None] = {}

    def _owner_lock_key(self, reservation_id: str) -> str:
        return f"{self.OWNER_LOCK_PREFIX}{reservation_id}"

    def _probe_liveness_conn_locked(self) -> Connection | None:
        """Probe the current session without letting SQLAlchemy reconnect an invalidated handle."""
        conn = self._liveness_conn
        if conn is None:
            return None
        if not conn.closed and not conn.invalidated:
            try:
                conn.execute(text("SELECT 1"))
                return conn
            except SQLAlchemyError:
                pass
        self._drop_liveness_conn_locked()
        return None

    def _ensure_liveness_conn_locked(self, bind) -> Connection:
        conn = self._probe_liveness_conn_locked()
        if conn is not None:
            return conn
        raw_conn = bind.connect()
        try:
            self._liveness_conn = raw_conn.execution_options(isolation_level="AUTOCOMMIT")
        except Exception:
            raw_conn.close()
            raise
        return self._liveness_conn

    def _drop_liveness_conn_locked(self) -> None:
        conn = self._liveness_conn
        self._liveness_conn = None
        self._owned_reservations.clear()
        if conn is not None:
            try:
                conn.invalidate()
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass

    def close_liveness_connection(self, *, force: bool = True) -> None:
        """Close the worker's autocommit liveness connection, releasing all session advisory locks.

        When `force=True` (default), invalidates the underlying DBAPI socket so PostgreSQL
        immediately drops any session-level advisory locks instead of returning the connection
        to the SQLAlchemy pool. When `force=False`, closes only if no owner locks are held.
        """
        with self._liveness_lock:
            if not force and self._owned_reservations:
                return
            self._drop_liveness_conn_locked()

    def _acquire_owner_liveness_lock(self, bind, reservation_id: str) -> bool:
        with self._liveness_lock:
            conn = self._ensure_liveness_conn_locked(bind)
            try:
                acquired = conn.scalar(
                    text("SELECT pg_try_advisory_lock(hashtextextended(:owner_key, 0))"),
                    {"owner_key": self._owner_lock_key(reservation_id)},
                )
            except SQLAlchemyError:
                # The server may have taken the lock before the client saw the error.
                self._drop_liveness_conn_locked()
                raise
            if acquired:
                self._owned_reservations[reservation_id] = None
            elif not self._owned_reservations:
                self._drop_liveness_conn_locked()
            return bool(acquired)

    def _release_owner_liveness_lock(self, reservation_id: str) -> None:
        with self._liveness_lock:
            if reservation_id not in self._owned_reservations:
                return
            del self._owned_reservations[reservation_id]
            conn = self._liveness_conn
            if conn is None or conn.closed or conn.invalidated or not self._owned_reservations:
                self._drop_liveness_conn_locked()
                return
            try:
                conn.execute(
                    text("SELECT pg_advisory_unlock(hashtextextended(:owner_key, 0))"),
                    {"owner_key": self._owner_lock_key(reservation_id)},
                )
            except SQLAlchemyError:
                self._drop_liveness_conn_locked()

    def get_lease_seconds(self, reservation_id: str) -> float:
        with self._liveness_lock:
            lease_seconds = self._owned_reservations.get(reservation_id)
            if lease_seconds is not None:
                return lease_seconds
        settings = get_settings()
        read_timeout = float(getattr(settings, "UPLOAD_READ_TIMEOUT_SECONDS", 30.0))
        return max(read_timeout + 60.0, 120.0)

    def acquire(
        self,
        *,
        max_concurrent: int | None = None,
        lease_seconds: float | None = None,
    ) -> tuple[bool, str | None]:
        settings = get_settings()
        limit = (
            max_concurrent
            if max_concurrent is not None
            else int(getattr(settings, "UPLOAD_MAX_GLOBAL_CONCURRENT_REQUESTS", 16))
        )
        if lease_seconds is None:
            read_timeout = float(getattr(settings, "UPLOAD_READ_TIMEOUT_SECONDS", 30.0))
            lease_seconds = max(read_timeout + 60.0, 120.0)

        reservation_id = uuid4().hex
        owner_locked = False
        handed_off = False
        try:
            with _rate_limit_session() as db:
                bind = db.get_bind()
                owner_locked = self._acquire_owner_liveness_lock(bind, reservation_id)
                if not owner_locked:
                    return False, None

                _acquire_advisory_locks(db, self.SCOPE, [self.BUCKET_KEY])
                now_utc = datetime.now(timezone.utc)
                # Reclaim ONLY expired reservations whose owning worker is no longer alive
                # (non-blocking pg_try_advisory_xact_lock returns False for any live owner).
                db.execute(
                    delete(RateLimitEvent).where(
                        RateLimitEvent.scope == self.SCOPE,
                        RateLimitEvent.bucket_key == self.BUCKET_KEY,
                        RateLimitEvent.expires_at <= now_utc,
                        RateLimitEvent.reservation_id.is_not(None),
                        text(
                            "pg_try_advisory_xact_lock("
                            "hashtextextended('upload_slot_owner:' || rate_limit_events.reservation_id, 0)"
                            ")"
                        ),
                    )
                )
                active_count = int(
                    db.scalar(
                        select(func.count(RateLimitEvent.id)).where(
                            RateLimitEvent.scope == self.SCOPE,
                            RateLimitEvent.bucket_key == self.BUCKET_KEY,
                        )
                    )
                    or 0
                )
                if active_count >= limit:
                    db.commit()
                    return False, None

                db.add(
                    RateLimitEvent(
                        scope=self.SCOPE,
                        bucket_key=self.BUCKET_KEY,
                        reservation_id=reservation_id,
                        is_in_flight=True,
                        created_at=now_utc,
                        expires_at=now_utc + timedelta(seconds=lease_seconds),
                    )
                )
                db.commit()

            with self._liveness_lock:
                if (
                    reservation_id not in self._owned_reservations
                    or self._probe_liveness_conn_locked() is None
                ):
                    return False, None
                self._owned_reservations[reservation_id] = float(lease_seconds)
                handed_off = True
            return True, reservation_id
        except SQLAlchemyError as exc:
            _handle_store_failure("acquire_upload_slot", self.SCOPE, exc)
            return True, f"failopen-{uuid4().hex}"
        finally:
            if owner_locked and not handed_off:
                self._release_owner_liveness_lock(reservation_id)

    def renew(
        self,
        reservation_id: str | None,
        *,
        lease_seconds: float | None = None,
    ) -> bool:
        """Verify ownership liveness and extend `expires_at` for an active reservation.

        Returns True if the reservation is still owned and renewed, False if the lease was lost.
        """
        if not reservation_id:
            return False
        if reservation_id.startswith("failopen-"):
            return True

        with self._liveness_lock:
            active_lease = self._owned_reservations.get(reservation_id)
            if active_lease is None:
                return False
            effective_lease = float(lease_seconds) if lease_seconds is not None else active_lease
            conn = self._probe_liveness_conn_locked()
            if conn is None:
                return False

        try:
            with _rate_limit_session() as db:
                now_utc = datetime.now(timezone.utc)
                result = db.execute(
                    update(RateLimitEvent)
                    .where(
                        RateLimitEvent.scope == self.SCOPE,
                        RateLimitEvent.bucket_key == self.BUCKET_KEY,
                        RateLimitEvent.reservation_id == reservation_id,
                    )
                    .values(expires_at=now_utc + timedelta(seconds=effective_lease))
                )
                db.commit()
            if result.rowcount != 1:
                return False
            with self._liveness_lock:
                return (
                    self._liveness_conn is conn
                    and self._owned_reservations.get(reservation_id) is not None
                    and self._probe_liveness_conn_locked() is conn
                )
        except SQLAlchemyError as exc:
            log_structured_event(
                rate_limit_logger,
                logging.WARNING,
                "upload_slot_renew_failed",
                scope=self.SCOPE,
                error_type=type(exc).__name__,
            )
            return False

    def release(self, reservation_id: str | None) -> None:
        if not reservation_id or reservation_id.startswith("failopen-"):
            return
        with self._liveness_lock:
            if self._owned_reservations.get(reservation_id) is None:
                return
            self._owned_reservations[reservation_id] = None
        try:
            with _rate_limit_session() as db:
                db.execute(
                    delete(RateLimitEvent).where(
                        RateLimitEvent.scope == self.SCOPE,
                        RateLimitEvent.bucket_key == self.BUCKET_KEY,
                        RateLimitEvent.reservation_id == reservation_id,
                    )
                )
                db.commit()
        except SQLAlchemyError as exc:
            log_structured_event(
                rate_limit_logger,
                logging.ERROR,
                "upload_slot_release_failed",
                scope=self.SCOPE,
                error_type=type(exc).__name__,
            )
        finally:
            self._release_owner_liveness_lock(reservation_id)


login_rate_limiter = LoginRateLimiter()
registration_rate_limiter = SlidingWindowRateLimiter(prefix="register")
upload_rate_limiter = SlidingWindowRateLimiter(prefix="upload")
upload_concurrency_limiter = DistributedUploadConcurrencyLimiter()


def reset_all_rate_limiters() -> None:
    """Clear all shared rate-limit rows (used exclusively by automated test fixtures)."""
    upload_concurrency_limiter.close_liveness_connection()
    try:
        with _rate_limit_session() as db:
            db.execute(delete(RateLimitEvent))
            db.commit()
    except SQLAlchemyError:
        pass
