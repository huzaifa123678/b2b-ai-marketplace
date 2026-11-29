# Hardening Step 1 — Database Schema, Concurrency & Alembic Migration Audit

**Audit Baseline Branch:** `stage3d-stage4-dashboards` (`b3e4c0c91bf215a99971154eb79a3ff7e0ee693d`)  
**Application Tables:** `15` (+ `alembic_version`)  
**Alembic Revisions:** `10` linear revisions (`0001_stage1_foundation` -> `0010_stage3d_order_tracking`)  
**Database Engine:** PostgreSQL (`postgresql+psycopg`, `pool_pre_ping=True`, `hide_parameters=True`)

---

## 1. SQLAlchemy Models & PostgreSQL Constraints Inventory

All ORM models inherit `Base` (`backend/app/db/base.py:17-18`, naming convention `NAMING_CONVENTION` at `L8-L14`), and all tables except `revoked_tokens` and `order_status_events` include `TimestampMixin` (`created_at`, `updated_at` `TIMESTAMPTZ NOT NULL DEFAULT now()`).

| # | Table (`backend/app/models/...`) | Primary Key | Foreign Keys (`ondelete`) | Check / Exclusion Constraints | Unique Constraints & Unique Indexes | Secondary Indexes |
|---|---|---|---|---|---|---|
| 1 | `roles` (`role.py`) | `id` (`SERIAL`) | None | None | `ix_roles_name` (`UNIQUE (name)`) + redundant DB `uq_roles_name` | — |
| 2 | `users` (`user.py`) | `id` (`UUID`) | `role_id -> roles.id (RESTRICT)` | None | `ix_users_email` (`UNIQUE (email)`) + redundant DB `uq_users_email` | `ix_users_role_id` |
| 3 | `buyer_profiles` (`buyer_profile.py`) | `id` (`UUID`) | `user_id -> users.id (CASCADE)` | None | `ix_buyer_profiles_user_id` (`UNIQUE (user_id)`) + redundant DB `uq_buyer_profiles_user_id` | — |
| 4 | `supplier_profiles` (`supplier_profile.py`) | `id` (`UUID`) | `user_id -> users.id (CASCADE)` | None *(note: `verification_status` has no DB `CHECK` constraint)* | `uq_supplier_profiles_registration_number` (`registration_number`), `ix_supplier_profiles_user_id` (`UNIQUE (user_id)`) + redundant DB `uq_supplier_profiles_user_id` | `ix_supplier_profiles_company_name`, `ix_supplier_profiles_city`, `ix_supplier_profiles_country` |
| 5 | `revoked_tokens` (`revoked_token.py`) | `id` (`UUID`) | `user_id -> users.id (CASCADE)` | None | `ix_revoked_tokens_jti` (`UNIQUE (jti)`) + redundant DB `uq_revoked_tokens_jti` | `ix_revoked_tokens_user_id` *(missing `expires_at` index)* |
| 6 | `categories` (`category.py`) | `id` (`UUID`) | `parent_id -> categories.id (RESTRICT)` | None | `uq_categories_parent_name` (`parent_id, name` — **NULLs distinct!**), `ix_categories_slug` (`UNIQUE (slug)`) + redundant DB `uq_categories_slug` | `ix_categories_parent_id` |
| 7 | `products` (`product.py`) | `id` (`UUID`) | `supplier_id -> supplier_profiles.id (CASCADE)`, `category_id -> categories.id (RESTRICT)`, `subcategory_id -> categories.id (RESTRICT)` | `base_price_pkr > 0`, `min_order_quantity >= 1`, `currency = 'PKR'` | `uq_products_supplier_sku` (`supplier_id, sku`) | `ix_products_supplier_id`, `ix_products_category_id`, `ix_products_subcategory_id`, `ix_products_name`, `ix_products_is_active`, `ix_products_is_admin_suspended` |
| 8 | `inventory_records` (`inventory.py`) | `id` (`UUID`) | `product_id -> products.id (CASCADE)` | `available_quantity >= 0`, `reserved_quantity >= 0`, `low_stock_threshold >= 0` | `ix_inventory_records_product_id` (`UNIQUE (product_id)`) + redundant DB `uq_inventory_records_product_id` | — |
| 9 | `product_pricing_tiers` (`pricing_tier.py`) | `id` (`UUID`) | `product_id -> products.id (CASCADE)` | `min_quantity >= 1`, `max_quantity IS NULL OR max_quantity >= min_quantity`, `unit_price_pkr > 0`, **PostgreSQL GiST Exclusion:** `ex_pricing_tiers_no_overlap` (`product_id WITH =, int4range(min_quantity, max_quantity+1, '[)') WITH &&`) | `uq_pricing_tiers_product_min_qty` (`product_id, min_quantity`) | `ix_product_pricing_tiers_product_id` |
| 10 | `product_images` (`product_image.py`) | `id` (`UUID`) | `product_id -> products.id (CASCADE)` | `file_size_bytes > 0` | `uq_product_images_storage_filename` (`storage_filename`), `uq_product_images_product_sort_order` (`product_id, sort_order`), partial unique `ix_product_images_one_primary_per_product` (`product_id WHERE is_primary IS TRUE`) | `ix_product_images_product_id` |
| 11 | `rfqs` (`rfq.py`) | `id` (`UUID`) | `buyer_id -> buyer_profiles.id (RESTRICT)`, `supplier_id -> supplier_profiles.id (RESTRICT)`, `product_id -> products.id (RESTRICT)` | `requested_quantity >= 1`, `target_unit_price_pkr IS NULL OR target_unit_price_pkr > 0`, `currency = 'PKR'`, `status IN ('OPEN','QUOTED','ACCEPTED','DECLINED','CANCELLED','EXPIRED')` | `ix_rfqs_rfq_number` (`UNIQUE (rfq_number)`) | `ix_rfqs_buyer_id`, `ix_rfqs_supplier_id`, `ix_rfqs_product_id`, `ix_rfqs_status`, `ix_rfqs_buyer_status_created`, `ix_rfqs_supplier_status_created` |
| 12 | `rfq_invited_suppliers` (`rfq.py`) | `id` (`UUID`) | `rfq_id -> rfqs.id (CASCADE)`, `supplier_id -> supplier_profiles.id (RESTRICT)` | None | `ix_rfq_invited_suppliers_rfq_supplier` (`UNIQUE (rfq_id, supplier_id)`) | `ix_rfq_invited_suppliers_rfq_id`, `ix_rfq_invited_suppliers_supplier_id` |
| 13 | `quotations` (`quotation.py`) | `id` (`UUID`) | `rfq_id -> rfqs.id (RESTRICT)`, `buyer_id -> buyer_profiles.id (RESTRICT)`, `supplier_id -> supplier_profiles.id (RESTRICT)`, `product_id -> products.id (RESTRICT)` | `quoted_quantity >= 1`, `unit_price_pkr > 0`, `total_price_pkr > 0`, `currency = 'PKR'`, `delivery_lead_time_days BETWEEN 1 AND 365`, `status IN ('PENDING','ACCEPTED','REJECTED','WITHDRAWN','EXPIRED')` | `ix_quotations_quotation_number` (`UNIQUE`), partial unique `ix_quotations_one_pending_per_rfq_supplier` (`rfq_id, supplier_id WHERE status = 'PENDING'`), partial unique `ix_quotations_one_accepted_per_rfq` (`rfq_id WHERE status = 'ACCEPTED'`) | `ix_quotations_rfq_id`, `ix_quotations_buyer_id`, `ix_quotations_supplier_id`, `ix_quotations_product_id`, `ix_quotations_status`, `ix_quotations_buyer_status_created`, `ix_quotations_supplier_status_created` |
| 14 | `orders` (`order.py`) | `id` (`UUID`) | `quotation_id -> quotations.id (RESTRICT)`, `rfq_id -> rfqs.id (RESTRICT)`, `buyer_id -> buyer_profiles.id (RESTRICT)`, `supplier_id -> supplier_profiles.id (RESTRICT)`, `product_id -> products.id (RESTRICT)`, `inventory_record_id -> inventory_records.id (RESTRICT)` | `ordered_quantity >= 1`, `reserved_quantity BETWEEN 0 AND ordered_quantity`, `unit_price_pkr > 0`, `total_price_pkr > 0`, `currency = 'PKR'`, `delivery_lead_time_days BETWEEN 1 AND 365`, `status IN ('CONFIRMED','PROCESSING','SHIPPED','DELIVERED','CANCELLED')`, `reservation_status IN ('RESERVED','RELEASED','NOT_APPLICABLE')`, `cancelled_by_role IS NULL OR IN ('BUYER','SUPPLIER')` | `ix_orders_order_number` (`UNIQUE`), `ix_orders_quotation_id` (`UNIQUE`), partial unique `ix_orders_buyer_idempotency_key` (`buyer_id, idempotency_key WHERE idempotency_key IS NOT NULL`) | `ix_orders_rfq_id`, `ix_orders_buyer_id`, `ix_orders_supplier_id`, `ix_orders_product_id`, `ix_orders_inventory_record_id`, `ix_orders_status`, `ix_orders_buyer_status_created`, `ix_orders_supplier_status_created` |
| 15 | `order_status_events` (`order.py`) | `id` (`UUID`) | `order_id -> orders.id (RESTRICT)`, `actor_user_id -> users.id (SET NULL)` | `from_status IS NULL OR IN (...)`, `to_status IN (...)`, `actor_role IN ('BUYER','SUPPLIER','SYSTEM')` | None | `ix_order_status_events_order_id`, `ix_order_status_events_order_created` (`order_id, created_at`) |

