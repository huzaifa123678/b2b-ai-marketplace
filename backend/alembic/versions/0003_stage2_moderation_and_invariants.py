"""Stage 2 moderation separation and product_images concurrency invariants.

Revision ID: 0003_stage2_moderation
Revises: 0002_stage2_marketplace
Create Date: 2026-11-21 03:15:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003_stage2_moderation"
down_revision: Union[str, None] = "0002_stage2_marketplace"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "products",
        sa.Column(
            "is_admin_suspended",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "products",
        sa.Column("admin_suspension_reason", sa.Text(), nullable=True),
    )
    op.create_index(
        op.f("ix_products_is_admin_suspended"),
        "products",
        ["is_admin_suspended"],
        unique=False,
    )

    op.create_unique_constraint(
        "uq_product_images_product_sort_order",
        "product_images",
        ["product_id", "sort_order"],
    )
    op.create_index(
        "ix_product_images_one_primary_per_product",
        "product_images",
        ["product_id"],
        unique=True,
        postgresql_where=sa.text("is_primary IS TRUE"),
    )


def downgrade() -> None:
    op.drop_index("ix_product_images_one_primary_per_product", table_name="product_images")
    op.drop_constraint("uq_product_images_product_sort_order", "product_images", type_="unique")

    op.drop_index(op.f("ix_products_is_admin_suspended"), table_name="products")
    op.drop_column("products", "admin_suspension_reason")
    op.drop_column("products", "is_admin_suspended")
