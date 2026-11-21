"""Add PostgreSQL GiST exclusion constraint preventing overlapping pricing tiers.

Revision ID: 0004_stage2_tier_excl
Revises: 0003_stage2_moderation
Create Date: 2026-11-21 03:45:00
"""

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004_stage2_tier_excl"
down_revision: Union[str, None] = "0003_stage2_moderation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # btree_gist is a trusted PostgreSQL extension available to DB owners without superuser
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist;")
    op.execute(
        """
        ALTER TABLE product_pricing_tiers
        ADD CONSTRAINT ex_pricing_tiers_no_overlap
        EXCLUDE USING gist (
            product_id WITH =,
            int4range(
                min_quantity,
                CASE WHEN max_quantity IS NULL THEN NULL ELSE max_quantity + 1 END,
                '[)'
            ) WITH &&
        );
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE product_pricing_tiers DROP CONSTRAINT IF EXISTS ex_pricing_tiers_no_overlap;"
    )