---

## 2. Complete Alembic Revision Chain (`0001` -> `0010`)

| Revision ID | `down_revision` | File (`backend/alembic/versions/...`) | Upgrade Operations | Downgrade Behavior & Guards |
|---|---|---|---|---|
| `0001_stage1_foundation` | `None` | `0001_stage1_foundation.py` | Creates `roles` (seeds `BUYER`, `SUPPLIER`, `ADMIN`), `users`, `buyer_profiles`, `supplier_profiles`, `revoked_tokens` | Drops all 5 tables cleanly in reverse FK order |
| `0002_stage2_marketplace` | `0001_stage1_foundation` | `0002_stage2_marketplace.py` | Creates `categories` (seeds 4 parent + 9 subcategories), `products`, `inventory_records`, `product_pricing_tiers`, `product_images` | Drops all 5 Stage 2 tables cleanly |
| `0003_stage2_moderation` | `0002_stage2_marketplace` | `0003_stage2_moderation_and_invariants.py` | Adds `products.is_admin_suspended`, `admin_suspension_reason`; adds `uq_product_images_product_sort_order` & partial unique `ix_product_images_one_primary_per_product` | Drops added indexes, constraint, and columns |
| `0004_stage2_tier_excl` | `0003_stage2_moderation` | `0004_stage2_tier_excl.py` | `CREATE EXTENSION IF NOT EXISTS btree_gist;` + `ex_pricing_tiers_no_overlap` GiST exclusion constraint | `DROP CONSTRAINT IF EXISTS ex_pricing_tiers_no_overlap` *(leaves `btree_gist` extension installed)* |
| `0005_stage3a_rfqs` | `0004_stage2_tier_excl` | `0005_stage3a_rfqs.py` | Creates `rfqs` table, check constraints, and composite indexes | Drops `rfqs` indexes and table |
| `0006_stage3a_rfq_uniq_idx` | `0005_stage3a_rfqs` | `0006_stage3a_rfq_uniq_idx.py` | Drops duplicate `uq_rfqs_rfq_number` while retaining `ix_rfqs_rfq_number` | Re-creates `uq_rfqs_rfq_number` |
| `0007_stage3b_quotations` | `0006_stage3a_rfq_uniq_idx` | `0007_stage3b_quotations.py` | Creates `quotations` with single-active-per-RFQ partial unique index `ix_quotations_one_active_per_rfq` | Drops `quotations` indexes and table |
| `0008_stage3b_multi_supplier` | `0007_stage3b_quotations` | `0008_stage3b_multi_supplier.py` | Creates `rfq_invited_suppliers`, restores `<schema>.rfq_invited_suppliers_0008_archive` if present + backfills from `rfqs`/`quotations`, replaces single-active index with per-supplier pending + per-RFQ accepted indexes | Aborts if >1 `ACCEPTED` quote/RFQ; snapshots `rfq_invited_suppliers` to `<schema>.rfq_invited_suppliers_0008_archive` (**without table lock — Issue #3**); reconciles competing `PENDING` quotes to `WITHDRAWN`; restores `0007` index; drops `rfq_invited_suppliers` |
| `0009_stage3c_orders` | `0008_stage3b_multi_supplier` | `0009_stage3c_orders.py` | Enforces `READ COMMITTED` before DDL; creates `orders`; locks `orders`, `inventory_records`, `<schema>.orders_0009_archive` `IN ACCESS EXCLUSIVE MODE` (or `SHARE MODE` if no archive), validates `reserved_quantity = 0` baseline, re-reserves active stock, restores archived orders | Enforces `READ COMMITTED`; `LOCK TABLE orders, inventory_records IN ACCESS EXCLUSIVE MODE`; validates exact `reserved_quantity` accounting; archives `orders` to `<schema>.orders_0009_archive`; releases active reservations; drops `orders` |
| `0010_stage3d_order_tracking` | `0009_stage3c_orders` | `0010_stage3d_order_tracking.py` | Online `READ COMMITTED` check (`L26-L29`); adds 6 tracking columns on `orders`; expands `ck_orders_valid_status` to 5 states; creates `order_status_events`; backfills Stage 3C orders (**online mode only, `L87-L131`**) | SQL `DO $$` enforces `READ COMMITTED` + `LOCK TABLE orders IN SHARE ROW EXCLUSIVE MODE` + refuses downgrade if any order is in `PROCESSING`/`SHIPPED`/`DELIVERED`; drops `order_status_events` (**without archive**) and tracking columns |

---

## 3. Known Pre-Existing Defect (Tracked Separately — GitHub Issue #3)

### Issue #3 (P2): Migration `0008_stage3b_multi_supplier` Loses Concurrent Supplier Invitations During Populated Downgrade
- **GitHub Issue:** `https://github.com/huzaifa123678/b2b-ai-marketplace/issues/3` (**OPEN**)
- **Exact Code Location:** `backend/alembic/versions/0008_stage3b_multi_supplier.py:191-237` (archive `INSERT ... SELECT`) and `L302` (`op.drop_table("rfq_invited_suppliers")`).
- **Mechanism:**
  1. `downgrade()` runs under PostgreSQL default `READ COMMITTED` isolation without acquiring `LOCK TABLE <target_schema>.rfq_invited_suppliers IN SHARE MODE` (or `ACCESS EXCLUSIVE MODE`) before executing `SELECT ... FROM rfq_invited_suppliers` into `rfq_invited_suppliers_0008_archive` (`L222-L233`).
  2. A concurrent transaction (`POST /api/v1/buyer/rfqs/{rfq_id}/invite-suppliers` or `POST /api/v1/buyer/rfqs`) can commit a new `rfq_invited_suppliers` row *after* `0008`'s archive snapshot completes (`L233`) and *before* `op.drop_table("rfq_invited_suppliers")` (`L302`) acquires `ACCESS EXCLUSIVE`.
  3. `DROP TABLE` destroys that newly committed row, and a subsequent `0007 -> 0008` re-upgrade cannot recover unquoted invitations missing from `rfq_invited_suppliers_0008_archive`.
- **Operational Guardrail:** Do **NOT** run `alembic downgrade` past `0008_stage3b_multi_supplier` on any live/populated database until fixed and covered by a concurrent migration test.

---

## 4. Newly Discovered Database & Migration Issues (Step 1 Audit)

1. **[P2] Migration `0010_stage3d_order_tracking.py` Omits `READ COMMITTED` Guard and Stage 3C Audit Backfill in Offline (`--sql`) Mode (`L26-L29`, `L87-L131`):**
   - Unlike `0009` (and `0010` `downgrade()`), `0010` `upgrade()` checks `if conn is not None:` (`is_offline = context.is_offline_mode()`) in Python both for `_ensure_read_committed(conn)` and for backfilling `order_status_events` from pre-existing `orders`.
   - Running `alembic upgrade 0009_stage3c_orders:0010_stage3d_order_tracking --sql` generates SQL with **zero** `READ COMMITTED` check and **zero** `INSERT INTO order_status_events ... SELECT ... FROM orders` statements (contradicting `docs/STAGE3D_STAGE4_COMPLETION_REPORT.md:28`).
2. **[P3] Migration `0010_stage3d_order_tracking.py` Drops `order_status_events` Without Archiving on Downgrade (`L165-L167`):**
   - Even when all orders are `CONFIRMED` or `CANCELLED`, downgrading `0010 -> 0009` and re-upgrading `0009 -> 0010` permanently loses `actor_user_id` on `CONFIRMED`/`CANCELLED` events (re-backfilled as `NULL` / `'SYSTEM'`) and loses custom initial notes.
3. **[P2] Migration `0008_stage3b_multi_supplier.py` Lacks `READ COMMITTED` Transaction Isolation Guard (`L44-L302`):**
   - Unlike `0009` and `0010`, `0008` does not check `current_setting('transaction_isolation') = 'read committed'`; running `0008` under `REPEATABLE READ` / `SERIALIZABLE` could operate on a stale snapshot even after locks are added for Issue #3.
4. **[P2] Global `alembic check` Fails with 7 Stage 1/2 `UniqueConstraint` vs Unique `Index` Drift Operations:**
   - Migrations `0001` and `0002` created **both** `sa.UniqueConstraint` (`uq_*`) and `op.create_index(..., unique=True)` (`ix_*`) on 7 columns (`roles.name`, `users.email`, `buyer_profiles.user_id`, `supplier_profiles.user_id`, `revoked_tokens.jti`, `categories.slug`, `inventory_records.product_id`), whereas ORM `mapped_column(unique=True, index=True)` emits only the unique `Index`. (Migration `0006` fixed this only for `rfqs.rfq_number`.)
5. **[P3] ORM Check Constraint Double-Prefix Naming Mismatch & Missing GiST Declaration:**
   - `backend/app/db/base.py:11` defines `"ck": "ck_%(table_name)s_%(constraint_name)s"`, while models pass `CheckConstraint(..., name="ck_orders_...")`, producing doubled names (`ck_orders_ck_orders_...`) in `Base.metadata` versus single-prefixed names in Alembic migrations.
   - `ProductPricingTier` (`models/pricing_tier.py`) does not declare `ExcludeConstraint` `ex_pricing_tiers_no_overlap` from migration `0004`.
6. **[P2] PostgreSQL `UNIQUE (parent_id, name)` Allows Duplicate Top-Level Category Names (`0002:68`, `models/category.py:15`):**
   - Standard SQL `UNIQUE (parent_id, name)` treats `(NULL, 'Electronics & IT')` and `(NULL, 'Electronics & IT')` as distinct because `parent_id IS NULL` (missing partial unique index `WHERE parent_id IS NULL` or `NULLS NOT DISTINCT`).
7. **[P1] Permanent `InventoryRecord.reserved_quantity` Accumulation on `DELIVERED` Orders (`order_service.py:689-776`, `models/order.py:34-37`):**
   - `ck_orders_valid_reservation_status` allows only `('RESERVED', 'RELEASED', 'NOT_APPLICABLE')`. Delivered orders never transition to a consumed state and never decrement `inventory_records.reserved_quantity`.

---

## 5. Transactions, Row-Lock Ordering & Concurrency Invariants

### 5.1 Transaction Boundaries (`backend/app/db/session.py:19-32`)
- `SessionLocal` runs with `autoflush=False`, `autocommit=False`, `expire_on_commit=False` under PostgreSQL default `READ COMMITTED`.
- Each HTTP request gets one `Session` via `get_db()`, closed unconditionally in `finally: db.close()` (rolling back any uncommitted work on exception).
- Reference-number collision retries (`quotation_number`, `order_number`) use PostgreSQL `SAVEPOINT`s via `with db.begin_nested():` (`quotation_service.py:349`, `order_service.py:447`) so retrying a `quotation_number`/`order_number` collision preserves outer row locks (`RFQ`, `Product`, `Quotation`, `InventoryRecord`), while any other `IntegrityError` explicitly calls `db.rollback()` before raising `HTTPException(409)`.

### 5.2 Global Row-Lock Acquisition Order & Deadlock Analysis
Across all mutating services, explicit `SELECT ... FOR UPDATE` / `FOR SHARE` locks follow two strictly acyclic hierarchies:

1. **RFQ & Quotation Hierarchy (`RFQ -> Quotation`):**
   - `invite_suppliers_to_rfq` (`rfq_service.py:320`): `RFQ (FOR UPDATE)`
   - `cancel_buyer_rfq` (`rfq_service.py:429`): `RFQ (FOR UPDATE)` -> bulk `UPDATE quotations`
   - `decline_supplier_rfq` (`rfq_service.py:548`): `RFQ (FOR UPDATE)`
   - `submit_supplier_quotation` (`quotation_service.py:286`): `RFQ (FOR UPDATE)` -> `UPDATE/INSERT quotations`
   - `accept_buyer_quotation` / `reject_buyer_quotation` (`quotation_service.py:525-534`): `RFQ (FOR UPDATE)` -> `Quotation (FOR UPDATE)`
   - **Result:** Every mutation on an RFQ or its quotations locks the parent `RFQ` row **first**, guaranteeing zero lock-order inversions across concurrent submissions, cancellations, declines, acceptances, and rejections.

2. **Product, Order & Inventory Hierarchy (`Product -> Quotation -> Order -> InventoryRecord`):**
   - `update_supplier_product` / `update_product_inventory` / `upload_supplier_product_image` / `admin_update_product_moderation`: `Product (FOR UPDATE)` -> `[InventoryRecord (FOR UPDATE)]`
   - `place_buyer_order` (`order_service.py:285-300, 385-389`): `Product (FOR SHARE)` -> `Quotation (FOR UPDATE)` -> `InventoryRecord (FOR UPDATE)` -> `INSERT orders`
   - `cancel_buyer_order` / `cancel_supplier_order` (`order_service.py:901, 930, 803`): `Order (FOR UPDATE)` -> `InventoryRecord (FOR UPDATE)`
   - `start_supplier_order_processing` / `ship_supplier_order` / `deliver_supplier_order` (`order_service.py:618`): `Order (FOR UPDATE)`
   - **Result:**
     - Supplier product/stock edits (`Product FOR UPDATE -> InventoryRecord FOR UPDATE`) vs Buyer order placement (`Product FOR SHARE -> Quotation FOR UPDATE -> InventoryRecord FOR UPDATE`) serialize on `Product` **before** touching `InventoryRecord` — **deadlock-free** (verified by `test_supplier_stock_update_and_order_placement_do_not_deadlock`).
     - Order cancellation (`Order FOR UPDATE -> InventoryRecord FOR UPDATE`) vs Order placement (`Product -> Quotation -> InventoryRecord -> INSERT new Order`) never lock the same `Order` row — **deadlock-free**.
     - Order cancellation vs Supplier `process` on the same order both acquire `Order (FOR UPDATE)` first — **deadlock-free** (verified by `test_stage3d_concurrent_process_and_cancel_race_serializes_cleanly`).

### 5.3 Inventory Reservation & Idempotency Uniqueness Invariants
- **Reservation Invariant (Current Code):**
  `inventory_records.reserved_quantity == SUM(orders.reserved_quantity WHERE orders.inventory_record_id = inventory_records.id AND orders.status != 'CANCELLED' AND orders.reservation_status = 'RESERVED')`, enforced prior to every cancellation release (`order_service.py:814-832`) and during `0009` migration downgrade (`0009_stage3c_orders.py:322-340`). *(Requires Step 2+ design fix to transition delivered reservations out of `RESERVED`.)*
- **Order Idempotency Uniqueness:**
  Enforced at two layers:
  1. Application pre-check under `Quotation (FOR UPDATE)` lock (`order_service.py:320-340`).
  2. PostgreSQL partial unique index `ix_orders_buyer_idempotency_key` on `(buyer_id, idempotency_key) WHERE idempotency_key IS NOT NULL` (`0009_stage3c_orders.py:144-150`), scoped per buyer tenant so two different buyers using the same `Idempotency-Key` string never collide or leak across tenants, while concurrent same-buyer replays catch `IntegrityError` (`order_service.py:463-483`) and deterministically replay `200 OK` if `(quotation_id, delivery_city, delivery_address, buyer_notes)` match or `409 Conflict` if they differ.
