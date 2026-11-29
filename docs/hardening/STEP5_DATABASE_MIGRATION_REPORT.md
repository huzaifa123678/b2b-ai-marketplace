# Hardening Step 5 of 8 — Database and Migration Hardening Report

## 1. Baseline and Prior Step Approval Status

| Item | Verified Value |
| --- | --- |
| Repository | `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace` |
| Verified Step 4 baseline branch | `hardening-step4-rfq-orders` |
| Verified Step 4 local & remote HEAD | `9f0282c7d1d9f663c2d65ab179c647984432afc5` |
| Dedicated Step 5 branch | `hardening-step5-database` |
| Starting Alembic head | `0013_step3_category_collation` |
| New Alembic head | `0014_step5_db_schema_hardening` |
| Red-phase regression commit | `b548b59a54d3486d7497d5cad045ed8bdb4c1803` |
| Green implementation HEAD (verified local & origin) | `15e97705153da48490508f452b14683b2337100d` (initial Green commit `65a2a0333d4c3bd1a156c6a1346fdf49242b2e60`) |
| Step 2 approval status | **Pending** independent non-author security approval |
| Step 3 approval status | **Technical PASS** (same-author review limitation noted in `STEP4_RFQ_ORDERS_REPORT.md`) |
| Step 4 approval status | **Cross-model Technical PASS** (reviewed by a distinct model within shared conversation context; zero-shared-context independent approval remains pending) |
| GitHub Issue #3 status | **OPEN** (resolved in code & verified by concurrency regression; kept open until independently verified) |

All previous Step 1–4 fixes, tests, reports, demo scripts/assets, and business policies (including delivered catalog-backed orders retaining `RESERVED` stock) are preserved unchanged.

---

## 2. Database Integrity Verification Matrix

Direct PostgreSQL catalog inspection and database-level integration tests (`test_step5_database_hardening.py` and `test_step5_integrity_and_recovery.py`) verified all 15 application tables plus `alembic_version`:

