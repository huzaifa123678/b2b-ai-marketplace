# Hardening Step 1 — Existing Test Baseline & Execution Report

**Audit Baseline Branch:** `stage3d-stage4-dashboards` (`b3e4c0c91bf215a99971154eb79a3ff7e0ee693d`)  
**Execution Date:** 2026-11-24  
**Code Modification Status:** Zero source, test, or migration files modified.  
**Database Safety:** All database-backed tests and Alembic checks ran strictly against the isolated `TEST_DATABASE_URL` (`b2b_ai_marketplace_test`) and temporary upload directories (`tempfile.mkdtemp`). Neither `b2b_ai_marketplace_dev` nor `backend/storage/uploads/` was mutated.

---

## 1. Comparison Against Previously Reported Baseline

| Verification Suite | Previous Reported Baseline | Observed Step 1 Baseline | Match / Delta | Status |
|---|---:|---:|---|---|
| **Backend Pytest** | `200` passed | **`200 passed, 0 failed`** (`1` warning, `26` files, `162` `def test_*` functions + parametrized cases) | Exact match (`0` delta) | **PASS** |
| **Frontend Vitest** | `77` passed | **`77 passed, 0 failed`** (`14` test files) | Exact match (`0` delta) | **PASS** |
| **Playwright Chrome E2E** | `8` passed | **Run 1 (default CLI):** `0 passed, 8 failed` (missing bundled headless shell)<br>**Run 2 (`PLAYWRIGHT_CHANNEL=chrome`):** **`8 passed, 0 failed`** (`7` spec files) | Exact match (`8/8`) when `PLAYWRIGHT_CHANNEL=chrome` + ephemeral E2E admin are set | **PASS (with env caveat)** |
| **TypeScript Checking** | `0` errors | **`0 errors`** (`npx tsc --noEmit` & `tsc -b`) | Exact match | **PASS** |
| **Vite Production Build** | `0` errors | **`0 errors`** (`npm run build`, `1,614` modules) | Exact match | **PASS** |
| **Alembic Round-Trip & `--sql`** | Pass | **`0010 -> base -> 0010`:** `exit 0`<br>**`upgrade head --sql`:** `exit 0` (`716` lines) | Pass | **PASS** |
| **Alembic Global Drift (`alembic check`)** | *(Previously checked only on `orders` & `order_status_events`)* | **`FAILED` (`exit != 0`) — 7 Stage 1/2 `UniqueConstraint` drift items** | **Newly surfaced drift** | **DRIFT DETECTED** |

---

## 2. Detailed Execution Records

