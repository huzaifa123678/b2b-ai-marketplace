# Stage 3 Plan & Risk Review — RFQ, Quotations & Bulk Orders

**Project:** AI-Powered B2B E-Commerce & Supplier Marketplace  
**Branch:** `stage3-rfq-orders` (branched from `main` @ `f15f8d13c9342d32a3442c64f29f2e3a0086db49`)  
**Scope Exclusion:** No payment processing and no AI/ML features in Stage 3 (reserved for Stage 4/5).  
**Active Increment:** **Stage 3A — RFQ (Request for Quotation)** only. Stages 3B, 3C, and 3D are designed here for architectural continuity and will be implemented strictly in subsequent reviewed increments.

---

## 1. Increment Breakdown

| Increment | Scope | Database Migration | Status |
|---|---|---|---|
| **Stage 3A** | **RFQ Creation, Listing, Detail, Filtering & Lifecycle (Cancel / Decline)** | `0005_stage3a_rfqs` (`rfqs`) | **Active now** |
| **Stage 3B** | Supplier Quotations, Pricing Terms, Validity Windows & Buyer Comparison | `0006_stage3b_quotations` (`quotations`) | Planned (do not start yet) |
| **Stage 3C** | Bulk Order Placement (from Accepted Quotation or Direct Catalog), Atomic Stock Reservation | `0007_stage3c_orders` (`orders`) | Planned (do not start yet) |
| **Stage 3D** | Supplier Order Management (Accept/Process/Dispatch/Deliver) & Buyer Order Tracking Timeline | `0008_stage3d_order_tracking` (`order_status_history`) | Planned (do not start yet) |

---

## 2. End-to-End Business Workflows

### 2.1 Stage 3A — RFQ Workflow (Active)
1. **Buyer discovers a visible marketplace product** via `/marketplace` and opens `/marketplace/products/:productId`.
2. **Buyer submits an RFQ** (`POST /api/v1/buyer/rfqs`) specifying:
   - `product_id` (must pass Stage 2 public buyer-visibility criteria: `is_active=True`, `is_admin_suspended=False`, active category/subcategory, `available_quantity >= min_order_quantity` and `> 0`)
   - `requested_quantity` (strict positive integer `>= product.min_order_quantity`, `<= 10_000_000`)
   - `requirements` (detailed B2B specifications, packaging, quality, delivery instructions; 10–2000 chars)
   - optional `target_unit_price_pkr` (positive PKR decimal up to 2 decimal places)
   - optional `delivery_city`, `delivery_address`, `required_delivery_date` (today or future date, never in the past)
3. **Server enforces ownership & snapshots:**
   - Derives `buyer_id` strictly from authenticated `current_user.buyer_profile.id` (never trusts client-supplied buyer IDs).
   - Derives `supplier_id` strictly from `product.supplier_id`.
   - Captures immutable snapshots (`product_name_snapshot`, `product_sku_snapshot`, `unit_of_measure_snapshot`) so historical RFQs stay legible even if the supplier later edits or deactivates the product.
   - Generates a unique human-readable reference number (`RFQ-YYYYMMDD-XXXXXXXX`).
   - Initial status is always `OPEN`.
4. **Authorized Supplier views incoming RFQs** (`GET /api/v1/supplier/rfqs`, `GET /api/v1/supplier/rfqs/{rfq_id}`). Only RFQs where `rfq.supplier_id == current_supplier.id` are visible.
5. **Lifecycle transitions in Stage 3A:**
   - **Buyer cancels** own `OPEN` RFQ (`POST /api/v1/buyer/rfqs/{rfq_id}/cancel`) -> `CANCELLED` (sets `status_reason` and `closed_at`).
   - **Supplier declines** incoming `OPEN` RFQ (`POST /api/v1/supplier/rfqs/{rfq_id}/decline`) -> `DECLINED` (sets `status_reason` and `closed_at`).
   - Terminal states (`CANCELLED`, `DECLINED`) reject any further transition with `409 Conflict`.
6. **Admin oversight:** Platform administrators can inspect read-only platform RFQ overview (`GET /api/v1/admin/rfqs`) for operational visibility.

