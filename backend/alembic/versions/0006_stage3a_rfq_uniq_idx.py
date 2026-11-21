"""Stage 3A: Drop duplicate uq_rfqs_rfq_number constraint while preserving ix_rfqs_rfq_number unique index.

Revision ID: 0006_stage3a_rfq_uniq_idx
Revises: 0005_stage3a_rfqs
Create Date: 2026-11-22 02:10:00
"""

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0006_stage3a_rfq_uniq_idx"
down_revision: Union[str, None] = "0005_stage3a_rfqs"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Migration 0005 created both uq_rfqs_rfq_number (unique constraint) and
    # ix_rfqs_rfq_number (unique index) on rfqs.rfq_number. Drop the redundant
    # constraint so ORM (unique=True, index=True -> ix_rfqs_rfq_number) and DB
    # agree while keeping ix_rfqs_rfq_number uniqueness protection intact.
    op.drop_constraint("uq_rfqs_rfq_number", "rfqs", type_="unique")


def downgrade() -> None:
    op.create_unique_constraint("uq_rfqs_rfq_number", "rfqs", ["rfq_number"])
