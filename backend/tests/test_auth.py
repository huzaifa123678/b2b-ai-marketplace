"""Authentication, password hashing, JWT validation/expiration, and logout tests."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import create_access_token, verify_password
from app.models import BuyerProfile, SupplierProfile, User


def test_health_endpoint(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}


def test_buyer_registration_hashes_password_and_creates_profile(
    client: TestClient,
    db_session: Session,
) -> None:
    payload = {
        "email": "Buyer.One@AcmeRetail.com",
        "password": "BuyerPassword123",
        "full_name": "Ayesha Khan",
        "company_name": "Acme Retail Group",
        "industry": "Consumer Electronics",
        "phone": "+92-300-1112233",
        "city": "Lahore",
        "country": "Pakistan",
    }
    response = client.post("/api/v1/auth/register/buyer", json=payload)
    assert response.status_code == 201
    data = response.json()
    assert data["token_type"] == "bearer"
    assert data["access_token"]
    assert data["user"]["email"] == "buyer.one@acmeretail.com"
    assert data["user"]["role"] == "BUYER"

    user = db_session.scalar(select(User).where(User.email == "buyer.one@acmeretail.com"))
    assert user is not None
    assert user.password_hash != payload["password"]
    assert user.password_hash.startswith("$argon2id$")
    assert verify_password(payload["password"], user.password_hash)
    assert not verify_password("WrongPassword123", user.password_hash)

    profile = db_session.scalar(select(BuyerProfile).where(BuyerProfile.user_id == user.id))
    assert profile is not None
    assert profile.company_name == "Acme Retail Group"


def test_supplier_registration_and_duplicate_constraints(
    client: TestClient,
    db_session: Session,
) -> None:
    payload = {
        "email": "sales@titanmfg.com",
        "password": "SupplierPassword123",
        "full_name": "Bilal Ahmed",
        "company_name": "Titan Manufacturing Ltd",
        "business_type": "Manufacturer",
        "registration_number": "REG-TITAN-2026",
        "city": "Karachi",
        "country": "Pakistan",
    }
    response = client.post("/api/v1/auth/register/supplier", json=payload)
    assert response.status_code == 201
    assert response.json()["user"]["role"] == "SUPPLIER"

    profile = db_session.scalar(
        select(SupplierProfile).where(SupplierProfile.registration_number == "REG-TITAN-2026")
    )
    assert profile is not None
    assert profile.verification_status == "PENDING"

    # Duplicate email must return 409
    dup_email = client.post("/api/v1/auth/register/supplier", json=payload)
    assert dup_email.status_code == 409

    # Duplicate registration number with different email must return 409
    dup_reg = client.post(
        "/api/v1/auth/register/supplier",
        json={**payload, "email": "other@titanmfg.com"},
    )
    assert dup_reg.status_code == 409


def test_public_admin_registration_is_blocked(client: TestClient) -> None:
    # No public admin registration route exists
    res_route = client.post(
        "/api/v1/auth/register/admin",
        json={"email": "hacker@example.com", "password": "Password123", "full_name": "Hacker"},
    )
    assert res_route.status_code == 404

    # Attempting to inject role="ADMIN" into buyer registration is rejected (extra="forbid")
    res_buyer = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": "attacker@example.com",
            "password": "Password123",
            "full_name": "Attacker",
            "company_name": "Fake Corp",
            "role": "ADMIN",
        },
    )
    assert res_buyer.status_code == 422

    # Attempting to inject role="ADMIN" into supplier registration is rejected
    res_supplier = client.post(
        "/api/v1/auth/register/supplier",
        json={
            "email": "attacker2@example.com",
            "password": "Password123",
            "full_name": "Attacker Two",
            "company_name": "Fake Supply",
            "role": "ADMIN",
        },
    )
    assert res_supplier.status_code == 422


def test_weak_password_validation(client: TestClient) -> None:
    res = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": "weak@example.com",
            "password": "short",
            "full_name": "Weak Pass",
            "company_name": "Test Co",
        },
    )
    assert res.status_code == 422


def test_login_success_and_incorrect_password(client: TestClient) -> None:
    client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": "buyer.login@example.com",
            "password": "ValidPassword123",
            "full_name": "Login Buyer",
            "company_name": "Login Retail",
        },
    )

    ok_res = client.post(
        "/api/v1/auth/login",
        json={"email": "buyer.login@example.com", "password": "ValidPassword123"},
    )
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert body["access_token"]
    assert body["user"]["last_login_at"] is not None

    bad_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "buyer.login@example.com", "password": "WrongPassword123"},
    )
    assert bad_pw.status_code == 401
    assert "Invalid email or password" in bad_pw.json()["detail"]

    unknown_user = client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@example.com", "password": "ValidPassword123"},
    )
    assert unknown_user.status_code == 401


def test_unauthorized_access_invalid_and_expired_jwt(
    client: TestClient,
    db_session: Session,
) -> None:
    # No Authorization header
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/buyer/dashboard").status_code == 401
    assert client.get("/api/v1/supplier/dashboard").status_code == 401
    assert client.get("/api/v1/admin/dashboard").status_code == 401

    # Malformed token
    bad_res = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer not.a.valid.jwt"})
    assert bad_res.status_code == 401

    # Expired token
    reg = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": "expired.user@example.com",
            "password": "ValidPassword123",
            "full_name": "Expired User",
            "company_name": "Time Corp",
        },
    )
    user_id = reg.json()["user"]["id"]
    expired_token, _, _ = create_access_token(
        subject=user_id,
        role="BUYER",
        expires_delta=timedelta(seconds=-5),
    )
    exp_res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired_token}"})
    assert exp_res.status_code == 401
    assert "expired" in exp_res.json()["detail"].lower()


def test_logout_revokes_token_server_side(client: TestClient) -> None:
    reg = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": "logout.user@example.com",
            "password": "ValidPassword123",
            "full_name": "Logout User",
            "company_name": "Session Corp",
        },
    )
    token = reg.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Valid before logout
    me_before = client.get("/api/v1/auth/me", headers=headers)
    assert me_before.status_code == 200

    # Logout revokes jti
    logout_res = client.post("/api/v1/auth/logout", headers=headers)
    assert logout_res.status_code == 200

    # Token is rejected after logout
    me_after = client.get("/api/v1/auth/me", headers=headers)
    assert me_after.status_code == 401
    assert "revoked" in me_after.json()["detail"].lower()

    dash_after = client.get("/api/v1/buyer/dashboard", headers=headers)
    assert dash_after.status_code == 401
