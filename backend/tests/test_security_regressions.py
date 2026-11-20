"""Security regression tests for Stage 1 Codex P2 fixes.

Covers:
1. Sanitized validation error responses & log redaction (no password/token echo).
2. Argon2id hashing eliminating bcrypt's 72-byte silent truncation, Unicode
   password handling, and safe legacy bcrypt verification + transparent rehash.
"""

import logging

import bcrypt
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging_config import SensitiveDataFilter, redact_sensitive_text
from app.core.security import (
    hash_password,
    is_argon2id_hash,
    is_bcrypt_hash,
    password_needs_rehash,
    verify_password,
)
from app.models import Role, RoleName, User


# ---------------------------------------------------------------------------
# Fix 1: Sensitive Information in Validation Errors & Logs
# ---------------------------------------------------------------------------


def test_buyer_registration_validation_errors_never_echo_passwords(
    client: TestClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    weak_secret = "unique-weak-secret-9911"
    valid_secret = "UniqueValidSecret_7733"
    extra_secret = "UniqueExtraSecret_8844"

    with caplog.at_level(logging.WARNING):
        # 1) Rejected weak password
        res_weak = client.post(
            "/api/v1/auth/register/buyer",
            json={
                "email": "safe.buyer@example.com",
                "password": weak_secret,
                "full_name": "Safe Buyer",
                "company_name": "Safe Corp",
            },
        )
        assert res_weak.status_code == 422
        assert weak_secret not in res_weak.text
        detail = res_weak.json()["detail"]
        assert isinstance(detail, list) and len(detail) >= 1
        assert all("input" not in item and "ctx" not in item for item in detail)
        assert any("password" in item["loc"] for item in detail)
        assert any("Password must" in item["msg"] for item in detail)

        # 2) Invalid email with unique password
        res_email = client.post(
            "/api/v1/auth/register/buyer",
            json={
                "email": "not-an-email",
                "password": valid_secret,
                "full_name": "Safe Buyer",
                "company_name": "Safe Corp",
            },
        )
        assert res_email.status_code == 422
        assert valid_secret not in res_email.text
        assert all("input" not in item for item in res_email.json()["detail"])

        # 3) Forbidden extra field alongside unique password
        res_extra = client.post(
            "/api/v1/auth/register/buyer",
            json={
                "email": "extra.buyer@example.com",
                "password": extra_secret,
                "full_name": "Safe Buyer",
                "company_name": "Safe Corp",
                "role": "ADMIN",
            },
        )
        assert res_extra.status_code == 422
        assert extra_secret not in res_extra.text

    # Confirm none of the submitted passwords appeared in captured logs
    assert weak_secret not in caplog.text
    assert valid_secret not in caplog.text
    assert extra_secret not in caplog.text


def test_supplier_and_login_validation_errors_never_echo_credentials(
    client: TestClient,
) -> None:
    supplier_weak = "supplier-only-lower-5522"
    login_secret = "LoginUniqueSecret_4411"
    nested_secret = "NestedObjSecret_3300"
    malformed_secret = "BrokenJsonSecret_2299"

    # Supplier weak password
    res_sup = client.post(
        "/api/v1/auth/register/supplier",
        json={
            "email": "safe.supplier@example.com",
            "password": supplier_weak,
            "full_name": "Safe Supplier",
            "company_name": "Safe Supply Co",
        },
    )
    assert res_sup.status_code == 422
    assert supplier_weak not in res_sup.text
    assert any("password" in item["loc"] for item in res_sup.json()["detail"])

    # Login with invalid email and unique password
    res_login_email = client.post(
        "/api/v1/auth/login",
        json={"email": "bad-email", "password": login_secret},
    )
    assert res_login_email.status_code == 422
    assert login_secret not in res_login_email.text

    # Login with wrong type for password containing unique secret
    res_login_type = client.post(
        "/api/v1/auth/login",
        json={"email": "user@example.com", "password": {"nested": nested_secret}},
    )
    assert res_login_type.status_code == 422
    assert nested_secret not in res_login_type.text

    # Malformed JSON body containing unique secret
    res_bad_json = client.post(
        "/api/v1/auth/login",
        content=f'{{"email": "user@example.com", "password": "{malformed_secret}"',
        headers={"Content-Type": "application/json"},
    )
    assert res_bad_json.status_code == 422
    assert malformed_secret not in res_bad_json.text
    assert res_bad_json.json()["detail"][0]["msg"] == "Request body must be valid JSON."


def test_sensitive_log_filter_redacts_passwords_and_tokens() -> None:
    raw_msg = (
        'Auth failed password="TopSecretPassword123!" '
        "Authorization=Bearer eyJhbGciOiJIUzI1NiJ9.payload123.signature456"
    )
    scrubbed = redact_sensitive_text(raw_msg)
    assert "TopSecretPassword123!" not in scrubbed
    assert "eyJhbGciOiJIUzI1NiJ9" not in scrubbed
    assert "[REDACTED]" in scrubbed

    log_filter = SensitiveDataFilter()
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="token=%s password=%s",
        args=("Bearer secret.jwt.token", "PlainSecret999"),
        exc_info=None,
    )
    assert log_filter.filter(record) is True
    assert "PlainSecret999" not in record.getMessage()
    assert "secret.jwt.token" not in record.getMessage()


# ---------------------------------------------------------------------------
# Fix 2: Argon2id Long-Password, Boundary, Unicode, and Legacy bcrypt Tests
# ---------------------------------------------------------------------------


