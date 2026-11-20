"""Tests for the development-only admin bootstrap script."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import verify_password
from scripts.bootstrap_admin import bootstrap_admin_account


def test_bootstrap_admin_creates_and_is_idempotent(
    client: TestClient,
    db_session: Session,
) -> None:
    admin_user, created = bootstrap_admin_account(
        db_session,
        email="bootstrap.admin@nexusb2b.com",
        password="BootstrapPassword123",
        full_name="Bootstrap Admin",
        app_env="development",
    )
    assert created is True
    assert admin_user.role_name == "ADMIN"
    assert admin_user.password_hash != "BootstrapPassword123"
    assert verify_password("BootstrapPassword123", admin_user.password_hash)

    # Re-running is idempotent
    same_user, created_again = bootstrap_admin_account(
        db_session,
        email="bootstrap.admin@nexusb2b.com",
        password="BootstrapPassword123",
        full_name="Bootstrap Admin",
        app_env="development",
    )
    assert created_again is False
    assert same_user.id == admin_user.id

    # Bootstrapped admin can log in and query admin directory
    login_res = client.post(
        "/api/v1/auth/login",
        json={"email": "bootstrap.admin@nexusb2b.com", "password": "BootstrapPassword123"},
    )
    assert login_res.status_code == 200
    token = login_res.json()["access_token"]
    dash = client.get("/api/v1/admin/dashboard", headers={"Authorization": f"Bearer {token}"})
    assert dash.status_code == 200


def test_bootstrap_admin_refuses_production_and_weak_passwords(db_session: Session) -> None:
    with pytest.raises(RuntimeError):
        bootstrap_admin_account(
            db_session,
            email="prod.admin@nexusb2b.com",
            password="StrongPassword123",
            full_name="Prod Admin",
            app_env="production",
        )

    with pytest.raises(ValueError):
        bootstrap_admin_account(
            db_session,
            email="weak.admin@nexusb2b.com",
            password="weak",
            full_name="Weak Admin",
            app_env="development",
        )