### 2.2 Planned Stage 3B–3D Workflows (Architecture Reference Only)
- **Stage 3B (Quotations):** Supplier submits a structured quotation against an `OPEN` (or `QUOTED` if counter-offering policy allows) RFQ with `quoted_unit_price_pkr`, `quoted_quantity`, `delivery_lead_time_days`, `valid_until`, and `terms`. Submitting the first quotation transitions the RFQ `OPEN -> QUOTED`. Buyer compares quotations side-by-side and accepts one (`QUOTATION: SUBMITTED -> ACCEPTED`, `RFQ: QUOTED -> ACCEPTED`) or rejects (`REJECTED`).
- **Stage 3C (Orders):** Accepting a quotation (or placing a direct bulk order) atomically locks `inventory_records` (`SELECT ... FOR UPDATE`), verifies `available_quantity >= quantity`, moves stock from `available_quantity` to `reserved_quantity`, calculates totals strictly server-side from locked pricing/quotation snapshots, and creates an `orders` record with status `PENDING_SUPPLIER_CONFIRMATION`.
- **Stage 3D (Order Tracking):** Supplier confirms (`CONFIRMED`), processes (`PROCESSING`), dispatches with courier/tracking details (`DISPATCHED`), and marks delivered (`DELIVERED`), recording immutable `order_status_history` audit entries visible on buyer and supplier tracking pages.

---

## 3. Roles, Permissions & Isolation Matrix

| Action / Resource | BUYER | SUPPLIER | ADMIN | Unauthenticated |
|---|:---:|:---:|:---:|:---:|
| Create RFQ (`POST /buyer/rfqs`) | Own profile only (`201`) | `403` | `403` | `401` |
| List own RFQs (`GET /buyer/rfqs`) | Own RFQs only (`200`) | `403` | `403` | `401` |
| View buyer RFQ detail (`GET /buyer/rfqs/{id}`) | Own RFQ (`200`), other buyer's (`403`), missing (`404`) | `403` | `403` | `401` |
| Cancel buyer RFQ (`POST /buyer/rfqs/{id}/cancel`) | Own `OPEN` RFQ (`200`), other buyer's (`403`), non-`OPEN` (`409`) | `403` | `403` | `401` |
| List incoming supplier RFQs (`GET /supplier/rfqs`) | `403` | Own incoming RFQs only (`200`) | `403` | `401` |
| View supplier RFQ detail (`GET /supplier/rfqs/{id}`) | `403` | Own incoming (`200`), other supplier's (`403`), missing (`404`) | `403` | `401` |
| Decline supplier RFQ (`POST /supplier/rfqs/{id}/decline`) | `403` | Own `OPEN` (`200`), other supplier's (`403`), non-`OPEN` (`409`) | `403` | `401` |
| List all RFQs (`GET /admin/rfqs`) | `403` | `403` | All RFQs read-only (`200`) | `401` |

---

## 4. Valid Status Transitions

### 4.1 `RFQStatus` State Machine
Defined states: `OPEN`, `QUOTED`, `ACCEPTED`, `DECLINED`, `CANCELLED`, `EXPIRED`.

| From State | To State | Actor | Stage | Notes |
|---|---|---|---|---|
| *(new)* | `OPEN` | `BUYER` | **3A** | Created against buyer-visible product |
| `OPEN` | `CANCELLED` | `BUYER` (owner) | **3A** | Terminal; sets `closed_at` & optional `status_reason` |
| `OPEN` | `DECLINED` | `SUPPLIER` (owner) | **3A** | Terminal; sets `closed_at` & optional `status_reason` |
| `OPEN` | `QUOTED` | `SUPPLIER` (owner) | 3B | Triggered when supplier submits quotation |
| `QUOTED` | `ACCEPTED` | `BUYER` (owner) | 3B | Triggered when buyer accepts quotation |
| `QUOTED` | `CANCELLED` | `BUYER` (owner) | 3B | Cancels RFQ and withdraws pending quotes |
| `OPEN` / `QUOTED` | `EXPIRED` | System | 3B | Optional expiry sweep |

**Stage 3A Enforcement:** Any attempt to cancel or decline an RFQ whose status is not `OPEN` returns `409 Conflict` without modifying the row.

