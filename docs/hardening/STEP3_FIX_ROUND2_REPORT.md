# Hardening Step 3 — Fix Round 2 Report

**Date:** 2026-11-28  
**Branch:** `hardening-step3-marketplace`  
**Starting HEAD:** `cee926b11e91a1bc0241e76dfa4bdabab7d45f74`  
**Red-Phase Test Preservation Commit:** `6b77496` *(preserves all 5 failing independent Round 1 re-review regression tests unchanged before implementation)*  
**Step 2 Independent Security Approval Status:** **PENDING** *(explicitly not claimed)*  
**Methodology:** Minimal, Invariant-Driven TDD (`Red -> Green -> Refactor`)

---

## 1. Root Cause & Resolution Summary

| Finding | Severity | Root Cause | Minimal Invariant-Driven Resolution | Key Files |
|---|---|---|---|---|
| **`R1-IND-01a`** — Category Name Normalization Parity | **P2** | Python validators trimmed all Unicode/control whitespace (`str.strip()`), whereas PostgreSQL single-arg `btrim(name)` only trimmed ASCII space (`0x20`), allowing `\t`/`\n`/NBSP-padded duplicates to bypass migration conflict detection, DB unique indexes, and API duplicate checks. | Defined one shared, locale-independent, `IMMUTABLE` trim character set (`CATEGORY_TRIM_CHARS` / `CATEGORY_NORMALIZED_NAME_SQL`) covering ASCII space, `\t`, `\n`, `\r`, `\v`, `\f`, NBSP (`U+00A0`), and Unicode spaces (`U+1680`, `U+2000`–`U+200A`, `U+2028`, `U+2029`, `U+202F`, `U+205F`, `U+3000`). Aligned Pydantic validators (`strip_category_name`), service lookup (`func.lower(func.btrim(Category.name, CATEGORY_TRIM_CHARS)) == normalize_category_name(name)` with immediate `db.rollback()` on `409`), ORM `Category.__table_args__` indexes, and migration `0012` conflict detection & unique indexes. | `backend/app/models/category.py`, `backend/app/schemas/marketplace.py`, `backend/app/services/marketplace_service.py`, `backend/alembic/versions/0012_step3_category_uniqueness.py` |
| **`R1-IND-01b`** — Migration `0012` Concurrency Race | **P2** | `0012_step3_category_uniqueness.upgrade()` executed `_detect_existing_category_conflicts()` under a plain `SELECT` (`ACCESS SHARE`) before `CREATE UNIQUE INDEX` acquired a `SHARE` lock, allowing an in-flight concurrent duplicate `INSERT` to commit after conflict detection and bypass the structured conflict `RuntimeError`. | Added `_assert_read_committed_isolation(bind)` (rejecting non-`READ COMMITTED` sessions so post-lock snapshots always see committed writers) and acquired `LOCK TABLE categories IN SHARE MODE` strictly **before** `_detect_existing_category_conflicts(bind)`, holding the lock continuously through both `CREATE UNIQUE INDEX` statements until commit without modifying or deleting any existing category rows. | `backend/alembic/versions/0012_step3_category_uniqueness.py` |
| **`R1-IND-02`** — Frontend Read/Write Error Isolation & Stale Tab Count | **P2** | `AdminCatalogPage` and `SupplierProductsPage` shared a single `error` state between read queries and write mutations, causing failed mutations (`409` duplicate category, `503` product toggle) to wipe valid loaded product tables; additionally, `AdminCatalogPage` rendered stale `Products (N)` tab counts when a new filter load failed. | Separated `loadError` (read/query failures, paired with `Retry`) from `actionError` (mutation failures, displayed without hiding valid loaded product tables). Bound both `Products (N)` tab count and table rows on `AdminCatalogPage` to `isCurrentQueryLoaded = !loadError && overview !== null && loadedQueryKey === activeQueryKey`. Added monotonic `mutationIdRef` + `activeQueryKeyRef` guards so outdated delayed mutation responses cannot corrupt current query state. | `frontend/src/pages/AdminCatalogPage.tsx`, `frontend/src/pages/SupplierProductsPage.tsx` |

---

## 2. Category Name Normalization Contract

- **Trimmed Leading/Trailing Whitespace Set (`CATEGORY_TRIM_CHARS`):**
  ASCII space (`U+0020`), horizontal tab (`\t`), line feed (`\n`), carriage return (`\r`), vertical tab (`\v`), form feed (`\f`), NBSP (`U+00A0`), Ogham space mark (`U+1680`), En/Em/Figure/Hair/Thin spaces (`U+2000`–`U+200A`), line/paragraph separators (`U+2028`, `U+2029`), narrow NBSP (`U+202F`), medium mathematical space (`U+205F`), and ideographic space (`U+3000`).
- **Internal Whitespace:** Preserved as entered (no collapsing of interior spaces) identically in Python and PostgreSQL.
- **Case Folding & Collation Semantics:** Both Python `str.lower()` and PostgreSQL `lower()` perform simple (1-to-1) Unicode lowercase mapping under the database's UTF-8 collation (not full multi-character Unicode casefold such as `ß -> ss`), ensuring deterministic agreement between Python validation and PostgreSQL `IMMUTABLE` expression indexes (`uq_categories_root_normalized_name` and `uq_categories_child_parent_normalized_name`).