### 2.1 Backend Pytest Suite
- **Working Directory:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace\backend`
- **Command:** `.\.venv\Scripts\pytest -v`
- **Runtime Environment:** Python `3.12.10`, `pytest-8.4.2`, `anyio-4.16.0`, wired exclusively to `TEST_DATABASE_URL` (`b2b_ai_marketplace_test`) via `tests/conftest.py:36-41` and session-scoped `isolated_upload_dir` (`conftest.py:70-83`).
- **Exit Code:** `0`
- **Duration:** `124.29s` (`0:02:04`)
- **Result:** `200 passed, 1 warning`
- **Warning Recorded:**
  - `StarletteDeprecationWarning: Using 'httpx' with 'starlette.testclient' is deprecated; install 'httpx2' instead.` (`.venv\Lib\site-packages\fastapi\testclient.py:1`)
- **Per-File Test Breakdown (`26` files, `162` test definitions -> `200` collected items):**
  - Stage 1 Auth, Logging & RBAC: `test_admin_bootstrap.py` (2), `test_auth.py` (8), `test_auth_logging_security.py` (11), `test_independent_auth_logging_audit.py` (3), `test_rbac_and_profiles.py` (4), `test_security_regressions.py` (7)
  - Stage 2 Marketplace, Images & Tier Concurrency: `test_stage2_access_log_redaction.py` (3 defs / parametrized), `test_stage2_codex_fixes.py` (10), `test_stage2_final_codex_fixes.py` (8), `test_stage2_independent_access_security.py` (1), `test_stage2_independent_review.py` (4), `test_stage2_marketplace.py` (7)
  - Stage 3A RFQs: `test_stage3a_rfq.py` (12), `test_stage3a_rfq_independent.py` (4 defs / parametrized)
  - Stage 3B Quotations & Migration `0008`: `test_stage3b_fix_round1_independent.py` (7), `test_stage3b_fix_round2_independent.py` (4), `test_stage3b_independent_review.py` (5 defs / parametrized), `test_stage3b_migration_safety.py` (4), `test_stage3b_quotations.py` (16)
  - Stage 3C Bulk Orders & Migration `0009`: `test_stage3c_fix_round1_independent.py` (6), `test_stage3c_fix_round2_independent.py` (2 defs / parametrized), `test_stage3c_fix_round3_independent.py` (1 def / 4 parametrized), `test_stage3c_independent_review.py` (9 defs / parametrized), `test_stage3c_orders.py` (15)
  - Stage 3D + Stage 4 + Demo Seeder: `test_stage3d_stage4.py` (7), `test_seed_demo.py` (2)

---

### 2.2 Frontend Vitest Suite
- **Working Directory:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace\frontend`
- **Command:** `npm test` (`vitest run`)
- **Runtime Environment:** Vitest `v2.1.9`, `jsdom`
- **Exit Code:** `0`
- **Duration:** `74.08s`
- **Result:** `14 passed (14)` test files, `77 passed (77)` tests, `0 failed`
- **Non-Fatal Stderr Warnings Recorded:**
  - React Router v6 deprecation warnings (`v7_startTransition` and `v7_relativeSplatPath` future flags not opted in inside `App.tsx` / test routers).

---

