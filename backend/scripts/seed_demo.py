"""Explicit, idempotent local development demo data seeder.

Safety guarantees:
- Runs ONLY in development/local environments (never in production).
- Refuses to target TEST_DATABASE_URL or any database whose name contains 'test'.
- Reads demo account emails and passwords strictly from environment variables or
  local gitignored `.env` / `.env.demo.local` files (never hardcodes passwords).
- Safe to run repeatedly: skips existing accounts, products, inventory, pricing
  tiers, and images without overwriting user modifications or creating duplicates.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
import os
from pathlib import Path
import sys
from typing import Any
from urllib.parse import urlsplit

from dotenv import load_dotenv
from PIL import Image, ImageDraw
from pydantic import EmailStr, TypeAdapter
from sqlalchemy import select
from sqlalchemy.orm import Session

# Allow direct execution from repository root or backend/
BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.core.uploads import write_validated_image_bytes  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models import (  # noqa: E402
    BuyerProfile,
    Category,
    InventoryRecord,
    Order,
    OrderStatus,
    OrderStatusEvent,
    Product,
    ProductImage,
    ProductPricingTier,
    Quotation,
    QuotationStatus,
    ReservationStatus,
    RFQ,
    RFQInvitedSupplier,
    RFQStatus,
    Role,
    RoleName,
    SupplierProfile,
    User,
)
from app.schemas.auth import validate_password_strength  # noqa: E402

ALLOWED_SEED_ENVS = {"development", "local"}


@dataclass(frozen=True)
class DemoCredentials:
    admin_email: str
    admin_password: str
    buyer_email: str
    buyer_password: str
    supplier1_email: str
    supplier1_password: str
    supplier2_email: str
    supplier2_password: str


@dataclass
class SeedSummary:
    users_created: int = 0
    users_skipped: int = 0
    products_created: int = 0
    products_skipped: int = 0
    images_created: int = 0
    rfqs_created: int = 0
    quotations_created: int = 0
    orders_created: int = 0


def _load_local_env_files() -> None:
    """Load root .env and optional gitignored .env.demo.local without overriding OS env vars."""
    load_dotenv(REPO_ROOT / ".env", override=False)
    demo_env = REPO_ROOT / ".env.demo.local"
    if demo_env.is_file():
        load_dotenv(demo_env, override=False)


def _require_env(var_name: str) -> str:
    value = os.environ.get(var_name, "").strip()
    if not value or value.startswith("CHANGE_ME"):
        raise ValueError(
            f"Missing or placeholder environment variable '{var_name}'. "
            "Configure local demo credentials in gitignored '.env.demo.local' "
            "(see '.env.example' for variable names)."
        )
    return value


def load_demo_credentials_from_env() -> DemoCredentials:
    email_adapter = TypeAdapter(EmailStr)

    def _email(var_name: str) -> str:
        return str(email_adapter.validate_python(_require_env(var_name).lower()))

    def _password(var_name: str) -> str:
        return validate_password_strength(_require_env(var_name))

    return DemoCredentials(
        admin_email=_email("DEMO_ADMIN_EMAIL"),
        admin_password=_password("DEMO_ADMIN_PASSWORD"),
        buyer_email=_email("DEMO_BUYER_EMAIL"),
        buyer_password=_password("DEMO_BUYER_PASSWORD"),
        supplier1_email=_email("DEMO_SUPPLIER_EMAIL"),
        supplier1_password=_password("DEMO_SUPPLIER_PASSWORD"),
        supplier2_email=_email("DEMO_SUPPLIER2_EMAIL"),
        supplier2_password=_password("DEMO_SUPPLIER2_PASSWORD"),
    )


def validate_seed_target(
    *,
    app_env: str,
    database_url: str,
    test_database_url: str | None = None,
    allow_test_db: bool = False,
) -> None:
    """Guard against seeding production or the automated test database."""
    if app_env.lower() not in ALLOWED_SEED_ENVS:
        raise RuntimeError(
            f"Demo seeding is restricted to {sorted(ALLOWED_SEED_ENVS)} environments; "
            f"refusing to run in APP_ENV='{app_env}'."
        )
    if not allow_test_db:
        db_name = urlsplit(database_url).path.lstrip("/").lower()
        if (test_database_url and database_url == test_database_url) or "test" in db_name:
            raise RuntimeError(
                f"Refusing to seed test database '{db_name or '<unknown>'}'. "
                "Demo data must only be seeded into the dedicated development/demo database."
            )


def _generate_demo_product_png(
    *,
    accent_rgb: tuple[int, int, int],
    bg_rgb: tuple[int, int, int],
    badge_text: str,
) -> bytes:
    """Generate a clean, crisp placeholder PNG for a demo catalog product."""
    img = Image.new("RGB", (640, 420), color=bg_rgb)
    draw = ImageDraw.Draw(img)
    # Accent header bar and framed card
    draw.rectangle([0, 0, 640, 72], fill=accent_rgb)
    draw.rectangle([36, 108, 604, 384], outline=accent_rgb, width=4)
    draw.rectangle([56, 132, 236, 176], fill=accent_rgb)
    draw.text((70, 148), badge_text[:18], fill=(255, 255, 255))
    draw.text((56, 212), "NexusB2B Verified Wholesale Listing", fill=(30, 41, 59))
    draw.text((56, 248), "PKR Bulk Tiered Pricing  |  Direct Supplier Stock", fill=(71, 85, 105))

    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _get_role(db: Session, role_name: RoleName) -> Role:
    role = db.scalar(select(Role).where(Role.name == role_name.value))
    if role is None:
        raise RuntimeError(
            f"Role '{role_name.value}' is missing. Run 'alembic upgrade head' before seeding."
        )
    return role


def _get_category(db: Session, slug: str) -> Category:
    category = db.scalar(select(Category).where(Category.slug == slug))
    if category is None:
        raise RuntimeError(
            f"Seeded category '{slug}' is missing. Run 'alembic upgrade head' before seeding."
        )
    return category


def _ensure_user(
    db: Session,
    *,
    email: str,
    password: str,
    full_name: str,
    role: Role,
    summary: SeedSummary,
) -> tuple[User, bool]:
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        summary.users_skipped += 1
        return existing, False

    user = User(
        email=email,
        password_hash=hash_password(password),
        full_name=full_name,
        role_id=role.id,
        is_active=True,
    )
    user.role = role
    db.add(user)
    db.flush()
    summary.users_created += 1
    return user, True


def seed_demo_data(
    db: Session,
    *,
    credentials: DemoCredentials,
    app_env: str,
    database_url: str,
    test_database_url: str | None = None,
    allow_test_db: bool = False,
) -> SeedSummary:
    """Idempotently populate demo accounts, profiles, wholesale products, stock, tiers, and images."""
    validate_seed_target(
        app_env=app_env,
        database_url=database_url,
        test_database_url=test_database_url,
        allow_test_db=allow_test_db,
    )

    summary = SeedSummary()
    admin_role = _get_role(db, RoleName.ADMIN)
    buyer_role = _get_role(db, RoleName.BUYER)
    supplier_role = _get_role(db, RoleName.SUPPLIER)

    # 1. Admin account
    _ensure_user(
        db,
        email=credentials.admin_email,
        password=credentials.admin_password,
        full_name="NexusB2B Platform Admin",
        role=admin_role,
        summary=summary,
    )

    # 2. Buyer account + profile
    buyer_user, _ = _ensure_user(
        db,
        email=credentials.buyer_email,
        password=credentials.buyer_password,
        full_name="Ayesha Tariq",
        role=buyer_role,
        summary=summary,
    )
    buyer_profile = db.scalar(select(BuyerProfile).where(BuyerProfile.user_id == buyer_user.id))
    if buyer_profile is None:
        buyer_profile = BuyerProfile(
            user_id=buyer_user.id,
            company_name="PakBuild Procurement Pvt Ltd",
            industry="Construction & Enterprise IT",
            phone="+92-300-5550101",
            city="Lahore",
            country="Pakistan",
            address="Plot 22-C, Gulberg III Industrial Zone, Lahore",
        )
        db.add(buyer_profile)
        db.flush()

    # 3. Supplier 1 + profile
    sup1_user, _ = _ensure_user(
        db,
        email=credentials.supplier1_email,
        password=credentials.supplier1_password,
        full_name="Bilal Mehmood",
        role=supplier_role,
        summary=summary,
    )
    sup1_profile = db.scalar(select(SupplierProfile).where(SupplierProfile.user_id == sup1_user.id))
    if sup1_profile is None:
        sup1_profile = SupplierProfile(
            user_id=sup1_user.id,
            company_name="Indus Industrial & IT Supply",
            business_type="Distributor & Importer",
            registration_number="PK-KHI-IND-202601",
            phone="+92-321-5550192",
            contact_email=credentials.supplier1_email,
            city="Karachi",
            country="Pakistan",
            description=(
                "Direct B2B distributor of enterprise laptops, managed networking hardware, "
                "Portland cement, and Grade-60 steel rebar across Pakistan."
            ),
            verification_status="VERIFIED",
        )
        db.add(sup1_profile)
        db.flush()

    # 4. Supplier 2 + profile
    sup2_user, _ = _ensure_user(
        db,
        email=credentials.supplier2_email,
        password=credentials.supplier2_password,
        full_name="Sanaullah Khan",
        role=supplier_role,
        summary=summary,
    )
    sup2_profile = db.scalar(select(SupplierProfile).where(SupplierProfile.user_id == sup2_user.id))
    if sup2_profile is None:
        sup2_profile = SupplierProfile(
            user_id=sup2_user.id,
            company_name="Faisalabad Loom & Packaging Works",
            business_type="Manufacturer",
            registration_number="PK-FSD-FLW-202602",
            phone="+92-333-5550248",
            contact_email=credentials.supplier2_email,
            city="Faisalabad",
            country="Pakistan",
            description=(
                "ISO-certified textile mill and corrugated export carton manufacturer serving "
                "apparel exporters and industrial warehouses."
            ),
            verification_status="VERIFIED",
        )
        db.add(sup2_profile)
        db.flush()

    # 5. Demo B2B catalog products with PKR bulk tiers, inventory, and generated PNG artwork
    catalog_specs: list[dict[str, Any]] = [
        {
            "supplier": sup1_profile,
            "sku": "IND-LAP-001",
            "category_slug": "electronics-it",
            "subcategory_slug": "business-laptops",
            "name": "Enterprise ProBook 15 i7 Bulk Pack",
            "description": (
                "15.6-inch Full HD enterprise notebook with Intel Core i7, 16GB DDR5 RAM, "
                "512GB NVMe SSD, TPM 2.0 security, and 3-year commercial warranty for corporate rollouts."
            ),
            "unit_of_measure": "unit",
            "base_price_pkr": Decimal("185000.00"),
            "min_order_quantity": 1,
            "available_quantity": 65,
            "low_stock_threshold": 10,
            "tiers": [
                (1, 9, Decimal("185000.00")),
                (10, 24, Decimal("172500.00")),
                (25, None, Decimal("160000.00")),
            ],
            "image": ((30, 64, 175), (239, 246, 255), "IT HARDWARE", "probook-15-bulk.png"),
        },
        {
            "supplier": sup1_profile,
            "sku": "IND-NET-002",
            "category_slug": "electronics-it",
            "subcategory_slug": "networking-equipment",
            "name": "Managed 24-Port Gigabit PoE+ Switch",
            "description": (
                "Rackmount L2/L3 managed 24-port Gigabit switch with 370W PoE+ budget, "
                "4 SFP+ 10G uplinks, VLAN QoS, and redundant power input for office campuses."
            ),
            "unit_of_measure": "unit",
            "base_price_pkr": Decimal("48500.00"),
            "min_order_quantity": 1,
            "available_quantity": 120,
            "low_stock_threshold": 15,
            "tiers": [
                (1, 4, Decimal("48500.00")),
                (5, 19, Decimal("44000.00")),
                (20, None, Decimal("39500.00")),
            ],
            "image": ((15, 118, 110), (240, 253, 250), "NETWORKING", "poe-switch-24p.png"),
        },
        {
            "supplier": sup1_profile,
            "sku": "IND-CEM-003",
            "category_slug": "construction-materials",
            "subcategory_slug": "cement-concrete",
            "name": "OPC Grade-53 Portland Cement (50kg Bag)",
            "description": (
                "High-strength Ordinary Portland Cement compliant with PSQCA standards for "
                "commercial towers, bridges, and precast concrete batches. Palletized delivery."
            ),
            "unit_of_measure": "bag",
            "base_price_pkr": Decimal("1380.00"),
            "min_order_quantity": 50,
            "available_quantity": 2500,
            "low_stock_threshold": 300,
            "tiers": [
                (50, 199, Decimal("1350.00")),
                (200, 999, Decimal("1290.00")),
                (1000, None, Decimal("1220.00")),
            ],
            "image": ((71, 85, 105), (248, 250, 252), "CONSTRUCTION", "opc-cement-50kg.png"),
        },
        {
            "supplier": sup1_profile,
            "sku": "IND-STL-004",
            "category_slug": "construction-materials",
            "subcategory_slug": "steel-rebar",
            "name": "Deformed Steel Rebar Grade-60 (Metric Ton)",
            "description": (
                "ASTM A615 Grade-60 deformed reinforcing steel bars (12mm–25mm) with mill test "
                "certificates for seismic-grade commercial construction."
            ),
            "unit_of_measure": "metric ton",
            "base_price_pkr": Decimal("268000.00"),
            "min_order_quantity": 1,
            "available_quantity": 8,
            "low_stock_threshold": 10,
            "tiers": [
                (1, 4, Decimal("268000.00")),
                (5, 19, Decimal("259000.00")),
                (20, None, Decimal("251000.00")),
            ],
            "image": ((180, 83, 9), (255, 251, 235), "LOW STOCK STEEL", "steel-rebar-g60.png"),
        },
        {
            "supplier": sup2_profile,
            "sku": "FSL-PKG-005",
            "category_slug": "office-industrial-supplies",
            "subcategory_slug": "packaging-logistics",
            "name": "Heavy-Duty 5-Ply Corrugated Export Cartons",
            "description": (
                "Moisture-resistant 5-ply kraft corrugated shipping cartons (60x40x40 cm) rated "
                "for 35kg stacked container freight. Custom monochrome stencil option available."
            ),
            "unit_of_measure": "carton",
            "base_price_pkr": Decimal("240.00"),
            "min_order_quantity": 100,
            "available_quantity": 4200,
            "low_stock_threshold": 500,
            "tiers": [
                (100, 499, Decimal("225.00")),
                (500, 1999, Decimal("195.00")),
                (2000, None, Decimal("170.00")),
            ],
            "image": ((124, 45, 18), (255, 247, 237), "EXPORT PACKAGING", "export-cartons-5ply.png"),
        },
        {
            "supplier": sup2_profile,
            "sku": "FSL-FAB-006",
            "category_slug": "textiles-apparel",
            "subcategory_slug": "wholesale-fabrics",
            "name": "Combed Cotton Twill Fabric (240 GSM)",
            "description": (
                "Reactive-dyed 100% combed Pakistani cotton twill (60-inch width, 240 GSM) "
                "pre-shrunk for corporate workwear, hospitality uniforms, and export garments."
            ),
            "unit_of_measure": "meter",
            "base_price_pkr": Decimal("680.00"),
            "min_order_quantity": 50,
            "available_quantity": 1800,
            "low_stock_threshold": 200,
            "tiers": [
                (50, 249, Decimal("640.00")),
                (250, 999, Decimal("590.00")),
                (1000, None, Decimal("545.00")),
            ],
            "image": ((109, 40, 217), (245, 243, 255), "WHOLESALE TEXTILE", "cotton-twill-240gsm.png"),
        },
    ]

    for spec in catalog_specs:
        supplier_profile: SupplierProfile = spec["supplier"]
        existing_product = db.scalar(
            select(Product).where(
                Product.supplier_id == supplier_profile.id,
                Product.sku == spec["sku"],
            )
        )
        if existing_product is not None:
            summary.products_skipped += 1
            continue

        category = _get_category(db, spec["category_slug"])
        subcategory = _get_category(db, spec["subcategory_slug"])

        product = Product(
            supplier_id=supplier_profile.id,
            category_id=category.id,
            subcategory_id=subcategory.id,
            sku=spec["sku"],
            name=spec["name"],
            description=spec["description"],
            unit_of_measure=spec["unit_of_measure"],
            base_price_pkr=spec["base_price_pkr"],
            min_order_quantity=spec["min_order_quantity"],
            is_active=True,
            is_admin_suspended=False,
        )
        db.add(product)
        db.flush()

        db.add(
            InventoryRecord(
                product_id=product.id,
                available_quantity=spec["available_quantity"],
                low_stock_threshold=spec["low_stock_threshold"],
            )
        )

        for min_qty, max_qty, unit_price in spec["tiers"]:
            db.add(
                ProductPricingTier(
                    product_id=product.id,
                    min_quantity=min_qty,
                    max_quantity=max_qty,
                    unit_price_pkr=unit_price,
                )
            )

        accent_rgb, bg_rgb, badge_text, original_filename = spec["image"]
        png_bytes = _generate_demo_product_png(
            accent_rgb=accent_rgb,
            bg_rgb=bg_rgb,
            badge_text=badge_text,
        )
        storage_filename = write_validated_image_bytes(png_bytes, ".png")
        db.add(
            ProductImage(
                product_id=product.id,
                storage_filename=storage_filename,
                original_filename=original_filename,
                content_type="image/png",
                file_size_bytes=len(png_bytes),
                is_primary=True,
                sort_order=0,
            )
        )
        summary.products_created += 1
        summary.images_created += 1

    db.flush()

    # 5. Stage 3A–3D realistic synthetic procurement lifecycle (idempotent by RFQ/Order number)
    products_by_sku: dict[str, Product] = {
        p.sku: p
        for p in db.scalars(
            select(Product).where(Product.sku.in_(["IND-LAP-001", "IND-NET-002", "IND-CEM-003", "FSL-PKG-005", "FSL-FAB-006"]))
        ).all()
        if p.sku
    }
    now_utc = datetime.now(timezone.utc)

    def _ensure_demo_rfq(
        *,
        rfq_number: str,
        product: Product,
        supplier_profile: SupplierProfile,
        qty: int,
        target_price: Decimal,
        rfq_status: RFQStatus,
        requirements: str,
        days_ago: int,
    ) -> RFQ:
        existing_rfq = db.scalar(select(RFQ).where(RFQ.rfq_number == rfq_number))
        if existing_rfq is not None:
            return existing_rfq
        created_ts = now_utc - timedelta(days=days_ago)
        rfq = RFQ(
            rfq_number=rfq_number,
            buyer_id=buyer_profile.id,
            supplier_id=supplier_profile.id,
            product_id=product.id,
            product_name_snapshot=product.name,
            product_sku_snapshot=product.sku,
            unit_of_measure_snapshot=product.unit_of_measure,
            requested_quantity=qty,
            target_unit_price_pkr=target_price,
            requirements=requirements,
            delivery_city="Lahore",
            delivery_address="Plot 22-C, Gulberg III Industrial Zone, Lahore",
            status=rfq_status.value,
            created_at=created_ts,
            updated_at=created_ts,
        )
        db.add(rfq)
        db.flush()
        db.add(RFQInvitedSupplier(rfq_id=rfq.id, supplier_id=supplier_profile.id))
        summary.rfqs_created += 1
        return rfq

    def _ensure_demo_quote_and_order(
        *,
        rfq_number: str,
        quote_number: str,
        order_number: str | None,
        sku: str,
        supplier_profile: SupplierProfile,
        supplier_user: User,
        qty: int,
        unit_price: Decimal,
        lead_days: int,
        rfq_status: RFQStatus,
        quote_status: QuotationStatus,
        order_status: OrderStatus | None,
        days_ago: int,
        carrier_name: str | None = None,
        tracking_number: str | None = None,
        shipment_notes: str | None = None,
        cancel_reason: str | None = None,
    ) -> None:
        prod = products_by_sku.get(sku)
        if prod is None:
            return
        rfq = _ensure_demo_rfq(
            rfq_number=rfq_number,
            product=prod,
            supplier_profile=supplier_profile,
            qty=qty,
            target_price=unit_price,
            rfq_status=rfq_status,
            requirements=f"Bulk B2B procurement order for {prod.name} with GST invoice.",
            days_ago=days_ago,
        )
        quote = db.scalar(select(Quotation).where(Quotation.quotation_number == quote_number))
        if quote is None:
            q_ts = now_utc - timedelta(days=max(0, days_ago - 1))
            quote = Quotation(
                quotation_number=quote_number,
                rfq_id=rfq.id,
                buyer_id=buyer_profile.id,
                supplier_id=supplier_profile.id,
                product_id=prod.id,
                product_name_snapshot=prod.name,
                product_sku_snapshot=prod.sku,
                unit_of_measure_snapshot=prod.unit_of_measure,
                quoted_quantity=qty,
                unit_price_pkr=unit_price,
                total_price_pkr=(unit_price * Decimal(qty)).quantize(Decimal("0.01")),
                currency="PKR",
                delivery_lead_time_days=lead_days,
                supplier_notes="Standard corporate warranty and insured cargo dispatch included.",
                status=quote_status.value,
                accepted_at=q_ts if quote_status == QuotationStatus.ACCEPTED else None,
                created_at=q_ts,
                updated_at=q_ts,
            )
            db.add(quote)
            db.flush()
            summary.quotations_created += 1

        if order_number is None or order_status is None:
            return
        if db.scalar(select(Order).where(Order.order_number == order_number)) is not None:
            return

        inv = db.scalar(select(InventoryRecord).where(InventoryRecord.product_id == prod.id))
        confirmed_ts = now_utc - timedelta(days=max(0, days_ago - 1))
        processing_ts = confirmed_ts + timedelta(hours=4) if order_status in {OrderStatus.PROCESSING, OrderStatus.SHIPPED, OrderStatus.DELIVERED} else None
        shipped_ts = confirmed_ts + timedelta(hours=18) if order_status in {OrderStatus.SHIPPED, OrderStatus.DELIVERED} else None
        delivered_ts = confirmed_ts + timedelta(days=2) if order_status == OrderStatus.DELIVERED else None
        cancelled_ts = confirmed_ts + timedelta(hours=2) if order_status == OrderStatus.CANCELLED else None

        res_status = ReservationStatus.NOT_APPLICABLE.value
        res_qty = 0
        inv_id = None
        if inv is not None and inv.available_quantity >= qty:
            inv_id = inv.id
            res_qty = qty
            if order_status == OrderStatus.CANCELLED:
                res_status = ReservationStatus.RELEASED.value
            else:
                inv.available_quantity -= qty
                inv.reserved_quantity += qty
                res_status = ReservationStatus.RESERVED.value

        order = Order(
            order_number=order_number,
            quotation_id=quote.id,
            rfq_id=rfq.id,
            buyer_id=buyer_profile.id,
            supplier_id=supplier_profile.id,
            product_id=prod.id,
            inventory_record_id=inv_id,
            product_name_snapshot=prod.name,
            product_sku_snapshot=prod.sku,
            unit_of_measure_snapshot=prod.unit_of_measure,
            ordered_quantity=qty,
            unit_price_pkr=unit_price,
            total_price_pkr=(unit_price * Decimal(qty)).quantize(Decimal("0.01")),
            currency="PKR",
            delivery_lead_time_days=lead_days,
            delivery_city="Lahore",
            delivery_address="Plot 22-C, Gulberg III Industrial Zone, Lahore",
            buyer_notes="Deliver to Receiving Gate B during business hours.",
            reserved_quantity=res_qty,
            reservation_status=res_status,
            reserved_at=confirmed_ts if inv_id is not None else None,
            reservation_released_at=cancelled_ts if res_status == ReservationStatus.RELEASED.value else None,
            status=order_status.value,
            confirmed_at=confirmed_ts,
            processing_at=processing_ts,
            shipped_at=shipped_ts,
            delivered_at=delivered_ts,
            carrier_name=carrier_name,
            tracking_number=tracking_number,
            shipment_notes=shipment_notes,
            cancelled_at=cancelled_ts,
            cancelled_by_role="BUYER" if order_status == OrderStatus.CANCELLED else None,
            cancellation_reason=cancel_reason,
            created_at=confirmed_ts,
            updated_at=delivered_ts or shipped_ts or processing_ts or cancelled_ts or confirmed_ts,
        )
        db.add(order)
        db.flush()

        # Append authentic chronological audit events
        db.add(
            OrderStatusEvent(
                order_id=order.id,
                from_status=None,
                to_status=OrderStatus.CONFIRMED.value,
                actor_role="BUYER",
                actor_user_id=buyer_user.id,
                note="Bulk order placed and stock reserved.",
                created_at=confirmed_ts,
            )
        )
        if processing_ts is not None:
            db.add(
                OrderStatusEvent(
                    order_id=order.id,
                    from_status=OrderStatus.CONFIRMED.value,
                    to_status=OrderStatus.PROCESSING.value,
                    actor_role="SUPPLIER",
                    actor_user_id=supplier_user.id,
                    note="Warehouse picking and QA inspection started.",
                    created_at=processing_ts,
                )
            )
        if shipped_ts is not None:
            db.add(
                OrderStatusEvent(
                    order_id=order.id,
                    from_status=OrderStatus.PROCESSING.value,
                    to_status=OrderStatus.SHIPPED.value,
                    actor_role="SUPPLIER",
                    actor_user_id=supplier_user.id,
                    note=shipment_notes or "Dispatched via freight carrier.",
                    carrier_name=carrier_name,
                    tracking_number=tracking_number,
                    created_at=shipped_ts,
                )
            )
        if delivered_ts is not None:
            db.add(
                OrderStatusEvent(
                    order_id=order.id,
                    from_status=OrderStatus.SHIPPED.value,
                    to_status=OrderStatus.DELIVERED.value,
                    actor_role="SUPPLIER",
                    actor_user_id=supplier_user.id,
                    note="Signed proof of delivery confirmed at Lahore hub.",
                    created_at=delivered_ts,
                )
            )
        if cancelled_ts is not None:
            db.add(
                OrderStatusEvent(
                    order_id=order.id,
                    from_status=OrderStatus.CONFIRMED.value,
                    to_status=OrderStatus.CANCELLED.value,
                    actor_role="BUYER",
                    actor_user_id=buyer_user.id,
                    note=cancel_reason or "Cancelled prior to fulfillment.",
                    created_at=cancelled_ts,
                )
            )
        summary.orders_created += 1

    # Open RFQ (no quotation yet — ready for live demo quoting!)
    if "IND-LAP-001" in products_by_sku:
        _ensure_demo_rfq(
            rfq_number="RFQ-DEMO-0001",
            product=products_by_sku["IND-LAP-001"],
            supplier_profile=sup1_profile,
            qty=10,
            target_price=Decimal("228000.00"),
            rfq_status=RFQStatus.OPEN,
            requirements="Need 10 corporate workstations with 3-year on-site warranty.",
            days_ago=1,
        )

    # Pending Quotation (ready for live buyer acceptance & order placement!)
    _ensure_demo_quote_and_order(
        rfq_number="RFQ-DEMO-0002",
        quote_number="QUO-DEMO-0002",
        order_number=None,
        sku="FSL-PKG-005",
        supplier_profile=sup2_profile,
        supplier_user=sup2_user,
        qty=500,
        unit_price=Decimal("195.00"),
        lead_days=6,
        rfq_status=RFQStatus.QUOTED,
        quote_status=QuotationStatus.PENDING,
        order_status=None,
        days_ago=2,
    )

    # Order 1: CONFIRMED (ready for live Start Processing!)
    _ensure_demo_quote_and_order(
        rfq_number="RFQ-DEMO-0003",
        quote_number="QUO-DEMO-0003",
        order_number="ORD-DEMO-CONFIRMED",
        sku="IND-NET-002",
        supplier_profile=sup1_profile,
        supplier_user=sup1_user,
        qty=10,
        unit_price=Decimal("44000.00"),
        lead_days=5,
        rfq_status=RFQStatus.ACCEPTED,
        quote_status=QuotationStatus.ACCEPTED,
        order_status=OrderStatus.CONFIRMED,
        days_ago=2,
    )

    # Order 2: PROCESSING (ready for live Record Shipment!)
    _ensure_demo_quote_and_order(
        rfq_number="RFQ-DEMO-0004",
        quote_number="QUO-DEMO-0004",
        order_number="ORD-DEMO-PROCESSING",
        sku="IND-CEM-003",
        supplier_profile=sup1_profile,
        supplier_user=sup1_user,
        qty=200,
        unit_price=Decimal("1290.00"),
        lead_days=4,
        rfq_status=RFQStatus.ACCEPTED,
        quote_status=QuotationStatus.ACCEPTED,
        order_status=OrderStatus.PROCESSING,
        days_ago=4,
    )

    # Order 3: SHIPPED (live courier tracking visible on Buyer & Supplier dashboards!)
    _ensure_demo_quote_and_order(
        rfq_number="RFQ-DEMO-0005",
        quote_number="QUO-DEMO-0005",
        order_number="ORD-DEMO-SHIPPED",
        sku="IND-NET-002",
        supplier_profile=sup1_profile,
        supplier_user=sup1_user,
        qty=5,
        unit_price=Decimal("44000.00"),
        lead_days=5,
        rfq_status=RFQStatus.ACCEPTED,
        quote_status=QuotationStatus.ACCEPTED,
        order_status=OrderStatus.SHIPPED,
        days_ago=6,
        carrier_name="TCS Cargo Freight",
        tracking_number="TCS-PK-908124",
        shipment_notes="Sealed anti-static pallets; commercial invoice attached.",
    )

    # Order 4: DELIVERED (completed lifecycle with full 4-step audit log!)
    _ensure_demo_quote_and_order(
        rfq_number="RFQ-DEMO-0006",
        quote_number="QUO-DEMO-0006",
        order_number="ORD-DEMO-DELIVERED",
        sku="FSL-FAB-006",
        supplier_profile=sup2_profile,
        supplier_user=sup2_user,
        qty=250,
        unit_price=Decimal("590.00"),
        lead_days=7,
        rfq_status=RFQStatus.ACCEPTED,
        quote_status=QuotationStatus.ACCEPTED,
        order_status=OrderStatus.DELIVERED,
        days_ago=14,
        carrier_name="Leopards Freight Logistics",
        tracking_number="LEO-PK-442109",
        shipment_notes="Delivered in 5 moisture-sealed fabric rolls.",
    )

    # Order 5: CANCELLED (excluded from confirmed spend/revenue; stock cleanly released!)
    _ensure_demo_quote_and_order(
        rfq_number="RFQ-DEMO-0007",
        quote_number="QUO-DEMO-0007",
        order_number="ORD-DEMO-CANCELLED",
        sku="IND-CEM-003",
        supplier_profile=sup1_profile,
        supplier_user=sup1_user,
        qty=100,
        unit_price=Decimal("1350.00"),
        lead_days=4,
        rfq_status=RFQStatus.ACCEPTED,
        quote_status=QuotationStatus.ACCEPTED,
        order_status=OrderStatus.CANCELLED,
        days_ago=9,
        cancel_reason="Site pour schedule deferred to next quarter.",
    )

    db.commit()
    return summary


def main() -> int:
    _load_local_env_files()
    settings = get_settings()

    try:
        credentials = load_demo_credentials_from_env()
        with SessionLocal() as db:
            summary = seed_demo_data(
                db,
                credentials=credentials,
                app_env=settings.APP_ENV,
                database_url=settings.DATABASE_URL,
                test_database_url=settings.TEST_DATABASE_URL,
            )
    except Exception as exc:
        print(f"ERROR: Demo seed aborted: {exc}", file=sys.stderr)
        return 1

    db_name = urlsplit(settings.DATABASE_URL).path.lstrip("/")
    print(f"SUCCESS: Demo seed completed on database '{db_name}'.")
    print(
        f"  Accounts -> created: {summary.users_created}, already present (preserved): {summary.users_skipped}"
    )
    print(
        f"  Products -> created: {summary.products_created}, already present (preserved): {summary.products_skipped}"
    )
    print(f"  Product images created: {summary.images_created}")
    print(
        f"  Lifecycle data -> RFQs: {summary.rfqs_created}, Quotations: {summary.quotations_created}, Orders: {summary.orders_created}"
    )
    print("  Demo accounts configured via local ignored env (.env.demo.local):")
    print(f"    - ADMIN:      {credentials.admin_email}")
    print(f"    - BUYER:      {credentials.buyer_email}")
    print(f"    - SUPPLIER 1: {credentials.supplier1_email}")
    print(f"    - SUPPLIER 2: {credentials.supplier2_email}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
