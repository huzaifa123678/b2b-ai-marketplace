# Stage 3C — Bulk Orders & Atomic Inventory Reservation Report

**Branch:** `stage3c-orders-inventory` (branched from verified `main` @ `37b9defb28163be39a48ed3777806c16194ab7ac`)
**Methodology:** Spec-Driven Development + Strict TDD (Red → Green → Refactor)
**Status:** Ready for Independent Codex Review (NOT merged into `main`)

---

## 1. Delivered Scope

### Backend Domain, Database & Reversible Migration (`0009_stage3c_orders`)
- **Model (`backend/app/models/order.py`):**
  - `Order` table (`orders`) with immutable commercial snapshots (`product_name_snapshot`, `product_sku_snapshot`, `unit_of_measure_snapshot`, `ordered_quantity`, `unit_price_pkr`, `total_price_pkr`, `currency='PKR'`, `delivery_lead_time_days`).
  - Reservation tracking fields (`inventory_record_id`, `reserved_quantity`, `reservation_status` ∈ `{RESERVED, RELEASED, NOT_APPLICABLE}`, `reserved_at`, `reservation_released_at`).
  - Lifecycle fields (`status` ∈ `{CONFIRMED, CANCELLED}`, `confirmed_at`, `cancelled_at`, `cancelled_by_role`, `cancellation_reason`, `idempotency_key`).
  - Database constraints: `UNIQUE (order_number)`, `UNIQUE (quotation_id)` (1-to-1 order-per-accepted-quotation guard), partial `UNIQUE (buyer_id, idempotency_key) WHERE idempotency_key IS NOT NULL`, `ON DELETE RESTRICT` foreign keys, positive price/quantity/lead-time `CHECK` constraints, and zero duplicate constraints (verified zero `alembic.autogenerate.compare_metadata` drift).
- **Migration (`backend/alembic/versions/0009_stage3c_orders.py`):**
  - `down_revision = "0008_stage3b_multi_supplier"`.
  - Pure SQL/DDL compatible with online execution, offline `--sql` generation, and non-public schemas.
  - Safe `downgrade()` acquires `LOCK TABLE orders, inventory_records IN ACCESS EXCLUSIVE MODE;` (matching global lock order) and restores all active `CONFIRMED` + `RESERVED` order quantities back into `inventory_records.available_quantity` before dropping `orders`.
- **Service (`backend/app/services/order_service.py`) & Inventory Hardening (`backend/app/services/marketplace_service.py`):**
  - Deterministic global lock order: `Product` → `Quotation` → `Order` → `InventoryRecord` (acyclic / deadlock-free across Stage 2/3A/3B/3C).
  - Non-locking tenant ownership pre-checks (`404`/`403`) before acquiring row locks.
  - Server-side commercial snapshot derivation strictly from the locked `ACCEPTED` quotation; client-submitted price/quantity/status fields rejected (`extra="forbid"` → `422`).
  - Atomic catalog-backed inventory reservation (`available_quantity -= qty`, `reserved_quantity += qty`) when `quotation.supplier_id == product.supplier_id`. Insufficient stock rolls back cleanly with `HTTP 409`.
  - Documented multi-supplier policy: when an invited competing supplier (`quotation.supplier_id != product.supplier_id`) wins an RFQ, `product.supplier_id`'s inventory is untouched and the order records `reservation_status="NOT_APPLICABLE"`, `reserved_quantity=0`.
  - Safe idempotent retries via `Idempotency-Key` header (`201 Created` on first creation, `200 OK` on identical replay, `409 Conflict` on cross-quotation reuse or mismatched delivery/notes parameters).
  - Atomic single-release cancellation (`BUYER` or `SUPPLIER`) transitioning `CONFIRMED → CANCELLED` and `RESERVED → RELEASED`, preventing double-release under concurrent cancellations.
  - Hardened supplier inventory updates (`update_product_inventory`, `update_supplier_product`) with `InventoryRecord FOR UPDATE` locking and capacity guard (`available + reserved <= 100,000,000`), keeping `reserved_quantity` uneditable by suppliers.
  - Added `order_id` and `order_number` (batch-fetched without N+1 queries) to `QuotationDetailResponse`.
  - Added `"Idempotency-Key"` to FastAPI `CORSMiddleware` `allow_headers` (caught and verified via live Chrome Playwright E2E + CORS preflight regression test).
  - Structured allowlisted logging on `app.order` (`order_placed`, `order_cancelled`) with `"order_id"` added to `ALLOWED_STRUCTURED_LOG_FIELDS`.

### Backend API Endpoints
- **Buyer:**
  - `POST /api/v1/buyer/quotations/{quotation_id}/orders` (`201 Created` / `200 OK` on matching idempotent replay)
  - `GET /api/v1/buyer/orders` (status filter + deterministic `(created_at DESC, id DESC)` pagination)
  - `GET /api/v1/buyer/orders/{order_id}`
  - `POST /api/v1/buyer/orders/{order_id}/cancel`
