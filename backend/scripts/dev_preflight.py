"""Preflight verification for local development startup (packages, env, PostgreSQL, Alembic)."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

from dotenv import load_dotenv
import sqlalchemy as sa

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
ENV_FILE = REPO_ROOT / ".env"


def main() -> int:
    load_dotenv(ENV_FILE, override=False)

    required_modules = ["fastapi", "uvicorn", "sqlalchemy", "alembic", "psycopg", "argon2", "PIL"]
    missing = [mod for mod in required_modules if importlib.util.find_spec(mod) is None]
    if missing:
        print(f"MISSING_PACKAGES:{','.join(missing)}")
        return 2

    db_url = os.environ.get("DATABASE_URL", "").strip()
    test_db_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    jwt_key = os.environ.get("JWT_SECRET_KEY", "").strip()
    vite_api = os.environ.get("VITE_API_BASE_URL", "").strip()

    if not db_url or "CHANGE_ME" in db_url:
        print("BAD_ENV:DATABASE_URL is missing or still uses a CHANGE_ME placeholder.")
        return 3
    if not jwt_key or len(jwt_key) < 32 or "CHANGE_ME" in jwt_key:
        print("BAD_ENV:JWT_SECRET_KEY must be at least 32 characters and not a placeholder.")
        return 3
    if not vite_api:
        print("BAD_ENV:VITE_API_BASE_URL is missing (expected http://localhost:8000/api/v1).")
        return 3

    db_name = urlsplit(db_url).path.lstrip("/")
    if (test_db_url and db_url == test_db_url) or "test" in db_name.lower():
        print(
            f"TEST_DB_COLLISION:DATABASE_URL points to test database '{db_name}'. "
            "Use the dedicated dev database instead."
        )
        return 4

    try:
        engine = sa.create_engine(db_url, pool_pre_ping=True, hide_parameters=True)
        with engine.connect() as conn:
            conn.execute(sa.text("SELECT 1"))
            has_alembic = conn.execute(
                sa.text("SELECT to_regclass('public.alembic_version')")
            ).scalar()
            current_rev = None
            users_count = 0
            products_count = 0
            if has_alembic:
                current_rev = conn.execute(
                    sa.text("SELECT version_num FROM alembic_version LIMIT 1")
                ).scalar()
                try:
                    users_count = conn.execute(sa.text("SELECT count(*) FROM users")).scalar() or 0
                    products_count = (
                        conn.execute(sa.text("SELECT count(*) FROM products")).scalar() or 0
                    )
                except Exception:
                    pass
        engine.dispose()
    except Exception as exc:
        print(f"DB_CONNECT_ERROR:{type(exc).__name__}")
        return 5

    print(f"OK:{db_name}:{current_rev or 'none'}:{users_count}:{products_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