| Area | Verified PostgreSQL Enforcement & Invariant | Verification Coverage |
| --- | --- | --- |
| **Primary keys** | Every table has an explicit `PRIMARY KEY` (`SERIAL`/`BIGSERIAL` on `roles`, `rate_limit_events`; `UUID` on all 13 business/auth tables; `VARCHAR(32)` on `alembic_version`). | Catalog inspection + all ORM/SQL suites |
| **Foreign keys & deletion semantics** | **RESTRICT** protects commercial & taxonomy records (`users.role_id`, `categories.parent_id`, `products.category_id`/`subcategory_id`, `rfqs.*`, `rfq_invited_suppliers.supplier_id`, `quotations.*`, `orders.*`, `order_status_events.order_id`). **CASCADE** cleans up owned child entities (`buyer_profiles.user_id`, `supplier_profiles.user_id`, `revoked_tokens.user_id`, `products.supplier_id`, `inventory_records.product_id`, `product_pricing_tiers.product_id`, `product_images.product_id`, `rfq_invited_suppliers.rfq_id`). **SET NULL** preserves audit events when an unreferenced actor user is deleted (`order_status_events.actor_user_id`). Every FK referencing column is now indexed. | `test_referential_integrity_cascade_restrict_set_null_and_historical_snapshots`, `test_all_foreign_key_referencing_columns_are_indexed` |
| **Unique constraints & unique indexes** | Single-column uniqueness enforced via `ix_roles_name`, `ix_users_email`, `ix_buyer_profiles_user_id`, `ix_supplier_profiles_user_id`, `uq_supplier_profiles_registration_number`, `ix_revoked_tokens_jti`, `ix_categories_slug`, `ix_inventory_records_product_id`, `uq_product_images_storage_filename`, `ix_rfqs_rfq_number`, `ix_quotations_quotation_number`, `ix_orders_order_number`, `ix_orders_quotation_id`. Composite/partial uniqueness enforced on `(supplier_id, sku)`, `(product_id, min_quantity)`, `(product_id, sort_order)`, `is_primary IS TRUE`, `(rfq_id, supplier_id)`, `PENDING` per `(rfq_id, supplier_id)`, `ACCEPTED` per `rfq_id`, and `(buyer_id, idempotency_key) WHERE idempotency_key IS NOT NULL`. | `test_db_uniqueness_enforced_across_all_seven_reconciled_columns`, Stage 1–4 suites |
| **Category normalized-name uniqueness** | Partial expression unique indexes `uq_categories_root_normalized_name` (`WHERE parent_id IS NULL`) and `uq_categories_child_parent_normalized_name` (`WHERE parent_id IS NOT NULL`) enforce case-insensitive, Unicode-whitespace-trimmed uniqueness per hierarchy level. | `test_db_check_not_null_exclusion_and_monetary_precision_constraints`, Step 3 suites |
| **NOT NULL & CHECK constraints** | Non-nullability enforced on all required columns (`email`, `password_hash`, `base_price_pkr`, `confirmed_at`, etc.). `CHECK` constraints enforce `available_quantity >= 0`, `reserved_quantity >= 0`, `low_stock_threshold >= 0`, `base_price_pkr > 0`, `min_order_quantity >= 1`, `ordered_quantity >= 1`, `reserved_quantity BETWEEN 0 AND ordered_quantity`, `delivery_lead_time_days BETWEEN 1 AND 365`, `currency = 'PKR'`, and valid lifecycle status enums on `rfqs`, `quotations`, `orders`, and `order_status_events`. | `test_db_check_not_null_exclusion_and_monetary_precision_constraints` |
| **Pricing tier exclusion constraint** | PostgreSQL `btree_gist` exclusion constraint `ex_pricing_tiers_no_overlap` (`product_id WITH =, int4range(min_quantity, max_quantity + 1, '[)') WITH &&`) blocks overlapping bounded and unbounded quantity tiers while allowing adjacent ranges (`[5, 49]` and `[50, 99]`). | `test_db_check_not_null_exclusion_and_monetary_precision_constraints`, `test_concurrent_pricing_tier_updates_and_failed_transaction_cleanup` |
| **Monetary precision & historical snapshots** | Prices use exact `Numeric(12, 2)` (`unit_price_pkr`, `base_price_pkr`) and `Numeric(14, 2)` (`total_price_pkr`) without binary float drift. Subsequent edits to `Product` (`name`, `sku`, `unit_of_measure`, `base_price_pkr`) leave historical `RFQ`, `Quotation`, and `Order` snapshots immutable. Delivered catalog-backed orders retain `RESERVED` stock per documented business policy. | `test_referential_integrity_cascade_restrict_set_null_and_historical_snapshots` |

---

## 3. Confirmed Defects, Severity, and Resolutions

