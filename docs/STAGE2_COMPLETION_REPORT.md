# Stage 2 Completion Report — Product Marketplace & Inventory

- **Project:** AI-Powered B2B E-Commerce & Supplier Marketplace
- **Stage:** Stage 2 — Product Marketplace & Inventory (including Codex Review Fixes)
- **Date:** 2026-11-21
- **Status:** **COMPLETE & CI-VERIFIED (PR #1 Open & Unmerged — Ready for Independent Codex Re-Review)**

---

## 1. Implemented Features

### A. Supplier Product Management & Separated Admin Moderation
- Full product creation, atomic editing, listing, and safe supplier deactivation (`is_active = False` via `DELETE`) persisted in PostgreSQL.
- **Separated Moderation Controls:** `Product.is_active` controls supplier publication, while `Product.is_admin_suspended` + `Product.admin_suspension_reason` are controlled exclusively by Administrators (`PATCH /api/v1/admin/products/{product_id}/status`).
- Suppliers can **never** reactivate an admin-suspended product: backend `PUT /api/v1/supplier/products/{product_id}` returns `403 Forbidden` if a supplier attempts `is_active: true` on a suspended product, rejects `is_admin_suspended` via `extra="forbid"` (`422`), and the supplier UI replaces the Reactivate button with a `"Locked by Admin"` indicator.
- **Atomic Updates & Safe Create-with-Images:** `PUT /api/v1/supplier/products/{product_id}` atomically updates product details, inventory quantities, and pricing tiers inside one PostgreSQL transaction; invalid tiers roll back the entire request. Product creation retains the created product ID before uploading optional images so upload retries never duplicate listings.
- Strict cross-supplier ownership enforcement (`403 Forbidden` for any other supplier's product).

### B. Unified Buyer Visibility, Categories, Search & Pagination
- 2-level B2B category hierarchy (`categories` with self-referential `parent_id`), seeded in `0002_stage2_marketplace` with 4 top-level categories and 9 subcategories.
- **Single Unified Buyer Visibility Predicate:** Applied consistently across catalog browsing, product detail, bulk price calculator, supplier directory counts, supplier storefront, and public image delivery:
  1. `Product.is_active == True`
  2. `Product.is_admin_suspended == False`
  3. `InventoryRecord.available_quantity >= Product.min_order_quantity` (and `> 0`)
  4. Parent category is active (`ParentCategory.is_active == True`)
  5. Subcategory (when assigned) is active (`SubCategory.is_active == True`)
- Supports keyword search (`q`), `category_id`, `subcategory_id`, PKR `min_price`/`max_price` range validation, `supplier_id`, sorting, pagination (`page`, `page_size`, `total`, `total_pages`), and public-safe supplier storefronts (never exposing private tax/registration numbers).

### C. Quantity-Based Bulk Pricing (Exact Backend Decimal PKR & Strict Integers)
- Suppliers configure ordered quantity-based pricing tiers (e.g., `1–49: Rs. 25,000`, `50–99: Rs. 23,500`, `100+: Rs. 22,000`).
- Rejects overlapping intervals, tiers after open-ended (`max_quantity = null`) tiers, negative/zero prices, and invalid ranges.
- All quantity, stock, threshold, MOQ, and tier bound fields enforce `StrictInt` in Pydantic so JSON booleans (`true`/`false`) and fractional floats (`2.5`) are rejected with `422`.
- `POST /api/v1/marketplace/products/{product_id}/calculate-price` computes unit price, total amount, and bulk savings exclusively in Python `Decimal` (`ROUND_HALF_UP`, 2 decimal places) and rejects quantities below MOQ or exceeding `available_quantity`.

### D. Inventory Management (PostgreSQL-Backed & Stage-3-Ready)
- Dedicated `inventory_records` table tracking `available_quantity`, `reserved_quantity` (prepared for Stage 3 orders), and `low_stock_threshold`, backed by PostgreSQL `CHECK` constraints preventing negative stock.
- Automatic status calculation: `IN_STOCK`, `LOW_STOCK`, `OUT_OF_STOCK`.
- Dedicated Supplier Inventory Dashboard (`GET /api/v1/supplier/inventory`, `/supplier/inventory`) with live PostgreSQL metrics and inline stock updates.

### E. Hardened Product Image Uploads, Concurrency Safety & Takedown Visibility
- Server-side validation in [`backend/app/core/uploads.py`](../backend/app/core/uploads.py):
  - Strictly allows `JPEG`, `PNG`, and `WEBP` up to `5 MB`, max `4096x4096`px, max `16,000,000` pixels, single-frame only (`n_frames <= 1`).
  - Fully decodes pixels (`img.load()`), catches `Image.DecompressionBombError` and truncated/corrupted inputs as controlled HTTP `400` (never `500`), and **re-encodes** clean image bytes stripping EXIF/metadata/trailing payloads.
  - Serializes per-product image uploads & deletions in PostgreSQL using `SELECT ... FOR UPDATE` row locks on the owning product, reinforced by DB-level `uq_product_images_product_sort_order` and partial unique index `ix_product_images_one_primary_per_product`.
- **Visibility-Enforced Image Delivery:**
  - Public `GET /api/v1/marketplace/images/{image_id}` serves an image ONLY when its owning product satisfies the unified buyer visibility predicate, with `X-Content-Type-Options: nosniff` and `Cache-Control: no-store` so takedowns/suspensions take effect immediately.
  - Protected owner/admin preview routes (`GET /api/v1/supplier/products/{product_id}/images/{image_id}/content` and `GET /api/v1/admin/products/{product_id}/images/{image_id}/content`) serve previews using JWT authentication (`Cache-Control: private, no-store`).

### F. Admin Catalog & Category Controls
- Admin overview (`GET /api/v1/admin/products`) across all vendors with live counts (total, active, supplier-inactive, admin-suspended, out-of-stock, categories) and `PATCH /api/v1/admin/products/{product_id}/status` (`is_suspended`, `reason`).
- Full category & subcategory creation and activation management (`GET/POST/PUT /api/v1/admin/categories`).

---

## 2. Stage 2 API Endpoints

| Method | Endpoint | Access | Purpose |
| --- | --- | --- | --- |
| `GET` | `/api/v1/categories` | Authenticated | List active categories with nested subcategories |
| `GET` | `/api/v1/supplier/products` | `SUPPLIER` | List own products with search, status, stock filters, pagination |
| `POST` | `/api/v1/supplier/products` | `SUPPLIER` | Create product + inventory + optional bulk pricing tiers |
| `GET` | `/api/v1/supplier/products/{product_id}` | `SUPPLIER` (owner) | View own product detail (`403` for other suppliers) |
| `PUT` | `/api/v1/supplier/products/{product_id}` | `SUPPLIER` (owner) | Atomic update of details, inventory & tiers (`403` on admin-suspended reactivation) |
| `DELETE` | `/api/v1/supplier/products/{product_id}` | `SUPPLIER` (owner) | Deactivate own product (hides from buyers) |
| `PUT` | `/api/v1/supplier/products/{product_id}/pricing-tiers` | `SUPPLIER` (owner) | Replace bulk pricing tiers with non-overlap validation |
| `PUT` | `/api/v1/supplier/products/{product_id}/inventory` | `SUPPLIER` (owner) | Update available quantity & low-stock threshold |
| `GET` | `/api/v1/supplier/inventory` | `SUPPLIER` | Supplier inventory KPIs & filterable stock list |
| `POST` | `/api/v1/supplier/products/{product_id}/images` | `SUPPLIER` (owner) | Upload validated, re-encoded JPEG/PNG/WEBP product image |
| `GET` | `/api/v1/supplier/products/{product_id}/images/{image_id}/content` | `SUPPLIER` (owner) | Protected owner-only image preview (`private, no-store`) |
| `DELETE` | `/api/v1/supplier/products/{product_id}/images/{image_id}` | `SUPPLIER` (owner) | Delete own product image & stored file |
| `GET` | `/api/v1/marketplace/products` | Authenticated | Browse/search/filter/paginate buyer-visible products |
| `GET` | `/api/v1/marketplace/products/{product_id}` | Authenticated | View buyer-visible product detail |
| `POST` | `/api/v1/marketplace/products/{product_id}/calculate-price` | Authenticated | Exact backend `Decimal` PKR bulk price quote |
| `GET` | `/api/v1/marketplace/suppliers` | Authenticated | Public supplier summary list with unified visible counts |
| `GET` | `/api/v1/marketplace/suppliers/{supplier_id}` | Authenticated | Public-safe supplier storefront & visible catalog |
| `GET` | `/api/v1/marketplace/images/{image_id}` | Buyer-visible listings | Path-safe image streaming enforcing takedowns (`no-store`) |
| `GET` | `/api/v1/admin/products` | `ADMIN` | Multi-vendor product catalog overview & metrics |
| `PATCH` | `/api/v1/admin/products/{product_id}/status` | `ADMIN` | Admin moderation suspend / lift suspension (`is_suspended`, `reason`) |
| `GET` | `/api/v1/admin/products/{product_id}/images/{image_id}/content` | `ADMIN` | Protected admin-only image preview (`private, no-store`) |
| `GET` | `/api/v1/admin/categories` | `ADMIN` | List all categories (including inactive) |
| `POST` | `/api/v1/admin/categories` | `ADMIN` | Create top-level category or subcategory |
| `PUT` | `/api/v1/admin/categories/{category_id}` | `ADMIN` | Edit or toggle category/subcategory |

---

## 3. Database Changes & Migrations

- **Revision 1 (Stage 2 base):** [`0002_stage2_marketplace`](../backend/alembic/versions/0002_stage2_marketplace.py) — adds `categories` (seeded), `products`, `inventory_records`, `product_pricing_tiers`, `product_images`.
- **Revision 2 (Codex review fixes):** [`0003_stage2_moderation`](../backend/alembic/versions/0003_stage2_moderation_and_invariants.py) — adds `products.is_admin_suspended` (indexed boolean, default `false`), `products.admin_suspension_reason` (`TEXT`), `uq_product_images_product_sort_order`, and partial unique index `ix_product_images_one_primary_per_product` (`WHERE is_primary IS TRUE`).
- **Verification:** Full `upgrade head → downgrade base → upgrade head → current` verified on both local `b2b_ai_marketplace_test` and GitHub Actions CI PostgreSQL (`0003_stage2_moderation (head)`).

---

## 4. Frontend Pages & Components

- **Buyer:** `MarketplaceCatalogPage.tsx`, `ProductDetailPage.tsx`, `SupplierStorefrontPage.tsx`.
- **Supplier:** `SupplierProductsPage.tsx` (shows `"Suspended by Admin"` & locks Reactivate), `SupplierProductFormPage.tsx` (atomic single-PUT edits, safe image upload retry without duplicate creation), `SupplierInventoryPage.tsx`.
- **Admin:** `AdminCatalogPage.tsx` (Suspend / Lift Suspension controls, suspended count KPI & filter, category management).
- **Shared Component:** [`AuthenticatedImage.tsx`](../frontend/src/components/AuthenticatedImage.tsx) for JWT-protected supplier image previews.

---

## 5. Files Changed in Stage 2

See commit log on `stage2-marketplace` (`b7689ab`, `bc37fee`, `6ab8083`) and [`docs/STAGE2_FIX_REPORT.md`](STAGE2_FIX_REPORT.md) for the complete file-by-file breakdown. Pre-existing untracked review report [`docs/STAGE2_CODEX_REVIEW.md`](STAGE2_CODEX_REVIEW.md) was preserved untouched.

---

## 6. Executed Test Commands & Results

### Local Execution (Dedicated Test DB `b2b_ai_marketplace_test` Only)
| Suite | Exact Command | Result |
| --- | --- | --- |
| **Alembic Migrations** | `cd backend && $env:DATABASE_URL=$testDbUrl; .\.venv\Scripts\alembic.exe upgrade head && alembic downgrade base && alembic upgrade head && alembic current` | **PASS** (`0003_stage2_moderation (head)`) |
| **Backend Pytest (Stage 1 + Stage 2 + Codex Fixes)** | `cd backend && .\.venv\Scripts\pytest.exe -v` | **38 passed, 0 failed** (21.87s) |
| **Frontend Vitest (Stage 1 + Stage 2 + Codex Fixes)** | `cd frontend && npm test` | **11 passed, 0 failed** across 3 files (9.62s) |
| **Frontend Production Build** | `cd frontend && npm run build` | **PASS** (`tsc -b && vite build`, 0 errors, 6.07s) |
| **Playwright Chrome E2E (Stage 1 + Stage 2)** | `cd tests/e2e && PLAYWRIGHT_CHANNEL=chrome npx playwright test --workers=1` | **3 passed, 0 failed** (11.9s; test DB & temp uploads cleaned afterward) |

### GitHub Actions CI Verification (Temporary CI PostgreSQL Containers)
- **Verified Code Commit:** `6ab8083678c12bae0d8011e45dc41efd32a45ee2`
- **Pull Request CI Run URL:** `https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/44828855904` (**SUCCESS**)
- **Push CI Run URL:** `https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/44828846132` (**SUCCESS**)
  - **Backend Migrations & Pytest** (`ID 136608281520`, 54s): Alembic `0003_stage2_moderation (head)`; Pytest **38 passed (14.77s)**.
  - **Frontend Vitest & Production Build** (`ID 136608282063`, 25s): Vitest **11 passed (3 files)**; `tsc -b && vite build` → `✓ built in 3.25s`.
  - **End-to-End Playwright Browser Tests** (`ID 136608717147`, 1m 27s): Playwright Chromium → **3 passed (7.0s)** with zero logging errors.
- **Total Automated Tests Passed in CI:** **52 / 52** (38 Pytest + 11 Vitest + 3 Playwright E2E) + Alembic round-trip + TypeScript production build.

---

## 7. Security Checks

- Admin moderation bypass closed (DB column separation + backend `403` guard + frontend UI lock).
- Unified buyer visibility enforced across catalog, detail, quotes, storefronts, supplier counts, and public image delivery (`Cache-Control: no-store`).
- Image uploads fully decoded, dimension/pixel/frame bounded, re-encoded cleanly, and serialized under PostgreSQL `FOR UPDATE` locks + unique constraints.
- Validation error sanitizer (`backend/app/core/validation.py`) now enforces a strict allowlist of known API schema locations (`ALLOWED_LOC_SEGMENTS`), masking arbitrary client-supplied keys to `"unknown_field"` in both HTTP `422` responses and route-template warning logs.
- Log redaction filter (`backend/app/core/logging_config.py`) now redacts single- and double-quoted credentials containing whitespace as well as Bearer tokens, while preserving `uvicorn.access` tuple formatting.
- Verified `huzaifa123678/b2b-ai-marketplace` remains **`PRIVATE`** (`isPrivate: true`), zero `.env` or PDF files tracked.

---

## 8. GitHub Branch, Commit, CI & Pull Request Identity

- **Absolute Local Repository Path:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`
- **GitHub Repository URL:** `https://github.com/huzaifa123678/b2b-ai-marketplace` (**PRIVATE**)
- **Feature Branch:** `stage2-marketplace` (from `main` at `5dd8ae901d6c6eda5ae2722fd033f57a3a0df9af`)
- **Stage 2 Fix Implementation Commit:** `6ab8083678c12bae0d8011e45dc41efd32a45ee2`
- **Verified CI Runs:** PR Run `44828855904` & Push Run `44828846132` (**SUCCESS**)
- **Pull Request URL:** `https://github.com/huzaifa123678/b2b-ai-marketplace/pull/1` (`stage2-marketplace` → `main`, **OPEN / UNMERGED**)

---

## 9. Known Limitations

- Stage 3–5 scope (RFQs, quotations, order placement/tracking, payments, notifications, AI features) intentionally deferred.
- Shared/public deployment hardening items tracked in Stage 1 final review (placeholder `JWT_SECRET_KEY` startup rejection, application-layer login throttling, surfacing logout revocation failures in `AuthContext.tsx`, explicit local bootstrap env guard, and DB server/name identity verification in `conftest.py`) remain documented as pre-deployment hardening items.

---

## 10. Exact Instructions for Running the Marketplace Locally

```powershell
# Terminal 1 — Backend API
cd C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace\backend
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\uvicorn.exe app.main:app --reload --host 127.0.0.1 --port 8000

# Terminal 2 — Frontend Dev Server
cd C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace\frontend
npm run dev
```

Open `http://127.0.0.1:5173`.
