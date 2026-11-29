"""Tests for the explicit, idempotent local development demo data seeder."""

from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import InventoryRecord, Product, ProductImage, ProductPricingTier, User
from scripts.seed_demo import DemoCredentials, seed_demo_data, validate_seed_target


def _sample_credentials() -> DemoCredentials:
    return DemoCredentials(
        admin_email="demo.admin@nexusb2b.com",
        admin_password="DemoAdminPassword123!",
        buyer_email="demo.buyer@nexusb2b.com",
        buyer_password="DemoBuyerPassword123!",
        supplier1_email="demo.supplier1@nexusb2b.com",
        supplier1_password="DemoSupplierPassword123!",
        supplier2_email="demo.supplier2@nexusb2b.com",
        supplier2_password="DemoSupplier2Password123!",
    )


def test_seed_demo_refuses_production_and_test_databases() -> None:
    with pytest.raises(RuntimeError, match="production"):
        validate_seed_target(
            app_env="production",
            database_url="postgresql+psycopg://u:p@localhost:5432/b2b_ai_marketplace_dev",
        )

    with pytest.raises(RuntimeError, match="test database"):
        validate_seed_target(
            app_env="development",
            database_url="postgresql+psycopg://u:p@localhost:5432/b2b_ai_marketplace_test",
            test_database_url="postgresql+psycopg://u:p@localhost:5432/b2b_ai_marketplace_test",
        )

    with pytest.raises(RuntimeError, match="test database"):
        validate_seed_target(
            app_env="development",
            database_url="postgresql+psycopg://u:p@localhost:5432/custom_test_db",
            test_database_url="postgresql+psycopg://u:p@localhost:5432/other_db",
        )


def test_seed_demo_is_idempotent_and_preserves_existing_edits(db_session: Session) -> None:
    creds = _sample_credentials()

    first = seed_demo_data(
        db_session,
        credentials=creds,
        app_env="development",
        database_url="postgresql+psycopg://u:p@localhost:5432/b2b_ai_marketplace_dev",
        allow_test_db=True,
    )
    assert first.users_created == 4
    assert first.users_skipped == 0
    assert first.products_created == 6
    assert first.products_skipped == 0
    assert first.images_created == 6
    assert first.rfqs_created == 7
    assert first.quotations_created == 6
    assert first.orders_created == 5

    # Simulate user editing a seeded product's price and stock in the browser
    laptop = db_session.scalar(select(Product).where(Product.sku == "IND-LAP-001"))
    assert laptop is not None
    laptop.base_price_pkr = Decimal("199999.00")
    inv = db_session.scalar(select(InventoryRecord).where(InventoryRecord.product_id == laptop.id))
    assert inv is not None
    inv.available_quantity = 42
    db_session.commit()

    # Running the seed script a second time MUST NOT create duplicates or overwrite edits
    second = seed_demo_data(
        db_session,
        credentials=creds,
        app_env="development",
        database_url="postgresql+psycopg://u:p@localhost:5432/b2b_ai_marketplace_dev",
        allow_test_db=True,
    )
    assert second.users_created == 0
    assert second.users_skipped == 4
    assert second.products_created == 0
    assert second.products_skipped == 6
    assert second.images_created == 0
    assert second.rfqs_created == 0
    assert second.quotations_created == 0
    assert second.orders_created == 0

    assert db_session.scalar(select(func.count(User.id))) == 4
    assert db_session.scalar(select(func.count(Product.id))) == 6
    assert db_session.scalar(select(func.count(ProductImage.id))) == 6
    assert db_session.scalar(select(func.count(ProductPricingTier.id))) == 18

    db_session.refresh(laptop)
    db_session.refresh(inv)
    assert laptop.base_price_pkr == Decimal("199999.00")
    assert inv.available_quantity == 42
