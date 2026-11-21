"""Stage 2 marketplace: categories, products, inventory_records, pricing_tiers, product_images.

Revision ID: 0002_stage2_marketplace
Revises: 0001_stage1_foundation
Create Date: 2026-11-21 02:38:00
"""

from typing import Sequence, Union
from uuid import UUID

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0002_stage2_marketplace"
down_revision: Union[str, None] = "0001_stage1_foundation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Deterministic seed UUIDs for canonical B2B categories & subcategories
CAT_ELECTRONICS = UUID("10000000-0000-4000-8000-000000000001")
SUB_LAPTOPS = UUID("10000000-0000-4000-8000-000000000101")
SUB_NETWORKING = UUID("10000000-0000-4000-8000-000000000102")
SUB_SERVERS = UUID("10000000-0000-4000-8000-000000000103")

CAT_CONSTRUCTION = UUID("10000000-0000-4000-8000-000000000002")
SUB_CEMENT = UUID("10000000-0000-4000-8000-000000000201")
SUB_STEEL = UUID("10000000-0000-4000-8000-000000000202")

CAT_INDUSTRIAL = UUID("10000000-0000-4000-8000-000000000003")
SUB_FURNITURE = UUID("10000000-0000-4000-8000-000000000301")
SUB_PACKAGING = UUID("10000000-0000-4000-8000-000000000302")

CAT_TEXTILES = UUID("10000000-0000-4000-8000-000000000004")
SUB_FABRICS = UUID("10000000-0000-4000-8000-000000000401")
SUB_UNIFORMS = UUID("10000000-0000-4000-8000-000000000402")