### 2.3 TypeScript Checking & Vite Production Build
- **Working Directory:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace\frontend`
- **Commands:**
  1. `npx tsc --noEmit` -> **Exit Code `0`** (`0` diagnostics)
  2. `npm run build` (`tsc -b && vite build`) -> **Exit Code `0`** (`21.20s`)
- **Production Bundle Output (`frontend/dist/`, gitignored):**
  - `dist/index.html`: `0.49 kB` (`gzip: 0.34 kB`)
  - `dist/assets/index-CPQyoBg0.css`: `29.29 kB` (`gzip: 5.74 kB`)
  - `dist/assets/index-BP_HhnEo.js`: `461.08 kB` (`gzip: 110.56 kB`)

---

### 2.4 Playwright Chrome End-to-End (E2E) Suite
Ephemeral Uvicorn (`127.0.0.1:8000`) and Vite (`127.0.0.1:5173`) servers were started against `DATABASE_URL = TEST_DATABASE_URL` (`b2b_ai_marketplace_test`) and an isolated temporary `UPLOAD_DIR`, then torn down and cleaned after execution.

#### Preliminary Finding During E2E Admin Bootstrap
- Attempting to bootstrap an E2E admin with a `.local` email (`step1.e2e.admin@nexusb2b.local`, matching the `@nexusb2b.local` domain documented in `README.md:47-54` and `.env.example:36-43`) **failed with exit code `1`**:
  ```text
  ERROR: 1 validation error for function-after[_validate(), str]
    value is not a valid email address: The part after the @-sign is a special-use or reserved name that cannot be used with email.
  ```
- Switching to `ci.e2e.admin@nexusb2b.com` (matching `.github/workflows/ci.yml:180`) succeeded immediately.

#### Run 1 — Default `npx playwright test --workers=1` (as written in `README.md:128`)
- **Command:** `npx playwright test --workers=1` (without `PLAYWRIGHT_CHANNEL`)
- **Exit Code:** `1` (`8 failed`)
- **Failure Detail:**
  ```text
  Error: browserType.launch: Executable doesn't exist at C:\Users\Huzai\AppData\Local\ms-playwright\chromium_headless_shell-1255\chrome-headless-shell-win64\chrome-headless-shell.exe
  ```
- **Cause:** Local Windows environment uses system-installed Google Chrome rather than Playwright's downloaded Chromium shell; `tests/e2e/playwright.config.ts:18` supports `channel: process.env.PLAYWRIGHT_CHANNEL || undefined`, but `README.md` omits setting `$env:PLAYWRIGHT_CHANNEL="chrome"`.

#### Run 2 — `PLAYWRIGHT_CHANNEL=chrome npx playwright test --workers=1`
- **Command:** `npx playwright test --workers=1` with `PLAYWRIGHT_CHANNEL=chrome`, `E2E_ADMIN_EMAIL=ci.e2e.admin@nexusb2b.com`, `E2E_ADMIN_PASSWORD=<ephemeral>`
- **Exit Code:** `0`
- **Duration:** `48.9s`
- **Result:** **`8 passed (8), 0 failed, 0 skipped`**
  1. `stage1.spec.ts:10` — Landing page verifies live backend and PostgreSQL connectivity (`847ms`)
  2. `stage1.spec.ts:22` — Full Buyer, Supplier, RBAC, Profile persistence, Logout, and Admin flow (`3.9s`)
  3. `stage2.spec.ts:15` — Supplier publishes product with bulk pricing & image; Buyer searches, calculates bulk PKR price, and views storefront (`4.8s`)
  4. `stage3a_rfq.spec.ts:11` — Buyer submits RFQ from product page, Supplier reviews and declines it, and persisted status updates for both roles (`5.6s`)
  5. `stage3b_invitations.spec.ts:6` — Buyer invites suppliers on creation and after quoting, then compares their offers (`3.3s`)
  6. `stage3b_quotations.spec.ts:11` — Supplier quotes OPEN RFQ, Buyer rejects, Supplier submits revised quote, and Buyer accepts freezing agreement snapshot (`7.2s`)
  7. `stage3c_orders.spec.ts:11` — Full lifecycle: RFQ -> Quotation -> Accept -> Place Order -> Inventory Reserved -> Supplier & Buyer Order History -> Cancel Releases Stock (`9.2s`)
  8. `stage3d_stage4_demo.spec.ts:12` — Full B2B Demo Flow: RFQ -> Quote -> Accept -> Order -> Process -> Ship -> Buyer Tracking -> Deliver -> Live Dashboards (`11.9s`)

---

### 2.5 Isolated Test-DB Alembic Verification
Executed in `backend/` with `DATABASE_URL` overridden strictly to `TEST_DATABASE_URL` (`b2b_ai_marketplace_test`):

| Command | Exit Code | Actual Result |
|---|---:|---|
| `python -m alembic heads` | `0` | `0010_stage3d_order_tracking (head)` |
| `python -m alembic history` | `0` | Linear 10-revision chain (`<base> -> 0001 -> ... -> 0010`) |
| `python -m alembic upgrade head` | `0` | At `0010_stage3d_order_tracking` |
| `python -m alembic downgrade base` | `0` | Cleanly downgraded `0010 -> 0009 -> ... -> 0001 -> <base>` |
| `python -m alembic upgrade head` | `0` | Cleanly re-upgraded `<base> -> 0001 -> ... -> 0010` |
| `python -m alembic current` | `0` | `0010_stage3d_order_tracking (head)` |
| `python -m alembic upgrade head --sql` | `0` | Generated `716` lines of offline SQL *(note: `0010` skips `order_status_events` backfill in `--sql` mode — see Database Audit)* |
| `python -m alembic check` | non-zero (`-1`) | **`FAILED: New upgrade operations detected:`** 7 `remove_constraint` diffs on redundant `UniqueConstraint`s (`uq_buyer_profiles_user_id`, `uq_categories_slug`, `uq_inventory_records_product_id`, `uq_revoked_tokens_jti`, `uq_roles_name`, `uq_supplier_profiles_user_id`, `uq_users_email`) |
