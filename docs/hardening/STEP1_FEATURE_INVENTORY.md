# Hardening Step 1 — Complete Non-AI Feature Inventory

**Audit Baseline Branch:** `stage3d-stage4-dashboards` (`b3e4c0c91bf215a99971154eb79a3ff7e0ee693d`)  
**Modules Audited:** 19 non-AI functional modules across FastAPI backend, React/TypeScript frontend, PostgreSQL/Alembic schema, and local demo tooling.

## Summary of Module Readiness

| # | Module | Audit Status | Summary Assessment |
|---|---|---|---|
| 1 | Registration, login and logout | **Implemented with Gaps** | Buyer/Supplier registration, Argon2id hashing, login rate limiting, and `jti` logout revocation work end-to-end; missing registration rate limiting, NUL-byte checks, concurrent logout guard, and password reset/change. |
| 2 | Buyer, Supplier and Admin roles | **Implemented with Gaps** | Strict server-side RBAC (`require_roles`) and client `ProtectedRoute` enforced; Admin lacks API/UI to activate/deactivate users or verify suppliers, and no production Admin bootstrap path exists. |
| 3 | JWT authentication and session handling | **Implemented with Gaps** | HS256 JWT with required claims, DB `jti` revocation check, and role/active re-validation on every request; `revoked_tokens` grows unboundedly and frontend does not auto-clear `localStorage` on mid-session `401`. |
| 4 | Buyer and supplier profile management | **Implemented with Gaps** | Self-service `GET`/`PUT` persistence, registration-number uniqueness, and cross-tenant `403` isolation work; missing NUL-byte validation, empty-string `contact_email` clearing quirk, and deactivated supplier storefront leak. |
| 5 | Product creation, editing and moderation | **Implemented with Gaps** | Atomic product + tier + stock writes, image re-encoding, and strict supplier vs admin suspension separation work; missing NUL-byte checks, blocking Pillow/DB I/O in `async def`, and `page` overflow on catalog lists. |
| 6 | Categories, subcategories and product search | **Implemented with Gaps** | 2-level taxonomy, deactivation visibility cascade, and search/filter/sort work; duplicate top-level category names bypass `UNIQUE (parent_id, name)`, unescaped `%`/`_` wildcards, and non-finite `min_price`/`max_price` accepted. |
| 7 | MOQ and bulk pricing | **Verified Complete** | Exact `Decimal` (`ROUND_HALF_UP`) PKR tier pricing, MOQ & stock bounds, and PostgreSQL `btree_gist` non-overlapping tier exclusion constraint verified across backend, UI, and concurrency suites. |
| 8 | Inventory management | **Implemented with Gaps** | Real-time `IN_STOCK`/`LOW_STOCK`/`OUT_OF_STOCK` thresholds and row-locked stock updates work; unpaginated `/supplier/inventory` and permanent `reserved_quantity` accumulation from delivered orders. |
| 9 | RFQ creation and supplier invitations | **Implemented with Gaps** | Product snapshots, MOQ check, up to 20 invited active suppliers per call, and competing-supplier privacy masking work; `RFQStatus.EXPIRED` is dead code and primary supplier `User.is_active` is unchecked. |
| 10 | Supplier quotations and quotation comparison | **Implemented with Gaps** | Multi-supplier `ExactDecimal` PKR quoting, lazy + read-time expiry reconciliation, and side-by-side buyer comparison work; suppliers cannot withdraw/edit a mistaken `PENDING` quote, and `date.today()` uses host-local timezone. |
| 11 | Quotation acceptance and cancellation | **Verified Complete** | Owner-scoped `RFQ -> Quotation` `FOR UPDATE` locking, atomic sibling quote rejection on acceptance, `QUOTED -> OPEN` reopen on last rejection, and `WITHDRAWN` cascade on RFQ cancel verified under concurrency. |
| 12 | Order placement and idempotency | **Implemented with Gaps** | Server-derived commercial snapshots, `(buyer_id, idempotency_key)` partial unique index, `201` vs `200` replay, and `409` payload mismatch work; cancelled order permanently blocks re-ordering from the same `quotation_id`. |
| 13 | Inventory reservation and release | **Partially Implemented (Defect)** | Atomic stock reservation on `CONFIRMED` and validated release on `CANCELLED` work; **critical gap**: `SHIPPED`/`DELIVERED` never consume/decrement `reserved_quantity` (`ReservationStatus` lacks `CONSUMED`/`FULFILLED`). |
| 14 | Order processing, shipping and delivery | **Verified Complete** | Strict server-side state machine (`CONFIRMED -> PROCESSING -> SHIPPED -> DELIVERED`), carrier/tracking enforcement, order search, visual timeline, and 15s polling verified (aside from reservation consumption in #13). |
| 15 | Order status audit history | **Implemented with Gaps** | Immutable `order_status_events` appended atomically on creation, transitions, and cancellations; migration `0010` omits Stage 3C backfill in `--sql` offline mode and drops audit history without archiving on downgrade. |
| 16 | Buyer dashboard | **Verified Complete** | Live PostgreSQL grouped KPIs, exact non-cancelled PKR spend, 6-month trend & status distribution charts, and top-5 recent RFQs/Quotations/Orders verified with strict tenant isolation. |
| 17 | Supplier dashboard | **Implemented with Gaps** | Live PostgreSQL KPIs, low-stock alerts, charts, and queues work; `pending_quotations` and `pending_rfqs_count` miscount lapsed/rejected quotes, `orders_requiring_action` omits `SHIPPED`, and `reserved_inventory_units` includes delivered orders. |
| 18 | Admin dashboard | **Partially Implemented** | Read-only user metrics/tables and product/category moderation UI exist; **missing** user activation/deactivation, supplier verification approval/rejection, pagination on `/admin/dashboard`/`/admin/catalog`, and any UI for `/admin/rfqs`, `/admin/quotations`, `/admin/orders`. |
| 19 | Local demo and synthetic seeding | **Implemented with Gaps** | One-click Windows launchers and env-guarded idempotent `seed_demo.py` (4 users, 6 products, 7 RFQs, 6 quotes, 5 lifecycle orders) work; **defect**: `README.md` & `.env.example` prescribe `@nexusb2b.local` emails rejected by Pydantic `EmailStr`. |

---

## Detailed Module-by-Module Audit

### 1. Registration, Login and Logout
- **Implemented Functionality:** Self-service buyer and supplier registration with immediate JWT issuance; Argon2id password hashing (`64 MiB`, `time_cost=3`) with legacy bcrypt verification (rejecting >72-byte inputs) and transparent rehash on login; sliding-window login rate limiting; server-side token revocation on logout.
- **Backend Endpoints:** `POST /api/v1/auth/register/buyer` (`auth.py:28`), `POST /api/v1/auth/register/supplier` (`auth.py:50`), `POST /api/v1/auth/login` (`auth.py:72`), `POST /api/v1/auth/logout` (`auth.py:144`).
- **Frontend Pages:** `RegisterBuyerPage.tsx` (`/register/buyer`), `RegisterSupplierPage.tsx` (`/register/supplier`), `LoginPage.tsx` (`/login`), logout action in `Navbar.tsx` / `DashboardLayout.tsx`.
- **Database Tables:** `roles`, `users`, `buyer_profiles`, `supplier_profiles`, `revoked_tokens`.
- **Business Rules:** Passwords require 8–128 chars with upper, lower, and digit (`schemas/auth.py:10-21`); emails normalized to lowercase and unique (`409`); supplier `registration_number` unique (`409`); deactivated users receive `403` on login.
- **Permission Requirements:** Registration and login are public; `POST /api/v1/auth/logout` requires any active authenticated role.
- **Existing Tests:** `test_auth.py` (8), `test_auth_logging_security.py` (11), `test_independent_auth_logging_audit.py` (3), `test_security_regressions.py` (7), `AuthFlows.test.tsx` (3), `stage1.spec.ts` (2).
- **Missing Tests:** Concurrent identical-token `POST /api/v1/auth/logout` race test; NUL-byte (`\x00`) input tests on registration fields; registration rate-limiting/abuse tests; deactivated-account repeated login rate-limit test.
- **Known Limitations:**
  - Zero rate limiting on `/auth/register/buyer` and `/auth/register/supplier` (64 MiB Argon2id DoS + email enumeration via `409`).
  - `authenticate_user` (`auth_service.py:164-175`) runs Argon2id before checking `user.is_active`, and `auth.py:114-116` calls `settle_release` on `403`, allowing unlimited Argon2id calls on deactivated accounts.
  - Concurrent duplicate `POST /auth/logout` raises unhandled `IntegrityError` (`500`).
  - No password change, password reset, email verification, or MFA workflows.

---

### 2. Buyer, Supplier and Admin Roles
- **Implemented Functionality:** Single-role RBAC model (`BUYER`, `SUPPLIER`, `ADMIN`) seeded in migration `0001`, enforced server-side via `require_roles(*allowed_roles)` (`deps.py:96-107`) and client-side via `ProtectedRoute.tsx`. Development CLI `backend/scripts/bootstrap_admin.py` provisions `ADMIN` accounts.
- **Backend Endpoints:** Enforced across all `/buyer/*` (`BUYER`), `/supplier/*` (`SUPPLIER`), and `/admin/*` (`ADMIN`) endpoints; cross-role profile read on `GET /api/v1/buyer/profiles/{user_id}` and `GET /api/v1/supplier/profiles/{user_id}` (`ADMIN` or owner).
- **Frontend Pages:** `ProtectedRoute.tsx`, `UnauthorizedPage.tsx` (`/unauthorized`), role-specific navigation in `DashboardLayout.tsx`.
- **Database Tables:** `roles`, `users`.
- **Business Rules:** Public `ADMIN` registration does not exist (`404`/`405`); JWT `role` claim must match live `User.role_name` in DB (`deps.py:86-91`, else `401`); `User.is_active` must be `True` (`deps.py:80-84`, else `403`).
- **Permission Requirements:** Strict role separation; dual buyer+supplier accounts on a single email are not supported.
- **Existing Tests:** `test_rbac_and_profiles.py`, `test_admin_bootstrap.py`, `ProtectedRoutes.test.tsx`, `stage1.spec.ts`.
- **Missing Tests:** Role-change mid-session invalidation test (`payload["role"] != user.role_name`); deactivated-user mid-session `403` test across Stage 2/3 endpoints.
- **Known Limitations:**
  - `bootstrap_admin.py:34, 51` blocks `APP_ENV="production"`, leaving no documented production Admin provisioning tool.
  - Admin has **no endpoint or UI** to toggle `User.is_active` or update `SupplierProfile.verification_status`.

---

### 3. JWT Authentication and Session Handling
- **Implemented Functionality:** `HS256` (configurable `HS256`/`HS384`/`HS512`) signed JWT access tokens with `sub`, `role`, `jti`, `type="access"`, `iat`, `exp` (default 60 minutes, `security.py:81-116`); server-side `RevokedToken` lookup per request; `AuthContext.tsx` session hydration via `GET /api/v1/auth/me`.
- **Backend Endpoints:** `GET /api/v1/auth/me` (`auth.py:163`), `POST /api/v1/auth/logout` (`auth.py:144`).
- **Frontend Pages:** `AuthContext.tsx`, `lib/api.ts` (`localStorage` key `nexusb2b_access_token`).
- **Database Tables:** `users`, `revoked_tokens`.
- **Business Rules:** Minimum 32-char `JWT_SECRET_KEY` enforced by Pydantic `Settings` (`config.py:31`); missing/malformed/expired/revoked tokens return `401` with `WWW-Authenticate: Bearer`.
- **Permission Requirements:** Valid unrevoked Bearer token belonging to an active user.
- **Existing Tests:** `test_auth.py::test_unauthorized_access_invalid_and_expired_jwt`, `test_auth.py::test_logout_revokes_token_server_side`, `ProtectedRoutes.test.tsx`.
- **Missing Tests:** Frontend mid-session `401` expiration handling test; `revoked_tokens` table growth/cleanup test.
- **Known Limitations:**
  - `revoked_tokens` has no TTL cleanup job and no index on `expires_at` (`models/revoked_token.py:24`).
  - JWT stored in `window.localStorage` (`api.ts:68, 80-98`) rather than `HttpOnly` cookie; no refresh-token rotation.
  - Mid-session `401` responses in `apiRequest` (`api.ts:165-171`) do not clear `AuthContext` state or redirect to `/login` until page reload.

---

### 4. Buyer and Supplier Profile Management
- **Implemented Functionality:** Self-service profile viewing and partial updates (`exclude_unset=True`), profile completion percentage calculation, public supplier directory & storefront, and admin/owner profile lookup by `user_id`.
- **Backend Endpoints:** `GET/PUT /api/v1/buyer/profile` (`buyer.py:48, 56`), `GET /api/v1/buyer/profiles/{user_id}` (`buyer.py:65`), `GET/PUT /api/v1/supplier/profile` (`supplier.py:66, 74`), `GET /api/v1/supplier/profiles/{user_id}` (`supplier.py:83`), `GET /api/v1/marketplace/suppliers` (`marketplace.py:80`), `GET /api/v1/marketplace/suppliers/{supplier_id}` (`marketplace.py:89`).
- **Frontend Pages:** `ProfilePage.tsx` (`/profile`, `BUYER` & `SUPPLIER`), `SupplierStorefrontPage.tsx` (`/marketplace/suppliers/:supplierId`).
- **Database Tables:** `users`, `buyer_profiles`, `supplier_profiles`.
- **Business Rules:** `full_name` and `company_name` cannot be blanked; optional fields trim whitespace-only strings to `NULL`; `SupplierProfile.registration_number` is unique (`409`); public supplier endpoints strip `tax_id`, `registration_number`, `phone`, `contact_email`, and `address`.
- **Permission Requirements:** Role-isolated (`BUYER` vs `SUPPLIER`); `/profiles/{user_id}` restricted to owner or `ADMIN` (`403` checked before DB lookup to prevent UUID probing); `/profile` route excludes `ADMIN`.
- **Existing Tests:** `test_rbac_and_profiles.py` (3 profile/RBAC tests), `stage1.spec.ts`, `stage2.spec.ts`.
- **Missing Tests:** Frontend Vitest unit tests for `ProfilePage.tsx` and `SupplierStorefrontPage.tsx`; NUL-byte profile update tests; deactivated supplier storefront visibility test.
- **Known Limitations:**
  - Sending `"contact_email": ""` to `PUT /api/v1/supplier/profile` returns `422` (`EmailStr` validates before optional string normalization, `schemas/supplier.py:46, 62`).
  - `GET /api/v1/marketplace/suppliers/{supplier_id}` (`marketplace_service.py:1266-1299`) does not check `User.is_active`, exposing storefronts of deactivated suppliers.
  - Missing NUL-byte validation in `BuyerProfileUpdateRequest` and `SupplierProfileUpdateRequest`.

---

### 5. Product Creation, Editing and Moderation
- **Implemented Functionality:** Supplier product creation, combined atomic edit (details + inventory + pricing tiers under `SELECT ... FOR UPDATE`), soft deactivation (`DELETE` -> `is_active=False`), up to 6 Pillow-re-encoded JPEG/PNG/WEBP images per product, protected owner/admin image preview, and independent admin suspension (`is_admin_suspended`).
- **Backend Endpoints:** `GET/POST /api/v1/supplier/products` (`supplier.py:98, 119`), `GET/PUT/DELETE /api/v1/supplier/products/{product_id}` (`supplier.py:132, 141, 151`), `POST /api/v1/supplier/products/{product_id}/images` (`supplier.py:199`), `GET /api/v1/supplier/products/{product_id}/images/{image_id}/content` (`supplier.py:213`), `DELETE /api/v1/supplier/products/{product_id}/images/{image_id}` (`supplier.py:235`), `GET /api/v1/admin/products` (`admin.py:71`), `PATCH /api/v1/admin/products/{product_id}/status` (`admin.py:93`), `GET /api/v1/admin/products/{product_id}/images/{image_id}/content` (`admin.py:109`), `GET /api/v1/marketplace/images/{image_id}` (`marketplace.py:99`).
- **Frontend Pages:** `SupplierProductsPage.tsx` (`/supplier/products`), `SupplierProductFormPage.tsx` (`/supplier/products/new`, `/supplier/products/:productId/edit`), `AdminCatalogPage.tsx` (`/admin/catalog`), `AuthenticatedImage.tsx`.
- **Database Tables:** `products`, `inventory_records`, `product_pricing_tiers`, `product_images`, `categories`.
- **Business Rules:** `(supplier_id, sku)` unique (`409`); suppliers receive `403` if attempting `is_active=True` while `is_admin_suspended=True`; images capped at 5 MiB, 4096x4096 / 16 MP, single-frame, EXIF stripped, served with `X-Content-Type-Options: nosniff` and `Cache-Control: no-store`.
- **Permission Requirements:** Supplier mutations require owning `SUPPLIER` (`403` for other suppliers); moderation requires `ADMIN`; `/marketplace/images/{image_id}` is public **only** while `_is_product_buyer_visible` holds (`404` immediately on suspension/deactivation/OOS).
- **Existing Tests:** `test_stage2_marketplace.py`, `test_stage2_codex_fixes.py`, `test_stage2_final_codex_fixes.py`, `test_stage2_independent_review.py`, `Stage2Marketplace.test.tsx`, `stage2.spec.ts`.
- **Missing Tests:** NUL-byte tests on product/moderation schemas; extreme `page` overflow tests on `/supplier/products` and `/admin/products`; deactivated supplier product visibility tests; `AdminCatalogPage.tsx` Vitest coverage.
- **Known Limitations:**
  - `upload_product_image` (`supplier.py:204`) is `async def` but runs CPU-heavy 16MP Pillow re-encoding and blocking SQLAlchemy/disk I/O on the main event loop.
  - `_is_product_buyer_visible` (`marketplace_service.py:80-124`) omits `User.is_active == True` for the owning supplier.
  - `page` query param has no upper `le` bound on `/supplier/products`, `/admin/products`, and `/marketplace/products` (PostgreSQL `OFFSET` overflow -> `500`).
  - Suppliers cannot reorder product images or manually change primary image without deleting images.

---

### 6. Categories, Subcategories and Product Search
- **Implemented Functionality:** 2-level category hierarchy (13 canonical B2B categories/subcategories seeded in migration `0002`), admin category creation and active/inactive toggling, and buyer marketplace search/filtering/sorting/pagination.
- **Backend Endpoints:** `GET /api/v1/categories` (`categories.py:15`), `GET/POST /api/v1/admin/categories` (`admin.py:131, 139`), `PUT /api/v1/admin/categories/{category_id}` (`admin.py:152`), `GET /api/v1/marketplace/products` (`marketplace.py:27`), `GET /api/v1/marketplace/products/{product_id}` (`marketplace.py:56`).
- **Frontend Pages:** `MarketplaceCatalogPage.tsx` (`/marketplace`), `ProductDetailPage.tsx` (`/marketplace/products/:productId`), `AdminCatalogPage.tsx` (`/admin/catalog`).
- **Database Tables:** `categories`, `products`, `inventory_records`, `supplier_profiles`.
- **Business Rules:** Subcategories cannot nest >2 levels (`400`); deactivating a category or subcategory hides its products from all buyer views; buyer catalog filters by `q`, `category_id`, `subcategory_id`, `supplier_id`, `min_price`, `max_price`, and sorts by `newest`, `price_asc`, `price_desc`, `name_asc`.
- **Permission Requirements:** `GET /categories` and `/marketplace/*` require any active authenticated user; `/admin/categories*` requires `ADMIN`.
- **Existing Tests:** `test_stage2_marketplace.py` (category & buyer search tests), `test_stage2_codex_fixes.py::test_p2_inactive_category_and_subcategory_hidden_consistently_across_all_buyer_paths`, `Stage2Marketplace.test.tsx`, `stage2.spec.ts`.
- **Missing Tests:** Duplicate top-level category creation/rename test; `?min_price=Infinity` / `NaN` query validation test; `?q=%00` NUL-byte and `%`/`_` wildcard literal search tests.
- **Known Limitations:**
  - PostgreSQL `UNIQUE (parent_id, name)` (`0002_stage2_marketplace.py:68`) treats `NULL` `parent_id` values as distinct, allowing duplicate top-level category names (`electronics-it-2`).
  - `min_price` / `max_price` on `/marketplace/products` (`marketplace.py:33-34`) lack `.is_finite()` and max bounds (`?min_price=Infinity` passes Pydantic `ge=0`) and filter on `base_price_pkr` rather than bulk tier prices.
  - `%` and `_` are not escaped in `ILIKE` searches in `marketplace_service.py` (`551, 1084, 1362`).

---

### 7. MOQ and Bulk Pricing
- **Implemented Functionality:** Product-level `min_order_quantity` (`>= 1`), up to 20 quantity-based PKR pricing tiers per product, server-side `Decimal` (`ROUND_HALF_UP`) bulk total and savings calculation, and database-level non-overlapping range enforcement.
- **Backend Endpoints:** `PUT /api/v1/supplier/products/{product_id}/pricing-tiers` (`supplier.py:161`), `POST /api/v1/marketplace/products/{product_id}/calculate-price` (`marketplace.py:66`), plus inline tiers on `POST/PUT /api/v1/supplier/products`.
- **Frontend Pages:** `SupplierProductFormPage.tsx`, `ProductDetailPage.tsx` (live quantity calculator), `MarketplaceCatalogPage.tsx` (`lowest_unit_price_pkr` badge).
- **Database Tables:** `products`, `product_pricing_tiers` (`ex_pricing_tiers_no_overlap` GiST exclusion constraint in migration `0004`).
- **Business Rules:** `StrictInt` quantities reject booleans/floats; tiers sorted by `min_quantity`, open-ended `max_quantity=None` allowed only on final tier, overlaps rejected at both Python (`422`) and PostgreSQL GiST (`409`) layers; `calculate-price` enforces `MOQ <= quantity <= available_quantity` and `available_quantity >= MOQ`.
- **Permission Requirements:** Tier writes require owning `SUPPLIER`; `calculate-price` requires any active authenticated user.
- **Existing Tests:** `test_stage2_marketplace.py::test_bulk_pricing_decimal_boundaries_and_invalid_overlapping_tiers`, `test_stage2_codex_fixes.py` (3 tests), `test_stage2_final_codex_fixes.py` (3 concurrency + GiST tests), `test_stage2_independent_review.py`, `Stage2Marketplace.test.tsx`, `stage2.spec.ts`.
- **Missing Tests:** Unauthenticated/wrong-role negative test specifically targeting `PUT /supplier/products/{id}/pricing-tiers` with invalid body types.
- **Known Limitations:**
  - Tiers are permitted to specify a `unit_price_pkr` higher than `base_price_pkr` (savings clamps to `0.00`), and quantity gaps between non-contiguous tiers fall back to `base_price_pkr`.

---

### 8. Inventory Management
- **Implemented Functionality:** Per-product `InventoryRecord` tracking `available_quantity`, `reserved_quantity`, `low_stock_threshold`, and derived `stock_status` (`IN_STOCK`, `LOW_STOCK`, `OUT_OF_STOCK`), dedicated supplier inventory manager with inline updates and status filters.
- **Backend Endpoints:** `GET /api/v1/supplier/inventory` (`supplier.py:186`), `PUT /api/v1/supplier/products/{product_id}/inventory` (`supplier.py:176`), plus inline stock fields on `POST/PUT /api/v1/supplier/products`.
- **Frontend Pages:** `SupplierInventoryPage.tsx` (`/supplier/inventory`), `SupplierDashboardPage.tsx` (low-stock warning panel).
- **Database Tables:** `inventory_records`, `products`.
- **Business Rules:** `available_quantity` (`0..10,000,000`), `low_stock_threshold` (`0..1,000,000`), `available_quantity + reserved_quantity <= 100,000,000` (`409` on overflow); updates lock `Product` then `InventoryRecord` `FOR UPDATE`; suppliers can only edit `available_quantity` and `low_stock_threshold`, never `reserved_quantity`.
- **Permission Requirements:** Owning `SUPPLIER` only (`403` cross-supplier).
- **Existing Tests:** `test_stage2_marketplace.py::test_inventory_stock_validation_low_stock_and_out_of_stock_behavior`, `test_stage3c_independent_review.py::test_supplier_stock_update_and_order_placement_do_not_deadlock`, `Stage2Marketplace.test.tsx`, `Stage3COrders.test.tsx`, `stage2.spec.ts`.
- **Missing Tests:** Pagination/scale test on `/supplier/inventory`; stock-status metric consistency test between `/supplier/dashboard` and `/supplier/inventory`.
- **Known Limitations:**
  - `GET /api/v1/supplier/inventory` is unpaginated (`marketplace_service.py:847-856`).
  - `dashboard_service.py:341, 445` counts `available_quantity == 0` (`OUT_OF_STOCK`) inside `low_stock_products_count` / `low_stock_alerts`, whereas `InventoryRecord.stock_status` (`models/inventory.py:50-55`) separates `OUT_OF_STOCK` (`== 0`) from `LOW_STOCK` (`0 < avail <= threshold`).

---

### 9. RFQ Creation and Supplier Invitations
- **Implemented Functionality:** Buyers create RFQs against buyer-visible products (freezing product/SKU/unit snapshots) and optionally invite up to 20 additional active suppliers at creation or later while `OPEN`/`QUOTED`; suppliers view incoming RFQs with competing supplier identities masked.
- **Backend Endpoints:** `POST /api/v1/buyer/rfqs` (`buyer.py:80`), `GET /api/v1/buyer/rfqs` (`buyer.py:93`), `GET /api/v1/buyer/rfqs/{rfq_id}` (`buyer.py:110`), `POST /api/v1/buyer/rfqs/{rfq_id}/invite-suppliers` (`buyer.py:129`), `GET /api/v1/supplier/rfqs` (`supplier.py:253`), `GET /api/v1/supplier/rfqs/{rfq_id}` (`supplier.py:270`), `POST /api/v1/supplier/rfqs/{rfq_id}/decline` (`supplier.py:279`), `GET /api/v1/admin/rfqs` (`admin.py:167`).
- **Frontend Pages:** `ProductDetailPage.tsx` (inline RFQ creation + supplier multi-select), `BuyerRfqsPage.tsx` (`/buyer/rfqs`), `SupplierRfqsPage.tsx` (`/supplier/rfqs`).
- **Database Tables:** `rfqs`, `rfq_invited_suppliers`, `products`, `supplier_profiles`, `buyer_profiles`.
- **Business Rules:** `requested_quantity >= product.min_order_quantity` (`400`), `ExactDecimal` `target_unit_price_pkr`, NUL-byte rejection, `required_delivery_date >= date.today()`; sole primary supplier can decline an `OPEN` RFQ (`409` if other suppliers invited); `eligible_supplier_ids` masked to `[viewer_supplier_id]` for suppliers.
- **Permission Requirements:** `BUYER` owns RFQ (`403` cross-buyer); `SUPPLIER` must be primary or in `rfq_invited_suppliers` (`403` otherwise); `ADMIN` read-only list.
- **Existing Tests:** `test_stage3a_rfq.py` (12), `test_stage3a_rfq_independent.py` (4), `test_stage3b_fix_round1_independent.py`, `Stage3ARfq.test.tsx`, `Stage3ARfqIndependent.test.tsx`, `Stage3AActionTimingAudit.test.tsx`, `stage3a_rfq.spec.ts`, `stage3b_invitations.spec.ts`.
- **Missing Tests:** RFQ creation against a product owned by an inactive supplier (`User.is_active=False`); `RFQStatus.EXPIRED` lifecycle test.
- **Known Limitations:**
  - `RFQStatus.EXPIRED` is defined in DB/enum (`models/rfq.py:31`) but never transitioned or enforced when `required_delivery_date` passes.
  - Invited non-primary suppliers cannot individually decline an invitation.
  - `date.today()` uses server-local timezone rather than UTC (`schemas/rfq.py:77`).

---

### 10. Supplier Quotations and Quotation Comparison
- **Implemented Functionality:** Eligible suppliers submit formal PKR quotations (`quoted_quantity`, exact `Decimal` `unit_price_pkr`, computed `total_price_pkr`, `delivery_lead_time_days`, optional `valid_until` and `supplier_notes`); buyers filter quotations by `rfq_id` for side-by-side comparison with lowest-total and fastest-lead-time badges.
- **Backend Endpoints:** `POST /api/v1/supplier/rfqs/{rfq_id}/quotations` (`supplier.py:294`), `GET /api/v1/supplier/quotations` (`supplier.py:308`), `GET /api/v1/supplier/quotations/{quotation_id}` (`supplier.py:327`), `GET /api/v1/buyer/quotations` (`buyer.py:144`), `GET /api/v1/buyer/quotations/{quotation_id}` (`buyer.py:163`), `GET /api/v1/admin/quotations` (`admin.py:188`).
- **Frontend Pages:** `SupplierRfqsPage.tsx` (inline quote submission), `SupplierQuotationsPage.tsx` (`/supplier/quotations`), `BuyerQuotationsPage.tsx` (`/buyer/quotations` & `?rfq_id=...`).
- **Database Tables:** `quotations`, `rfqs`, `rfq_invited_suppliers`, `orders`.
- **Business Rules:** Partial unique index `ix_quotations_one_pending_per_rfq_supplier` allows 1 active `PENDING` quote per supplier per RFQ; lapsed `PENDING` quotes (`valid_until < date.today()`) are reconciled to `EXPIRED` under `RFQ` `FOR UPDATE` lock so suppliers can submit replacement offers; first quote transitions `RFQ` `OPEN -> QUOTED`; comparison rankings are suppressed in UI if results span multiple pages.
- **Permission Requirements:** Eligible `SUPPLIER` for quote submission/own read (`403` cross-supplier); owning `BUYER` for received quotes (`403` cross-buyer); `ADMIN` read-only list.
- **Existing Tests:** `test_stage3b_quotations.py` (16), `test_stage3b_independent_review.py` (5), `test_stage3b_fix_round1_independent.py` (7), `test_stage3b_fix_round2_independent.py` (4), `Stage3BQuotations.test.tsx`, `Stage3BIndependentReview.test.tsx`, `stage3b_quotations.spec.ts`, `stage3b_invitations.spec.ts`.
- **Missing Tests:** Malformed UTF-8 request body test against `ExactDecimalRequest.json()`.
- **Known Limitations:**
  - Suppliers **cannot withdraw or edit** their own `PENDING` quotation (`QuotationStatus.WITHDRAWN` has no supplier endpoint).
  - `quoted_quantity` is not required to match `rfq.requested_quantity` or `product.min_order_quantity`.
  - `ExactDecimalRequest.json()` (`exact_json.py:15-19`) raises unhandled `UnicodeDecodeError` (`500`) on invalid UTF-8 bytes.

---

### 11. Quotation Acceptance and Cancellation
- **Implemented Functionality:** Buyers accept one non-expired `PENDING` quotation (atomically closing the RFQ as `ACCEPTED` and rejecting competing `PENDING` offers) or reject individual `PENDING` quotations (returning RFQ to `OPEN` if zero active `PENDING` offers remain); buyers cancel `OPEN`/`QUOTED` RFQs (withdrawing all `PENDING` quotations).
- **Backend Endpoints:** `POST /api/v1/buyer/quotations/{quotation_id}/accept` (`buyer.py:172`), `POST /api/v1/buyer/quotations/{quotation_id}/reject` (`buyer.py:182`), `POST /api/v1/buyer/rfqs/{rfq_id}/cancel` (`buyer.py:119`).
- **Frontend Pages:** `BuyerQuotationsPage.tsx`, `BuyerRfqsPage.tsx`.
- **Database Tables:** `quotations` (`ix_quotations_one_accepted_per_rfq`), `rfqs`.
- **Business Rules:** Deterministic lock order `RFQ (FOR UPDATE) -> Quotation (FOR UPDATE)` scoped to owning buyer after non-locking ownership check (`403` vs `404`); expired quotes (`valid_until < date.today()`) cannot be accepted or rejected (`409`).
- **Permission Requirements:** Owning `BUYER` only (`403` for other buyers or non-buyer roles).
- **Existing Tests:** `test_stage3b_quotations.py` (concurrent accept/reject, double-accept, competing-offer acceptance), `test_stage3b_fix_round1_independent.py`, `test_stage3b_fix_round2_independent.py`, `Stage3BQuotations.test.tsx`, `Stage3BIndependentReview.test.tsx`, `stage3b_quotations.spec.ts`.
- **Missing Tests:** Timezone boundary test around UTC midnight vs local `date.today()`.
- **Known Limitations:**
  - If all `PENDING` quotations on a `QUOTED` RFQ lapse past `valid_until`, the RFQ stays in status `QUOTED` (cannot be rejected back to `OPEN`), though suppliers can submit a new quote or the buyer can cancel the RFQ.

---

### 12. Order Placement and Idempotency
- **Implemented Functionality:** Buyer converts an `ACCEPTED` quotation into a `CONFIRMED` bulk order with immutable commercial snapshots (`product_name_snapshot`, `product_sku_snapshot`, `unit_of_measure_snapshot`, `ordered_quantity`, `unit_price_pkr`, `total_price_pkr`, `delivery_lead_time_days`) and optional `Idempotency-Key` header support.
- **Backend Endpoints:** `POST /api/v1/buyer/quotations/{quotation_id}/orders` (`buyer.py:197`), `GET /api/v1/buyer/orders` (`buyer.py:221`), `GET /api/v1/buyer/orders/{order_id}` (`buyer.py:240`), `GET /api/v1/supplier/orders` (`supplier.py:341`), `GET /api/v1/supplier/orders/{order_id}` (`supplier.py:360`), `GET /api/v1/admin/orders` (`admin.py:209`).
- **Frontend Pages:** `BuyerQuotationsPage.tsx` (order modal generating stable UUID `Idempotency-Key` across retries), `BuyerOrdersPage.tsx`, `SupplierOrdersPage.tsx`.
- **Database Tables:** `orders`, `quotations`, `products`, `inventory_records`, `order_status_events`.
- **Business Rules:** Client cannot supply prices/quantities (`extra="forbid"`); `Idempotency-Key` (1–128 printable ASCII chars) is unique per `(buyer_id, idempotency_key)`: exact match returns `200 OK` (`created=False`), mismatched quotation or delivery fields returns `409 Conflict`; `ix_orders_quotation_id` enforces at most 1 order per quotation; blocks suspended products (`409`) and inactive catalog-backed products (`409`).
- **Permission Requirements:** Owning `BUYER` to place order (`403` cross-buyer); owning `BUYER`/`SUPPLIER` to read (`403` cross-tenant); `ADMIN` read-only list.
- **Existing Tests:** `test_stage3c_orders.py` (15), `test_stage3c_independent_review.py` (9), `test_stage3c_fix_round1_independent.py` (6), `Stage3COrders.test.tsx`, `Stage3CFixRound1Independent.test.tsx`, `Stage3CIndependentReview.test.tsx`, `stage3c_orders.spec.ts`.
- **Missing Tests:** Order placement attempt when supplier `User.is_active == False`; `?q=%00` NUL-byte query test on `/buyer/orders` and `/supplier/orders`.
- **Known Limitations:**
  - Unconditional unique index `ix_orders_quotation_id` (`models/order.py:84`) means if an order is `CANCELLED`, no replacement order can ever be placed from that accepted quotation.
  - Invited non-catalog supplier orders are blocked if the *original* supplier's product is admin-suspended (`order_service.py:360-364`).

---

### 13. Inventory Reservation and Release
- **Implemented Functionality:** Catalog-backed orders (`quotation.supplier_id == product.supplier_id`) atomically decrement `available_quantity` and increment `reserved_quantity` under `Product (FOR SHARE) -> Quotation (FOR UPDATE) -> InventoryRecord (FOR UPDATE)`; external invited-supplier orders record `reservation_status = 'NOT_APPLICABLE'`; cancelling a `CONFIRMED` order validates aggregate active reservations and releases stock back to `available_quantity` (`reservation_status = 'RELEASED'`).
- **Backend Endpoints:** `POST /api/v1/buyer/quotations/{quotation_id}/orders` (`buyer.py:197`), `POST /api/v1/buyer/orders/{order_id}/cancel` (`buyer.py:249`), `POST /api/v1/supplier/orders/{order_id}/cancel` (`supplier.py:399`).
- **Frontend Pages:** `BuyerOrdersPage.tsx`, `SupplierOrdersPage.tsx`, `SupplierInventoryPage.tsx`.
- **Database Tables:** `inventory_records`, `orders`.
- **Business Rules:** Rejects oversell with `409` + full rollback; `_cancel_order_locked` (`order_service.py:796-843`) verifies `inv.reserved_quantity == SUM(Order.reserved_quantity WHERE status != 'CANCELLED' AND reservation_status == 'RESERVED')` before releasing; cancellation forbidden once `PROCESSING`/`SHIPPED`/`DELIVERED` (`409`).
- **Permission Requirements:** Owning `BUYER` or owning `SUPPLIER` for cancellation (`403` cross-tenant).
- **Existing Tests:** `test_stage3c_orders.py`, `test_stage3c_independent_review.py`, `test_stage3c_fix_round1_independent.py`, `test_stage3d_stage4.py::test_stage3d_sibling_order_cancellation_accounts_for_in_progress_and_delivered_reservations`, `stage3c_orders.spec.ts`.
- **Missing Tests:** Post-delivery inventory accounting test verifying `reserved_quantity` returns to `0` after all orders are `DELIVERED` (currently fails by design — see limitation below).
- **Known Limitations (P1 Defect):**
  - **Delivered orders never consume/decrement `InventoryRecord.reserved_quantity`:** `ReservationStatus` only has `RESERVED`, `RELEASED`, `NOT_APPLICABLE` (`models/order.py:34-37`). When an order reaches `DELIVERED`, `reserved_quantity` remains permanently elevated on `inventory_records` and on Supplier Dashboard KPIs, eventually exhausting `MAX_TOTAL_INVENTORY_CAPACITY = 100_000_000`.

---

### 14. Order Processing, Shipping and Delivery
- **Implemented Functionality:** Supplier fulfillment transitions (`CONFIRMED -> PROCESSING -> SHIPPED -> DELIVERED`), mandatory courier/tracking capture on shipment (`carrier_name`, `tracking_number`, optional `shipment_notes`), search by `q` (`order_number`, product name, SKU), visual 4-step milestone `OrderTimeline`, counterparty contact cards, and 15-second background polling with unmount/stale-response guards.
- **Backend Endpoints:** `POST /api/v1/supplier/orders/{order_id}/process` (`supplier.py:369`), `POST /api/v1/supplier/orders/{order_id}/ship` (`supplier.py:379`), `POST /api/v1/supplier/orders/{order_id}/deliver` (`supplier.py:389`), `GET /api/v1/buyer/orders` (`buyer.py:221`), `GET /api/v1/supplier/orders` (`supplier.py:341`).
- **Frontend Pages:** `SupplierOrdersPage.tsx` (`/supplier/orders`, `/supplier/orders/:orderId`), `BuyerOrdersPage.tsx` (`/buyer/orders`, `/buyer/orders/:orderId`), `OrderTimeline.tsx`.
- **Database Tables:** `orders`, `order_status_events`.
- **Business Rules:** Enforced by `ALLOWED_ORDER_TRANSITIONS` (`order_service.py:52-58`); step skipping, reversals, duplicate transitions, and post-processing cancellations return `409`; owner-scoped `SELECT ... FOR UPDATE` on `orders`.
- **Permission Requirements:** Owning `SUPPLIER` only for `process`, `ship`, and `deliver` (`403` for buyers, admins, or other suppliers).
- **Existing Tests:** `test_stage3d_stage4.py` (5 order lifecycle/RBAC/concurrency/search tests), `Stage3DStage4.test.tsx` (3 UI tests), `stage3d_stage4_demo.spec.ts`.
- **Missing Tests:** Concurrent duplicate `/ship` or `/deliver` race tests (only concurrent `/process` vs `/cancel` is tested); 15-second polling timer cleanup/stale-response Vitest test; `/admin/orders` `q` search support (not exposed on `admin.py:209`).
- **Known Limitations:**
  - Buyers cannot confirm delivery or open disputes (`DELIVERED` is unilaterally marked by supplier).
  - Shipment tracking details (`carrier_name`, `tracking_number`) cannot be edited/corrected after `POST /ship`.

---

### 15. Order Status Audit History
- **Implemented Functionality:** Immutable `order_status_events` table recording `from_status`, `to_status`, `actor_role` (`BUYER`, `SUPPLIER`, `SYSTEM`), `actor_user_id`, `note`, `carrier_name`, `tracking_number`, and `created_at` on every order creation, fulfillment transition, and cancellation; rendered chronologically in the Fulfillment Activity Log on both Buyer and Supplier order pages.
- **Backend Endpoints:** Included as `status_history` inside `OrderDetailResponse` on all Buyer, Supplier, and Admin order endpoints (`order_service.py:111-123, 168`).
- **Frontend Pages:** `BuyerOrdersPage.tsx`, `SupplierOrdersPage.tsx`.
- **Database Tables:** `order_status_events` (created in `0010_stage3d_order_tracking.py`).
- **Business Rules:** Append-only in application code (no update/delete endpoints); `ondelete="RESTRICT"` on `order_id`, `ondelete="SET NULL"` on `actor_user_id`.
- **Permission Requirements:** Inherits parent order tenant isolation (`BUYER`, `SUPPLIER`, `ADMIN`).
- **Existing Tests:** `test_stage3d_stage4.py::test_stage3d_full_order_tracking_lifecycle_and_audit_history`, `test_stage3d_stage4.py::test_stage3d_migration_0010_zero_drift_and_downgrade_safety`, `Stage3DStage4.test.tsx`, `stage3d_stage4_demo.spec.ts`.
- **Missing Tests:** Offline `--sql` upgrade test for migration `0010` verifying Stage 3C order event backfill (would fail — see below).
- **Known Limitations:**
  - In `0010_stage3d_order_tracking.py:87-131`, Stage 3C backfill runs in Python `if conn is not None:`, so `alembic upgrade head --sql` (offline mode) emits **zero** backfill inserts for pre-existing orders, and `0010` `upgrade()` skips the `READ COMMITTED` guard in offline mode (`L26-L29`).
  - `0010` `downgrade()` (`L167`) drops `order_status_events` without an archive table, losing `actor_user_id` and custom notes on `0010 -> 0009 -> 0010` round-trip.

---

### 16. Buyer Dashboard
- **Implemented Functionality:** Live PostgreSQL-aggregated KPI cards (Confirmed Spend PKR excluding cancelled orders, Total/Active RFQs, Quotations Received, Orders Placed & In Progress, Delivered & Cancelled Orders, Platform Suppliers, Profile Completion %), Order Status Distribution & 6-Month Trend charts, and top-5 Recent Orders (with inline milestone bars & tracking numbers), Recent RFQs, and Recent Quotations.
- **Backend Endpoints:** `GET /api/v1/buyer/dashboard` (`buyer.py:40`, `dashboard_service.py:156-306`).
- **Frontend Pages:** `BuyerDashboardPage.tsx` (`/buyer/dashboard`), `DashboardAnalytics.tsx`, `OrderTimeline.tsx` (`OrderStatusMiniBar`).
- **Database Tables:** `buyer_profiles`, `supplier_profiles`, `rfqs`, `quotations`, `orders`.
- **Business Rules:** Grouped SQL `COUNT`/`SUM`/`DATE_TRUNC('month', ...)` queries with strict `buyer_id == profile.id` filtering; `CANCELLED` orders excluded from `total_order_value_pkr` and monthly trend values.
- **Permission Requirements:** `BUYER` role only (`403` for `SUPPLIER`/`ADMIN`).
- **Existing Tests:** `test_stage3d_stage4.py::test_stage4_buyer_and_supplier_dashboards_real_metrics_and_tenant_isolation`, `Stage3DStage4.test.tsx`, `stage3d_stage4_demo.spec.ts`.
- **Missing Tests:** 6-month trend boundary test with orders spanning multiple historical months.
- **Known Limitations:**
  - `available_suppliers_count` (`dashboard_service.py:164`) counts all `SupplierProfile` rows including deactivated (`User.is_active == False`) suppliers.

---

### 17. Supplier Dashboard
- **Implemented Functionality:** Live PostgreSQL-aggregated KPI cards (Confirmed Order Value PKR, Orders Received / Needs Action / Delivered, Catalog & Active Listings, Available & Reserved Inventory Units + Low-Stock count, RFQs Received & Awaiting Quote, Quotations Submitted/Accepted/Pending), Low-Stock Warning Alert panel, Order Status Distribution & 6-Month Trend charts, Incoming Bulk Orders queue (`Fulfill` deep links), Open RFQ Opportunities, Recent Quotations, and Product Stock Snapshot.
- **Backend Endpoints:** `GET /api/v1/supplier/dashboard` (`supplier.py:58`, `dashboard_service.py:309-591`).
- **Frontend Pages:** `SupplierDashboardPage.tsx` (`/supplier/dashboard`), `DashboardAnalytics.tsx`, `OrderTimeline.tsx`.
- **Database Tables:** `supplier_profiles`, `buyer_profiles`, `products`, `inventory_records`, `rfqs`, `rfq_invited_suppliers`, `quotations`, `orders`.
- **Business Rules:** Strict `supplier_id == profile.id` isolation across direct and invited RFQs, quotations, products, and orders; zero N+1 queries.
- **Permission Requirements:** `SUPPLIER` role only (`403` for `BUYER`/`ADMIN`).
- **Existing Tests:** `test_stage3d_stage4.py::test_stage4_buyer_and_supplier_dashboards_real_metrics_and_tenant_isolation`, `Stage3DStage4.test.tsx`, `stage3d_stage4_demo.spec.ts`.
- **Missing Tests:** Dashboard metric accuracy tests when quotations are lapsed (`valid_until < today`) or rejected, or when orders are in `SHIPPED` / `DELIVERED` states.
- **Known Limitations:**
  - `pending_quotations` (`dashboard_service.py:394`) counts lapsed `PENDING` rows (`valid_until < today`) as pending, contradicting `GET /supplier/quotations?status=PENDING`.
  - `pending_rfqs_count` (`369-383`) and `has_submitted_quotation` (`471-493`) exclude RFQs where the supplier's previous quote was `REJECTED` or `EXPIRED`.
  - `ACTION_REQUIRED_STATUSES` (`59-62`) includes `CONFIRMED` and `PROCESSING` only, omitting `SHIPPED` even though only the supplier can mark `SHIPPED -> DELIVERED`.
  - `reserved_inventory_units` (`336, 358`) stays permanently inflated by `DELIVERED` orders (see Module 13).

---

### 18. Admin Dashboard
- **Implemented Functionality:** Platform user/role metrics, client-filtered Buyer and Supplier directories (`/admin/dashboard`), product moderation (`Suspend` / `Lift Suspension`) and category creation/activation governance (`/admin/catalog`), plus backend-only read endpoints for RFQs, Quotations, and Orders.
- **Backend Endpoints:** `GET /api/v1/admin/dashboard` (`admin.py:40`), `GET /api/v1/admin/buyers` (`admin.py:48`), `GET /api/v1/admin/suppliers` (`admin.py:57`), `GET /api/v1/admin/products` (`admin.py:71`), `PATCH /api/v1/admin/products/{product_id}/status` (`admin.py:93`), `GET /api/v1/admin/products/{product_id}/images/{image_id}/content` (`admin.py:109`), `GET/POST /api/v1/admin/categories` (`admin.py:131, 139`), `PUT /api/v1/admin/categories/{category_id}` (`admin.py:152`), `GET /api/v1/admin/rfqs` (`admin.py:167`), `GET /api/v1/admin/quotations` (`admin.py:188`), `GET /api/v1/admin/orders` (`admin.py:209`).
- **Frontend Pages:** `AdminDashboardPage.tsx` (`/admin/dashboard`), `AdminCatalogPage.tsx` (`/admin/catalog`).
- **Database Tables:** Reads across `users`, `roles`, `buyer_profiles`, `supplier_profiles`, `products`, `inventory_records`, `categories`, `rfqs`, `quotations`, `orders`.
- **Business Rules:** Strict `ADMIN` role enforcement (`403` for `BUYER`/`SUPPLIER`).
- **Permission Requirements:** `ADMIN` role only.
- **Existing Tests:** `test_rbac_and_profiles.py`, `test_stage2_marketplace.py`, `test_stage2_codex_fixes.py`, `ProtectedRoutes.test.tsx`, `stage1.spec.ts`.
- **Missing Tests:** Zero Vitest tests for `AdminCatalogPage.tsx`; zero E2E tests for Admin product suspension or category governance; minimal filter/edge tests on `/admin/rfqs`, `/admin/quotations`, `/admin/orders`.
- **Known Limitations:**
  - **No user activation/deactivation (`User.is_active`) or supplier verification (`SupplierProfile.verification_status`) endpoints or UI.**
  - **No frontend UI** consumes `/admin/rfqs`, `/admin/quotations`, `/admin/orders`, `/admin/buyers?search=...`, `/admin/suppliers?search=...`, `/admin/products/{id}/images/{img}/content`, or `/buyer|supplier/profiles/{user_id}`.
  - `GET /api/v1/admin/dashboard`, `/admin/buyers`, and `/admin/suppliers` return **unbounded, unpaginated** result sets.
  - `AdminCatalogPage.tsx` hardcodes `page: 1, page_size: 30` with **no pagination UI**, fires dual API requests on every keystroke without debounce, and hardcodes `"Suspended by administrator"` with no custom reason input.

---

### 19. Local Demo and Synthetic Seeding
- **Implemented Functionality:** Windows batch/PowerShell launcher (`start-dev.bat` -> `scripts/dev-launcher.ps1`) with preflight checks (`backend/scripts/dev_preflight.py`), automatic `alembic upgrade head` on dev DB, dual terminal wrappers (`scripts/run-backend.cmd`, `scripts/run-frontend.cmd`), health polling, clean process-tree shutdown (`stop-dev.bat` -> `scripts/dev-stop.ps1`), and idempotent demo seeder (`seed-demo.bat` -> `backend/scripts/seed_demo.py`).
- **Backend Endpoints:** Uses `GET /api/v1/health` during launcher readiness polling; `seed_demo.py` writes via SQLAlchemy `SessionLocal`.
- **Frontend Pages:** Exercises all Buyer, Supplier, and Admin pages in local browser demo.
- **Database Tables:** Seeds `users` (4), `buyer_profiles` (1), `supplier_profiles` (2 `VERIFIED`), `products` (6), `inventory_records` (6), `product_pricing_tiers` (18), `product_images` (6), `rfqs` (7), `rfq_invited_suppliers` (7), `quotations` (6), `orders` (5 across all 5 statuses), `order_status_events` (12).
- **Business Rules:** Refuses `APP_ENV` outside `{"development", "local"}` and refuses `TEST_DATABASE_URL` or any DB containing `"test"` in its name (`seed_demo.py:130-150`); reads credentials from `.env` / `.env.demo.local` with zero hardcoded passwords; preserves existing user/product edits on re-run.
- **Permission Requirements:** Local OS CLI execution with access to `.env` and `.env.demo.local`.
- **Existing Tests:** `test_seed_demo.py` (2 tests), `stage3d_stage4_demo.spec.ts`.
- **Missing Tests:** Zero unit tests for `load_demo_credentials_from_env()` (`seed_demo.py:109-127`) or `dev_preflight.py`.
- **Known Limitations:**
  - **P2 Documentation / `.env.example` Defect:** `README.md` (`L47-L54`) and `.env.example` (`L36-L43`) instruct users to configure `@nexusb2b.local` demo emails (`admin.demo@nexusb2b.local`, etc.), which **fail immediately** in `seed_demo.py:113` (`TypeAdapter(EmailStr)`) and `POST /api/v1/auth/login` (`LoginRequest.email: EmailStr`) because `email-validator` rejects RFC 6762 reserved `.local` domains!
  - `seed_demo.py:524` writes PNG files to `backend/storage/uploads/` before the final `db.commit()` (`L900`), leaving orphan files on rollback, and seeds `ORD-DEMO-DELIVERED` with `reserved_quantity` still counted on `IND-CEM-003` (`L667-L673`).
  - `README.md:19` inaccurately states `React 19` (`frontend/package.json` uses `react ^18.3.1`) and `README.md:128` omits `$env:PLAYWRIGHT_CHANNEL="chrome"` when running Playwright locally with system Chrome.
