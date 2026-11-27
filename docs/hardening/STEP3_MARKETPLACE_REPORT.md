# Hardening Step 3 of 8 — Marketplace Functional Testing & Hardening Report

**Date:** 2026-11-27  
**Branch:** `hardening-step3-marketplace` *(branched from `hardening-step2-auth-api-security` @ `2a3abf1f71b2449d07e3f93b986b484d64c21ef8`)*  
**Step 2 Independent Security Approval Status:** **PENDING** *(Step 2 Fix Round 4 has NOT received independent approval yet; recorded honestly per Step 3 baseline rules)*  
**Methodology:** Specification-Driven Development + Invariant-Based Testing + TDD (`Red -> Green -> Refactor`)  
**Repository:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`

---

## 1. Executive Summary

Hardening Step 3 audited and verified all existing marketplace functionality across **Product Management**, **Categories & Search**, **Bulk Pricing & MOQ**, **Inventory Integrity**, **Supplier Profiles & Admin Moderation**, and **Product Images**, while preserving all Step 2 security protections, existing migrations (`0011_step2_security_hardening`), tests, demo assets, untracked Stage 2 review reports, and **OPEN GitHub Issue `#3`**.

Five confirmed functional and data-integrity defects (`MKT-01` through `MKT-05`) were reproduced first via failing regression tests (**Red phase**), resolved with minimal safe fixes without schema migrations, and permanently locked down with **`8` new backend Pytest tests** (`backend/tests/test_step3_marketplace_hardening.py`) and **`2` new frontend Vitest tests** (`frontend/src/__tests__/Step3MarketplaceHardening.test.tsx`).

---

## 2. Marketplace Feature Inventory & Verification Matrix

| Area | Endpoints & UI Pages | Core Business Invariants Verified | Status |
|---|---|---|---|
| **1. Product Management** | `POST/GET /supplier/products`, `GET/PUT/DELETE /supplier/products/{id}`; `SupplierProductsPage.tsx`, `SupplierProductFormPage.tsx` | Supplier ownership (`403` cross-tenant), atomic `FOR UPDATE` edits + rollback on failure, unique `(supplier_id, sku)` (`409`) while cross-supplier identical SKUs allowed, soft deactivation preserves existing `Order`/`RFQ`/`Quotation` references, explicit `null` on non-nullable fields rejected `422` (`MKT-03`) while `sku: null`/`subcategory_id: null` clear cleanly. | **VERIFIED** |
| **2. Categories & Search** | `GET /categories`, `GET/POST/PUT /admin/categories`, `GET /marketplace/products`, `GET /marketplace/products/{id}`, `GET /marketplace/suppliers/{id}`; `MarketplaceCatalogPage.tsx`, `ProductDetailPage.tsx`, `SupplierStorefrontPage.tsx` | 2-level hierarchy enforced (`400` on 3rd level), duplicate top-level & child category names rejected `409` case-insensitively with per-level advisory lock (`MKT-01`), inactive parent/subcategory hides products consistently across catalog/detail/storefront/images/pricing, `ILIKE` wildcard escaping, `min_price <= max_price`, deterministic sorting & pagination, stale-response request guard on `MarketplaceCatalogPage` (`MKT-05`). | **VERIFIED** |
| **3. Bulk Pricing & MOQ** | `PUT /supplier/products/{id}/pricing-tiers`, `POST /marketplace/products/{id}/calculate-price`; `ProductDetailPage.tsx` | Strict integer quantities (`StrictInt` rejects bool/float/`<=0`), MOQ enforcement (`<MOQ` -> `400`), `>available_stock` -> `400`, exact `Decimal` (`ROUND_HALF_UP`) PKR arithmetic across tier min/max boundaries, gap fallback to `base_price_pkr`, open-ended final tier, non-overlapping ranges enforced in Python (`422`) and PostgreSQL GiST (`409`), concurrent tier updates serialized via `FOR UPDATE`. | **VERIFIED** |
| **4. Inventory Integrity** | `GET /supplier/inventory`, `PUT /supplier/products/{id}/inventory`; `SupplierInventoryPage.tsx` | Non-negative `available_quantity` and `reserved_quantity` (`CheckConstraint` + `NonNegativeStrictInt`), supplier stock updates never reduce `reserved_quantity` (existing order reservations preserved), total capacity `available + reserved <= 100,000,000` (`409`), concurrent updates serialized via `FOR UPDATE`, catalog visibility tracks `available_quantity >= min_order_quantity > 0`. | **VERIFIED** |
| **5. Supplier Profiles & Admin Moderation** | `GET/PUT /supplier/profile`, `GET /admin/products`, `PATCH /admin/products/{id}/status`; `ProfilePage.tsx`, `AdminCatalogPage.tsx` | Supplier optional `contact_email` clearable via `""`/whitespace (`MKT-02`), `verification_status` protected (`extra="forbid"` -> `422`), unique `registration_number` (`409`), deactivated supplier hidden across all buyer endpoints, admin suspension prevents supplier reactivation (`403`), `status_filter=inactive` matches `metrics.inactive_products` (`MKT-04`), `AdminCatalogPage` paginates (`page_size=20`), displays `admin_suspension_reason`, and guards against stale search responses (`MKT-05`). | **VERIFIED** |
| **6. Product Images** | `POST/DELETE /supplier/products/{id}/images`, `GET /supplier/products/{id}/images/{img}/content`, `GET /admin/products/{id}/images/{img}/content`, `GET /marketplace/images/{img}` | Max 6 images, ownership isolation (`403`), primary promotion on primary image deletion, DB commit precedes disk unlink (file preserved if DB commit fails), immediate `404` on takedown/OOS, all Step 2 upload security protections preserved untouched. | **VERIFIED** |

