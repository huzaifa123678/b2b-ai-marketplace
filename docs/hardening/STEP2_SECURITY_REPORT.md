# Hardening Step 2 — Authentication, Authorization & API Security Report

**Audit & Hardening Date:** 2026-11-26  
**Step:** Hardening Step 2 of 8 (Authentication, Authorization & API Security)  
**Repository Path:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`  
**Standards Referenced:** OWASP API Security Top 10 (2023) & OWASP ASVS v4.0

---

## 1. Verified Baseline & Branch Lineage

| Field | Verified Value |
|---|---|
| **Step 1 Baseline Branch** | `hardening-step1-baseline-audit` |
| **Step 1 Local & Remote HEAD** | `b006979961d5fc7d0236c66eb9835688d3fb4428` (CI Run `45431597974` — `completed / success`) |
| **Stage 3D + Stage 4 Commit Included** | `b3e4c0c91bf215a99971154eb79a3ff7e0ee693d` (parent of `b006979`) |
| **Step 1 Deliverables Verified** | All 7 reports in `docs/hardening/STEP1_*.md` committed and pushed |
| **Step 2 Feature Branch** | `hardening-step2-auth-api-security` (branched directly from `b006979`) |
| **Step 2 Implementation Commit** | `c41134c13e462bd6793c661eefa3e623eabfa367` (CI Run `45868203658` — `completed / success`) |
| **Merged into `main`?** | **No** (preserved strictly on feature branch for independent Codex security review) |
| **Preserved Artifacts** | All 7 Step 1 reports, all 6 untracked `docs/STAGE2_*.md` review files, all Alembic migrations (`0001`–`0010`), all existing tests, local demo files, and **OPEN GitHub Issue #3** (`https://github.com/huzaifa123678/b2b-ai-marketplace/issues/3`) preserved untouched |

---

## 2. Security Areas Audited

### 2.1 Phase 2 — Authentication & Session Security
- Registration & login payload validation (`extra="forbid"`, password complexity 8–128 chars, NUL-byte safety)
- Argon2id password hashing (`time_cost=3`, `memory_cost=65536`, `parallelism=4`) and non-truncating legacy bcrypt verification + transparent rehash
- Constant-work login verification to prevent timing-based user enumeration
- JWT signing, algorithm pinning (`HS256` only; `alg: none` and algorithm confusion rejected), claim types, UUID claim validation, expiry, and server-side revocation (`RevokedToken.jti`)
- Logout concurrency safety and expired revoked-token pruning
- Mid-session account deactivation (`403`) and role-drift (`401`) enforcement on live DB state
- Brute-force & DoS rate limiting across login, inactive-account login, and unauthenticated registration endpoints
- Frontend mid-session `401` token clearing and redirect handling

### 2.2 Phase 3 — Authorization, RBAC & Tenant Isolation
- Full audit of all 70 custom application routes across Buyer (`17`), Supplier (`27`), Admin (`12`), Auth (`5`), Marketplace (`6`), Categories (`1`), Health (`1`), and Root (`1`)
- Authentication enforcement (`401`) and strict role enforcement (`403`) on backend dependencies (`get_current_user`, `require_roles`)
- Object-level ownership isolation (BOLA / IDOR) across profiles, products, pricing tiers, inventory, product images, RFQs, RFQ supplier invitations, quotations, and orders
- Cross-tenant lock contention prevention (owner-scoped `SELECT ... FOR UPDATE` before locking rows)
- Deactivated supplier account lifecycle isolation across catalog, product detail, bulk price calculator, public storefronts, public images, RFQ creation, quotation acceptance, order placement, and dashboard supplier counts

