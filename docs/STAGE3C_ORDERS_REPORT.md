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

## 2. Verification Summary

- **TDD Red Phase (Verified Before Implementation):** `pytest tests/test_stage3c_orders.py` → `8 failed, 0 passed`.
- **Stage 3C Backend Suite (`tests/test_stage3c_orders.py`):** `9/9 PASSED` (lifecycle & snapshot immutability, price tampering/NUL/validation, insufficient stock rollback & reserved stock protection, CORS preflight + idempotency + duplicate prevention, RBAC/cross-tenant isolation + invited non-catalog supplier order, cancellation & double-release prevention, real multi-thread PostgreSQL concurrency races, tied-timestamp pagination + structured logging + Alembic zero-drift + offline `--sql`, populated `0009 -> 0008 -> 0009` stock restoration).
- **Full Backend Regression (`pytest`):** `159/159 PASSED`.
- **Alembic Isolated Test DB Round-Trip:** `upgrade head → downgrade base → upgrade head → current` → `0009_stage3c_orders (head)`.
- **Frontend Vitest (`npm test -- --run`):** `11 test files, 66/66 PASSED` (including 5 new Stage 3C UI & RBAC tests in `Stage3COrders.test.tsx`).
- **Frontend Build (`npm run build`):** `tsc -b && vite build` succeeded with 0 errors.
- **Full Playwright Chrome E2E (`7/7 PASSED`):** All Stages 1, 2, 3A, 3B, and new `stage3c_orders.spec.ts` passed against live FastAPI + PostgreSQL + Vite with verified zero-query / zero-secret Uvicorn logs.

---

## 3. Known Pre-Existing Risk (Tracked & Open)

- **Stage 3B Migration 0008 Concurrency P2 Defect — GitHub Issue `#3`:**
  - Link: `https://github.com/huzaifa123678/b2b-ai-marketplace/issues/3`
  - Status: **OPEN** (explicitly documented, preserved, and NOT closed by Stage 3C).
  - Production Policy: Do **not** execute migration `0008` downgrade against live data while Issue `#3` remains open.

---

## 4. Scope Boundaries Respected

- No PR created or merged into `main`.
- No Stage 3D (shipment tracking), payment gateway, or AI features added.
- `main`, `setup-local-browser-demo`, and all 6 pre-existing untracked Stage 2 reports in `docs/` remain untouched.
