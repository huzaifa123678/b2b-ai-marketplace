# Hardening Step 3 — Fix Round 1 Report

**Date:** 2026-11-28  
**Branch:** `hardening-step3-marketplace`  
**Starting HEAD:** `a498a7a65b5722901a2e08b3ee3cf5d60c167260`  
**Red-Phase Test Preservation Commit:** `7303797` *(preserves all 5 failing independent regression tests before implementation)*  
**Step 2 Independent Security Approval Status:** **PENDING** *(explicitly not claimed)*  
**Methodology:** Spec-Driven Development + TDD (`Red -> Green -> Refactor`) + Database-Level Business Invariants

---

## 1. Summary of Findings & Resolutions

| Finding | Severity | Resolution | Key Files |
|---|---|---|---|
| **`STEP3-IND-01`** — Category Uniqueness, Cross-Parent Concurrent Slug Collision & DB-Level Integrity | **P2** | Added Alembic migration `0012_step3_category_uniqueness` with read-only pre-apply conflict detection (fails loudly via `RuntimeError` without deleting, renaming, or merging existing rows) and two PostgreSQL partial functional unique indexes (`uq_categories_root_normalized_name` on `(lower(btrim(name))) WHERE parent_id IS NULL` and `uq_categories_child_parent_normalized_name` on `(parent_id, lower(btrim(name))) WHERE parent_id IS NOT NULL`), aligned in `Category.__table_args__`. Enforced deterministic lock ordering in `marketplace_service.py` (**Level 1:** `category:level:{parent_id\|root}` -> **Level 2:** `category:slug:{base_slug}`), bounded `SAVEPOINT` (`db.begin_nested()`) retry for `uq_categories_slug` conflicts under `REPEATABLE READ`, and accurate constraint-based `409` error classification. | `backend/alembic/versions/0012_step3_category_uniqueness.py`, `backend/app/models/category.py`, `backend/app/services/marketplace_service.py` |
| **`STEP3-IND-02`** — Pagination Recovery After Moderation / Result-Count Shrinkage | **P2** | Added strictly decreasing page clamping (`clampedPage = Math.max(1, total_pages); if (clampedPage < page) { setPage(clampedPage); return; }`) in `AdminCatalogPage.tsx`, `MarketplaceCatalogPage.tsx`, and `SupplierProductsPage.tsx`. Automatically refetches the last available page (including `page = 1` for zero-result sets), preserves active search/filter state, prevents infinite refetch loops, and keeps `requestIdRef` delayed-response protection intact. | `frontend/src/pages/AdminCatalogPage.tsx`, `frontend/src/pages/MarketplaceCatalogPage.tsx`, `frontend/src/pages/SupplierProductsPage.tsx` |
| **`STEP3-IND-03`** — Stale Results Displayed on Failed Filter / Page Requests | **P2** | Associated rendered results with the exact active query key (`loadedQueryKey === activeQueryKey`), cleared stale result state on request failure, kept filter/search controls accessible, added working **`Retry`** actions on `AdminCatalogPage`, `MarketplaceCatalogPage`, and `SupplierProductsPage`, and ensured delayed outdated responses cannot restore stale rows after failure. | `frontend/src/pages/AdminCatalogPage.tsx`, `frontend/src/pages/MarketplaceCatalogPage.tsx`, `frontend/src/pages/SupplierProductsPage.tsx` |
| **Additional Functional Gaps (Section 5)** | **P3** | (1) Added full pagination (`page_size=20`, `Previous`/`Next`, page recovery, `requestIdRef`, error `Retry`) to `SupplierProductsPage.tsx` so suppliers can navigate beyond 30 products. (2) Eliminated redundant stale-page fetch on `MarketplaceCatalogPage.tsx` `<form>` submit when `page > 1`. (3) Added explicit-null `422` validation on required `SupplierProfileUpdateRequest` fields (`full_name`, `company_name`) and `CategoryUpdateRequest` fields (`name`, `is_active`), while keeping optional fields (`contact_email`, `description`) clearable via `null` and omitted fields unchanged. | `frontend/src/pages/SupplierProductsPage.tsx`, `frontend/src/pages/MarketplaceCatalogPage.tsx`, `backend/app/schemas/supplier.py`, `backend/app/schemas/marketplace.py` |

---

## 2. Database Constraints & Business Invariants (`0012_step3_category_uniqueness`)

1. **Root Normalized Uniqueness (`uq_categories_root_normalized_name`):** `UNIQUE (lower(btrim(name))) WHERE parent_id IS NULL` — guarantees case- and whitespace-normalized root category uniqueness at the PostgreSQL schema level under `READ COMMITTED`, `REPEATABLE READ`, and direct SQL writes.
2. **Child Normalized Uniqueness (`uq_categories_child_parent_normalized_name`):** `UNIQUE (parent_id, lower(btrim(name))) WHERE parent_id IS NOT NULL` — enforces normalized uniqueness per parent while permitting identical subcategory names under distinct parents.
3. **Pre-Apply Conflict Detection:** `_detect_existing_category_conflicts()` inspects both root and child duplicate groups before DDL; if any conflict exists, migration aborts atomically with `RuntimeError` without modifying or deleting existing records.
4. **Deterministic Lock Order:** `category:level:{parent_id|root}` (Level 1) -> `category:slug:{base_slug}` (Level 2, `create_category` only) forms an acyclic 2-level lock hierarchy (deadlock-free), backed by `SAVEPOINT` retry for `uq_categories_slug` under `REPEATABLE READ`.