- **Supplier:**
  - `GET /api/v1/supplier/orders`
  - `GET /api/v1/supplier/orders/{order_id}`
  - `POST /api/v1/supplier/orders/{order_id}/cancel`
- **Admin:**
  - `GET /api/v1/admin/orders` (read-only platform oversight)

### Frontend Workflows
- **`BuyerQuotationsPage.tsx`:** Inline **Place Bulk Order** confirmation panel on `ACCEPTED` quotations without an order (displays frozen PKR terms, optional delivery city/address/notes, generates a stable per-draft `Idempotency-Key` reused on unchanged retries and rotated on payload edits, never shows success before backend commit, refreshes on `409` conflict), and **Order Placed (`ORD-...`) → View Order** badge once created.
- **`BuyerOrdersPage.tsx` (`/buyer/orders`) & `SupplierOrdersPage.tsx` (`/supplier/orders`):** Status filter tabs (`All Orders`, `Confirmed`, `Cancelled`), pagination, sequence-guarded fetches, error-clears-stale-cards protection, reservation status badges, and per-order inline cancellation with `409` invalidation and silent refresh.
- **`SupplierInventoryPage.tsx`:** Added read-only **Reserved Qty** column showing reserved stock locked by confirmed orders alongside editable `Available Qty`.
- **Navigation & Routing:** Added `/buyer/orders` and `/supplier/orders` `ProtectedRoute` entries in `App.tsx`, navbar links in `Navbar.tsx`, and quick links on `BuyerDashboardPage.tsx` & `SupplierDashboardPage.tsx`.

---

## 2. Fix Round 1 — Resolution of All Six Independent Codex Findings

1. **P1 — PostgreSQL Deadlock During Order Placement (`SQLSTATE 40P01`):**
   - **Root Cause:** Supplier inventory edits locked `Product (FOR UPDATE)` → `InventoryRecord (FOR UPDATE)`, while `place_buyer_order` locked `Quotation (FOR UPDATE)` → `InventoryRecord (FOR UPDATE)` without locking `Product`, so `INSERT INTO orders` acquired PostgreSQL's implicit FK `FOR KEY SHARE` on `Product` in reverse order.
   - **Fix:** Enforced deterministic lock ordering `Product (FOR SHARE via with_for_update(read=True))` → `Quotation (FOR UPDATE)` → `InventoryRecord (FOR UPDATE)` in `order_service.py` (and added `Product FOR UPDATE` in `admin_update_product_moderation` in `marketplace_service.py`). `FOR SHARE` serializes cleanly with `Product FOR UPDATE` edits while remaining compatible with concurrent `FOR KEY SHARE` / `FOR SHARE` readers (no new deadlock cycles).
2. **P2 — Deactivated Product Ordering:**
   - **Root Cause:** `place_buyer_order` checked `product.is_admin_suspended` without checking `product.is_active` under the `Product` lock.
   - **Fix:** Revalidates `not product.is_active` for catalog-backed orders and `product.is_admin_suspended` for all orders under the held `Product FOR SHARE` lock (returning `HTTP 409 Conflict`), evaluated *after* checking existing valid `Idempotency-Key` replays so existing replays remain `200 OK` without touching stock.
3. **P2 — Migration `0009` Order & Idempotency History Preservation:**
   - **Root Cause:** `0009_stage3c_orders.py` dropped `orders` on downgrade without archiving order/idempotency history, allowing a previously cancelled order's `Idempotency-Key` to create a new `CONFIRMED` order after `0009 → 0008 → 0009`.
   - **Fix:** Populated downgrades archive all rows into `<current_schema>.orders_0009_archive` under `LOCK TABLE orders, inventory_records IN ACCESS EXCLUSIVE MODE` before restoring active reservations and dropping `orders` (empty downgrades create no archive table). Re-upgrade (`0008 → 0009`) atomically validates parent integrity and stock capacity, re-reserves active `CONFIRMED + RESERVED` stock, restores every archived order row with exact IDs/snapshots/status history/idempotency keys, and drops the archive table.
4. **P2 — Reservation Accounting Corruption:**
   - **Root Cause:** Both `_cancel_order_locked` (`min(order.reserved_quantity, inv.reserved_quantity)`) and `0009` downgrade (`GREATEST(0, ...)`) silently clamped short `inventory_records.reserved_quantity` balances and still marked orders `CANCELLED / RELEASED`.
   - **Fix:** Removed all silent clamping in both `_cancel_order_locked` and `0009_stage3c_orders.py`. Inconsistent reservation metadata, missing `inventory_records`, short `reserved_quantity < order.reserved_quantity`, or capacity overflow now abort atomically (`HTTP 409` in API; `RAISE EXCEPTION` in online and offline `--sql` migrations) without mutating stock or order status.