### 4.2 Planned Quotation & Order State Machines (3B–3D Reference)
- **Quotation:** `SUBMITTED -> ACCEPTED | REJECTED | WITHDRAWN | EXPIRED`.
- **Order:** `PENDING_CONFIRMATION -> CONFIRMED -> PROCESSING -> DISPATCHED -> DELIVERED` (or `PENDING_CONFIRMATION | CONFIRMED -> CANCELLED` with atomic inventory release).

---

## 5. Database Schema Plan

### 5.1 Active Migration — `0005_stage3a_rfqs` (`rfqs` table)
Revision ID: `0005_stage3a_rfqs` (<= 32 chars, `down_revision = "0004_stage2_tier_excl"`).

| Column | Type | Constraints / Notes |
|---|---|---|
| `id` | `UUID` | Primary key (`uuid4`) |
| `rfq_number` | `VARCHAR(40)` | `NOT NULL`, `UNIQUE`, indexed (`RFQ-YYYYMMDD-XXXXXXXX`) |
| `buyer_id` | `UUID` | `FK -> buyer_profiles.id ON DELETE RESTRICT`, `NOT NULL`, indexed |
| `supplier_id` | `UUID` | `FK -> supplier_profiles.id ON DELETE RESTRICT`, `NOT NULL`, indexed |
| `product_id` | `UUID` | `FK -> products.id ON DELETE RESTRICT`, `NOT NULL`, indexed |
| `product_name_snapshot` | `VARCHAR(200)` | `NOT NULL` |
| `product_sku_snapshot` | `VARCHAR(80)` | `NULLABLE` |
| `unit_of_measure_snapshot` | `VARCHAR(40)` | `NOT NULL` |
| `requested_quantity` | `INTEGER` | `NOT NULL`, `CHECK (requested_quantity >= 1)` |
| `target_unit_price_pkr` | `NUMERIC(12, 2)` | `NULLABLE`, `CHECK (target_unit_price_pkr IS NULL OR target_unit_price_pkr > 0)` |
| `currency` | `VARCHAR(3)` | `NOT NULL`, default `'PKR'`, `CHECK (currency = 'PKR')` |
| `requirements` | `TEXT` | `NOT NULL` |
| `delivery_city` | `VARCHAR(100)` | `NULLABLE` |
| `delivery_address` | `TEXT` | `NULLABLE` |
| `required_delivery_date` | `DATE` | `NULLABLE` |
| `status` | `VARCHAR(20)` | `NOT NULL`, default `'OPEN'`, indexed, `CHECK (status IN ('OPEN','QUOTED','ACCEPTED','DECLINED','CANCELLED','EXPIRED'))` |
| `status_reason` | `TEXT` | `NULLABLE` |
| `closed_at` | `TIMESTAMPTZ` | `NULLABLE` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL`, server default `now()` |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL`, server default `now()` |

Composite indexes:
- `ix_rfqs_buyer_status_created (buyer_id, status, created_at)`
- `ix_rfqs_supplier_status_created (supplier_id, status, created_at)`

### 5.2 Planned Future Tables (3B–3D, Not Created in 3A)
- `quotations` (`rfq_id`, `supplier_id`, `quoted_unit_price_pkr`, `quoted_quantity`, `total_price_pkr`, `delivery_lead_time_days`, `valid_until`, `terms`, `status`)
- `orders` (`order_number`, `buyer_id`, `supplier_id`, `product_id`, `quotation_id`, `quantity`, `unit_price_pkr`, `total_price_pkr`, `currency`, `shipping_address`, `status`)
- `order_status_history` (`order_id`, `previous_status`, `new_status`, `changed_by_user_id`, `note`, `tracking_reference`, `created_at`)

---

## 6. Stage 3A API Contract

All endpoints live under `/api/v1` and use strict Pydantic v2 models (`extra="forbid"`):
- `POST /api/v1/buyer/rfqs` -> `201 Created` (`RFQDetailResponse`)
- `GET /api/v1/buyer/rfqs` -> `200 OK` (`PaginatedRFQResponse`; query params: `status`, `page`, `page_size`)
- `GET /api/v1/buyer/rfqs/{rfq_id}` -> `200 OK` (`RFQDetailResponse`)
- `POST /api/v1/buyer/rfqs/{rfq_id}/cancel` -> `200 OK` (`RFQDetailResponse`; optional `RFQStatusActionRequest` body `{ reason?: string }`)
- `GET /api/v1/supplier/rfqs` -> `200 OK` (`PaginatedRFQResponse`; query params: `status`, `page`, `page_size`)
- `GET /api/v1/supplier/rfqs/{rfq_id}` -> `200 OK` (`RFQDetailResponse`)
- `POST /api/v1/supplier/rfqs/{rfq_id}/decline` -> `200 OK` (`RFQDetailResponse`; optional `RFQStatusActionRequest` body `{ reason?: string }`)
- `GET /api/v1/admin/rfqs` -> `200 OK` (`PaginatedRFQResponse`; query params: `status`, `page`, `page_size`)