---

## 3. Confirmed Defects, Root Causes, Fixes & TDD Evidence

| ID | Severity | Area | Root Cause | Minimal Safe Fix | TDD Red -> Green Evidence |
|---|---|---|---|---|---|
| **MKT-01** | **P2** | Categories | PostgreSQL `UNIQUE (parent_id, name)` treats `NULL != NULL`, allowing duplicate top-level categories (`parent_id IS NULL`) to succeed with `201` (`slug-2`) instead of `409 Conflict`. | Added `_assert_unique_category_name_at_level()` in `backend/app/services/marketplace_service.py` using `pg_advisory_xact_lock` per parent level and case-insensitive `func.lower(Category.name)` duplicate check in both `create_category()` and `update_category()`. | **Red:** `test_mkt01_duplicate_top_level_category_names_rejected_with_409` got `201` (`slug="precision-hydraulics-2"`). **Green:** Exact, case-variant, and rename duplicates return `409`. |
| **MKT-02** | **P2** | Supplier Profile | `SupplierProfileUpdateRequest.contact_email: EmailStr \| None` lacked a `mode="before"` empty-string coercion validator, rejecting `""` / `"   "` with `422` when a supplier cleared their optional contact email. | Added `@field_validator("contact_email", mode="before")` in `backend/app/schemas/supplier.py` to reject NUL bytes, strip whitespace, and coerce empty strings to `None` before `EmailStr` validation. | **Red:** `test_mkt02_supplier_profile_can_clear_optional_contact_email_with_empty_string` got `422`. **Green:** Returns `200` with `contact_email: None`; invalid non-empty email still returns `422`. |
| **MKT-03** | **P2** | Product Update | Sending explicit `null` for non-nullable fields (`base_price_pkr: null`, `is_active: null`) passed Pydantic validation and triggered PostgreSQL `NotNullViolation`, which `update_supplier_product()` misreported as `409 Conflicting product or pricing-tier update detected`. | Added `@model_validator(mode="after")` (`reject_explicit_null_on_non_nullable_fields`) on `ProductUpdateRequest` in `backend/app/schemas/marketplace.py` checking `self.model_fields_set` for non-nullable fields while preserving nullable `sku: null` and `subcategory_id: null`. | **Red:** `test_mkt03_product_update_rejects_explicit_null_on_non_nullable_fields_with_422` got `409`. **Green:** All non-nullable `null`s return `422`; `sku: null` and `subcategory_id: null` return `200`. |
| **MKT-04** | **P2** | Admin Catalog Filter | `get_admin_catalog_overview()` counted `metrics.inactive_products` as `is_active=False AND is_admin_suspended=False`, but `status_filter="inactive"` queried only `is_active=False`, causing suspended+inactive listings to leak into the `"Supplier Inactive"` list and mismatch the KPI count. | Updated `status_filter == "inactive"` in `backend/app/services/marketplace_service.py` to filter `Product.is_active.is_(False), Product.is_admin_suspended.is_(False)`. | **Red:** `test_mkt04_admin_catalog_inactive_filter_matches_inactive_metric_and_excludes_suspended` saw suspended product in `status_filter=inactive`. **Green:** Excluded; list total equals `metrics.inactive_products`. |
| **MKT-05** | **P2** | Marketplace & Admin Catalog UI | `AdminCatalogPage.tsx` hardcoded `page: 1, page_size: 30` with no pagination controls (items > 30 unreachable), never rendered `admin_suspension_reason`, and neither `AdminCatalogPage.tsx` nor `MarketplaceCatalogPage.tsx` guarded against out-of-order delayed search responses. | Added `page` state + `Previous`/`Next` pagination controls (`page_size=20`), suspension reason display, and monotonic `requestIdRef` stale-response guards to `frontend/src/pages/AdminCatalogPage.tsx` and `frontend/src/pages/MarketplaceCatalogPage.tsx`. | **Red:** Both tests in `Step3MarketplaceHardening.test.tsx` failed (missing suspension reason/pagination; stale response overwrote newer catalog search). **Green:** Both pass cleanly. |

