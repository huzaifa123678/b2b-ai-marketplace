"""Independent checks for HTTP logging, database diagnostics, and login admission."""

from concurrent.futures import ThreadPoolExecutor
from io import StringIO
import logging
import sys
from threading import Event
from types import SimpleNamespace

from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
import pytest
from sqlalchemy.exc import DataError

from app.api.v1 import auth
from app.core import rate_limit
from app.core.logging_config import SafeStreamHandler, SensitiveDataFilter
from app.main import app
from app.schemas.auth import LoginRequest


def test_http_validation_and_logs_keep_synthetic_inputs_private(caplog):
    password = 'SyntheticAuditPassword"\\&<secret>'
    token = "SyntheticAuditOpaqueToken"
    query = "SyntheticAuditQuerySecret"
    junk_field = "SyntheticAuditUnknownField"

    with TestClient(app) as client, caplog.at_level(logging.INFO):
        response = client.post(
            "/api/v1/auth/login",
            params={"access_token": query},
            headers={"Authorization": f"Bearer {token}"},
            json={"email": "invalid-email", "password": password, junk_field: True},
        )
        normal = client.get("/")

    assert response.status_code == 422
    assert normal.status_code == 200
    assert "request_validation_failed" in caplog.text
    assert "http_request" in caplog.text
    for marker in ("SyntheticAuditPassword", token, query, junk_field):
        assert marker not in response.text and marker not in caplog.text


def test_database_exception_does_not_log_password_hash_parameters():
    synthetic_hash = "$argon2id$SyntheticAuditVerifier"
    output = StringIO()
    handler = SafeStreamHandler(output)
    handler.addFilter(SensitiveDataFilter())
    try:
        raise DataError(
            "INSERT INTO users (password_hash) VALUES (%(password_hash)s)",
            {"password_hash": synthetic_hash},
            ValueError("Synthetic database write failure"),
        )
    except DataError:
        record = logging.LogRecord(
            "uvicorn.error", logging.ERROR, __file__, 1, "Request failed", (), sys.exc_info()
        )
        handler.handle(record)

    assert "Request failed" in output.getvalue()
    assert synthetic_hash not in output.getvalue(), "The database diagnostic retained a password hash"


def test_login_admission_counts_a_verification_already_in_progress(monkeypatch):
    settings = SimpleNamespace(
        LOGIN_RATE_LIMIT_MAX_ATTEMPTS=1,
        LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS=1,
        LOGIN_RATE_LIMIT_WINDOW_SECONDS=60,
    )
    monkeypatch.setattr(rate_limit, "get_settings", lambda: settings)
    monkeypatch.setattr(auth, "login_rate_limiter", rate_limit.LoginRateLimiter())
    verification_started = Event()
    finish_verification = Event()

    def verify_credentials(db, payload):
        if not verification_started.is_set():
            verification_started.set()
            assert finish_verification.wait(timeout=5)
        raise HTTPException(status_code=401, detail="Invalid email or password")

    monkeypatch.setattr(auth.auth_service, "authenticate_user", verify_credentials)

    def attempt():
        request = Request({"type": "http", "client": ("192.0.2.5", 1234)})
        payload = LoginRequest(email="audit@example.com", password="SyntheticAuditWrongPassword1")
        with pytest.raises(HTTPException) as response:
            auth.login(request, payload, db=None)
        return response.value.status_code

    with ThreadPoolExecutor(max_workers=1) as executor:
        first = executor.submit(attempt)
        try:
            assert verification_started.wait(timeout=5)
            second_status = attempt()
        finally:
            finish_verification.set()
        assert first.result(timeout=5) == 401

    assert second_status == 429, "Concurrent admission exceeded the configured login budget"
