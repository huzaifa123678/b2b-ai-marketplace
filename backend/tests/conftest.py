"""Pytest fixtures wired exclusively to the dedicated PostgreSQL test database."""

from collections.abc import Generator
import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, delete
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.rate_limit import reset_all_rate_limiters, set_rate_limit_session_factory
from app.db.session import get_db, set_worker_session_factory
from app.main import app
from app.models import (
    BuyerProfile,
    Category,
    InventoryRecord,
    Order,
    OrderStatusEvent,
    Product,
    ProductImage,
    ProductPricingTier,
    Quotation,
    RateLimitEvent,
    RevokedToken,
    RFQ,
    RFQInvitedSupplier,
    SupplierProfile,
    User,
)

settings = get_settings()
TEST_DB_URL = settings.TEST_DATABASE_URL
ALEMBIC_HEAD = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "alembic")).get_current_head()
if not TEST_DB_URL:
    raise RuntimeError("TEST_DATABASE_URL must be configured in .env before running pytest.")
if TEST_DB_URL == settings.DATABASE_URL:
    raise RuntimeError("TEST_DATABASE_URL must point to a separate test database, not DATABASE_URL.")

test_engine = create_engine(TEST_DB_URL, pool_pre_ping=True, hide_parameters=True, future=True)
TestingSessionLocal = sessionmaker(
    bind=test_engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
    class_=Session,
)

# Seeded category slugs preserved across test cleanups
SEEDED_CATEGORY_SLUGS = {
    "electronics-it",
    "construction-materials",
    "office-industrial-supplies",
    "textiles-apparel",
    "business-laptops",
    "networking-equipment",
    "servers-storage",
    "cement-concrete",
    "steel-rebar",
    "office-furniture",
    "packaging-logistics",
    "wholesale-fabrics",
    "corporate-uniforms",
}


@pytest.fixture(scope="session", autouse=True)
def isolated_upload_dir(tmp_path_factory: pytest.TempPathFactory) -> Generator[Path, None, None]:
    """Direct all test image uploads into an isolated pytest temporary directory."""
    upload_dir = tmp_path_factory.mktemp("stage2_uploads")
    original = os.environ.get("UPLOAD_DIR")
    os.environ["UPLOAD_DIR"] = str(upload_dir)
    get_settings.cache_clear()
    try:
        yield upload_dir
    finally:
        if original is None:
            os.environ.pop("UPLOAD_DIR", None)
        else:
            os.environ["UPLOAD_DIR"] = original
        get_settings.cache_clear()


@pytest.fixture(scope="session", autouse=True)
def apply_test_migrations() -> Generator[None, None, None]:
    """Run Alembic migrations on the dedicated test database once per test session."""
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))

    original_db_url = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = TEST_DB_URL
    try:
        command.upgrade(alembic_cfg, "head")
    finally:
        if original_db_url is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = original_db_url

    # Wire PostgreSQL shared rate-limit store & worker DB sessions strictly to isolated TEST_DATABASE_URL
    set_rate_limit_session_factory(TestingSessionLocal)
    set_worker_session_factory(TestingSessionLocal)
    reset_all_rate_limiters()

    yield
    test_engine.dispose()


@pytest.fixture(autouse=True)
def _reset_shared_rate_limits() -> Generator[None, None, None]:
    """Ensure every test starts and ends with clean PostgreSQL rate-limit buckets."""
    set_rate_limit_session_factory(TestingSessionLocal)
    set_worker_session_factory(TestingSessionLocal)
    reset_all_rate_limiters()
    yield
    set_rate_limit_session_factory(TestingSessionLocal)
    set_worker_session_factory(TestingSessionLocal)
    reset_all_rate_limiters()


def _ensure_head_schema(db: Session) -> None:
    from sqlalchemy import text

    try:
        current_rev = db.scalar(text("SELECT version_num FROM alembic_version"))
    except Exception:
        db.rollback()
        current_rev = None
    if current_rev != ALEMBIC_HEAD:
        db.rollback()
        backend_dir = Path(__file__).resolve().parents[1]
        alembic_cfg = Config(str(backend_dir / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
        original_db_url = os.environ.get("DATABASE_URL")
        os.environ["DATABASE_URL"] = TEST_DB_URL
        try:
            command.upgrade(alembic_cfg, "head")
        finally:
            if original_db_url is None:
                os.environ.pop("DATABASE_URL", None)
            else:
                os.environ["DATABASE_URL"] = original_db_url


def _cleanup_test_tables(db: Session) -> None:
    _ensure_head_schema(db)
    db.execute(delete(OrderStatusEvent))
    db.execute(delete(Order))
    db.execute(delete(Quotation))
    db.execute(delete(RFQInvitedSupplier))
    db.execute(delete(RFQ))
    db.execute(delete(ProductImage))
    db.execute(delete(ProductPricingTier))
    db.execute(delete(InventoryRecord))
    db.execute(delete(Product))
    # Delete non-seeded categories (subcategories first, then parents)
    db.execute(
        delete(Category).where(
            Category.parent_id.is_not(None),
            Category.slug.not_in(SEEDED_CATEGORY_SLUGS),
        )
    )
    db.execute(
        delete(Category).where(
            Category.parent_id.is_(None),
            Category.slug.not_in(SEEDED_CATEGORY_SLUGS),
        )
    )
    db.execute(delete(RateLimitEvent))
    db.execute(delete(RevokedToken))
    db.execute(delete(BuyerProfile))
    db.execute(delete(SupplierProfile))
    db.execute(delete(User))
    db.commit()


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    """Provide a clean database session per test while keeping seeded roles and categories intact."""
    reset_all_rate_limiters()
    db = TestingSessionLocal()
    try:
        _cleanup_test_tables(db)
        yield db
    finally:
        reset_all_rate_limiters()
        db.rollback()
        _cleanup_test_tables(db)
        db.close()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient, None, None]:
    def _override_get_db() -> Generator[Session, None, None]:
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()