5. **P2 — Incorrect Buyer Reservation Message:**
   - **Root Cause:** `BuyerQuotationsPage` unconditionally stated `"Available catalog stock will be atomically reserved upon confirmation."` even for invited external-supplier quotations where reservation is `NOT_APPLICABLE`.
   - **Fix:** Exposed `is_catalog_backed` on `QuotationDetailResponse` and updated `BuyerQuotationsPage.tsx` pre-confirmation and post-confirmation copy to explicitly distinguish catalog-backed stock reservation (reserved only after successful backend confirmation) vs external supplier fulfillment (`NOT_APPLICABLE`, 0 catalog units reserved) and accurately qualify indeterminate quotes.
6. **P3 — Direct `View Order` Navigation:**
   - **Root Cause:** `View Order` linked to `/buyer/orders`, forcing buyers onto page 1 of the list instead of the specific order.
   - **Fix:** Linked `View Order` directly to `/buyer/orders/:orderId`, added `/buyer/orders/:orderId` and `/supplier/orders/:orderId` protected routes in `App.tsx`, and updated `BuyerOrdersPage.tsx` and `SupplierOrdersPage.tsx` to fetch deep-linked orders directly via `GET /buyer/orders/{order_id}` / `GET /supplier/orders/{order_id}` (working beyond page 1 with full backend RBAC enforcement).

---

## 3. Fix Round 2 — Resolution of All Three Codex P2 Findings

1. **P2 — Migration `0009` Transaction Isolation Guard (`READ COMMITTED` Required):**
   - **Root Cause:** Under `REPEATABLE READ` (or `SERIALIZABLE`), PostgreSQL freezes the transaction snapshot on the first statement, so after `LOCK TABLE orders, inventory_records IN ACCESS EXCLUSIVE MODE` waits for a concurrent writer to commit, `CREATE TABLE orders_0009_archive AS SELECT * FROM orders` still reads the stale snapshot and silently omits the newly committed order before `DROP TABLE orders`.
   - **Fix:** Added a pre-mutation isolation check (`current_setting('transaction_isolation') <> 'read committed'`) at the start of `0009` `downgrade()` and before archive restoration in `upgrade()` (without altering transaction isolation mid-transaction). Unsupported isolation levels abort atomically before changing any data or schema; under `READ COMMITTED`, PostgreSQL establishes fresh per-statement snapshots after acquiring `ACCESS EXCLUSIVE` locks, preserving all committed orders.
2. **P2 — Aggregate Reservation Accounting Validation:**
   - **Root Cause:** Cancellation only verified `inv.reserved_quantity >= order.reserved_quantity` for the single cancelled order, missing aggregate shortfalls or excesses across multiple active orders sharing the same `InventoryRecord`.
   - **Fix:** Under `Order (FOR UPDATE)` → `InventoryRecord (FOR UPDATE)`, `_cancel_order_locked` now computes `SUM(Order.reserved_quantity)` across all active `CONFIRMED + RESERVED` orders for that `inventory_record_id` and requires exact equality `inv.reserved_quantity == aggregate_active_reserved`, rejecting shortfalls or excesses atomically with `HTTP 409`. Applied matching `FULL OUTER JOIN` aggregate accounting validation in `0009` `downgrade()` (also rejecting orphaned `reserved_quantity > 0`) and clean `reserved_quantity = 0` validation before archive restoration in `upgrade()`.
3. **P2 — Accurate Idempotent Replay Feedback (`BuyerQuotationsPage.tsx`):**
   - **Root Cause:** `handleConfirmPlaceOrder` unconditionally rendered `"Order ... confirmed ..."` and fell through to external-fulfillment text whenever `reservation_status !== "RESERVED"`, misreporting a replayed `CANCELLED` + `RELEASED` catalog order as a newly confirmed external-fulfillment order.
   - **Fix:** Added `formatOrderPlacementFeedback(order)` inspecting `order.status` first (`CANCELLED` vs `CONFIRMED`) and handling `RESERVED`, `RELEASED`, and `NOT_APPLICABLE` explicitly, rendering replayed `CANCELLED` orders with `AlertBanner` `variant="info"` and truthful release/cancellation wording.

---

## 4. Fix Round 3 — Resolution of Remaining Migration `0009` Defects