def test_argon2id_distinguishes_passwords_across_72_and_128_byte_boundaries() -> None:
    # 71 bytes vs 72 bytes vs 73 bytes sharing identical prefix
    prefix_71 = "Aa1" + "x" * 68  # 71 bytes
    pw_71 = prefix_71
    pw_72 = prefix_71 + "Z"  # 72 bytes
    pw_73_a = pw_72 + "A"  # 73 bytes
    pw_73_b = pw_72 + "B"  # 73 bytes, identical first 72 bytes

    hash_73_a = hash_password(pw_73_a)
    assert is_argon2id_hash(hash_73_a)
    assert verify_password(pw_73_a, hash_73_a) is True
    assert verify_password(pw_73_b, hash_73_a) is False
    assert verify_password(pw_72, hash_73_a) is False
    assert verify_password(pw_71, hash_73_a) is False

    # 128-character boundary (max allowed by schema)
    pw_128_a = "Aa1" + "m" * 124 + "1"
    pw_128_b = "Aa1" + "m" * 124 + "2"
    assert len(pw_128_a) == 128
    hash_128_a = hash_password(pw_128_a)
    assert verify_password(pw_128_a, hash_128_a) is True
    assert verify_password(pw_128_b, hash_128_a) is False


def test_argon2id_handles_multibyte_unicode_passwords_beyond_72_bytes(
    client: TestClient,
) -> None:
    # 30 Unicode chars with 4-byte emoji -> > 100 UTF-8 bytes
    base_unicode = "Aa1" + "🔐" * 24  # 3 + 96 = 99 UTF-8 bytes
    pw_unicode_a = base_unicode + "α"
    pw_unicode_b = base_unicode + "β"
    assert len(pw_unicode_a) < 72
    assert len(pw_unicode_a.encode("utf-8")) > 72

    reg = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": "unicode.buyer@example.com",
            "password": pw_unicode_a,
            "full_name": "Unicode Buyer",
            "company_name": "Global Trade Co",
        },
    )
    assert reg.status_code == 201

    ok_login = client.post(
        "/api/v1/auth/login",
        json={"email": "unicode.buyer@example.com", "password": pw_unicode_a},
    )
    assert ok_login.status_code == 200

    wrong_login = client.post(
        "/api/v1/auth/login",
        json={"email": "unicode.buyer@example.com", "password": pw_unicode_b},
    )
    assert wrong_login.status_code == 401


def test_api_73_and_128_char_passwords_no_truncation_and_129_rejected_safely(
    client: TestClient,
) -> None:
    pw_73_a = "Aa1" + "k" * 69 + "X"
    pw_73_b = "Aa1" + "k" * 69 + "Y"

    reg = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": "long73@example.com",
            "password": pw_73_a,
            "full_name": "Long Pass User",
            "company_name": "Long Pass Corp",
        },
    )
    assert reg.status_code == 201

    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": "long73@example.com", "password": pw_73_a},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": "long73@example.com", "password": pw_73_b},
        ).status_code
        == 401
    )

    # 129 characters exceeds max_length=128 and must not echo submitted value
    pw_129 = "Aa1" + "q" * 126
    res_129 = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": "toolong@example.com",
            "password": pw_129,
            "full_name": "Too Long",
            "company_name": "Too Long Corp",
        },
    )
    assert res_129.status_code == 422
    assert pw_129 not in res_129.text


def test_legacy_bcrypt_hash_verifies_rejects_truncation_and_rehashes_to_argon2id(
    client: TestClient,
    db_session: Session,
) -> None:
    # Seed a legacy user with an exact 72-byte bcrypt hash
    legacy_pw_72 = "Legacy72A" + "z" * 63
    assert len(legacy_pw_72.encode("utf-8")) == 72
    legacy_hash = bcrypt.hashpw(legacy_pw_72.encode("utf-8"), bcrypt.gensalt(rounds=10)).decode(
        "utf-8"
    )
    assert is_bcrypt_hash(legacy_hash)
    assert password_needs_rehash(legacy_hash) is True

    # Must NEVER silently truncate a 73-byte candidate against the 72-byte legacy bcrypt hash
    assert verify_password(legacy_pw_72, legacy_hash) is True
    assert verify_password(legacy_pw_72 + "EXTRA", legacy_hash) is False

    buyer_role = db_session.scalar(select(Role).where(Role.name == RoleName.BUYER.value))
    assert buyer_role is not None

    legacy_user = User(
        email="legacy.bcrypt@example.com",
        password_hash=legacy_hash,
        full_name="Legacy Account",
        role_id=buyer_role.id,
        is_active=True,
    )
    db_session.add(legacy_user)
    db_session.commit()

    # Extended >72-byte candidate sharing the first 72 bytes is rejected
    bad_ext = client.post(
        "/api/v1/auth/login",
        json={"email": "legacy.bcrypt@example.com", "password": legacy_pw_72 + "!"},
    )
    assert bad_ext.status_code == 401

    # Authentic legacy password succeeds and transparently upgrades stored hash to Argon2id
    ok_login = client.post(
        "/api/v1/auth/login",
        json={"email": "legacy.bcrypt@example.com", "password": legacy_pw_72},
    )
    assert ok_login.status_code == 200

    db_session.refresh(legacy_user)
    assert is_argon2id_hash(legacy_user.password_hash)
    assert password_needs_rehash(legacy_user.password_hash) is False

    # Subsequent login continues to work seamlessly against the new Argon2id hash
    second_login = client.post(
        "/api/v1/auth/login",
        json={"email": "legacy.bcrypt@example.com", "password": legacy_pw_72},
    )
    assert second_login.status_code == 200