---

## 7. Stage 3A Frontend Screens

1. **Product Detail Page (`/marketplace/products/:productId`):**
   - For authenticated `BUYER` users, display a dedicated **"Request Bulk Quotation (RFQ)"** card pre-filled with the selected quantity, optional target unit price (PKR), delivery city, required delivery date, and detailed specifications/requirements.
   - Submitting creates the RFQ via `POST /api/v1/buyer/rfqs`, displays the generated `rfq_number`, and provides a direct link to `/buyer/rfqs`.
2. **Buyer RFQs Page (`/buyer/rfqs`):**
   - Status filter pills (`ALL`, `OPEN`, `QUOTED`, `ACCEPTED`, `DECLINED`, `CANCELLED`), summary badges, RFQ detail cards showing product snapshot, supplier company, requested quantity, target unit price (PKR), delivery city/date, requirements, status reason, and a **"Cancel RFQ"** action with optional reason for `OPEN` RFQs.
3. **Supplier Incoming RFQs Page (`/supplier/rfqs`):**
   - Status filter pills, buyer company & location details, product snapshot, requested quantity, target unit price (PKR), delivery expectations, requirements, and a **"Decline RFQ"** action with optional reason for `OPEN` RFQs (with clear note that quotation submission arrives in Stage 3B).
4. **Navigation & Dashboard Links:**
   - Add `"RFQs"` navigation link in `Navbar` for Buyer (`/buyer/rfqs`) and Supplier (`/supplier/rfqs`) and quick-action buttons on `BuyerDashboardPage` and `SupplierDashboardPage`.

---

## 8. Risk Review & Mitigations

| Risk Category | Specific Threat / Failure Mode | Mitigation in Stage 3A (and 3B–3D) |
|---|---|---|
| **Visibility Oracle** | Buyer probes inactive, admin-suspended, out-of-stock, or inactive-category product IDs by attempting to create an RFQ. | Reuse the exact Stage 2 `_is_product_buyer_visible` / `_buyer_visible_products_query` rules; return `404 Product not found or unavailable` for any non-visible listing. |
| **Cross-Tenant IDOR** | Buyer B reads/cancels Buyer A's RFQ; Supplier B reads/declines Supplier A's RFQ; Buyer spoofs `buyer_id` or `supplier_id`. | Derive `buyer_id` from `current_user.buyer_profile.id` and `supplier_id` from `product.supplier_id`. Enforce strict ownership checks returning `403 Forbidden`. |
| **Cross-Tenant Lock Contention** | Unauthorized user submits cancel/decline with another user's `rfq_id` and blocks/holds a `FOR UPDATE` row lock. | Perform `SELECT ... FOR UPDATE` **scoped to the owner** (`RFQ.id == rfq_id, RFQ.buyer_id == buyer.id` or `RFQ.supplier_id == supplier.id`). Only if no row matches, run a non-locking `SELECT RFQ.id` check to distinguish `403` vs `404`. |
| **Concurrent State Transition Race** | Buyer cancels an `OPEN` RFQ at the exact moment Supplier declines it. | Owner-scoped `SELECT ... FOR UPDATE` serializes transactions on the RFQ row in PostgreSQL. Re-check `rfq.status == RFQStatus.OPEN.value` under the lock; the second transaction sees the committed terminal status and receives `409 Conflict`. |
| **Validation & Type Coercion** | Booleans accepted as integers (`requested_quantity: true`), negative/zero target price, past delivery dates, unknown fields echoed back in 422 errors. | Use Pydantic v2 `StrictInt` for `requested_quantity`, `Decimal` (`> 0`, `<= 2` decimal places) for `target_unit_price_pkr`, `date` validator rejecting dates before `date.today()`, `extra="forbid"`, and register all new RFQ fields in `ALLOWED_LOC_SEGMENTS` (`backend/app/core/validation.py`). |
| **Pricing & Inventory Drift (3B–3C)** | Supplier modifies product price or stock decreases between RFQ creation and order placement. | Stage 3A stores product metadata snapshots on `rfqs` and does **not** lock stock prematurely (an inquiry is non-binding). Stage 3B will snapshot quoted prices with `valid_until`, and Stage 3C will lock `inventory_records` atomically at order placement. |
| **Sensitive Data in Logs** | Free-text RFQ requirements, delivery addresses, or user emails printed into application/access logs. | Use `log_structured_event()` with allowlisted metadata only (`event`, `user_id`, `role`, `rfq_id`, `outcome`, `reason`)—never log bodies, emails, or query strings. |
| **Test DB Safety** | Running migrations or tests mutates `b2b_ai_marketplace_dev`. | All tests and Alembic round-trips target `b2b_ai_marketplace_test` exclusively, and `conftest.py` deletes `RFQ` rows before `Product`/`BuyerProfile`/`SupplierProfile`/`User`. |