def upgrade() -> None:
    categories_table = op.create_table(
        "categories",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("slug", sa.String(length=140), nullable=False),
        sa.Column("parent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"],
            ["categories.id"],
            name=op.f("fk_categories_parent_id_categories"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_categories")),
        sa.UniqueConstraint("parent_id", "name", name="uq_categories_parent_name"),
        sa.UniqueConstraint("slug", name=op.f("uq_categories_slug")),
    )
    op.create_index(op.f("ix_categories_parent_id"), "categories", ["parent_id"], unique=False)
    op.create_index(op.f("ix_categories_slug"), "categories", ["slug"], unique=True)

    # Seed default B2B wholesale categories & subcategories
    op.bulk_insert(
        categories_table,
        [
            {
                "id": CAT_ELECTRONICS,
                "name": "Electronics & IT",
                "slug": "electronics-it",
                "parent_id": None,
                "description": "Enterprise computing, laptops, networking, and IT hardware.",
                "is_active": True,
            },
            {
                "id": CAT_CONSTRUCTION,
                "name": "Construction & Materials",
                "slug": "construction-materials",
                "parent_id": None,
                "description": "Bulk cement, structural steel, and building supplies.",
                "is_active": True,
            },
            {
                "id": CAT_INDUSTRIAL,
                "name": "Office & Industrial Supplies",
                "slug": "office-industrial-supplies",
                "parent_id": None,
                "description": "Commercial furniture, warehouse packaging, and logistics gear.",
                "is_active": True,
            },
            {
                "id": CAT_TEXTILES,
                "name": "Textiles & Apparel",
                "slug": "textiles-apparel",
                "parent_id": None,
                "description": "Wholesale fabrics, garments, and corporate uniforms.",
                "is_active": True,
            },
            {
                "id": SUB_LAPTOPS,
                "name": "Business Laptops",
                "slug": "business-laptops",
                "parent_id": CAT_ELECTRONICS,
                "description": "Bulk commercial laptops and mobile workstations.",
                "is_active": True,
            },
            {
                "id": SUB_NETWORKING,
                "name": "Networking Equipment",
                "slug": "networking-equipment",
                "parent_id": CAT_ELECTRONICS,
                "description": "Enterprise routers, switches, and access points.",
                "is_active": True,
            },
            {
                "id": SUB_SERVERS,
                "name": "Servers & Storage",
                "slug": "servers-storage",
                "parent_id": CAT_ELECTRONICS,
                "description": "Rack servers, NAS units, and enterprise SSD arrays.",
                "is_active": True,
            },
            {
                "id": SUB_CEMENT,
                "name": "Cement & Concrete",
                "slug": "cement-concrete",
                "parent_id": CAT_CONSTRUCTION,
                "description": "Portland cement bags and ready-mix aggregates.",
                "is_active": True,
            },
            {
                "id": SUB_STEEL,
                "name": "Steel & Rebar",
                "slug": "steel-rebar",
                "parent_id": CAT_CONSTRUCTION,
                "description": "Grade-60 deformed steel bars and structural beams.",
                "is_active": True,
            },
            {
                "id": SUB_FURNITURE,
                "name": "Office Furniture",
                "slug": "office-furniture",
                "parent_id": CAT_INDUSTRIAL,
                "description": "Bulk ergonomic chairs, workstations, and conference tables.",
                "is_active": True,
            },
            {
                "id": SUB_PACKAGING,
                "name": "Packaging & Logistics",
                "slug": "packaging-logistics",
                "parent_id": CAT_INDUSTRIAL,
                "description": "Corrugated cartons, pallets, and industrial strapping.",
                "is_active": True,
            },
            {
                "id": SUB_FABRICS,
                "name": "Wholesale Fabrics",
                "slug": "wholesale-fabrics",
                "parent_id": CAT_TEXTILES,
                "description": "Cotton, denim, and blended textile rolls.",
                "is_active": True,
            },
            {
                "id": SUB_UNIFORMS,
                "name": "Corporate Uniforms",
                "slug": "corporate-uniforms",
                "parent_id": CAT_TEXTILES,
                "description": "Bulk branded workwear and industrial safety apparel.",
                "is_active": True,
            },
        ],
    )

    op.create_table(
        "products",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("supplier_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("category_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("subcategory_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("sku", sa.String(length=80), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "unit_of_measure",
            sa.String(length=40),
            server_default=sa.text("'unit'"),
            nullable=False,
        ),
        sa.Column(
            "currency",
            sa.String(length=3),
            server_default=sa.text("'PKR'"),
            nullable=False,
        ),
        sa.Column("base_price_pkr", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "min_order_quantity",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("base_price_pkr > 0", name="ck_products_base_price_positive"),
        sa.CheckConstraint("min_order_quantity >= 1", name="ck_products_moq_positive"),
        sa.CheckConstraint("currency = 'PKR'", name="ck_products_currency_pkr"),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["categories.id"],
            name=op.f("fk_products_category_id_categories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["subcategory_id"],
            ["categories.id"],
            name=op.f("fk_products_subcategory_id_categories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supplier_id"],
            ["supplier_profiles.id"],
            name=op.f("fk_products_supplier_id_supplier_profiles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_products")),
        sa.UniqueConstraint("supplier_id", "sku", name="uq_products_supplier_sku"),
    )
    op.create_index(op.f("ix_products_category_id"), "products", ["category_id"], unique=False)
    op.create_index(op.f("ix_products_is_active"), "products", ["is_active"], unique=False)
    op.create_index(op.f("ix_products_name"), "products", ["name"], unique=False)
    op.create_index(op.f("ix_products_subcategory_id"), "products", ["subcategory_id"], unique=False)
    op.create_index(op.f("ix_products_supplier_id"), "products", ["supplier_id"], unique=False)

    op.create_table(
        "inventory_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "available_quantity",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "reserved_quantity",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "low_stock_threshold",
            sa.Integer(),
            server_default=sa.text("10"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("available_quantity >= 0", name="ck_inventory_available_non_negative"),
        sa.CheckConstraint("reserved_quantity >= 0", name="ck_inventory_reserved_non_negative"),
        sa.CheckConstraint("low_stock_threshold >= 0", name="ck_inventory_threshold_non_negative"),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_inventory_records_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_inventory_records")),
        sa.UniqueConstraint("product_id", name=op.f("uq_inventory_records_product_id")),
    )
    op.create_index(
        op.f("ix_inventory_records_product_id"),
        "inventory_records",
        ["product_id"],
        unique=True,
    )

    op.create_table(
        "product_pricing_tiers",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("min_quantity", sa.Integer(), nullable=False),
        sa.Column("max_quantity", sa.Integer(), nullable=True),
        sa.Column("unit_price_pkr", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("min_quantity >= 1", name="ck_pricing_tiers_min_qty_positive"),
        sa.CheckConstraint(
            "max_quantity IS NULL OR max_quantity >= min_quantity",
            name="ck_pricing_tiers_max_gte_min",
        ),
        sa.CheckConstraint("unit_price_pkr > 0", name="ck_pricing_tiers_unit_price_positive"),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_product_pricing_tiers_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_pricing_tiers")),
        sa.UniqueConstraint("product_id", "min_quantity", name="uq_pricing_tiers_product_min_qty"),
    )
    op.create_index(
        op.f("ix_product_pricing_tiers_product_id"),
        "product_pricing_tiers",
        ["product_id"],
        unique=False,
    )

    op.create_table(
        "product_images",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("product_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("storage_filename", sa.String(length=120), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=50), nullable=False),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("is_primary", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("file_size_bytes > 0", name="ck_product_images_size_positive"),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["products.id"],
            name=op.f("fk_product_images_product_id_products"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_images")),
        sa.UniqueConstraint("storage_filename", name=op.f("uq_product_images_storage_filename")),
    )
    op.create_index(
        op.f("ix_product_images_product_id"),
        "product_images",
        ["product_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_product_images_product_id"), table_name="product_images")
    op.drop_table("product_images")

    op.drop_index(op.f("ix_product_pricing_tiers_product_id"), table_name="product_pricing_tiers")
    op.drop_table("product_pricing_tiers")

    op.drop_index(op.f("ix_inventory_records_product_id"), table_name="inventory_records")
    op.drop_table("inventory_records")

    op.drop_index(op.f("ix_products_supplier_id"), table_name="products")
    op.drop_index(op.f("ix_products_subcategory_id"), table_name="products")
    op.drop_index(op.f("ix_products_name"), table_name="products")
    op.drop_index(op.f("ix_products_is_active"), table_name="products")
    op.drop_index(op.f("ix_products_category_id"), table_name="products")
    op.drop_table("products")

    op.drop_index(op.f("ix_categories_slug"), table_name="categories")
    op.drop_index(op.f("ix_categories_parent_id"), table_name="categories")
    op.drop_table("categories")
