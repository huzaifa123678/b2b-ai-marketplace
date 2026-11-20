# Stage 2 Codex Review Fix Report

- **Project:** AI-Powered B2B E-Commerce & Supplier Marketplace
- **Branch:** `stage2-marketplace` (PR #1 targeting `main`, unmerged)
- **Review Reference:** [`docs/STAGE2_CODEX_REVIEW.md`](STAGE2_CODEX_REVIEW.md) (preserved untouched)
- **Date:** 2026-11-21
- **Status:** **FIXED & CI-VERIFIED (Ready for Independent Codex Re-Review)**

---

## 1. Defect-by-Defect Remediation Summary

All defects were first reproduced via automated tests in [`backend/tests/test_stage2_codex_fixes.py`](../backend/tests/test_stage2_codex_fixes.py) (9 failing assertions before fixes) and then resolved end-to-end:

### 1. Admin Moderation Bypass (P1 — Fixed)
- **Root Cause:** Both admin moderation and supplier deactivation wrote to `Product.is_active`, allowing a supplier to reactivate an admin-suspended listing.
- **Fix:**
  - Added `products.is_admin_suspended` (indexed boolean, default `false`) and `products.admin_suspension_reason` (`TEXT`) in [`backend/app/models/product.py`](../backend/app/models/product.py) and Alembic revision [`0003_stage2_moderation`](../backend/alembic/versions/0003_stage2_moderation_and_invariants.py).
  - Updated `PATCH /api/v1/admin/products/{product_id}/status` to write exclusively `is_admin_suspended` + `reason`, leaving supplier `is_active` independent.
  - Enforced backend guard in `update_supplier_product()` returning `403 Forbidden` if a supplier attempts `is_active: true` on a suspended product (`is_admin_suspended` is also excluded from `ProductUpdateRequest` with `extra="forbid"`).
  - Updated [`SupplierProductsPage.tsx`](../frontend/src/pages/SupplierProductsPage.tsx), [`SupplierProductFormPage.tsx`](../frontend/src/pages/SupplierProductFormPage.tsx), and [`AdminCatalogPage.tsx`](../frontend/src/pages/AdminCatalogPage.tsx) to show `"Suspended by Admin"`, replace Reactivate with `"Locked by Admin"`, and separate Suspend / Lift Suspension controls.
- **Tests:** `test_p1_supplier_cannot_reactivate_admin_suspended_product` (Pytest) + Vitest suspended-listing lock test.

### 2. Category, Subcategory, MOQ & Image Visibility Consistency (P2 & P3 — Fixed)
- **Root Cause:** Catalog/detail/storefront checked only top-level category, quotes omitted category checks, supplier counts diverged, listings with `0 < stock < MOQ` appeared in catalog, and `GET /api/v1/marketplace/images/{image_id}` ignored product visibility and cached responses for 1 hour.
- **Fix:**
  - Centralized ONE reusable predicate `_buyer_visible_products_query()` / `_is_product_buyer_visible()` in [`backend/app/services/marketplace_service.py`](../backend/app/services/marketplace_service.py) checking `is_active == True`, `is_admin_suspended == False`, `available_quantity >= min_order_quantity`, active parent category, and active subcategory (when set).
  - Applied consistently across catalog browse, product detail, bulk price calculation, supplier directory counts, supplier storefront, and public image delivery.
  - Updated `GET /api/v1/marketplace/images/{image_id}` to return `404` for hidden/suspended/OOS/sub-MOQ/inactive-category listings and emit `Cache-Control: no-store`.
  - Added JWT-protected owner/admin preview endpoints (`GET /api/v1/supplier/products/{product_id}/images/{image_id}/content` and `GET /api/v1/admin/products/{product_id}/images/{image_id}/content`, `Cache-Control: private, no-store`) and [`AuthenticatedImage.tsx`](../frontend/src/components/AuthenticatedImage.tsx).
- **Tests:** `test_p2_inactive_category_and_subcategory_hidden_consistently_across_all_buyer_paths`, `test_p2_image_visibility_enforces_takedown_and_protected_owner_admin_preview`, `test_p3_product_with_stock_below_moq_is_not_advertised_as_available`.

### 3. Image Upload Decode/Bounds & Concurrency Invariants (P2 — Fixed)
- **Root Cause:** Uploads verified container headers without full pixel decoding, dimension/frame caps, or `DecompressionBombError` handling, and concurrent image uploads could race on cap/sort_order/primary state.
- **Fix:**
  - Hardened [`backend/app/core/uploads.py`](../backend/app/core/uploads.py): enforces `4096x4096`px max dimensions, `16,000,000` max pixels, single frame (`n_frames <= 1`), catches `Image.DecompressionBombError`/`Warning` and truncated binaries as HTTP `400`, calls `img.load()` to decode all pixels, and re-encodes clean JPEG/PNG/WEBP output bytes.
  - Serialized per-product image mutations under PostgreSQL `SELECT ... FOR UPDATE` locks on `Product` inside `upload_supplier_product_image()` and `delete_supplier_product_image()`.
  - Added DB-level `uq_product_images_product_sort_order` and partial unique index `ix_product_images_one_primary_per_product` (`WHERE is_primary IS TRUE`) in migration `0003_stage2_moderation`.
- **Tests:** `test_p2_image_upload_rejects_truncated_and_oversized_dimensions_and_accepts_webp`, `test_p2_concurrent_image_uploads_preserve_primary_and_cap_invariants`.

### 4. Atomic Product Updates, Safe Create-with-Images & Strict Integer Quantities (P2 & P3 — Fixed)
- **Root Cause:** Edit submitted details, inventory, and tiers across three separate requests (risking partial saves), Create could duplicate listings on retry after an image upload failure, and quantity fields accepted JSON booleans (`true`/`false`).
- **Fix:**
  - Extended `ProductUpdateRequest` and `update_supplier_product()` to commit product details, inventory, and pricing tiers atomically in a single PostgreSQL transaction (validating tiers before mutation and rolling back completely on error).
  - Updated [`SupplierProductFormPage.tsx`](../frontend/src/pages/SupplierProductFormPage.tsx) to issue a single atomic `PUT` on edit and retain `createdProductId` during create so failed image uploads switch seamlessly into edit/retry without duplicate creation.
  - Applied `StrictInt` across all quantity, stock, threshold, MOQ, and pricing-tier request fields in [`backend/app/schemas/marketplace.py`](../backend/app/schemas/marketplace.py).
- **Tests:** `test_p2_atomic_product_update_rolls_back_all_fields_when_tiers_invalid`, `test_p3_quantity_and_stock_fields_reject_booleans_and_floats`, plus Vitest atomic-PUT test.

### 5. Stage 1 Validation Location & Log Redaction Gaps (P2 — Fixed)
- **Root Cause:** Regex location filter still permitted arbitrary identifier-shaped client keys in HTTP 422 / warnings, and the log filter did not redact quoted passwords containing whitespace.
- **Fix:**
  - Replaced regex matching in [`backend/app/core/validation.py`](../backend/app/core/validation.py) with explicit schema-field allowlist `ALLOWED_LOC_SEGMENTS`, masking all unknown keys to `"unknown_field"` with static messages.
  - Updated [`backend/app/core/logging_config.py`](../backend/app/core/logging_config.py) to redact double- and single-quoted values containing whitespace as well as unquoted values and Bearer tokens across root and app/uvicorn loggers while preserving `uvicorn.access` tuple formatting.
- **Tests:** `test_stage1_untrusted_identifier_location_never_echoed_in_response_or_logs`, `test_stage1_log_filter_redacts_quoted_passwords_with_whitespace`.

---

## 2. Files Changed in This Fix Pass (Commit `6ab8083`)

- **Created (3 code/test/migration files + this report):**
  - `backend/alembic/versions/0003_stage2_moderation_and_invariants.py`
  - `backend/tests/test_stage2_codex_fixes.py`
  - `frontend/src/components/AuthenticatedImage.tsx`
  - `docs/STAGE2_FIX_REPORT.md`
- **Modified (17 code/test files + completion report):**
  - `backend/app/api/v1/{admin,marketplace,supplier}.py`
  - `backend/app/core/{logging_config,uploads,validation}.py`
  - `backend/app/models/{product,product_image}.py`
  - `backend/app/schemas/marketplace.py`
  - `backend/app/services/marketplace_service.py`
  - `backend/tests/test_stage2_marketplace.py`
  - `frontend/src/lib/api.ts`, `frontend/src/types/marketplace.ts`
  - `frontend/src/pages/{AdminCatalogPage,SupplierProductFormPage,SupplierProductsPage}.tsx`
  - `frontend/src/__tests__/Stage2Marketplace.test.tsx`
  - `docs/STAGE2_COMPLETION_REPORT.md`
- **Preserved Untouched:** `docs/STAGE2_CODEX_REVIEW.md` (untracked, zero modifications).

---

## 3. Executed Test Commands & Results

### Local Verification (Dedicated `b2b_ai_marketplace_test` Only)
| Suite | Command | Result |
| --- | --- | --- |
| **Alembic Round-Trip** | `cd backend && $env:DATABASE_URL=$testDbUrl; .\.venv\Scripts\alembic.exe upgrade head && alembic downgrade base && alembic upgrade head && alembic current` | **PASS** (`0003_stage2_moderation (head)`) |
| **Backend Pytest** | `cd backend && .\.venv\Scripts\pytest.exe -v` | **38 passed, 0 failed** (21.87s) |
| **Frontend Vitest** | `cd frontend && npm test` | **11 passed, 0 failed** (3 files, 9.62s) |
| **Frontend Production Build** | `cd frontend && npm run build` | **PASS** (`tsc -b && vite build`, 0 errors, 6.07s) |
| **Playwright Chrome E2E** | `cd tests/e2e && PLAYWRIGHT_CHANNEL=chrome npx playwright test --workers=1` | **3 passed, 0 failed** (11.9s) |

### GitHub Actions CI Verification
- **Code Commit:** `6ab8083678c12bae0d8011e45dc41efd32a45ee2`
- **PR CI Run:** `https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/44828855904` (**SUCCESS**)
- **Push CI Run:** `https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/44828846132` (**SUCCESS**)
  - Backend Migrations & Pytest: **PASS** (`0003_stage2_moderation (head)`, **38 passed**)
  - Frontend Vitest & Production Build: **PASS** (**11 passed**, `built in 3.25s`)
  - End-to-End Playwright Browser Tests: **PASS** (**3 passed**, zero logging errors)

---

## 4. Remaining Issues / Deferred Pre-Deployment Hardening

- **All Stage 2 P1, P2, and P3 findings and both Stage 1 validation/log-redaction findings from `docs/STAGE2_CODEX_REVIEW.md` are resolved and verified.**
- Pre-deployment hardening items carried over from Stage 1 (rejecting `.env.example` placeholder `JWT_SECRET_KEY` at startup, application-layer login throttling, surfacing logout revocation failures in `AuthContext.tsx`, explicit local-env requirement for `bootstrap_admin.py`, and DB server/name identity verification in `conftest.py`) remain tracked for dedicated pre-deployment hardening prior to shared/public rollout.
- PR #1 remains **OPEN / UNMERGED** and Stage 3 has **not** started.

---

## 5. Repository Identity

- **Absolute Path:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`
- **Branch:** `stage2-marketplace`
- **Fix Code Commit:** `6ab8083678c12bae0d8011e45dc41efd32a45ee2`
- **Pull Request:** `https://github.com/huzaifa123678/b2b-ai-marketplace/pull/1` (**OPEN / UNMERGED**)
- **Preserved Untracked File:** `docs/STAGE2_CODEX_REVIEW.md`
