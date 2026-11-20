"""Development-only CLI to securely bootstrap an initial ADMIN account.

Usage (PowerShell):
    $env:BOOTSTRAP_ADMIN_EMAIL="admin@nexusb2b.com"
    $env:BOOTSTRAP_ADMIN_PASSWORD="StrongPassword123!"
    $env:BOOTSTRAP_ADMIN_FULL_NAME="Platform Administrator"
    python scripts/bootstrap_admin.py

Never hardcode admin credentials or commit them to version control.
"""

from __future__ import annotations

import getpass
import os
import sys
from pathlib import Path

from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

# Allow direct execution from backend/ or repository root
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models import Role, RoleName, User  # noqa: E402
from app.schemas.auth import validate_password_strength  # noqa: E402

ALLOWED_BOOTSTRAP_ENVS = {"development", "local", "test"}


def bootstrap_admin_account(
    db: Session,
    *,
    email: str,
    password: str,
    full_name: str,
    app_env: str,
) -> tuple[User, bool]:
    """Create an initial ADMIN account if not already present.

    Returns (user, created_flag).
    Raises RuntimeError if invoked outside allowed development/test environments,
    or ValueError if inputs are invalid.
    """
    if app_env.lower() not in ALLOWED_BOOTSTRAP_ENVS:
        raise RuntimeError(
            f"Admin bootstrap is restricted to {sorted(ALLOWED_BOOTSTRAP_ENVS)} environments; "
            f"refusing to run in APP_ENV='{app_env}'."
        )

    normalized_email = TypeAdapter(EmailStr).validate_python(email.strip().lower())
    validate_password_strength(password)
    cleaned_name = full_name.strip()
    if len(cleaned_name) < 2:
        raise ValueError("Admin full name must be at least 2 characters.")

    admin_role = db.scalar(select(Role).where(Role.name == RoleName.ADMIN.value))
    if admin_role is None:
        raise RuntimeError("ADMIN role is not seeded. Run 'alembic upgrade head' first.")

    existing = db.scalar(select(User).where(User.email == str(normalized_email)))
    if existing is not None:
        if existing.role_name != RoleName.ADMIN.value:
            raise ValueError(
                f"An account with email '{normalized_email}' already exists with non-ADMIN role '{existing.role_name}'."
            )
        return existing, False

    admin_user = User(
        email=str(normalized_email),
        password_hash=hash_password(password),
        full_name=cleaned_name,
        role_id=admin_role.id,
        is_active=True,
    )
    db.add(admin_user)
    db.commit()
    db.refresh(admin_user)
    return admin_user, True


def main() -> int:
    settings = get_settings()
    if settings.APP_ENV.lower() not in ALLOWED_BOOTSTRAP_ENVS:
        print(
            f"ERROR: bootstrap_admin.py is development-only (APP_ENV={settings.APP_ENV}).",
            file=sys.stderr,
        )
        return 1

    email = os.environ.get("BOOTSTRAP_ADMIN_EMAIL")
    password = os.environ.get("BOOTSTRAP_ADMIN_PASSWORD")
    full_name = os.environ.get("BOOTSTRAP_ADMIN_FULL_NAME")

    if not email:
        email = input("Admin email: ").strip()
    if not full_name:
        full_name = input("Admin full name [Platform Administrator]: ").strip() or "Platform Administrator"
    if not password:
        password = getpass.getpass("Admin password (min 8 chars, upper/lower/digit): ")

    db = SessionLocal()
    try:
        user, created = bootstrap_admin_account(
            db,
            email=email,
            password=password,
            full_name=full_name,
            app_env=settings.APP_ENV,
        )
    except (ValidationError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()

    if created:
        print(f"SUCCESS: Created ADMIN account for {user.email} (id={user.id}).")
    else:
        print(f"INFO: ADMIN account already exists for {user.email} (id={user.id}); no changes made.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
