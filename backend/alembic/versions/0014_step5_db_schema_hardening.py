"""Step 5: Reconcile seven redundant Stage 1/2 UniqueConstraints with unique ix_* indexes and index order_status_events.actor_user_id FK.

Revision ID: 0014_step5_db_schema_hardening
Revises: 0013_step3_category_collation
Create Date: 2026-11-28 04:15:00.000000

Schema & Integrity Policy:
- Migrations `0001` and `0002` created both a `UniqueConstraint` (`uq_*`) and an identical
  unique B-tree `Index` (`ix_*`) on 7 single `NOT NULL` columns:
  1. `roles.name` (`uq_roles_name` + `ix_roles_name`)
  2. `users.email` (`uq_users_email` + `ix_users_email`)
  3. `buyer_profiles.user_id` (`uq_buyer_profiles_user_id` + `ix_buyer_profiles_user_id`)
  4. `supplier_profiles.user_id` (`uq_supplier_profiles_user_id` + `ix_supplier_profiles_user_id`)
  5. `revoked_tokens.jti` (`uq_revoked_tokens_jti` + `ix_revoked_tokens_jti`)
  6. `categories.slug` (`uq_categories_slug` + `ix_categories_slug`)
  7. `inventory_records.product_id` (`uq_inventory_records_product_id` + `ix_inventory_records_product_id`)
- None of the 7 `uq_*` constraints is referenced by a foreign key or configured as DEFERRABLE.
  Following the precedent of `0006_stage3a_rfq_uniq_idx`, this migration first verifies in SQL
  that every retained `ix_*` unique index is present, unique, valid, and ready in the active
  schema before dropping the redundant `uq_*` constraint—preserving identical uniqueness
  guarantees, removing 7 duplicate B-tree indexes, and eliminating all Alembic metadata drift.
- Adds `ix_order_status_events_actor_user_id` on `order_status_events (actor_user_id)` so the
  `ON DELETE SET NULL` foreign key to `users.id` and actor audit queries never trigger a full-table
  sequential scan on `order_status_events`.
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0014_step5_db_schema_hardening"
down_revision: str | None = "0013_step3_category_collation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Verify READ COMMITTED isolation and confirm every retained ix_* unique index is valid,
    # ready, and unique in the active schema BEFORE dropping any redundant uq_* constraint.
    op.execute(
        sa.text(
            """
            DO $step5_schema_guard$
            DECLARE
                iso TEXT;
                pair RECORD;
                target_schema TEXT;
                idx_valid BOOLEAN;
            BEGIN
                iso := lower(trim(current_setting('transaction_isolation')));
                IF iso <> 'read committed' THEN
                    RAISE EXCEPTION
                        'Migration 0014_step5_db_schema_hardening requires READ COMMITTED transaction isolation (current: %).',
                        iso;
                END IF;

                FOR pair IN
                    SELECT * FROM (
                        VALUES
                            ('roles', 'ix_roles_name'),
                            ('users', 'ix_users_email'),
                            ('buyer_profiles', 'ix_buyer_profiles_user_id'),
                            ('supplier_profiles', 'ix_supplier_profiles_user_id'),
                            ('revoked_tokens', 'ix_revoked_tokens_jti'),
                            ('categories', 'ix_categories_slug'),
                            ('inventory_records', 'ix_inventory_records_product_id')
                    ) AS t(tbl_name, idx_name)
                LOOP
                    SELECT n.nspname
                    INTO target_schema
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE c.oid = to_regclass(format('%I', pair.tbl_name));

                    SELECT (i.indisunique AND i.indisvalid AND i.indisready)
                    INTO idx_valid
                    FROM pg_index i
                    JOIN pg_class tbl ON tbl.oid = i.indrelid
                    JOIN pg_class idx ON idx.oid = i.indexrelid
                    JOIN pg_namespace ns ON ns.oid = tbl.relnamespace
                    WHERE ns.nspname = target_schema
                      AND tbl.relname = pair.tbl_name
                      AND idx.relname = pair.idx_name;

                    IF COALESCE(idx_valid, FALSE) IS NOT TRUE THEN
                        RAISE EXCEPTION
                            'Cannot drop redundant constraint on %.%: retained unique index % is missing or invalid.',
                            target_schema, pair.tbl_name, pair.idx_name;
                    END IF;
                END LOOP;
            END
            $step5_schema_guard$;
            """
        )
    )

    op.drop_constraint(op.f("uq_roles_name"), "roles", type_="unique")
    op.drop_constraint(op.f("uq_users_email"), "users", type_="unique")
    op.drop_constraint(op.f("uq_buyer_profiles_user_id"), "buyer_profiles", type_="unique")
    op.drop_constraint(op.f("uq_supplier_profiles_user_id"), "supplier_profiles", type_="unique")
    op.drop_constraint(op.f("uq_revoked_tokens_jti"), "revoked_tokens", type_="unique")
    op.drop_constraint(op.f("uq_categories_slug"), "categories", type_="unique")
    op.drop_constraint(op.f("uq_inventory_records_product_id"), "inventory_records", type_="unique")

    op.create_index(
        op.f("ix_order_status_events_actor_user_id"),
        "order_status_events",
        ["actor_user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_order_status_events_actor_user_id"),
        table_name="order_status_events",
    )

    op.create_unique_constraint(
        op.f("uq_inventory_records_product_id"),
        "inventory_records",
        ["product_id"],
    )
    op.create_unique_constraint(
        op.f("uq_categories_slug"),
        "categories",
        ["slug"],
    )
    op.create_unique_constraint(
        op.f("uq_revoked_tokens_jti"),
        "revoked_tokens",
        ["jti"],
    )
    op.create_unique_constraint(
        op.f("uq_supplier_profiles_user_id"),
        "supplier_profiles",
        ["user_id"],
    )
    op.create_unique_constraint(
        op.f("uq_buyer_profiles_user_id"),
        "buyer_profiles",
        ["user_id"],
    )
    op.create_unique_constraint(
        op.f("uq_users_email"),
        "users",
        ["email"],
    )
    op.create_unique_constraint(
        op.f("uq_roles_name"),
        "roles",
        ["name"],
    )