### 2.3 Phase 4 — API Security Hardening
- Strict input validation & NUL-byte (`\x00`) rejection across all Stage 1, 2, 3 schemas and all 7 search query parameters
- SQL injection verification (100% SQLAlchemy ORM parameterized queries; zero raw interpolated SQL; `ILIKE` `%`/`_`/`\` escaping added across all search surfaces)
- XSS & unsafe output audit across frontend (`0` `dangerouslySetInnerHTML`, `innerHTML`, `eval`, `document.write`, or dynamic `href` sinks; `storefront.website` rendered as escaped text)
- CORS origin allowlist enforcement (`CORS_ORIGINS` explicit list, wildcard `*` stripped when `allow_credentials=True`)
- CSRF posture analysis: API authenticates strictly via `Authorization: Bearer <JWT>` header (not cookies), eliminating classic ambient-cookie CSRF; `CORS_ORIGINS` restricts cross-origin browser reads/preflights
- Rate limiting on sensitive & resource-intensive endpoints (login, registration, product image uploads)
- HTTP security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, `Content-Security-Policy`, `Cache-Control: no-store` on `/api/v1/auth/*`, and `Strict-Transport-Security` in production)
- Production OpenAPI/schema hiding (`/docs`, `/redoc`, and `/openapi.json` disabled when `APP_ENV == "production"`)
- Safe file/image uploads (MIME/magic check, 5 MB cap, `<=4096x4096`/16 MP, single-frame, full decode + re-encode to UUID, path-traversal guard, offloaded off asyncio event loop via `run_in_threadpool`)
- Resource exhaustion controls (pagination `page <= 100_000` + `page > total_pages` short-circuit, finite bounded `Decimal` price filters, UTF-8 error handling in `ExactDecimalRequest`)
- Sensitive-data redaction in responses and logs (`validation.py` + `logging_config.py`)
- Dependency vulnerability scanning (`npm audit` for `frontend` & `tests/e2e`; OSV.dev PyPI batch scan for all `47` installed backend packages)

---

## 3. Confirmed Vulnerabilities, Severity & TDD Fixes

Every confirmed defect below was reproduced first via a failing regression test (**Red phase**: `12` backend defect tests + `1` frontend session test failed prior to fixes), patched with the minimum safe fix, and verified **Green**.

| ID | Severity | OWASP / ASVS | Confirmed Vulnerability & Root Cause | Fix Implemented | Permanent Regression Test |
|---|---|---|---|---|---|
| **SEC-01** | **High** | API4:2023 / ASVS 2.2.1 | **Deactivated-Account Login Argon2id DoS Bypass:** `POST /api/v1/auth/login` ran 64 MiB Argon2id verification on `is_active=False` accounts before raising `403`, then called `login_rate_limiter.settle_release(...)` (`auth.py:114-116`), granting unlimited unthrottled Argon2id executions. | Changed `403` handler in `backend/app/api/v1/auth.py` to call `login_rate_limiter.settle_failure(...)` so inactive-account attempts consume the same lockout budget (`429` + `Retry-After`). | `test_inactive_account_login_is_rate_limited_and_blocks_argon2_dos` (`Red: 403 != 429` -> `Green`) |
| **SEC-02** | **High** | API4:2023 / API2:2023 | **Unthrottled Registration Endpoints (Argon2id DoS & Email Enumeration):** `POST /api/v1/auth/register/buyer` and `/register/supplier` lacked any rate limiting while running 64 MiB Argon2id hashing and returning `409` on duplicate emails. | Added thread-safe bounded `SlidingWindowRateLimiter` (`registration_rate_limiter`) in `backend/app/core/rate_limit.py` and configurable `REGISTER_RATE_LIMIT_MAX_ATTEMPTS` / `REGISTER_RATE_LIMIT_WINDOW_SECONDS` in `config.py`; enforced on both registration endpoints with structured `auth_register_rate_limited` warning logs and `Retry-After`. | `test_registration_endpoints_enforce_ip_rate_limiting` (`Red: 201 != 429` -> `Green`) |
| **SEC-03** | **High** | API2:2023 / ASVS 2.2.2 | **Timing-Based User Enumeration on Login:** `auth_service.authenticate_user` short-circuited `if user is None or not verify_password(...)`, returning in ~1 ms for nonexistent emails vs ~150 ms (Argon2id) for existing accounts. | Pre-computed module-level `DUMMY_PASSWORD_HASH` (Argon2id) in `backend/app/core/security.py` and executed `verify_password(payload.password, DUMMY_PASSWORD_HASH)` when `user is None` in `auth_service.py`. | `test_unknown_email_login_executes_constant_work_password_verification` (`Red: 0 calls != 1` -> `Green`) |
| **SEC-04** | **High** | API2:2023 / Availability | **Concurrent Logout `HTTP 500` Race & Unbounded `revoked_tokens` Growth:** `auth_service.logout_user` performed non-atomic `SELECT` then `INSERT` (raising `IntegrityError` under simultaneous logouts) and never purged expired rows. | Replaced with atomic PostgreSQL `INSERT ... ON CONFLICT (jti) DO NOTHING` (`pg_insert`) plus opportunistic `DELETE FROM revoked_tokens WHERE expires_at < now_utc` inside `auth_service.logout_user`. | `test_concurrent_logout_is_idempotent_and_purges_expired_revoked_tokens` (`Red: expired row remained` -> `Green`) |
| **SEC-05** | **High** | API1:2023 / API5:2023 | **Deactivated Supplier Lifecycle Bypass:** Setting `User.is_active = False` on a supplier left their products visible in `/marketplace/products`, `/marketplace/products/{id}`, `/calculate-price`, `/marketplace/suppliers/{id}`, `/marketplace/images/{id}`, buyer RFQs, quotation acceptance, order placement, and dashboard supplier counts. | Joined `User` and enforced `User.is_active.is_(True)` in `_buyer_visible_products_query`, `_is_product_buyer_visible`, `get_buyer_visible_image`, `calculate_bulk_price`, `get_public_supplier_storefront`, `dashboard_service.build_buyer_dashboard`, `quotation_service.accept_buyer_quotation` (`409`), and `order_service.place_buyer_order` (`409`). | `test_deactivated_supplier_hidden_from_marketplace_storefront_images_rfq_and_orders` (`Red: total 1 != 0` -> `Green`) |
| **SEC-06** | **High** | API8:2023 / Availability | **Unhandled PostgreSQL `DataError` (`HTTP 500`) on NUL Bytes (`\x00`):** Stage 1/2 Pydantic schemas (`auth.py`, `buyer.py`, `supplier.py`, `marketplace.py`), all 7 search query params (`q` / `search`), and JWT `jti` claims did not reject `\x00`, crashing PostgreSQL UTF-8 queries with `500`. | Centralized `reject_nul_chars` / `reject_nul_chars_optional` in `backend/app/core/validation.py`; applied across all Stage 1/2 schemas and all 7 search query params (`Annotated[..., AfterValidator(reject_nul_chars_optional)]`); validated strict non-NUL UUID `sub`/`jti` and string `role` in `security.decode_access_token`. | `test_nul_bytes_rejected_with_422_across_stage1_stage2_schemas_and_search_queries` & `test_jwt_forged_alg_none_wrong_alg_tampered_and_malformed_tokens` (`Red: psycopg.DataError` -> `Green`) |
| **SEC-07** | **High** | API4:2023 / API8:2023 | **Unhandled `OFFSET` Overflow (`HTTP 500`), Non-Finite Price Queries & Invalid UTF-8 `HTTP 500`:** Three catalog endpoints omitted `page <= 100_000` and `page > total_pages` guards (`NumericValueOutOfRange`); `min_price`/`max_price` accepted `Infinity`/`NaN`; `ExactDecimalRequest.json()` raised unhandled `UnicodeDecodeError` (`500`). | Added `le=100_000` on `page`, `allow_inf_nan=False` + `le=Decimal("9999999999.99")` on `min_price`/`max_price`, `total == 0 or page > total_pages` short-circuits in `marketplace_service.py`, and caught `UnicodeDecodeError` in `exact_json.py` converting to `JSONDecodeError` (sanitized `422`). | `test_catalog_pagination_overflow_non_finite_prices_and_invalid_utf8_json` (`Red: NumericValueOutOfRange` -> `Green`) |
| **SEC-08** | **Medium** | API1:2023 / API4:2023 | **Cross-Tenant Row-Lock Contention on Product Writes:** `_get_owned_product_or_error(..., for_update=True)` locked `Product` by `id` BEFORE verifying `product.supplier_id == supplier.id`, enabling a rival supplier to block on/contend with a victim supplier's row locks. | Refactored `for_update=True` in `marketplace_service.py` to execute owner-scoped `WHERE Product.id == product_id AND Product.supplier_id == supplier.id FOR UPDATE`, falling back to a non-locking existence check to return `403` vs `404`. | `test_foreign_supplier_product_mutation_does_not_lock_victim_row` (`Red: LockNotAvailable` -> `Green`) |
| **SEC-09** | **Medium** | API4:2023 | **Unthrottled & Event-Loop-Blocking Image Uploads:** `POST /api/v1/supplier/products/{id}/images` had no rate limit and ran CPU-bound 16 MP Pillow decode/re-encode + sync SQLAlchemy `FOR UPDATE` + disk I/O directly on the asyncio event loop. | Added `upload_rate_limiter` (`UPLOAD_RATE_LIMIT_MAX_ATTEMPTS=30` / `900s` per `user_id:ip`) in `supplier.py`; offloaded `_decode_and_reencode_image_bytes` in `uploads.py` and sync DB/disk persistence in `marketplace_service.py` via `starlette.concurrency.run_in_threadpool`. | `test_image_upload_rate_limiting` (`Red: 201 != 429` -> `Green`) + existing concurrent upload race tests |
| **SEC-10** | **Medium** | API8:2023 / API9:2023 | **Missing HTTP Security Headers & Production `/openapi.json` Exposure:** No global security headers middleware existed, auth responses lacked `Cache-Control: no-store`, and `/openapi.json` remained public when `APP_ENV == "production"`. | Updated `create_app()` in `backend/app/main.py` to read `get_settings()` dynamically, set `openapi_url=None` in production, and added `security_headers_middleware` setting `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy`, strict API `Content-Security-Policy`, `Cache-Control: no-store` + `Pragma: no-cache` on `/api/v1/auth/*`, and `Strict-Transport-Security` in production. | `test_http_security_headers_and_production_openapi_disabled` (`Red: None != nosniff` -> `Green`) |
| **SEC-11** | **Low** | API8:2023 | **Unescaped `ILIKE` Wildcards in Catalog & Admin Searches:** `%`, `_`, and `\` were not escaped in `marketplace_service.py` (`list_supplier_products`, `browse_marketplace_products`, `get_admin_catalog_overview`) and `admin_service.py` (`list_buyers`, `list_suppliers`), allowing wildcard expansion. | Applied `escape_like_pattern` with `escape="\\"` across all 5 search queries (matching `order_service.py`), plus added deterministic `.id.desc()` pagination tie-breakers and `"Idempotency-Key"` to `validation.ALLOWED_LOC_SEGMENTS`. | `test_search_ilike_wildcards_escaped_and_sql_injection_neutralized` (`Red: total 2 != 1` -> `Green`) |
| **SEC-12** | **Low** | ASVS 3.3 | **Frontend Stale Session Retained on Mid-Session `401`:** Authenticated SPA requests receiving `401` (expired/revoked JWT) did not clear `localStorage` or redirect to `/login`. | Dispatched `UNAUTHORIZED_EVENT` (`nexusb2b:unauthorized`) in `frontend/src/lib/api.ts` on authenticated `401` responses and subscribed in `AuthContext.tsx` to clear stored token and user state immediately. | `AuthSessionHardening.test.tsx` (`Red: stayed on BuyerDashboard` -> `Green`) |

---

## 4. API Authorization & Cross-Tenant Coverage Summary

In addition to all existing Step 1 RBAC and isolation tests, Step 2 closed **all 14 previously untested direct RBAC / cross-tenant endpoints** flagged in `STEP1_API_SECURITY_MATRIX.md` via `test_direct_rbac_and_cross_tenant_matrix_for_all_step1_gap_endpoints`, plus `test_mid_session_deactivation_and_role_mismatch_rejected`:

- **Unauthenticated (`401`) direct checks added:** `GET /categories`, `GET /marketplace/suppliers`, `GET /marketplace/suppliers/{id}`, `POST /marketplace/products/{id}/calculate-price`.
- **Role restriction (`403`) direct checks added:** `PUT /buyer/profile` (supplier/admin blocked), `PUT /supplier/profile` (buyer/admin blocked), `GET /supplier/inventory` (buyer/admin blocked), `GET /admin/suppliers`, `GET /admin/products`, `GET /admin/products/{id}/images/{img_id}/content`, `GET /admin/categories`, `PUT /admin/categories/{id}` (buyer & supplier blocked).
- **Cross-tenant object isolation (`403`) direct checks added:** `GET /supplier/products/{id}`, `DELETE /supplier/products/{id}/images/{img_id}`, `POST /supplier/orders/{id}/deliver`, plus non-locking foreign-tenant checks on `PUT /supplier/products/{id}`, `DELETE /supplier/products/{id}`, `PUT /supplier/products/{id}/inventory`, and `PUT /supplier/products/{id}/pricing-tiers`.
- **Session lifecycle isolation checks added:** Mid-session `is_active=False` (`403`), mid-session role change (`401`), and deactivated supplier visibility/commerce blocking across all 10 buyer-facing surfaces.

---

## 5. Complete Verification Results

### 5.1 Automated Test Suites (Local Isolated `TEST_DATABASE_URL`)

| Suite | Command | Exact Result | Duration |
|---|---|---|---|
| **Backend Step 2 Security Regressions (Red Phase)** | `pytest tests/test_step2_security_hardening.py -v` (pre-fix) | `12 failed, 2 passed` (12 defects reproduced) | `15.93s` |
| **Backend Step 2 Security Regressions (Green Phase)** | `pytest tests/test_step2_security_hardening.py -v` (post-fix) | **`14 passed, 0 failed`** | `12.19s` |
| **Frontend Step 2 Session Hardening (Red -> Green)** | `npx vitest run src/__tests__/AuthSessionHardening.test.tsx` | `1 failed` (Red) -> **`1 passed`** (Green) | `9.44s` |
| **Full Backend Pytest Suite** | `pytest -q` (`27` files on isolated `TEST_DATABASE_URL`) | **`214 passed, 0 failed`** (baseline `200` + `14` new) | `109.75s` |
| **Full Frontend Vitest Suite** | `npm test` (`15` files) | **`78 passed, 0 failed`** (baseline `77` + `1` new) | `21.83s` |
| **TypeScript Type Check & Vite Production Build** | `npx tsc --noEmit && npm run build` | **`0 errors`** (`1614` modules built) | `17.77s` |
| **Playwright Chrome E2E Suite** | `PLAYWRIGHT_CHANNEL=chrome npx playwright test --workers=1` (isolated `TEST_DATABASE_URL` + temp upload dir) | **`8 passed, 0 failed`** | `34.0s` |

### 5.2 Dependency Vulnerability Scan Results

| Ecosystem | Scope & Tool | Findings | Assessment / Disposition |
|---|---|---|---|
| **Backend PyPI (`47` installed packages)** | OSV.dev `querybatch` API against `backend/.venv` | **`pillow 12.3.0`** (62 advisories reported in OSV) and **`pytest 8.4.2`** (`GHSA-6w46-j5rx-g56g`, `PYSEC-2026-1845` — test-only tool) | **Documented (Unresolved / Deferred to Dependency Upgrade Pass):** Pillow is mitigated in-depth by strict format allowlist (`JPEG`/`PNG`/`WEBP`), 5 MB cap, `<=4096x4096`/16 MP decompression-bomb limit, single-frame restriction, and authenticated supplier upload rate limiting; `pytest` is dev/test-only. Upgrading packages in `requirements.txt` / lockfiles deferred to a dedicated dependency-upgrade review so no breaking dependency changes occur in Step 2. |
| **Frontend Production (`frontend/`, `--omit=dev`)** | `npm audit --omit=dev` | **2 moderate** in `react-router` / `react-router-dom` `6.28.0` (`GHSA-wrjc-x8rr-h8h6` open redirect via backslash in `<Link>`/`useNavigate`, `GHSA-337j-9hxr-rhxg` SSR hydration) | **Documented (Unresolved / Deferred):** App is a pure client-side SPA (no React Router SSR hydration) and uses only static internal route paths in `<Link>`/`navigate`. Upstream fix requires breaking major upgrade `react-router-dom@7.x` (`npm audit fix --force`); deferred to avoid breaking changes without dedicated UI migration testing. |
| **Frontend Dev (`frontend/`)** | `npm audit` | **6 dev-only** (`vitest`, `@vitest/mocker`, `vite-node`, `esbuild`, `tinypool`: 3 moderate, 1 high, 2 critical) | **Dev/Test-Only (Not Shipped in Production Bundle):** Fix requires breaking major upgrade to `vitest@5.1.2`. Deferred to a dedicated tooling upgrade step. |
| **E2E (`tests/e2e/`)** | `npm audit` | **`0 vulnerabilities`** | Clean. |

---

## 6. Unresolved / Deferred Risks (Explicitly Tracked)

1. **In-Memory Rate Limiting & Reverse-Proxy IP Resolution (Architectural — Step 2 Residual Risk):**
   - `login_rate_limiter`, `registration_rate_limiter`, and `upload_rate_limiter` store buckets per-process in memory and derive `client_ip` directly from `request.client.host` (intentionally ignoring untrusted `X-Forwarded-For`). In multi-worker or load-balanced production deployments, this should be backed by a shared store (e.g., Redis) with trusted reverse-proxy CIDR configuration.
2. **Browser JWT Storage (`localStorage`) vs HttpOnly Cookies:**
   - Access tokens remain in `localStorage` (eliminating cookie CSRF while relying on strict React XSS hygiene and API CSP). Migrating to `HttpOnly; Secure; SameSite` cookies + CSRF double-submit / refresh token rotation is an architectural change intentionally deferred to avoid breaking the existing SPA + E2E contract.
3. **Dependency Upgrades (`pillow`, `react-router-dom` v7, `vitest` v5):**
   - Documented in Section 5.2 above; deferred to avoid unrequested breaking upgrades in Step 2.
4. **Out-of-Scope Business / Migration Items from Step 1 (Preserved for Subsequent Hardening Steps):**
   - Inventory consumption on `DELIVERED` (`P1-1`), Admin user-status & supplier-verification endpoints/UI (`P1-6` governance UI), Migration `0008` concurrent downgrade lock (**GitHub Issue #3**, still `OPEN`), Migration `0010` offline `--sql` backfill parity, `alembic check` duplicate `UniqueConstraint` cleanup, and `.local` demo email docs (`P2-1`).

---

## 7. Files Changed in Step 2

### Backend Application (`22` modified files)
- `backend/app/core/config.py` — Added registration & upload rate-limit settings.
- `backend/app/core/rate_limit.py` — Added `SlidingWindowRateLimiter`, `registration_rate_limiter`, `upload_rate_limiter`, and `reset_all_rate_limiters()`.
- `backend/app/core/security.py` — Added `DUMMY_PASSWORD_HASH` and strict JWT claim type / UUID / NUL-byte validation in `decode_access_token`.
- `backend/app/core/validation.py` — Added `reject_nul_chars`, `reject_nul_chars_optional`, `escape_like_pattern`, and `"Idempotency-Key"` in `ALLOWED_LOC_SEGMENTS`.
- `backend/app/core/exact_json.py` — Caught `UnicodeDecodeError` and raised `JSONDecodeError` (clean `422`).
- `backend/app/core/uploads.py` — Offloaded CPU-bound Pillow decode/re-encode to `run_in_threadpool`.
- `backend/app/main.py` — Dynamic `get_settings()`, production `openapi_url=None`, global HTTP security headers middleware, auth `Cache-Control: no-store`, production HSTS, updated root `stage` to `"4"`.
- `backend/app/api/v1/auth.py` — Enforced registration IP rate limits; settled `403` inactive login as failure.
- `backend/app/api/v1/buyer.py` — Added `\x00` validation to `GET /orders?q=`.
- `backend/app/api/v1/supplier.py` — Added `\x00` validation to `q`, `page <= 100_000`, and `upload_rate_limiter` on `POST /products/{id}/images`.
- `backend/app/api/v1/admin.py` — Added `\x00` validation to `search`/`q` and `page <= 100_000` on `GET /products`.
- `backend/app/api/v1/marketplace.py` — Added `\x00` validation to `q`, `page <= 100_000`, and finite bounded `min_price`/`max_price`.
- `backend/app/schemas/auth.py`, `buyer.py`, `supplier.py`, `marketplace.py` — Enforced `reject_nul_chars` across all Stage 1 & Stage 2 string fields.
- `backend/app/services/auth_service.py` — Added constant-work dummy Argon2id check on unknown email; atomic `ON CONFLICT DO NOTHING` + expired-row purge in `logout_user`.
- `backend/app/services/marketplace_service.py` — Enforced `User.is_active == True` across buyer visibility/storefront/images/price calculator; owner-scoped `FOR UPDATE` in `_get_owned_product_or_error`; `ILIKE` escaping + `page > total_pages` short-circuits; offloaded sync image persistence to `run_in_threadpool`.
- `backend/app/services/admin_service.py` — Escaped `ILIKE` wildcards (`\`, `%`, `_`).
- `backend/app/services/order_service.py` — Blocked order placement if supplier user account is inactive (`409`).
- `backend/app/services/quotation_service.py` — Blocked quotation acceptance if supplier user account is inactive (`409`).
- `backend/app/services/dashboard_service.py` — Counted only active suppliers in `available_suppliers_count`.

### Frontend Application (`2` modified files)
- `frontend/src/lib/api.ts` — Dispatched `UNAUTHORIZED_EVENT` and cleared token on authenticated `401` responses.
- `frontend/src/context/AuthContext.tsx` — Listened for `UNAUTHORIZED_EVENT` to clear session state immediately.

### Tests & Documentation (`1` modified test fixture, `2` new test suites, `1` new report)
- `backend/tests/conftest.py` — Reset all rate limiters (`reset_all_rate_limiters()`) per test.
- `backend/tests/test_step2_security_hardening.py` *(new)* — 14 backend authentication, RBAC, tenant-isolation, and API security regression tests.
- `frontend/src/__tests__/AuthSessionHardening.test.tsx` *(new)* — Mid-session `401` token clearing and login-redirect regression test.
- `docs/hardening/STEP2_SECURITY_REPORT.md` *(new)* — This completion report.

---

## 8. GitHub Actions CI, Fix Round 1 & Final Git State

- **Branch:** `hardening-step2-auth-api-security` (NOT merged into `main`)
- **Initial Step 2 Implementation Commit Verified on CI:** `c41134c13e462bd6793c661eefa3e623eabfa367` (CI Run `45868203658` — `completed / success`)
- **Initial Step 2 Report Commit Verified on CI:** `732d6042fe0104516219739c36589e51743b2623` (CI Run `45869027951` — `completed / success`)
- **Independent Step 2 Security Review:** Identified 5 reproducible defects (`F-01`–`F-05`), 1 production architecture blocker (`F-06`), 1 runtime dependency upgrade (`Pillow 12.3.0` -> `13.0.0`), and 6 `P3` defense-in-depth improvements.
- **Step 2 Fix Round 1:** Resolved all findings `F-01` through `F-06`, all 6 `P3` items, and upgraded `Pillow` (`13.0.0`, `0` OSV vulns) & `pytest` (`9.2.0`, `0` OSV vulns) with Alembic migration `0011_step2_security_hardening` and PostgreSQL-backed distributed rate limiting + trusted-proxy support. Verified on CI Run `45875612352` (`https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/45875612352`, commit `00b416f13189da28af88b93e6a5bc9f7cabc206f` — **`completed / success`**) and report commit `575cc1310070898a0cf75f461f65eb47f0c182fd` (CI Run `45876341074` — **`completed / success`**). Full details are in `docs/hardening/STEP2_FIX_ROUND1_REPORT.md`.
- **Step 2 Fix Round 2:** Resolved post-lock rate-limit timestamps (`F-01`), upload resource protections (`F-02`), Pillow MPO rejection (`F-03`), production JWT/HSTS guardrails (`F-04`), frontend session race conditions (`F-05`), Uvicorn `--no-proxy-headers` + bounded PostgreSQL cleanup (`F-06`), and paginated Admin Directories (`X-Total-Count`). Verified on CI Run `45883232235` (`https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/45883232235`, commit `2f2bd14f2b7bdf3bc77773efd180c7e2623550b9` — **`completed / success`**). Full details are in `docs/hardening/STEP2_FIX_ROUND2_REPORT.md`.
- **Step 2 Fix Round 3:** Resolved all 6 independent Round 2 re-review findings (`R2-NEW-01` through `R2-NEW-06`): deterministic `auth_token:{jti}` advisory lock serializing concurrent `logout_user` against upload persistence + pre-commit `token_exp` revalidation, pre-commit vs post-commit file cleanup separation with ambiguous commit probing, coroutine-level `asyncio.timeout` (`408`) preserving external `CancelledError` across multipart parsing and spool reads, `_StrictCompletionMultiPartParser` (`on_end`) replacing tail substring checks, per-tab `loadedSearch` tracking on `AdminDashboardPage`, deployment-wide PostgreSQL upload concurrency slots (`UPLOAD_MAX_GLOBAL_CONCURRENT_REQUESTS=16`) with lease recovery, `>= 2` character-class JWT entropy check & report alignment, and `app.server` CLI flag parsing. Verified locally (`253` backend Pytest, `87` frontend Vitest, `tsc` + Vite build, `9` Playwright Chrome E2E). Full details are documented in `docs/hardening/STEP2_FIX_ROUND3_REPORT.md`.

**Status:** Step 2 Fix Round 3 completed; awaiting focused independent re-review. Step 3 has NOT been started.