1. **P2 — Orphaned Reserved Inventory During Restoration:**
   - **Root Cause:** `0009` `upgrade()` archive restoration previously checked `ir.reserved_quantity <> 0` only on `inventory_records` joined to archived active orders, missing orphaned positive `reserved_quantity` balances on unrelated `inventory_records` rows.
   - **Fix:** Inside `0009` `upgrade()`, after acquiring `ACCESS EXCLUSIVE` locks, validated **ALL** `inventory_records` rows in `current_schema()` have clean baseline `reserved_quantity = 0` before re-applying archived active reservations (and also verified `reserved_quantity = 0` on fresh non-archive upgrades), aborting atomically without dropping `orders_0009_archive` or mutating stock if any orphaned balance exists.
2. **P3 — Isolation Guard Runs After DDL Begins:**
   - **Root Cause:** In `0009` `upgrade()`, `CREATE TABLE orders` and index creation ran before the archive-aware `READ COMMITTED` check, causing FK lock waits/timeouts on `quotations` under `REPEATABLE READ` or `SERIALIZABLE` instead of immediate isolation rejection.
   - **Fix:** Moved the archive-aware `READ COMMITTED` check (`to_regclass(format('%I.orders_0009_archive', current_schema())) IS NOT NULL AND current_setting('transaction_isolation') <> 'read committed'`) to the very start of `upgrade()`, before `CREATE TABLE orders` or any DDL/data mutation, rejecting unsupported isolation levels immediately and atomically in both online and offline `--sql` execution.

---

## 5. Fix Round 4 — Unconditional Pre-DDL Isolation Guard on No-Archive Upgrade Path

- **P2 — No-Archive Migration Isolation Safety ([0009_stage3c_orders.py](file:///c:/Users/Huzai/OneDrive/Desktop/b2b-ai-marketplace/backend/alembic/versions/0009_stage3c_orders.py)):**
  - **Root Cause:** The pre-DDL `READ COMMITTED` guard in `upgrade()` previously gated on `to_regclass(v_archive) IS NOT NULL`. On a fresh/no-archive `0008 → 0009` upgrade under `REPEATABLE READ` or `SERIALIZABLE`, a snapshot frozen before locking `inventory_records` could miss a concurrent inventory writer committing an orphaned `reserved_quantity > 0`.
  - **Fix:** Made the pre-DDL `READ COMMITTED` check (`current_setting('transaction_isolation') <> 'read committed'`) unconditional at the very beginning of `upgrade()` (before any DDL, lock, or snapshot-producing query) so BOTH archive and no-archive upgrade paths reject `REPEATABLE READ` and `SERIALIZABLE` immediately and atomically in online and offline `--sql` execution.

---

## 6. Verification Summary

- **Fix Round 4 TDD Red Phase (Before Fix):**
  - `pytest tests/test_stage3c_fix_round3_independent.py` → `2 passed` (`READ COMMITTED` online/offline), `4 failed` (`REPEATABLE READ` & `SERIALIZABLE` online/offline committed `0009` with concurrent orphaned `reserved_quantity=10`).
- **Stage 3C Backend Suites:** `41/41 PASSED` (`15/15` in `test_stage3c_orders.py` + `10/10` unchanged in `test_stage3c_independent_review.py` + `8/8` unchanged in `test_stage3c_fix_round1_independent.py` + `2/2` unchanged in `test_stage3c_fix_round2_independent.py` + `6/6` unchanged in `test_stage3c_fix_round3_independent.py`).
- **Full Backend Regression (`pytest`):** `191/191 PASSED` across 24 test files.
- **Alembic Isolated Test DB Round-Trip:** `upgrade head → downgrade base → upgrade head → current` → `0009_stage3c_orders (head)` + `READ COMMITTED` / `REPEATABLE READ` / `SERIALIZABLE`, archive & no-archive, online & offline, and non-public schema checks passing.
- **Frontend Vitest (`npm test -- --run`):** `13 test files, 72/72 PASSED`.
- **Frontend Build (`npm run build`):** `tsc -b && vite build` succeeded with 0 errors.
- **Full Playwright Chrome E2E (`7/7 PASSED`):** All Stages 1, 2, 3A, 3B, and `stage3c_orders.spec.ts` passed against live FastAPI + PostgreSQL + Vite with verified zero-query / zero-secret Uvicorn logs.

---

## 7. Known Pre-Existing Risk (Tracked & Open)

- **Stage 3B Migration 0008 Concurrency P2 Defect — GitHub Issue `#3`:**
  - Link: `https://github.com/huzaifa123678/b2b-ai-marketplace/issues/3`
  - Status: **OPEN** (explicitly documented, preserved, and NOT closed by Stage 3C).
  - Production Policy: Do **not** execute migration `0008` downgrade against live data while Issue `#3` remains open.

---

## 8. Scope Boundaries Respected

- No PR created or merged into `main`.
- No Stage 3D (shipment tracking), payment gateway, or AI features added.
- `main`, `setup-local-browser-demo`, and all 6 pre-existing untracked Stage 2 reports in `docs/` remain untouched.
