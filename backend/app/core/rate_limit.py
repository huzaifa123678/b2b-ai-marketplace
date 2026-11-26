"""PostgreSQL-backed distributed sliding-window rate limiters and trusted-proxy IP extraction.

Uses PostgreSQL transactional advisory locks (`pg_advisory_xact_lock`) in deterministic sorted
key order over the shared `rate_limit_events` table so rate limits remain atomic and consistent
across multiple workers and application instances without requiring separate Redis infrastructure.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import logging
import math
from uuid import uuid4

from fastapi import HTTPException, Request, status
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging_config import log_structured_event
from app.db.session import SessionLocal
from app.models.rate_limit_event import RateLimitEvent

rate_limit_logger = logging.getLogger("app.security")

# Safety ceiling so an unexpectedly crashed worker cannot hold an in-flight login slot forever.
STALE_IN_FLIGHT_SECONDS = 120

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
    """Extract client IP safely, trusting X-Forwarded-For ONLY from explicitly trusted proxies.

    When the direct peer is listed in TRUSTED_PROXY_IPS, walks the X-Forwarded-For chain from
    right to left, skipping trusted proxy hops and returning the rightmost untrusted valid IP.
    Spoofed left-hand headers injected by untrusted clients are therefore ignored.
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

    # Walk right-to-left: skip configured trusted proxies; return rightmost untrusted valid IP.
    for hop in reversed(hops):
        hop_addr = _parse_ip(hop)
        if hop_addr is None:
            # Malformed hop inserted after or by proxy -> do not trust further left entries
            return peer_ip
        if _is_trusted_proxy(hop_addr, trusted_networks):
            continue
        return str(hop_addr)

    # All forwarded hops were trusted proxies; fall back safely to direct peer.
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


def _purge_globally_expired(db: Session, now_utc: datetime) -> None:
    stale_in_flight_cutoff = now_utc - timedelta(seconds=STALE_IN_FLIGHT_SECONDS)
    db.execute(
        delete(RateLimitEvent).where(
            or_(
                (RateLimitEvent.is_in_flight.is_(False)) & (RateLimitEvent.expires_at <= now_utc),
                (RateLimitEvent.is_in_flight.is_(True))
                & (RateLimitEvent.created_at <= stale_in_flight_cutoff),
            )
        )
    )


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
        """Atomically check (ip, email) and ip budgets and reserve one in-flight verification slot."""
        settings = get_settings()
        window = settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS
        max_acct = settings.LOGIN_RATE_LIMIT_MAX_ATTEMPTS
        max_ip = settings.LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS
        now_utc = datetime.now(timezone.utc)
        expires_at = now_utc + timedelta(seconds=window)

        acct_key = _account_key(client_ip, email)
        ip_key = _ip_key(client_ip)
        keys = [acct_key, ip_key]

        try:
            with _rate_limit_session() as db:
                _acquire_advisory_locks(db, self.SCOPE, keys)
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
            # Table may not exist yet before session-level migrations run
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

        If ANY budget is exhausted, consumes ZERO slots across all budgets and returns `(False, retry_after)`.
        """
        if not budgets:
            return True, 0

        now_utc = datetime.now(timezone.utc)
        normalized = [
            (f"{self._prefix}:{identifier}", max_attempts, window_seconds)
            for identifier, max_attempts, window_seconds in budgets
        ]
        bucket_keys = [b[0] for b in normalized]

        try:
            with _rate_limit_session() as db:
                _acquire_advisory_locks(db, self._prefix, bucket_keys)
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
                # Opportunistically clean up globally expired rows so table growth stays bounded
                _purge_globally_expired(db, now_utc)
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


login_rate_limiter = LoginRateLimiter()
registration_rate_limiter = SlidingWindowRateLimiter(prefix="register")
upload_rate_limiter = SlidingWindowRateLimiter(prefix="upload")


def reset_all_rate_limiters() -> None:
    """Clear all shared rate-limit rows (used exclusively by automated test fixtures)."""
    try:
        with _rate_limit_session() as db:
            db.execute(delete(RateLimitEvent))
            db.commit()
    except SQLAlchemyError:
        pass
