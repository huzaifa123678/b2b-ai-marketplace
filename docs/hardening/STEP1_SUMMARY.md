# Hardening Step 1 — Executive Summary & Step 2 Handoff

**Audit Date:** 2026-11-24  
**Step:** Hardening Step 1 of 8 (Complete Project Baseline & Requirements Audit — Audit-Only)

---

## 1. Repository & Baseline Identification

- **Repository Path:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`
- **Remote Origin:** `https://github.com/huzaifa123678/b2b-ai-marketplace.git`
- **Local & Remote `main` HEAD:** `980c4c09f0952cff418e6f21c7ab3558c2d47d64` (Stage 3C merged via PR #5; CI run `45039681396` green)
- **Stage 3D + Stage 4 Merged into `main`?** **No** (`stage3d-stage4-dashboards` is 1 commit ahead of `main`, unmerged).
- **Verified Audit Baseline Branch & HEAD:** `stage3d-stage4-dashboards` @ `b3e4c0c91bf215a99971154eb79a3ff7e0ee693d` (CI run `45212048552` green).
- **Preserved Artifacts:** All 6 untracked Stage 2 review reports (`docs/STAGE2_*.md`), local demo launchers/scripts/seeder/docs/uploads, local `setup-local-browser-demo` branch (`d328cac`), and **OPEN GitHub Issue #3** (`https://github.com/huzaifa123678/b2b-ai-marketplace/issues/3`) were preserved completely untouched.

---

## 2. Quantitative Audit Overview

### 2.1 Feature Inventory Counts (`19` Non-AI Modules)
- **Verified Complete:** `4` modules (MOQ & Bulk Pricing; Quotation Acceptance & Cancellation; Order Processing, Shipping & Delivery; Buyer Dashboard)
- **Implemented with Gaps:** `13` modules (Registration/Login/Logout; Roles; JWT Session Handling; Profiles; Product Creation/Editing/Moderation; Categories & Search; Inventory Management; RFQs & Invitations; Supplier Quotations & Comparison; Order Placement & Idempotency; Order Status Audit History; Supplier Dashboard; Local Demo & Seeding)
- **Partially Implemented / Architectural Defect:** `2` modules (Inventory Reservation & Release — missing consumption on `DELIVERED`; Admin Dashboard — missing user/verification controls, pagination, and RFQ/Quote/Order UI)

### 2.2 API Endpoints Reviewed
- **Custom Application Routes:** `70` (`1` root, `1` health, `5` auth, `17` buyer, `27` supplier, `12` admin, `1` categories, `6` marketplace)
- **Built-In FastAPI OpenAPI/Docs Routes:** `4` (`/docs`, `/docs/oauth2-redirect`, `/redoc`, `/openapi.json`)
- **Rate-Limited Endpoints:** `1 / 70` (`POST /api/v1/auth/login` only; **69 endpoints have no rate limiting**)

### 2.3 Requirements-to-Test Coverage (`45` Granular Requirements)
- **`VERIFIED`:** `19` (`42.2%`)
- **`PARTIALLY COVERED`:** `21` (`46.7%`)
- **`NOT COVERED`:** `5` (`11.1%` — Password reset/change; Supplier quotation withdrawal; Inventory consumption on `DELIVERED`; Admin user-status & supplier-verification controls; Automated tests for `dev_preflight.py`)
- **`BLOCKED`:** `0` (`0.0%`)

### 2.4 Executed Test & Verification Results
- **Backend Pytest (`TEST_DATABASE_URL`):** `200 passed, 0 failed` (`1` deprecation warning, `124.29s`) — matches `200` baseline.
- **Frontend Vitest:** `77 passed, 0 failed` across `14` files (`74.08s`) — matches `77` baseline.
- **Playwright Chrome E2E (`PLAYWRIGHT_CHANNEL=chrome` on `TEST_DATABASE_URL`):** `8 passed, 0 failed` (`48.9s`) — matches `8` baseline *(failed `0/8` on default CLI without `PLAYWRIGHT_CHANNEL=chrome`)*.
- **TypeScript (`tsc --noEmit` & `tsc -b`) & Vite Production Build (`npm run build`):** `0 errors` (`21.20s`).
- **Alembic Isolated Test-DB Verification:** `0010 -> base -> 0010` round-trip and `upgrade head --sql` (`716` lines) passed (`exit 0`); **`alembic check` failed** with 7 Stage 1/2 duplicate `UniqueConstraint` drift items.

---

## 3. Consolidated Findings Register (P0 / P1 / P2 / P3)

### Pre-Existing Tracked Risk (Separate)
- **[P2 — GitHub Issue #3, OPEN]** `backend/alembic/versions/0008_stage3b_multi_supplier.py:191-237, 302`: `downgrade()` archives `rfq_invited_suppliers` under `READ COMMITTED` without first locking `rfq_invited_suppliers`, allowing concurrent supplier invitations committed before `DROP TABLE` to be permanently lost on `0008 -> 0007 -> 0008`.

### Newly Identified Findings in Step 1

#### P0 Findings (Critical Security Breach / Unauthenticated RCE / SQLi / Cross-Tenant Takeover)
- **None (`0`).** SQL parameterization, JWT claim verification, RBAC role guards, cross-tenant IDOR prevention, upload re-encoding/path safety, commercial price immutability, and log/error secret redaction are solidly implemented.

#### P1 Findings (`6` — High-Impact Correctness Bugs, Unhandled HTTP `500`s, DoS & Governance Gaps)
1. **P1-1 — Delivered Orders Never Consume `InventoryRecord.reserved_quantity`:** `order_service.py:689-777` & `models/order.py:34-37` leave `reservation_status='RESERVED'` and `reserved_quantity` permanently elevated after `DELIVERED`, distorting supplier inventory KPIs and eventually exhausting `MAX_TOTAL_INVENTORY_CAPACITY` (`100,000,000`).
2. **P1-2 — Unhandled PostgreSQL `DataError` (`HTTP 500`) on NUL Bytes (`\x00`):** Missing `_reject_nul_chars` across Stage 1/2 request schemas (`schemas/auth.py`, `buyer.py`, `supplier.py`, `marketplace.py`) and all 7 search query parameters (`q` / `search`).
3. **P1-3 — Unhandled PostgreSQL `OFFSET` Overflow (`HTTP 500`) on 3 Catalog Endpoints:** `GET /marketplace/products` (`marketplace.py:36`), `GET /supplier/products` (`supplier.py:103`), and `GET /admin/products` (`admin.py:77`) omit `le=100_000` on `page` and omit the `page > total_pages` guard.
4. **P1-4 — Missing Rate Limits on Expensive Endpoints & Deactivated-Account Argon2id DoS Bypass:** `69/70` endpoints lack rate limiting (notably unauthenticated 64 MiB Argon2id `/auth/register/*` and 16MP Pillow `/images`), and `POST /auth/login` on `is_active=False` accounts runs Argon2id before `403` then calls `settle_release` (`auth.py:114-116`), granting unlimited unthrottled Argon2id executions.
5. **P1-5 — Event-Loop Blocking in `async def upload_product_image`:** `supplier.py:204` + `marketplace_service.py:903-963` run CPU-bound 16MP Pillow decode/re-encode and synchronous SQLAlchemy `FOR UPDATE` + disk I/O directly on the asyncio event loop.
6. **P1-6 — Deactivated Supplier Accounts Remain Live in Marketplace + Missing Admin Governance Controls:** `_buyer_visible_products_query()` (`marketplace_service.py:80-124`) and `get_public_supplier_storefront()` (`1266-1299`) never check `User.is_active == True`, allowing buyers to browse, RFQ, and order from locked-out suppliers; meanwhile Admin has **no API/UI** to toggle `User.is_active` or approve/reject `SupplierProfile.verification_status`.

#### P2 Findings (`9` — Medium-Risk Deployment, Migration, Data-Integrity & UX Defects)
1. **P2-1 — Demo Seeder & Login Reject `.local` Emails Prescribed in `README.md` & `.env.example`:** `README.md:47-54` and `.env.example:36-43` instruct users to set `@nexusb2b.local`, which fails `EmailStr` validation in `seed_demo.py:113`, `bootstrap_admin.py`, and `POST /auth/login`.
2. **P2-2 — Migration `0010` Omits `READ COMMITTED` Guard & Stage 3C Event Backfill in Offline `--sql` Mode:** `0010_stage3d_order_tracking.py:26-29, 87-131` skips both checks/backfills when `context.is_offline_mode()` is `True`, and `0008` lacks any `READ COMMITTED` guard.
3. **P2-3 — Global `alembic check` Fails on 7 Stage 1/2 Redundant `UniqueConstraint`s:** `0001` & `0002` created duplicate `uq_*` constraints alongside unique `ix_*` indexes on 7 tables.
4. **P2-4 — `LoginRateLimiter` Proxy IP Collapse, Process-Local State & Eviction Risks:** `get_client_ip` (`rate_limit.py:23-27`) collapses all users onto one proxy IP behind Nginx/ALB without trusted proxy headers (`20` failures lock out entire platform); buckets are per-worker in-memory only.
5. **P2-5 — Unbounded `revoked_tokens` Growth & Concurrent Logout `HTTP 500`:** `auth_service.py:191-200` has a `SELECT`-then-`INSERT` race raising `500` `IntegrityError` on simultaneous logouts, and expired rows are never cleaned up (nor is `expires_at` indexed).
6. **P2-6 — Unbounded Queries & Missing Admin UI Pagination/Oversight:** `/admin/dashboard`, `/admin/buyers`, `/admin/suppliers`, `/marketplace/suppliers`, `/marketplace/suppliers/{id}`, and `/supplier/inventory` have no pagination; `AdminCatalogPage.tsx` hardcodes `page: 1` (hiding products >30); `/admin/rfqs`, `/admin/quotations`, and `/admin/orders` have zero frontend UI.
7. **P2-7 — Duplicate Top-Level Category Names Bypass `UNIQUE (parent_id, name)`:** PostgreSQL treats `NULL` `parent_id` values as distinct (`0002_stage2_marketplace.py:68`).
8. **P2-8 — Non-Finite `min_price`/`max_price` Query Params & `ExactDecimalRequest` Invalid UTF-8 `HTTP 500`:** `marketplace.py:33-34` accepts `?min_price=Infinity`; `exact_json.py:15-19` raises unhandled `UnicodeDecodeError` (`500`) on non-UTF-8 request bodies.
9. **P2-9 — Supplier Dashboard Metric Discrepancies, Missing Quote Withdrawal & Local-Timezone `date.today()`:** `dashboard_service.py:369-395, 59-62` miscounts lapsed/rejected quotes and omits `SHIPPED` from `orders_requiring_action`; suppliers cannot withdraw a mistaken `PENDING` quote; `date.today()` uses host-local timezone instead of UTC; cancelled orders permanently consume their `quotation_id`.

#### P3 Findings (`6` — Low-Severity Hardening, Polish & Documentation Gaps)
1. **P3-1:** Unescaped `%` and `_` `ILIKE` wildcards in `marketplace_service.py:551, 1084, 1362` and `admin_service.py:25, 64` + missing tie-breaker `.id` sort in `marketplace_service.py:583, 1392`.
2. **P3-2:** `GET /openapi.json` remains public when `APP_ENV == "production"`, and `GET /` (`main.py:106`) reports stale `"stage": "2"`.
3. **P3-3:** `_get_owned_product_or_error(..., for_update=True)` (`marketplace_service.py:272`) locks `Product` before checking `product.supplier_id != supplier.id`; `0010` downgrade drops `order_status_events` unarchived; `db/base.py:11` double-prefixes `ck_` names in ORM metadata.
4. **P3-4:** Frontend stores JWT in `localStorage` and does not auto-logout/redirect on mid-session `401` (`api.ts:165-171`); `SupplierProfileUpdateRequest` rejects `contact_email=""` with `422`.
5. **P3-5:** `validation.py:98` stores `"idempotency-key"` lowercase vs `"Idempotency-Key"` alias; `seed_demo.py:524` writes images before `db.commit()`; `dev_preflight.py:22` omits `jwt`/`bcrypt`/`pydantic_settings`.
6. **P3-6:** `README.md` states `React 19` (actual: `React 18.3.1`) and omits `$env:PLAYWRIGHT_CHANNEL="chrome"` for Windows local E2E runs; React Router v7 future-flag warnings in Vitest; Starlette `httpx` deprecation warning in Pytest.

---

## 4. Risks Requiring Immediate Investigation Before Production or Merge

1. **Inventory Accounting Integrity (`P1-1`):** Must decide and implement `ReservationStatus.CONSUMED` (or `FULFILLED`) on `DELIVERED` (and align migration `0009`/`0010` downgrade guards + `seed_demo.py`) before real order volume accumulates permanent `reserved_quantity` drift.
2. **Unhandled HTTP `500` Input Surfaces (`P1-2`, `P1-3`, `P2-5`, `P2-8`):** NUL bytes in Stage 1/2 payloads & search queries, extreme `page` values on Stage 2 catalog routes, invalid UTF-8 JSON bodies, and concurrent logouts are trivially triggerable `500` errors.
3. **Argon2id / Pillow Resource Exhaustion (`P1-4`, `P1-5`):** Public registration and deactivated-account login bypasses allow unauthenticated callers to saturate memory/CPU and block the asyncio event loop.
4. **Migration Safety (`Issue #3` + `P2-2` + `P2-3`):** Resolve `0008` concurrent downgrade lock (Issue #3), fix `0010` offline `--sql` backfill/isolation parity, and reconcile the 7 `alembic check` `UniqueConstraint` drifts (plus add `alembic check` to CI).
5. **Broken Out-of-the-Box Demo Email Domain (`P2-1`):** Replace `@nexusb2b.local` in `README.md` and `.env.example` with a valid domain (e.g., `@nexusb2b.com` or `@example.com`) and unit-test `load_demo_credentials_from_env()`.

---

## 5. Prioritized Recommendations for Hardening Step 2

1. **Input & Crash Hardening Pass:** Centralize NUL-byte (`\x00`) rejection across all Pydantic schemas and query parameters, cap `page <= 100_000` + short-circuit `page > total_pages` on all 3 catalog endpoints, bound `min_price`/`max_price` to finite `Numeric(12,2)` values, catch `UnicodeDecodeError` in `ExactDecimalRequest.json()`, and make `logout_user` idempotent under concurrency (`ON CONFLICT DO NOTHING` + expired-token cleanup).
2. **Auth, Rate-Limit & Async Concurrency Hardening:** Add rate limiting + concurrency semaphores to registration and image upload endpoints, fix the `403` inactive-account `settle_release` Argon2id bypass, document/configure trusted proxy IP handling, and move `upload_product_image` CPU/DB work off the main event loop (`run_in_threadpool` or sync endpoint after async chunk read).
3. **Tenant Lifecycle & Admin Governance:** Enforce `User.is_active == True` on owning suppliers across `_buyer_visible_products_query`, `_is_product_buyer_visible`, and `get_public_supplier_storefront`; add Admin user activation/deactivation and supplier verification endpoints + pagination.
4. **Inventory Consumption & Migration Hardening:** Introduce `CONSUMED`/`FULFILLED` reservation settlement on `DELIVERED`, resolve GitHub Issue #3 (`0008` table lock + concurrency test), convert `0010` backfill to pure SQL for `--sql` parity, clean up the 7 duplicate `uq_*` constraints via a safe migration so `alembic check` passes in CI, and fix the `@nexusb2b.local` demo config/docs defect.