---

## 3. Migration Compatibility & Safety Assessment (`0012_step3_category_uniqueness`)

- **Deployment Assessment:** Checked the non-test local development database (`b2b_ai_marketplace_dev`, read-only `SELECT version_num FROM alembic_version` -> `0010_stage3d_order_tracking`). Migration `0012_step3_category_uniqueness` has **never** been applied outside disposable `TEST_DATABASE_URL` and ephemeral CI containers, and `hardening-step3-marketplace` has never been merged into `main`. Updating `0012_step3_category_uniqueness` in place on this feature branch preserves clean linear history without rewriting any deployed environment.
- **Concurrency & Rollback Safety:** Verified `READ COMMITTED` enforcement, `LOCK TABLE categories IN SHARE MODE` held across conflict detection and index creation, non-destructive conflict reporting (existing rows preserved untouched on failure), clean `downgrade -> 0011` and `downgrade -> base -> upgrade head`, and **zero schema drift** on both new indexes under `alembic check`.

---

## 4. Red -> Green Evidence & Actual Test Results

- **Red Phase (Commit `6b77496` on `cee926b`):**
  - `pytest tests/test_step3_fix_round1_independent.py`: **`2 failed`** (`R1-IND-01a` returned `201` against `'\tIndustrial Boilers\n'`; `R1-IND-01b` bypassed `_detect_existing_category_conflicts` with raw `UniqueViolation`).
  - `vitest run src/__tests__/Step3FixRound1Independent.test.tsx`: **`3 failed`** (`R1-IND-02a/b` wiped valid loaded tables on mutation failure; `R1-IND-02c` kept stale `Products (25)` tab badge on read failure).
- **Green Phase (All 5 Preserved Independent Tests Unchanged + New Round 2 Tests):**

| Verification Suite | Scope | Actual Result |
|---|---|---|
| **Targeted Round 2 Backend** | `test_step3_fix_round1_independent.py` (2) + `test_step3_fix_round2.py` (2) + `test_step3_independent_review.py` (2) + `test_step3_fix_round1.py` (5) | **`11 passed, 0 failed`** |
| **Full Backend Pytest (`TEST_DATABASE_URL`)** | `286` tests *(minimum required: 284)* | **`286 passed, 0 failed`** |
| **Full Frontend Vitest** | `26` test files, `103` tests *(minimum required: 101; includes `Step3FixRound1Independent.test.tsx` (3) + `Step3FixRound2.test.tsx` (2))* | **`103 passed, 0 failed`** |
| **TypeScript & Vite Build** | `npx tsc --noEmit` & `npm run build` | **`PASS` (`0` errors, `1614` modules built)** |
| **Playwright Chrome E2E** | `9` specs on isolated `TEST_DATABASE_URL` + disposable `UPLOAD_DIR` + Uvicorn `--no-proxy-headers` | **`9 passed, 0 failed`** |
| **Alembic Round-Trip & Drift** | `downgrade base -> upgrade head` + `downgrade 0011 -> upgrade head` + `alembic check` | **`PASS`** (`0012_step3_category_uniqueness (head)`, zero drift on `0012` indexes) |

---

## 5. Changed Files

- **Backend:**
  - `backend/app/models/category.py`
  - `backend/app/schemas/marketplace.py`
  - `backend/app/services/marketplace_service.py`
  - `backend/alembic/versions/0012_step3_category_uniqueness.py`
  - `backend/tests/test_step3_fix_round1_independent.py` *(preserved in Red commit `6b77496`)*
  - `backend/tests/test_step3_fix_round2.py` *(new)*
- **Frontend:**
  - `frontend/src/pages/AdminCatalogPage.tsx`
  - `frontend/src/pages/SupplierProductsPage.tsx`
  - `frontend/src/__tests__/Step3FixRound1Independent.test.tsx` *(preserved in Red commit `6b77496`)*
  - `frontend/src/__tests__/Step3FixRound2.test.tsx` *(new)*
- **Reports:**
  - `docs/hardening/STEP3_FIX_ROUND2_REPORT.md` *(new)*
  - `docs/hardening/STEP3_MARKETPLACE_REPORT.md` *(updated)*

---

## 6. Remaining Limitations & Tracked Items

1. **Step 2 Independent Security Approval:** Remains **PENDING** (not claimed).
2. **GitHub Issue `#3`:** Preserved **OPEN** (Stage 3B migration `0008` downgrade concurrency window).
3. **Unicode Case-Folding Scope:** Simple 1-to-1 `lower()` is used consistently in Python and PostgreSQL; full multi-character Unicode casefold (e.g., German `ß` vs `ss`) is outside the current simple-lowercase contract.
4. **Pre-existing `alembic check` Baseline:** Seven pre-existing Stage 1/2 `unique=True, index=True` ORM constraints remain untouched; `0012_step3_category_uniqueness` introduces zero schema drift.
