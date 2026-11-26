"""Thread-safe sliding-window login rate limiter with atomic in-flight reservation.

Protects POST /api/v1/auth/login against concurrent brute-force bursts and
IP-based credential stuffing by reserving admission atomically before password
verification and settling the reservation on success, failure, or error.
"""

from __future__ import annotations

from collections import deque
import hashlib
import math
import threading
import time

from fastapi import Request

from app.core.config import get_settings

_MAX_TRACKED_KEYS = 10_000


def get_client_ip(request: Request) -> str:
    """Return the direct peer IP address without trusting spoofable forwarding headers."""
    if request.client and request.client.host:
        return str(request.client.host)
    return "unknown"


def _account_key(client_ip: str, email: str) -> str:
    normalized = email.strip().lower().encode("utf-8")
    digest = hashlib.sha256(normalized).hexdigest()[:24]
    return f"acct:{client_ip}:{digest}"


def _ip_key(client_ip: str) -> str:
    return f"ip:{client_ip}"


class LoginRateLimiter:
    """Atomic reserve-and-settle sliding-window limiter keyed by (ip, email) and ip."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_reservation_id = 1
        self._in_flight: set[int] = set()
        # Maps bucket key -> deque of (monotonic_timestamp, reservation_id)
        self._attempts: dict[str, deque[tuple[float, int]]] = {}

    def _prune_bucket(self, key: str, now: float, window: int) -> deque[tuple[float, int]]:
        bucket = self._attempts.get(key)
        if bucket is None:
            return deque()
        cutoff = now - window
        pruned = deque(
            item for item in bucket if item[0] > cutoff or item[1] in self._in_flight
        )
        if pruned:
            self._attempts[key] = pruned
        else:
            self._attempts.pop(key, None)
        return pruned

    def _evict_if_oversized(self, now: float, window: int) -> None:
        if len(self._attempts) < _MAX_TRACKED_KEYS:
            return
        cutoff = now - window
        stale_keys = [
            key
            for key, bucket in self._attempts.items()
            if (not bucket or bucket[-1][0] <= cutoff)
            and all(item[1] not in self._in_flight for item in bucket)
        ]
        for key in stale_keys:
            self._attempts.pop(key, None)
        while len(self._attempts) >= _MAX_TRACKED_KEYS:
            candidate = next(
                (
                    key
                    for key, bucket in self._attempts.items()
                    if all(item[1] not in self._in_flight for item in bucket)
                ),
                next(iter(self._attempts)),
            )
            self._attempts.pop(candidate, None)

    def _remove_reservation(self, key: str, reservation_id: int) -> None:
        bucket = self._attempts.get(key)
        if not bucket:
            return
        filtered = deque(item for item in bucket if item[1] != reservation_id)
        if filtered:
            self._attempts[key] = filtered
        else:
            self._attempts.pop(key, None)

    def acquire(self, client_ip: str, email: str) -> tuple[bool, int, int | None]:
        """Atomically check budgets and reserve one in-flight verification slot.

        Returns `(allowed, retry_after_seconds, reservation_id)`.
        """
        settings = get_settings()
        window = settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS
        max_acct = settings.LOGIN_RATE_LIMIT_MAX_ATTEMPTS
        max_ip = settings.LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS
        now = time.monotonic()

        acct_key = _account_key(client_ip, email)
        ip_key = _ip_key(client_ip)

        with self._lock:
            acct_bucket = self._prune_bucket(acct_key, now, window)
            ip_bucket = self._prune_bucket(ip_key, now, window)

            blocked = False
            retry_after = 0
            if len(acct_bucket) >= max_acct:
                blocked = True
                retry_after = max(retry_after, math.ceil(window - (now - acct_bucket[0][0])))
            if len(ip_bucket) >= max_ip:
                blocked = True
                retry_after = max(retry_after, math.ceil(window - (now - ip_bucket[0][0])))

            if blocked:
                return False, max(1, retry_after), None

            self._evict_if_oversized(now, window)
            reservation_id = self._next_reservation_id
            self._next_reservation_id += 1
            self._in_flight.add(reservation_id)

            acct_bucket.append((now, reservation_id))
            ip_bucket.append((now, reservation_id))
            self._attempts[acct_key] = acct_bucket
            self._attempts[ip_key] = ip_bucket
            return True, 0, reservation_id

    def settle_failure(self, client_ip: str, email: str, reservation_id: int) -> None:
        """Finalize a failed authentication attempt (keeps the reserved slot counted)."""
        _ = (client_ip, email)
        with self._lock:
            self._in_flight.discard(reservation_id)

    def settle_success(self, client_ip: str, email: str, reservation_id: int) -> None:
        """Clear prior settled account failures while preserving other active in-flight reservations."""
        acct_key = _account_key(client_ip, email)
        ip_key = _ip_key(client_ip)
        with self._lock:
            self._in_flight.discard(reservation_id)
            bucket = self._attempts.get(acct_key)
            if bucket:
                preserved = deque(
                    item
                    for item in bucket
                    if item[1] != reservation_id and item[1] in self._in_flight
                )
                if preserved:
                    self._attempts[acct_key] = preserved
                else:
                    self._attempts.pop(acct_key, None)
            self._remove_reservation(ip_key, reservation_id)

    def settle_release(self, client_ip: str, email: str, reservation_id: int) -> None:
        """Release an in-flight reservation when verification did not fail due to bad credentials."""
        acct_key = _account_key(client_ip, email)
        ip_key = _ip_key(client_ip)
        with self._lock:
            self._in_flight.discard(reservation_id)
            self._remove_reservation(acct_key, reservation_id)
            self._remove_reservation(ip_key, reservation_id)

    def reset(self) -> None:
        """Reset all tracked rate-limit buckets (used by automated test fixtures)."""
        with self._lock:
            self._attempts.clear()
            self._in_flight.clear()
            self._next_reservation_id = 1


class SlidingWindowRateLimiter:
    """Thread-safe bounded sliding-window rate limiter for registration and expensive endpoints."""

    def __init__(self, *, prefix: str) -> None:
        self._prefix = prefix
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def _prune(self, key: str, now: float, window: int) -> deque[float]:
        bucket = self._buckets.get(key)
        if bucket is None:
            return deque()
        cutoff = now - window
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if not bucket:
            self._buckets.pop(key, None)
        return bucket

    def _evict_if_oversized(self, now: float, window: int) -> None:
        if len(self._buckets) < _MAX_TRACKED_KEYS:
            return
        cutoff = now - window
        stale = [k for k, b in self._buckets.items() if not b or b[-1] <= cutoff]
        for k in stale:
            self._buckets.pop(k, None)
        while len(self._buckets) >= _MAX_TRACKED_KEYS:
            oldest_key = next(iter(self._buckets))
            self._buckets.pop(oldest_key, None)

    def consume(self, identifier: str, *, max_attempts: int, window_seconds: int) -> tuple[bool, int]:
        """Atomically record an attempt if within budget; return `(allowed, retry_after_seconds)`."""
        now = time.monotonic()
        key = f"{self._prefix}:{identifier}"
        with self._lock:
            bucket = self._prune(key, now, window_seconds)
            if len(bucket) >= max_attempts:
                retry_after = math.ceil(window_seconds - (now - bucket[0]))
                return False, max(1, retry_after)
            self._evict_if_oversized(now, window_seconds)
            bucket.append(now)
            self._buckets[key] = bucket
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


login_rate_limiter = LoginRateLimiter()
registration_rate_limiter = SlidingWindowRateLimiter(prefix="register")
upload_rate_limiter = SlidingWindowRateLimiter(prefix="upload")


def reset_all_rate_limiters() -> None:
    """Reset all in-memory rate limiters (used by automated test fixtures)."""
    login_rate_limiter.reset()
    registration_rate_limiter.reset()
    upload_rate_limiter.reset()