| ID | Severity | Violated Invariant & Root Cause | Fix Implemented | Regression Test |
| --- | --- | --- | --- | --- |
| **S5-01 (Issue #3)** | **Medium (P2)** | `0008_stage3b_multi_supplier.py` `downgrade()` read `rfq_invited_suppliers` into `rfq_invited_suppliers_0008_archive` under `READ COMMITTED` without first locking `rfq_invited_suppliers`, only acquiring `ACCESS EXCLUSIVE` at `DROP TABLE` (`L302`). Concurrent invitation writes committing after the archive snapshot and before `DROP TABLE` were permanently destroyed across `0008 -> 0007 -> 0008`. In addition, neither `upgrade()` nor `downgrade()` enforced `READ COMMITTED` isolation. | Added pure SQL `READ COMMITTED` checks at the start of both `upgrade()` and `downgrade()` in `0008_stage3b_multi_supplier.py`, acquired `LOCK TABLE rfqs, rfq_invited_suppliers, quotations IN ACCESS EXCLUSIVE MODE` **before** quotation validation and archive snapshotting in `downgrade()`, and locked `rfqs, quotations, rfq_invited_suppliers` (plus the archive table when present) in `upgrade()`. | `test_issue3_0008_concurrent_invitation_writer_preserved_across_downgrade_and_reupgrade`, `test_0008_refuses_repeatable_read_isolation_on_upgrade_and_downgrade` |
| **S5-02** | **Medium (P2)** | Migrations `0001` and `0002` created both a `UniqueConstraint` (`uq_*`) and an identical unique B-tree `Index` (`ix_*`) on 7 single `NOT NULL` columns, maintaining 7 redundant B-tree indexes and causing `alembic check` / `compare_metadata` to fail with 7 drift operations. | Added migration `0014_step5_db_schema_hardening.py` which verifies in SQL (`READ COMMITTED`) that each retained `ix_*` index is `indisunique`, `indisvalid`, and `indisready` in the active schema before dropping the 7 redundant `uq_*` constraints (with full `downgrade()` restoration). Added `alembic check` to `.github/workflows/ci.yml`. | `test_seven_schema_differences_resolved_and_alembic_check_zero_drift`, `test_db_uniqueness_enforced_across_all_seven_reconciled_columns`, `test_migration_0014_populated_round_trip_and_missing_index_guard` |
| **S5-03** | **Medium (P2)** | `0010_stage3d_order_tracking.py` `upgrade()` gated both `_ensure_read_committed` and the Stage 3C `order_status_events` audit backfill behind `if conn is not None:`, omitting isolation enforcement and leaving pre-existing Stage 3C orders with zero status events when upgraded via offline `--sql` scripts. | Replaced the Python-only check and loop in `0010_stage3d_order_tracking.py` `upgrade()` with pure PostgreSQL `DO $$` (`READ COMMITTED` + `LOCK TABLE orders IN ACCESS EXCLUSIVE MODE`) and pure SQL `INSERT INTO order_status_events ... SELECT gen_random_uuid(), ... FROM orders`, preserving identical online and offline `--sql` behavior. | `test_0010_offline_sql_enforces_read_committed_and_backfills_stage3c_order_events` |
| **S5-04** | **Low (P3)** | `order_status_events.actor_user_id -> users.id (ON DELETE SET NULL)` was the sole unindexed foreign key across all 15 application tables, forcing a full-table `Seq Scan` on the append-only `order_status_events` log during user deletion or actor audit lookups. | Added `index=True` on `OrderStatusEvent.actor_user_id` in `backend/app/models/order.py` and created `ix_order_status_events_actor_user_id` in `0014_step5_db_schema_hardening.py`. | `test_all_foreign_key_referencing_columns_are_indexed`, `test_order_events_actor_fk_index_used_by_planner` |

---

## 4. Detailed Assessment of GitHub Issue #3 and Historical Compatibility

### Reproduction
In `test_issue3_0008_concurrent_invitation_writer_preserved_across_downgrade_and_reupgrade`, an isolated schema at `0008_stage3b_multi_supplier` held an active `RowExclusiveLock` from an uncommitted `INSERT INTO rfq_invited_suppliers` in Session W while `alembic downgrade 0007_stage3b_quotations` started in a worker thread. On the baseline code:
1. `0008.downgrade()` did not lock `rfq_invited_suppliers` before archiving, so its `INSERT ... SELECT` read only pre-existing rows while Session W was still uncommitted.
2. `0008.downgrade()` then blocked on `AccessExclusiveLock` at `DROP TABLE rfq_invited_suppliers`.
3. Once `pg_locks` confirmed the downgrade was waiting on Session W, Session W committed its invitation; `DROP TABLE` immediately woke up and destroyed the newly committed row.
4. Re-upgrading `0007 -> 0008` failed deterministically (`AssertionError: Concurrent supplier invitation committed before 0008 table drop was permanently lost!`).

### Resolution & Historical Revision Compatibility
Because Issue #3 occurs inside `0008.downgrade()`, a forward-only tip revision (`0014`) cannot intercept a rollback from `0008` to `0007` (`0014.downgrade()` has already completed before `0008.downgrade()` executes). Updating `0008_stage3b_multi_supplier.py` (and `0010_stage3d_order_tracking.py` for offline `--sql` parity) is 100% compatible with already-migrated databases at `0008`–`0013` because:
- Revision identifiers (`0008_stage3b_multi_supplier`, `0010_stage3d_order_tracking`), `down_revision` links, table structures, column types, constraints, and index definitions are completely unchanged.
- Databases already at `0013` upgrade cleanly to `0014` without replaying `0008` or `0010`, while any future rollback or fresh installation benefits from upfront `READ COMMITTED` + `ACCESS EXCLUSIVE` table locking.
- GitHub Issue #3 remains **OPEN** pending independent non-author verification.

---

## 5. Status of All Seven Schema Differences

| # | Table & Column | Dropped Redundant Constraint | Retained Unique Index | Semantics & Compatibility Analysis |
| --- | --- | --- | --- | --- |
| 1 | `buyer_profiles.user_id` | `uq_buyer_profiles_user_id` | `ix_buyer_profiles_user_id` | Single `NOT NULL` UUID column; immediate (non-deferrable); no inbound FK references (`fk_*` reference `buyer_profiles.id`). Identical enforcement; removes duplicate B-tree index. |
| 2 | `categories.slug` | `uq_categories_slug` | `ix_categories_slug` | Single `NOT NULL` `VARCHAR(140)`; immediate; no inbound FKs; `_is_category_slug_conflict` in `marketplace_service.py` already matches `ix_categories_slug`. |
| 3 | `inventory_records.product_id` | `uq_inventory_records_product_id` | `ix_inventory_records_product_id` | Single `NOT NULL` UUID; immediate; inbound FK `orders.inventory_record_id` references `inventory_records.id`, not `product_id`. |
| 4 | `revoked_tokens.jti` | `uq_revoked_tokens_jti` | `ix_revoked_tokens_jti` | Single `NOT NULL` `VARCHAR(64)`; immediate; `logout_user` uses `.on_conflict_do_nothing(index_elements=[RevokedToken.jti])`, which infers `ix_revoked_tokens_jti` directly. |
| 5 | `roles.name` | `uq_roles_name` | `ix_roles_name` | Single `NOT NULL` `VARCHAR(32)`; immediate; inbound FK `users.role_id` references `roles.id`, not `name`. |
| 6 | `supplier_profiles.user_id` | `uq_supplier_profiles_user_id` | `ix_supplier_profiles_user_id` | Single `NOT NULL` UUID; immediate; inbound FKs reference `supplier_profiles.id`, not `user_id`. |
| 7 | `users.email` | `uq_users_email` | `ix_users_email` | Single `NOT NULL` `VARCHAR(255)`; immediate; inbound FKs reference `users.id`, not `email`. |

**Verification:** Both `alembic check` (`No new upgrade operations detected.`, exit code `0`) and `compare_metadata(ctx, Base.metadata)` (`opts={"compare_type": True, "compare_server_default": True}`) now return **zero differences** across all 15 tables, and CI enforces `alembic check` on every push and pull request.

---

## 6. Transaction, Concurrency, and Migration Safety Audit

### Transaction & Lock-Ordering Audit
- **Request-scoped atomicity:** `get_db()` yields a single `READ COMMITTED` SQLAlchemy `Session` (`autoflush=False`, `autocommit=False`, `expire_on_commit=False`) and closes it unconditionally in `finally`. Savepoints (`db.begin_nested()`) isolate recoverable slug/reference-number collision retries without releasing outer row locks, while unhandled `IntegrityError`s roll back cleanly without leaking pooled connections (`test_concurrent_pricing_tier_updates_and_failed_transaction_cleanup`).
- **Acyclic lock hierarchies:**
  1. `RFQ (FOR UPDATE)` -> `Quotation (FOR UPDATE)` across RFQ invitations, cancellations, declines, quotation submissions, acceptances, and rejections.
  2. `Product (FOR UPDATE / FOR SHARE)` -> `Quotation (FOR UPDATE)` -> `InventoryRecord (FOR UPDATE)` -> `Order` across product/tier/stock updates and order placement; `Order (FOR UPDATE)` -> `InventoryRecord (FOR UPDATE)` across order cancellation and fulfillment transitions (`populate_existing=True` enforced in Step 4).

### Migration Chain Audit (`0001` -> `0014`) & Supported Deployment Procedures
- **Clean installation (`base -> 0014`):** Verified locally and in CI.
- **Upgrades from historical revisions (`0007 -> 0008`, `0009 -> 0010` online & `--sql`, `0012 -> 0013 -> 0014`):** Verified with populated data in isolated schemas.
- **Reversible data-preserving rollbacks (`0014 <-> 0013`, `0013 <-> 0012`, `0009 <-> 0008`, `0008 <-> 0007`):**
  - `0014 <-> 0013`: Non-destructive metadata/index alignment.
  - `0009 <-> 0008`: Archives `orders` into `<schema>.orders_0009_archive` and restores exact reservations under `READ COMMITTED` + `ACCESS EXCLUSIVE` locks (only permitted when no orders are in `PROCESSING`/`SHIPPED`/`DELIVERED`).
  - `0008 <-> 0007`: Archives `rfq_invited_suppliers` into `<schema>.rfq_invited_suppliers_0008_archive` and reconciles extra `PENDING` quotations to `WITHDRAWN` under `READ COMMITTED` + `ACCESS EXCLUSIVE` locks; aborts atomically if multiple `ACCEPTED` quotations exist per RFQ.
- **Explicitly Destructive / Development-Only Downgrade Paths (DO NOT RUN ON PRODUCTION DATA):**
  - `0010 -> 0009`: Refuses downgrade if any order is in `PROCESSING`/`SHIPPED`/`DELIVERED`, but drops `order_status_events` without archiving `actor_user_id` or custom notes on `CONFIRMED`/`CANCELLED` orders.
  - `0011 -> 0010`: Drops ephemeral `rate_limit_events`.
  - `0007 -> base` (`0007`, `0005`, `0002`, `0001`): Drops `quotations`, `rfqs`, catalog/inventory tables, and user/profile tables (`DROP TABLE`). Intended strictly for disposable test/CI round-trip verification; **never** execute `downgrade` below `0013` on production databases without a verified pre-migration `pg_dump` backup and maintenance window.
- **Supported Production Upgrade Procedure:**
  1. Capture a verified `pg_dump --format=custom` backup prior to schema changes.
  2. Ensure application database connection uses PostgreSQL `READ COMMITTED` isolation (default).
  3. Run `alembic upgrade head` (`0012`, `0013`, and `0014` require online connectivity to validate indexes/conflicts under table locks).
  4. Verify `alembic current` reports `0014_step5_db_schema_hardening (head)` and `alembic check` exits `0`.

---

## 7. Red and Green TDD Evidence

`backend/tests/test_step5_database_hardening.py` was committed separately in Red commit `b548b59a54d3486d7497d5cad045ed8bdb4c1803` and remained **byte-for-byte unchanged** (`git diff b548b59..15e9770 -- backend/tests/test_step5_database_hardening.py` is empty) in Green commit `15e97705153da48490508f452b14683b2337100d`.

| Deterministic Regression Test (`test_step5_database_hardening.py`) | Red (`b548b59`) | Green (`15e9770`) |
| --- | --- | --- |
| `test_issue3_0008_concurrent_invitation_writer_preserved_across_downgrade_and_reupgrade` | **FAILED** (concurrent invitation lost after `0008 -> 0007 -> 0008`) | **PASSED** |
| `test_0008_refuses_repeatable_read_isolation_on_upgrade_and_downgrade` | **FAILED** (`DID NOT RAISE Error` under `REPEATABLE READ`) | **PASSED** |
| `test_seven_schema_differences_resolved_and_alembic_check_zero_drift` | **FAILED** (7 `remove_constraint` drift items) | **PASSED** |
| `test_0010_offline_sql_enforces_read_committed_and_backfills_stage3c_order_events` | **FAILED** (skipped isolation check & `0` backfilled events in `--sql` mode) | **PASSED** |
| `test_all_foreign_key_referencing_columns_are_indexed` | **FAILED** (`order_status_events.('actor_user_id',)` unindexed) | **PASSED** |

---

## 8. Database Index Performance Evidence (`EXPLAIN ANALYZE`)

Executed `EXPLAIN (ANALYZE, BUFFERS)` on a disposable schema seeded with 100 users/profiles, 1,500 products & inventory records, 800 RFQs, 1,600 invitations, 1,000 quotations, 600 orders, 2,400 order status events, 1,000 revoked tokens, and 2,000 rate-limit events:

| Query Domain | Representative Query | Observed Plan & Timing | Assessment |
| --- | --- | --- | --- |
| **Authentication** | `revoked_tokens WHERE jti = ?` / `users WHERE email = ?` | `Index Scan using ix_revoked_tokens_jti` (`0.027 ms`, 3 buffers); `ix_users_email` unique B-tree index (`0.03 ms`) | Optimal; redundant duplicate `uq_*` indexes removed, halving unique-index write overhead on `users` & `revoked_tokens`. |
| **Product catalog** | Active/unsuspended products by category, `ORDER BY created_at DESC, id ASC LIMIT 12` | Hash join + top-N heapsort (`1.000 ms` across 1,500 products); selective supplier/subcategory filters use `ix_products_supplier_id` / `ix_products_subcategory_id` | Fast (`<=1 ms`); no speculative extra catalog indexes needed. |
| **Supplier products** | `products WHERE supplier_id = ? AND is_active IS TRUE ORDER BY created_at DESC, id DESC LIMIT 20` | `Bitmap Index Scan on ix_products_supplier_id` (`0.111 ms`, 2 index buffers) | Optimal. |
| **Categories** | Root/child normalized-name lookup & hierarchy lookup | Covered by `uq_categories_root_normalized_name`, `uq_categories_child_parent_normalized_name`, `ix_categories_parent_id`, and `ix_categories_slug` (`0.026 ms`) | Optimal; redundant `uq_categories_slug` removed. |
| **RFQs** | Buyer status page & Supplier primary + invited `OPEN` RFQs | `Bitmap Index Scan on ix_rfqs_buyer_status_created` (`0.074 ms`); `Index Scan using ix_rfqs_status` + `Bitmap Index Scan on ix_rfq_invited_suppliers_supplier_id` (`0.119 ms`) | Optimal. |
| **Quotations** | Buyer/Supplier status-filtered paginated list | `Bitmap Index Scan on ix_quotations_buyer_status_created` (`0.098 ms`, 2 index buffers) | Optimal. |
| **Orders & audit events** | Buyer/Supplier order status page; order timeline; `actor_user_id` FK lookup | `Bitmap Index Scan on ix_orders_buyer_status_created` (`0.042 ms`); `Bitmap Index Scan on ix_order_status_events_order_created` (`0.049 ms`); **`actor_user_id` improved from `Seq Scan` (36 buffers, 2,364 rows filtered) to `Index Scan using ix_order_status_events_actor_user_id`** | **Evidence-backed index added (`ix_order_status_events_actor_user_id`)**. |
| **Inventory** | `inventory_records WHERE product_id = ?` | `Index Scan using ix_inventory_records_product_id` (`0.015 ms`) | Optimal; redundant `uq_inventory_records_product_id` removed. |
| **Rate-limit events** | Sliding-window count `WHERE scope = ? AND bucket_key = ? AND expires_at > now()` | `Bitmap Index Scan on ix_rate_limit_events_scope_bucket_expires` (`0.065 ms`, 2 index buffers) | Optimal. |

---

## 9. Backup and Recovery Verification

Verified end-to-end backup and restoration on disposable schemas (`test_postgresql_pg_dump_and_pg_restore_preserves_schema_counts_revision_and_invariants`, executed on PostgreSQL 18 locally and PostgreSQL 16 in CI):
- **Schema & revision restoration:** All 16 tables (`alembic_version` + 15 application tables) restored cleanly at `0014_step5_db_schema_hardening` with `compare_metadata(ctx, Base.metadata) == []` (including byte-exact preservation of Unicode whitespace/line-separator literals in `uq_categories_*_normalized_name`).
- **Record counts & invariants:** Exact row counts matched pre-backup state across all 16 tables; `inventory_records.reserved_quantity` matched `SUM(orders.reserved_quantity)` for active `RESERVED` orders; GiST exclusion and unique indexes remained enforced post-restore.

### Documented Backup & Recovery Procedure (Credential-Free)
1. **Create compressed custom-format backup** (using matching PostgreSQL client major version, supplying connection URI via environment variable `PGURI` rather than command-line literals in shared environments):
   ```bash
   pg_dump --dbname="$PGURI" --format=custom --no-owner --no-privileges --file=backup_$(date -u +%Y%m%dT%H%M%SZ).dump
   ```
2. **Verify archive table of contents** before storage:
   ```bash
   pg_restore --list backup_<timestamp>.dump >/dev/null
   ```
3. **Restore into an isolated target database** with strict error halting:
   ```bash
   pg_restore --dbname="$RESTORE_PGURI" --clean --if-exists --no-owner --no-privileges --exit-on-error backup_<timestamp>.dump
   ```
4. **Post-restore verification:** Confirm `alembic current` equals the expected head (`0014_step5_db_schema_hardening`), `alembic check` returns `0`, and active inventory reservation totals reconcile (`reserved_quantity == SUM(active RESERVED orders)`). Note that uploaded product image files in `UPLOAD_DIR` must be backed up and restored alongside the PostgreSQL dump so `product_images.storage_filename` references remain consistent.

---

## 10. Full Verification Results

| Verification Check | Baseline | Step 5 Result |
| --- | --- | --- |
| **Backend Pytest** (isolated `TEST_DATABASE_URL` + temp `UPLOAD_DIR`) | 294 passed | **306 passed** (1 warning, `158.92s`) |
| **Frontend Vitest** | 138 passed | **138 passed** across 32 files (`45.97s`) |
| **Playwright Chrome E2E** (isolated DB + temp `UPLOAD_DIR`) | 9 passed | **9 passed** (`37.0s`) |
| **Total automated tests** | 441 | **453 passed** |
| **Alembic round-trip** (`upgrade head -> downgrade base -> upgrade head -> current`) | `0013` | **Passed** (`0014_step5_db_schema_hardening (head)`) |
| **Alembic schema-drift check** (`alembic check` & `compare_metadata`) | 7 diffs (nonzero) | **Passed** (`No new upgrade operations detected.`, `0` diffs) |
| **TypeScript (`npx tsc --noEmit`) & Vite build (`npm run build`)** | Passed | **Passed** (`1614` modules transformed) |
| **GitHub Actions CI (Green SHA `15e97705153da48490508f452b14683b2337100d`)** | — | **All 3 jobs passed** — [Run 46083192988](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/46083192988) (`Backend Migrations & Pytest` `3m10s`, `Frontend Vitest & Production Build` `1m21s`, `End-to-End Playwright Browser Tests` `1m45s`) |

---

## 11. Changed Files, Remaining Limitations, and Publication

### Changed Files
- `backend/alembic/versions/0008_stage3b_multi_supplier.py`
- `backend/alembic/versions/0010_stage3d_order_tracking.py`
- `backend/alembic/versions/0014_step5_db_schema_hardening.py`
- `backend/app/models/order.py`
- `backend/tests/test_step3_fix_round3.py` (fixture setup positioned at `0013` for `0013 <-> 0012` tests; all assertions unchanged)
- `backend/tests/test_step5_database_hardening.py` (Red-phase commit `b548b59`, unchanged in Green)
- `backend/tests/test_step5_integrity_and_recovery.py`
- `.github/workflows/ci.yml` (added `alembic check` gate)
- `docs/hardening/STEP5_DATABASE_MIGRATION_REPORT.md`

### Remaining Limitations
- **Delivered-stock reservation policy:** Catalog-backed orders in `DELIVERED` state intentionally retain `reservation_status = 'RESERVED'` and `inventory_records.reserved_quantity` until a separate business policy decision defines post-delivery stock consumption/reconciliation.
- **Online-only migrations (`0012`, `0013`) & table locks (`0008`, `0009`, `0010`, `0012`, `0013`):** Conflict-validating and archive-restoring migrations intentionally acquire `SHARE` / `ACCESS EXCLUSIVE` locks briefly under `READ COMMITTED` and block concurrent writes on the locked tables during migration execution; run migrations during controlled deployment windows.
- **Filesystem media backups:** `pg_dump` captures `product_images` metadata rows; physical image blobs in `UPLOAD_DIR` require coordinated filesystem/object-storage backup in production deployments.
- **Governance gates:** Step 2 independent security approval remains pending, and [GitHub Issue #3](https://github.com/huzaifa123678/b2b-ai-marketplace/issues/3) remains open pending independent verification of `0008`.

### Publication & HEAD Tracking
- Verified Green implementation local and remote HEAD prior to report commit: `15e97705153da48490508f452b14683b2337100d`
- Final report publication SHA on `hardening-step5-database` is resolved via `git log -1 --format=%H -- docs/hardening/STEP5_DATABASE_MIGRATION_REPORT.md` and verified in [Branch CI](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/workflows/ci.yml?query=branch%3Ahardening-step5-database).

Stopped for independent review.