---

## 3. Red -> Green Evidence

- **Red Phase (Commit `7303797` on `a498a7a6`):**
  - `pytest tests/test_step3_independent_review.py`: **`2 failed`** (`STEP3-IND-01a` hit `uq_categories_slug` -> false `409`; `STEP3-IND-01b` committed duplicate root categories under `REPEATABLE READ`).
  - `vitest run src/__tests__/Step3IndependentReview.test.tsx`: **`3 failed`** (`STEP3-IND-02a` stranded on `"Page 2 of 1"`; `STEP3-IND-02b` stranded with hidden pagination; `STEP3-IND-03` kept stale product visible under error banner).
- **Green Phase (Post-Implementation, All 5 Preserved Independent Tests Unweakened):**
  - `pytest tests/test_step3_independent_review.py tests/test_step3_fix_round1.py tests/test_step3_marketplace_hardening.py`: **`15 passed, 0 failed`**.
  - `vitest run src/__tests__/Step3IndependentReview.test.tsx src/__tests__/Step3FixRound1.test.tsx src/__tests__/Step3MarketplaceHardening.test.tsx`: **`8 passed, 0 failed`**.

---

## 4. Verification Results (Isolated `TEST_DATABASE_URL` & Disposable `UPLOAD_DIR`)

| Suite / Check | Result |
|---|---|
| **Full Backend Pytest** | **`282 passed, 0 failed`** (`275` baseline + `2` preserved independent + `5` new Round 1 concurrency/migration/null tests) |
| **Full Frontend Vitest** | **`98 passed, 0 failed`** across `24` test files (`92` baseline + `3` preserved independent + `3` new Round 1 tests) |
| **Playwright Chrome E2E** | **`9 passed, 0 failed`** (isolated `TEST_DATABASE_URL`, disposable `UPLOAD_DIR`, Uvicorn `--no-proxy-headers`, live access-log redaction verified) |
| **TypeScript & Vite Build** | **`PASS`** (`npx tsc --noEmit` 0 errors; `npm run build` 1614 modules built) |
| **Alembic Round-Trip & Drift Check** | **`PASS`** (`upgrade head -> downgrade base -> upgrade head -> 0012_step3_category_uniqueness (head)`; zero drift on new `categories` indexes) |

---

## 5. Changed Files

- **Backend Application & Migration:**
  - `backend/alembic/versions/0012_step3_category_uniqueness.py` *(new)*
  - `backend/app/models/category.py`
  - `backend/app/services/marketplace_service.py`
  - `backend/app/schemas/marketplace.py`
  - `backend/app/schemas/supplier.py`
- **Frontend Application:**
  - `frontend/src/pages/AdminCatalogPage.tsx`
  - `frontend/src/pages/MarketplaceCatalogPage.tsx`
  - `frontend/src/pages/SupplierProductsPage.tsx`
- **Tests & Documentation:**
  - `backend/tests/test_step3_independent_review.py` *(preserved from independent review, committed in Red phase `7303797`)*
  - `frontend/src/__tests__/Step3IndependentReview.test.tsx` *(preserved from independent review, committed in Red phase `7303797`)*
  - `backend/tests/test_step3_fix_round1.py` *(new)*
  - `frontend/src/__tests__/Step3FixRound1.test.tsx` *(new)*
  - `backend/tests/conftest.py`, `backend/tests/test_stage3c_fix_round1_independent.py`, `backend/tests/test_stage3c_independent_review.py`, `backend/tests/test_stage3c_orders.py`, `backend/tests/test_step2_fix_round1.py` *(head revision string updated `0011_step2_security_hardening` -> `0012_step3_category_uniqueness`; zero assertions weakened)*
  - `docs/hardening/STEP3_FIX_ROUND1_REPORT.md` *(new)*
  - `docs/hardening/STEP3_MARKETPLACE_REPORT.md` *(updated)*

---

## 6. Remaining Risks & Tracked Items

1. **Step 2 Independent Security Approval:** Remains **PENDING** (not claimed).
2. **Open GitHub Issue `#3`:** Preserved open (Stage 3B migration `0008` downgrade concurrency window).
3. **Pre-existing `alembic check` baseline:** Seven pre-existing Stage 1/2 `unique=True, index=True` column constraints vs explicit `UniqueConstraint` declarations remain untouched; migration `0012` introduced zero drift.
4. **Intentional API Contract Tightening (Section 5):** Sending explicit `null` for required non-nullable fields `full_name` / `company_name` on `PUT /api/v1/supplier/profile` or `name` / `is_active` on `PUT /api/v1/admin/categories/{id}` now returns `422` instead of silently ignoring `null`, matching `ProductUpdateRequest` (`MKT-03`). Omitted fields remain unchanged and optional fields (`contact_email`, `description`) remain clearable via `null`.
