"""Comprehensive security tests for authentication, structured allowlisted logging,
query-free HTTP access logging, exception/formatting safety, and login rate limiting.
"""

from io import StringIO
import json
import logging
from urllib.parse import quote

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging_config import (
    ALLOWED_STRUCTURED_LOG_FIELDS,
    SafeStreamHandler,
    SensitiveDataFilter,
    format_structured_event,
    log_structured_event,
    sanitize_access_path,
)
from app.core.security import is_argon2id_hash
from app.models import User


def test_registration_login_logout_emit_allowlisted_logs_without_secrets_or_bodies(
    client: TestClient,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Full auth lifecycle with long Unicode password preserves Argon2id and never logs secrets."""
    long_unicode_pw = "Nexus🔐B2B_SecurePass_" + ("Ü" * 45) + "_2026!"
    assert len(long_unicode_pw) <= 128
    assert len(long_unicode_pw.encode("utf-8")) > 100

    with caplog.at_level(logging.INFO):
        reg = client.post(
            "/api/v1/auth/register/buyer?debug_token=QueryLeakReg99",
            json={
                "email": "sec.audit.buyer@example.com",
                "password": long_unicode_pw,
                "full_name": "Audit Buyer",
                "company_name": "Audit Holdings",
            },
        )
        assert reg.status_code == 201
        reg_token = reg.json()["access_token"]

        # Verify Argon2id hash stored in DB (never plaintext)
        user = db_session.scalar(select(User).where(User.email == "sec.audit.buyer@example.com"))
        assert user is not None
        assert is_argon2id_hash(user.password_hash)
        assert long_unicode_pw not in user.password_hash

        # Login with the same long Unicode password + secret in query string
        login = client.post(
            "/api/v1/auth/login?%25252570assword=QueryLeakLogin88&q=pwd%3DQueryLeakAlias77",
            json={
                "email": "sec.audit.buyer@example.com",
                "password": long_unicode_pw,
            },
        )
        assert login.status_code == 200
        login_token = login.json()["access_token"]

        # Logout revokes token without logging Authorization header or JWT
        logout = client.post(
            "/api/v1/auth/logout?access_token=QueryLeakLogout66",
            headers={"Authorization": f"Bearer {login_token}"},
        )
        assert logout.status_code == 200

    all_logs = caplog.text
    for secret in (
        long_unicode_pw,
        reg_token,
        login_token,
        "QueryLeakReg99",
        "QueryLeakLogin88",
        "QueryLeakAlias77",
        "QueryLeakLogout66",
        "sec.audit.buyer@example.com",
    ):
        assert secret not in all_logs

    # Verify structured access timing logs and auth audit events were recorded with allowlisted keys
    structured_records = [
        json.loads(rec.getMessage())
        for rec in caplog.records
        if rec.name in ("app.access", "app.auth") and rec.getMessage().startswith("{")
    ]
    events = {entry["event"] for entry in structured_records}
    assert "http_request" in events
    assert "auth_register_succeeded" in events
    assert "auth_login_succeeded" in events
    assert "auth_logout_succeeded" in events

    for entry in structured_records:
        assert set(entry.keys()).issubset(ALLOWED_STRUCTURED_LOG_FIELDS)
        if entry["event"] == "http_request":
            assert "?" not in entry["path"]
            assert isinstance(entry["duration_ms"], (int, float))
            assert entry["duration_ms"] >= 0


def test_invalid_auth_input_and_errors_never_leak_credentials_in_responses_or_logs(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_short = "SecErr1"
    secret_long = "LongErrPass_" + ("X" * 130)
    secret_wrong = "WrongLoginSecret991!"
    secret_query = "QueryErrSecret552"

    with caplog.at_level(logging.INFO):
        r1 = client.post(
            f"/api/v1/auth/register/buyer?token={secret_query}",
            json={
                "email": "not-an-email",
                "password": secret_short,
                "full_name": "A",
                "company_name": "B",
                "untrusted_secret_key": "UntrustedVal99",
            },
        )
        r2 = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.com", "password": secret_long},
        )
        r3 = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.com", "password": secret_wrong},
        )

    assert r1.status_code == 422
    assert r2.status_code == 422
    assert r3.status_code == 401

    combined_output = r1.text + r2.text + r3.text + caplog.text
    for secret in (
        secret_short,
        secret_long,
        secret_wrong,
        secret_query,
        "untrusted_secret_key",
        "UntrustedVal99",
    ):
        assert secret not in combined_output


def test_structured_logger_enforces_strict_field_allowlist() -> None:
    """Non-allowlisted fields (password, token, body, query, email) must be dropped silently."""
    raw_json = format_structured_event(
        "auth_login_failed",
        method="POST",
        path="/api/v1/auth/login?%70assword=PathQueryLeak1",
        status_code=401,
        duration_ms=12.4,
        password="DroppedPassword123",
        token="DroppedToken456",
        authorization="Bearer DroppedBearer789",
        body='{"password":"DroppedBody000"}',
        query="pwd=DroppedQuery111",
        email="dropped@example.com",
    )
    parsed = json.loads(raw_json)
    assert set(parsed.keys()) == {"event", "method", "path", "status_code", "duration_ms"}
    assert parsed["path"] == "/api/v1/auth/login"
    for forbidden in (
        "DroppedPassword123",
        "DroppedToken456",
        "DroppedBearer789",
        "DroppedBody000",
        "DroppedQuery111",
        "dropped@example.com",
        "PathQueryLeak1",
    ):
        assert forbidden not in raw_json


def test_exception_tracebacks_and_logging_failures_never_leak_raw_credentials(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Both exc_info tracebacks and formatting failures must scrub secrets and drop raw args."""
    stream = StringIO()
    handler = SafeStreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s | %(message)s"))
    handler.addFilter(SensitiveDataFilter())

    test_logger = logging.getLogger("app.test.exc_safety")
    test_logger.setLevel(logging.INFO)
    test_logger.propagate = False
    test_logger.addHandler(handler)
    try:
        # 1. Exception traceback containing sensitive key=value & URL with query secret
        try:
            raise ValueError(
                'Upstream rejected request https://idp.example.com/auth?pwd=ExcUrlSecret11 '
                'with password="Exc\\"PassSecret22" Authorization="Bearer ExcJwtSecret33"'
            )
        except ValueError:
            test_logger.exception("Auth backend error status=%d", 502)

        # 2. Malformed format string with raw secret positional argument
        test_logger.error("Broken format %d %s", "not-an-int", "RawArgFallbackSecret44")

        # 3. Direct SafeStreamHandler.handleError invocation with raw args (simulating formatter crash)
        class ExplodingFormatter(logging.Formatter):
            def format(self, record: logging.LogRecord) -> str:
                raise RuntimeError("Simulated formatter crash")

        crash_stream = StringIO()
        crash_handler = SafeStreamHandler(crash_stream)
        crash_handler.setFormatter(ExplodingFormatter())
        raw_rec = logging.LogRecord(
            "app.test.crash",
            logging.ERROR,
            __file__,
            1,
            "password=%s",
            ("DirectCrashSecret55",),
            None,
        )
        crash_handler.emit(raw_rec)
    finally:
        test_logger.removeHandler(handler)

    captured_err = capsys.readouterr().err
    logged = stream.getvalue()

    for secret in (
        "ExcUrlSecret11",
        "Exc",
        "PassSecret22",
        "ExcJwtSecret33",
        "RawArgFallbackSecret44",
        "DirectCrashSecret55",
    ):
        assert secret not in logged
        assert secret not in captured_err

    assert "Logging formatting error suppressed" in captured_err
    assert "status=502" in logged


def test_sanitize_access_path_handles_extreme_nesting_and_malformed_urls() -> None:
    # 10x nested percent-encoding in query string -> completely stripped
    deeply_encoded = "%70assword"
    for _ in range(10):
        deeply_encoded = quote(deeply_encoded, safe="")
    assert sanitize_access_path(f"/api/v1/health?{deeply_encoded}=SuperSecret") == "/api/v1/health"

    # Deeply nested percent-encoding in a path segment -> segment fails closed
    assert sanitize_access_path(f"/api/v1/items/{deeply_encoded}") == "/api/v1/items/[REDACTED]"

    # Control chars / CRLF injection in raw target -> fail closed
    assert sanitize_access_path("/api/v1/health\r\nInjected: yes") == "/[REDACTED]"


def test_login_rate_limiting_blocks_brute_force_without_blocking_normal_users(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Register two legitimate users
    for email, company in (
        ("normal.buyer@example.com", "Normal Co"),
        ("target.buyer@example.com", "Target Co"),
    ):
        res = client.post(
            "/api/v1/auth/register/buyer",
            json={
                "email": email,
                "password": "ValidPassword123",
                "full_name": "Test User",
                "company_name": company,
            },
        )
        assert res.status_code == 201

    # Normal user mistypes password twice, then logs in successfully -> NOT blocked and bucket resets
    for _ in range(2):
        bad = client.post(
            "/api/v1/auth/login",
            json={"email": "normal.buyer@example.com", "password": "WrongPassword1"},
        )
        assert bad.status_code == 401

    good = client.post(
        "/api/v1/auth/login",
        json={"email": "normal.buyer@example.com", "password": "ValidPassword123"},
    )
    assert good.status_code == 200

    # Brute-force attack against target.buyer@example.com: 5 failures allowed, 6th returns 429
    with caplog.at_level(logging.WARNING):
        for attempt in range(5):
            r = client.post(
                "/api/v1/auth/login",
                json={"email": "target.buyer@example.com", "password": f"BruteSecretAttempt{attempt}!"},
            )
            assert r.status_code == 401

        blocked = client.post(
            "/api/v1/auth/login",
            json={"email": "target.buyer@example.com", "password": "ValidPassword123"},
        )
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1
        assert "too many failed login attempts" in blocked.json()["detail"].lower()

    # Normal buyer is still NOT blocked by target.buyer's per-account lockout
    still_ok = client.post(
        "/api/v1/auth/login",
        json={"email": "normal.buyer@example.com", "password": "ValidPassword123"},
    )
    assert still_ok.status_code == 200

    # Verify no attempted passwords or emails appeared in rate-limit logs
    for attempt in range(5):
        assert f"BruteSecretAttempt{attempt}!" not in caplog.text
    assert "ValidPassword123" not in caplog.text
    assert "target.buyer@example.com" not in caplog.text
    assert "auth_login_rate_limited" in caplog.text


def test_login_rate_limiting_blocks_ip_credential_stuffing_across_accounts(
    client: TestClient,
) -> None:
    # 20 failed logins across distinct accounts from the same IP trigger IP-level 429 on 21st
    for idx in range(20):
        res = client.post(
            "/api/v1/auth/login",
            json={"email": f"stuffing.user{idx}@example.com", "password": "WrongStuffingPass1"},
        )
        assert res.status_code == 401

    stuffed = client.post(
        "/api/v1/auth/login",
        json={"email": "stuffing.fresh@example.com", "password": "WrongStuffingPass1"},
    )
    assert stuffed.status_code == 429
    assert int(stuffed.headers["Retry-After"]) >= 1


def test_wrapped_database_exceptions_and_engine_hide_parameters_never_leak_hashes() -> None:
    """SQLAlchemy engine hides bound parameters and wrapped DB exceptions log only safe metadata."""
    import sys
    from sqlalchemy.exc import DataError
    from app.db.session import engine as app_engine

    assert app_engine.hide_parameters is True

    synthetic_argon2 = "$argon2id$v=19$m=65536,t=3,p=4$SyntheticSalt$SyntheticHashValue"
    synthetic_bcrypt = "$2b$12$SyntheticBcryptSaltAndHashValue12345678901234567890"

    class FakePgError(Exception):
        sqlstate = "22001"

    stream = StringIO()
    handler = SafeStreamHandler(stream)
    handler.addFilter(SensitiveDataFilter())

    try:
        try:
            raise DataError(
                "INSERT INTO users (email, password_hash) VALUES (%(email)s, %(p)s)",
                {"email": "secret.user@example.com", "p": synthetic_argon2, "old": synthetic_bcrypt},
                FakePgError(f"value too long for {synthetic_argon2}"),
            )
        except DataError as db_err:
            raise RuntimeError("Outer registration wrapper failed") from db_err
    except RuntimeError:
        record = logging.LogRecord(
            "uvicorn.error", logging.ERROR, __file__, 1, "Unhandled DB error", (), sys.exc_info()
        )
        handler.handle(record)

    logged = stream.getvalue()
    assert "Unhandled DB error" in logged
    assert "sqlalchemy.exc.DataError" in logged
    assert '"sqlstate":"22001"' in logged
    assert synthetic_argon2 not in logged
    assert synthetic_bcrypt not in logged
    assert "secret.user@example.com" not in logged


def test_login_rate_limiter_releases_reservation_after_unexpected_error(monkeypatch) -> None:
    """An unexpected server error releases its in-flight slot instead of permanently locking out."""
    from types import SimpleNamespace
    from fastapi import Request
    from app.api.v1 import auth
    from app.core import rate_limit
    from app.schemas.auth import LoginRequest

    settings = SimpleNamespace(
        LOGIN_RATE_LIMIT_MAX_ATTEMPTS=1,
        LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=1,
        LOGIN_RATE_LIMIT_WINDOW_SECONDS=60,
    )
    monkeypatch.setattr(rate_limit, "get_settings", lambda: settings)
    limiter = rate_limit.LoginRateLimiter()
    monkeypatch.setattr(auth, "login_rate_limiter", limiter)

    calls = {"count": 0}

    def flaky_auth(db, payload):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("Transient DB connection blip")
        return SimpleNamespace(
            user=SimpleNamespace(id="00000000-0000-4000-8000-000000000001", role="BUYER")
        )

    monkeypatch.setattr(auth.auth_service, "authenticate_user", flaky_auth)
    req = Request({"type": "http", "client": ("192.0.2.99", 5555)})
    payload = LoginRequest(email="transient@example.com", password="ValidPassword123")

    with pytest.raises(RuntimeError):
        auth.login(req, payload, db=None)

    # Because the transient error released its reservation, the retry succeeds instead of 429
    res = auth.login(req, payload, db=None)
    assert res.user.role == "BUYER"


def test_nested_exception_group_with_sqlalchemy_error_omits_sql_and_driver_details() -> None:
    """SQLAlchemy errors nested inside ExceptionGroups must omit SQL, params, and driver values."""
    import sys
    from sqlalchemy.exc import DataError

    class FakeDriverError(Exception):
        sqlstate = "22P02"

    synthetic_hash = "$argon2id$v=19$m=65536,t=3,p=4$GroupSalt$NestedGroupHash99"
    driver_leak = "DriverLeakValue88"
    email_leak = "group.user@example.com"

    stream = StringIO()
    handler = SafeStreamHandler(stream)
    handler.addFilter(SensitiveDataFilter())

    try:
        db_err = DataError(
            "INSERT INTO users (email, password_hash) VALUES (%(email)s, %(password_hash)s)",
            {"email": email_leak, "password_hash": synthetic_hash},
            FakeDriverError(f"DETAIL: Key (raw_col)=({driver_leak}) is invalid"),
        )
        inner_group = ExceptionGroup("inner task group", [db_err])
        raise ExceptionGroup("outer task group", [ValueError("unrelated"), inner_group])
    except ExceptionGroup:
        record = logging.LogRecord(
            "uvicorn.error",
            logging.ERROR,
            __file__,
            1,
            "Grouped request failure",
            (),
            sys.exc_info(),
        )
        handler.handle(record)

    logged = stream.getvalue()
    assert "Grouped request failure" in logged
    assert "sqlalchemy.exc.DataError" in logged
    assert '"sqlstate":"22P02"' in logged
    for sensitive in ("INSERT INTO users", email_leak, synthetic_hash, driver_leak):
        assert sensitive not in logged


def test_successful_login_preserves_other_in_flight_reservations_for_same_account(
    monkeypatch,
) -> None:
    """A successful login must not clear active reservations belonging to other in-flight logins."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from types import SimpleNamespace
    from fastapi import HTTPException, Request
    from app.api.v1 import auth
    from app.core import rate_limit
    from app.schemas.auth import LoginRequest

    settings = SimpleNamespace(
        LOGIN_RATE_LIMIT_MAX_ATTEMPTS=2,
        LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=10,
        LOGIN_RATE_LIMIT_WINDOW_SECONDS=60,
    )
    monkeypatch.setattr(rate_limit, "get_settings", lambda: settings)
    monkeypatch.setattr(auth, "login_rate_limiter", rate_limit.LoginRateLimiter())

    first_started = Event()
    third_started = Event()
    release_slow = Event()

    def controlled_auth(db, payload):
        if payload.password == "SlowWrongFirst1":
            first_started.set()
            assert release_slow.wait(timeout=5)
            raise HTTPException(status_code=401, detail="Invalid email or password.")
        if payload.password == "SlowWrongThird3":
            third_started.set()
            assert release_slow.wait(timeout=5)
            raise HTTPException(status_code=401, detail="Invalid email or password.")
        if payload.password == "FastValidSecond2":
            return SimpleNamespace(
                user=SimpleNamespace(id="00000000-0000-4000-8000-000000000002", role="BUYER")
            )
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    monkeypatch.setattr(auth.auth_service, "authenticate_user", controlled_auth)

    def send_login(password: str) -> int:
        req = Request({"type": "http", "client": ("192.0.2.77", 4321)})
        payload = LoginRequest(email="shared.account@example.com", password=password)
        try:
            auth.login(req, payload, db=None)
            return 200
        except HTTPException as exc:
            return exc.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        fut_first = pool.submit(send_login, "SlowWrongFirst1")
        try:
            assert first_started.wait(timeout=5)
            # Second concurrent login succeeds while first is still active.
            assert send_login("FastValidSecond2") == 200

            # Third login occupies the second slot (with first still in flight => 2/2).
            fut_third = pool.submit(send_login, "SlowWrongThird3")
            assert third_started.wait(timeout=5)

            # Fourth concurrent login MUST be throttled with 429 because first + third are active.
            fourth_status = send_login("FourthConcurrent4")
        finally:
            release_slow.set()

        assert fut_first.result(timeout=5) == 401
        assert fut_third.result(timeout=5) == 401

    assert fourth_status == 429
    # Both slow requests settled as failures (2/2), so a subsequent attempt is still throttled.
    assert send_login("FifthAfterFailures5") == 429
