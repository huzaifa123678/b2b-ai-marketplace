"""Step 2 Fix Round 1: PostgreSQL distributed rate-limit store and revoked_tokens.expires_at index.

Revision ID: 0011_step2_security_hardening
Revises: 0010_stage3d_order_tracking
Create Date: 2026-11-26 23:05:00.000000
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0011_step2_security_hardening"
down_revision: str | None = "0010_stage3d_order_tracking"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_revoked_tokens_expires_at",
        "revoked_tokens",
        ["expires_at"],
        unique=False,
    )

    op.create_table(
        "rate_limit_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("scope", sa.String(length=32), nullable=False),
        sa.Column("bucket_key", sa.String(length=160), nullable=False),
        sa.Column("reservation_id", sa.String(length=64), nullable=True),
        sa.Column("is_in_flight", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_rate_limit_events_scope_bucket_expires",
        "rate_limit_events",
        ["scope", "bucket_key", "expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_rate_limit_events_expires_at",
        "rate_limit_events",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_rate_limit_events_reservation_id",
        "rate_limit_events",
        ["reservation_id"],
        unique=False,
        postgresql_where=sa.text("reservation_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_rate_limit_events_reservation_id", table_name="rate_limit_events")
    op.drop_index("ix_rate_limit_events_expires_at", table_name="rate_limit_events")
    op.drop_index("ix_rate_limit_events_scope_bucket_expires", table_name="rate_limit_events")
    op.drop_table("rate_limit_events")
    op.drop_index("ix_revoked_tokens_expires_at", table_name="revoked_tokens")