---

## 9. Stage 3A Test Coverage Checklist

- [ ] **Pytest (Written FIRST before implementation — strict TDD):**
  - Buyer creates RFQ on visible product (`201`), unique `rfq_number`, server-assigned `OPEN` status, product snapshots persisted to PostgreSQL.
  - Validation errors: `requested_quantity < product.min_order_quantity` (`400`), boolean/float/zero/negative `requested_quantity` (`422`), `target_unit_price_pkr <= 0` or > 2 decimals (`422`), past `required_delivery_date` (`422`), short/blank `requirements` (`422`), extra forbidden fields (`422`, unknown key masked to `unknown_field`).
  - Visibility enforcement: inactive product, admin-suspended product, out-of-stock/below-MOQ product, and inactive-category product all return `404` on RFQ creation.
  - RBAC & Cross-Tenant Isolation: Supplier/Admin cannot create/list/cancel buyer RFQs (`403`); Buyer cannot list/view/decline supplier RFQs (`403`); Buyer B cannot view or cancel Buyer A's RFQ (`403`); Supplier B cannot view or decline Supplier A's RFQ (`403`); Admin can list all RFQs (`200`) while Buyer/Supplier get `403`.
  - Lifecycle transitions: Buyer cancels own `OPEN` RFQ -> `CANCELLED` (re-cancel -> `409`); Supplier declines own incoming `OPEN` RFQ -> `DECLINED` (re-decline -> `409`); Buyer cannot cancel a `DECLINED` RFQ (`409`); Supplier cannot decline a `CANCELLED` RFQ (`409`).
  - Concurrency test: Simultaneous buyer cancel & supplier decline across two PostgreSQL sessions yields exactly one `200` and one `409` with consistent persisted state.
  - Filtering & pagination (`status=OPEN`, `status=CANCELLED`, `page`, `page_size`).
  - Structured logging verification: RFQ events emit safe allowlisted JSON without leaking emails or free-text bodies.
- [ ] **Alembic Migration Round-Trip (on `b2b_ai_marketplace_test` only):**
  - `upgrade head` -> `downgrade base` -> `upgrade head` -> `current` == `0005_stage3a_rfqs (head)`.
- [ ] **Vitest Frontend Tests:**
  - Buyer submits RFQ from `ProductDetailPage`.
  - Buyer views, filters, and cancels RFQ on `BuyerRfqsPage`.
  - Supplier views, filters, and declines incoming RFQ on `SupplierRfqsPage`.
- [ ] **Playwright Real-Browser E2E (`tests/e2e/stage3a_rfq.spec.ts`):**
  - Supplier publishes product -> Buyer submits RFQ from product detail -> Buyer verifies `OPEN` RFQ on `/buyer/rfqs` -> Supplier logs in, views incoming RFQ on `/supplier/rfqs`, and declines with reason -> Reload confirms persisted `DECLINED` state; Buyer logs back in and sees `DECLINED` status & reason.
- [ ] **Full Regression Verification:**
  - All existing Stage 1 & Stage 2 Pytest, Vitest, Playwright tests, frontend TypeScript/Vite build, and GitHub Actions CI pass on `stage3-rfq-orders`.
