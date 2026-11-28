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
  under table locks that every retained `ix_*` index enforces equivalent uniqueness in the
  active schema before dropping the redundant `uq_*` constraint—preserving identical uniqueness
  guarantees, removing 7 duplicate B-tree indexes, and eliminating all Alembic metadata drift.
- Adds `ix_order_status_events_actor_user_id` on `order_status_events (actor_user_id)` so the
  `ON DELETE SET NULL` foreign key to `users.id` and actor audit queries can use an index scan.
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0014_step5_db_schema_hardening"
down_revision: str | None = "0013_step3_category_collation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _lock_uniqueness_tables(*, repair_history: bool = False) -> None:
    # Resolve relations in the migration schema. An explicit list gives both directions
    # and the forward reconciliation revision the same lock order.
    op.execute(
        sa.text(
            """
            DO $step5_lock$
            DECLARE
                target_schema TEXT := current_schema();
                target_table TEXT;
                history_tables TEXT[] := """ + (
                    "ARRAY['orders', 'order_status_events']" if repair_history else "ARRAY['order_status_events']"
                ) + """;
            BEGIN
                IF current_setting('transaction_isolation') <> 'read committed' THEN
                    RAISE EXCEPTION
                        'Step 5 uniqueness migration requires READ COMMITTED transaction isolation (current: %).',
                        current_setting('transaction_isolation');
                END IF;

                FOREACH target_table IN ARRAY ARRAY[
                    'roles', 'users', 'buyer_profiles', 'supplier_profiles',
                    'revoked_tokens', 'categories', 'inventory_records'
                ] || history_tables LOOP
                    EXECUTE format('LOCK TABLE %I.%I IN ACCESS EXCLUSIVE MODE', target_schema, target_table);
                    IF to_regclass(format('%I', target_table)) IS DISTINCT FROM
                       to_regclass(format('%I.%I', target_schema, target_table)) THEN
                        RAISE EXCEPTION 'Relation %.% is shadowed on the migration search path.',
                            target_schema, target_table;
                    END IF;
                END LOOP;
            END
            $step5_lock$;
            """
        )
    )


def _verify_retained_indexes(*, restore_missing: bool) -> None:
    # Only 0015 may rebuild a missing index, on databases where the original 0014
    # already removed its constraint. An incompatible index always requires review.
    op.execute(
        sa.text(
            """
            DO $step5_schema_guard$
            DECLARE
                pair RECORD;
                target_schema TEXT := current_schema();
                table_oid REGCLASS;
                index_oid REGCLASS;
                old_constraint RECORD;
                idx_valid BOOLEAN;
                restore_missing CONSTANT BOOLEAN := """ + ("true" if restore_missing else "false") + """;
            BEGIN
                FOR pair IN
                    SELECT * FROM (
                        VALUES
                            ('roles', 'name', 'uq_roles_name', 'ix_roles_name'),
                            ('users', 'email', 'uq_users_email', 'ix_users_email'),
                            ('buyer_profiles', 'user_id', 'uq_buyer_profiles_user_id', 'ix_buyer_profiles_user_id'),
                            ('supplier_profiles', 'user_id', 'uq_supplier_profiles_user_id', 'ix_supplier_profiles_user_id'),
                            ('revoked_tokens', 'jti', 'uq_revoked_tokens_jti', 'ix_revoked_tokens_jti'),
                            ('categories', 'slug', 'uq_categories_slug', 'ix_categories_slug'),
                            ('inventory_records', 'product_id', 'uq_inventory_records_product_id', 'ix_inventory_records_product_id')
                    ) AS t(tbl_name, column_name, constraint_name, idx_name)
                LOOP
                    table_oid := to_regclass(format('%I.%I', target_schema, pair.tbl_name));
                    index_oid := to_regclass(format('%I.%I', target_schema, pair.idx_name));

                    IF restore_missing AND index_oid IS NULL THEN
                        -- PostgreSQL rejects existing duplicates atomically, preserving the rows.
                        EXECUTE format('CREATE UNIQUE INDEX %I ON %I.%I (%I)',
                            pair.idx_name, target_schema, pair.tbl_name, pair.column_name);
                        index_oid := to_regclass(format('%I.%I', target_schema, pair.idx_name));
                    END IF;

                    SELECT true INTO idx_valid
                    FROM pg_index i
                    JOIN pg_class tbl ON tbl.oid = table_oid
                    JOIN pg_class idx ON idx.oid = index_oid
                    JOIN pg_am method ON method.oid = idx.relam
                    JOIN pg_attribute col ON col.attrelid = tbl.oid AND col.attname = pair.column_name
                    JOIN pg_opclass opc ON opc.oid = i.indclass[0]
                    WHERE i.indrelid = tbl.oid AND i.indexrelid = idx.oid
                      AND idx.relnamespace = tbl.relnamespace AND idx.relowner = tbl.relowner
                      AND method.amname = 'btree' AND idx.relkind = 'i'
                      AND i.indisunique AND i.indisvalid AND i.indisready AND i.indislive AND i.indimmediate
                      AND i.indnkeyatts = 1 AND i.indnatts = 1 AND i.indkey[0] = col.attnum
                      AND i.indpred IS NULL AND i.indexprs IS NULL
                      AND col.attnotnull AND NOT col.attisdropped AND i.indcollation[0] = col.attcollation
                      AND opc.opcnamespace = 'pg_catalog'::regnamespace AND opc.opcdefault
                      AND (
                          (col.atttypid = 'uuid'::regtype AND opc.opcname = 'uuid_ops')
                          OR (col.atttypid = 'varchar'::regtype AND opc.opcname = 'text_ops')
                      );

                    IF COALESCE(idx_valid, FALSE) IS NOT TRUE THEN
                        RAISE EXCEPTION
                            'Retained unique index % is missing or invalid for %.% (%). Restore an equivalent full unique index before retrying.',
                            pair.idx_name, target_schema, pair.tbl_name, pair.column_name;
                    END IF;

                    IF NOT restore_missing THEN
                        SELECT c.oid, c.conindid INTO old_constraint
                        FROM pg_constraint c
                        JOIN pg_index old_idx ON old_idx.indexrelid = c.conindid
                        JOIN pg_index retained ON retained.indexrelid = index_oid
                        WHERE c.conrelid = table_oid AND c.conname = pair.constraint_name
                          AND c.contype = 'u' AND NOT c.condeferrable AND c.convalidated
                          AND c.conindid <> index_oid AND cardinality(c.conkey) = 1
                          AND c.conkey[1] = retained.indkey[0]
                          AND old_idx.indclass = retained.indclass AND old_idx.indcollation = retained.indcollation;

                        IF NOT FOUND OR EXISTS (
                            SELECT FROM pg_constraint fk
                            WHERE fk.contype = 'f' AND fk.conindid = old_constraint.conindid
                        ) THEN
                            RAISE EXCEPTION 'Cannot safely remove constraint % on %.%: definition or dependencies differ.',
                                pair.constraint_name, target_schema, pair.tbl_name;
                        END IF;
                    END IF;
                END LOOP;
            END
            $step5_schema_guard$;
            """
        )
    )


def upgrade() -> None:
    _lock_uniqueness_tables()
    _verify_retained_indexes(restore_missing=False)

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
    _lock_uniqueness_tables()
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