---

## 4. Verification Results (Isolated `TEST_DATABASE_URL` & Disposable `UPLOAD_DIR`)

| Suite / Check | Scope | Result |
|---|---|---|
| **TDD Red Phase** | `test_step3_marketplace_hardening.py` + `Step3MarketplaceHardening.test.tsx` on `2a3abf1f` | All 5 defects (`MKT-01`–`MKT-05`) reproduced Red |
| **Full Backend Pytest** | `286` tests (`275` Step 3 baseline + `2` Round 1 independent + `5` Fix Round 1 + `2` Round 1 re-review independent + `2` Fix Round 2 tests) on isolated `TEST_DATABASE_URL` | **`286 passed, 0 failed`** |
| **Alembic Verification** | Full round-trip (`downgrade base -> upgrade head`, `0011 <-> 0012`) & schema-drift check on `TEST_DATABASE_URL` | `0012_step3_category_uniqueness (head)` |
| **Full Frontend Vitest** | `26` test files (`92` Step 3 baseline + `3` Round 1 independent + `3` Fix Round 1 + `3` Round 1 re-review independent + `2` Fix Round 2 tests) | **`103 passed (103)`** |
| **TypeScript & Vite Build** | `npx tsc --noEmit` & `npm run build` | **`0` errors** (`1614` modules built) |
| **Playwright Chrome E2E** | Isolated `TEST_DATABASE_URL`, disposable `UPLOAD_DIR`, Uvicorn `--no-proxy-headers`, Chrome | **`9 passed, 0 failed`** |

> **Step 3 Fix Round 1 & Round 2 Updates (2026-11-28):** Resolved all Step 3 independent review findings (`STEP3-IND-01`–`STEP3-IND-03`, `R1-IND-01a/b`, and `R1-IND-02`) plus Section 5 functional gaps. See `docs/hardening/STEP3_FIX_ROUND1_REPORT.md` and `docs/hardening/STEP3_FIX_ROUND2_REPORT.md` for full Red/Green evidence, the unified Python/PostgreSQL category normalization contract, `LOCK TABLE categories IN SHARE MODE` migration concurrency protection, and read/write error isolation.

---

## 5. Changed Files in Step 3

- **Backend Application:**
  - `backend/app/services/marketplace_service.py` — `_assert_unique_category_name_at_level()` (`MKT-01`) and `status_filter == "inactive"` parity (`MKT-04`).
  - `backend/app/schemas/supplier.py` — `coerce_empty_contact_email_to_none` before-validator (`MKT-02`).
  - `backend/app/schemas/marketplace.py` — `reject_explicit_null_on_non_nullable_fields` model validator on `ProductUpdateRequest` (`MKT-03`).
- **Frontend Application:**
  - `frontend/src/pages/AdminCatalogPage.tsx` — Product pagination (`page_size=20`), `admin_suspension_reason` display, and `requestIdRef` stale-response guard (`MKT-05`).
  - `frontend/src/pages/MarketplaceCatalogPage.tsx` — `requestIdRef` stale-response guard (`MKT-05`).
- **Permanent Tests & Report:**
  - `backend/tests/test_step3_marketplace_hardening.py` *(new)* — 8 backend marketplace invariant & defect regression tests.
  - `frontend/src/__tests__/Step3MarketplaceHardening.test.tsx` *(new)* — 2 frontend catalog pagination & stale-response regression tests.
  - `docs/hardening/STEP3_MARKETPLACE_REPORT.md` *(new)*.

---

## 6. Remaining Risks & Deferred Items (Explicitly Tracked)

1. **Step 2 Independent Security Approval Pending:** Step 2 (`hardening-step2-auth-api-security` @ `2a3abf1f71b2449d07e3f93b986b484d64c21ef8`) has not yet received independent security review sign-off.
2. **Stage 3D Delivery Inventory Consumption (`REQ-ORD-04`):** Preserved existing order reservation/cancellation policy per Step 3 scope; `DELIVERED` order reservation consumption belongs to the Stage 3/Step 4+ order workflow hardening track.
3. **Unpaginated Supplier Inventory Endpoint (`GET /supplier/inventory`):** Functional for current B2B catalog sizes; pagination can be added if a single supplier exceeds hundreds of SKUs.
4. **Deferred Pre-Existing Items:** Admin user activation/supplier verification write APIs (`REQ-ADM-02`), frontend dependency major upgrades (`react-router-dom` v7 / `vitest` v5), external production TLS/HSTS/reverse-proxy verification, and **OPEN GitHub Issue `#3`** (Migration `0008` downgrade concurrency window).
