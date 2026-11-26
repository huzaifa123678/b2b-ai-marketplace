# Hardening Step 2 — Security Fix Round 2 Report

**Date:** 2026-11-27  
**Branch:** `hardening-step2-auth-api-security`  
**Starting HEAD:** `575cc1310070898a0cf75f461f65eb47f0c182fd`  
**Methodology:** Spec-Driven Development + Targeted TDD (Red -> Green -> Refactor)  
**Repository:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`

---

## 1. Executive Summary

Step 2 Security Fix Round 2 resolves all remaining findings from the latest independent Codex security review across backend rate limiting, upload resource protection, Pillow JPEG/MPO handling, production startup configuration, frontend session race conditions, reverse-proxy trust / PostgreSQL rate-limit cleanup concurrency, and frontend/E2E integration of bounded Admin directory pagination.

Before modifying application code, `10` new backend regression tests (`backend/tests/test_step2_fix_round2.py`) and `4` new frontend regression tests (`frontend/src/__tests__/Step2FixRound2.test.tsx`) were written and executed against `575cc1310070898a0cf75f461f65eb47f0c182fd` to record concrete TDD Red reproductions (`8 failed, 2 passed` backend; `4 failed` frontend). Following targeted implementation, all new and existing verification suites pass cleanly (`243` backend Pytest, `85` frontend Vitest, TypeScript + Vite production build, and `9` Playwright Chrome E2E tests including live `X-Total-Count` and multi-page Admin Directory verification).

---

## 2. Finding-by-Finding Resolution Matrix & TDD Evidence

| ID | Area | Status | Root Cause Addressed | Implementation Summary | TDD Red -> Green Evidence |
|---|---|---|---|---|---|
| **F-01** | Rate-Limit Timing | **RESOLVED** | `LoginRateLimiter.acquire()` and `SlidingWindowRateLimiter.consume_multi()` sampled `datetime.now(timezone.utc)` *before* acquiring PostgreSQL advisory locks, causing requests waiting across window boundaries to evaluate stale pre-lock timestamps and miscalculate `expires_at` / `Retry-After`. | Moved `now_utc = datetime.now(timezone.utc)` strictly *after* `_acquire_advisory_locks()` inside both `LoginRateLimiter.acquire()` and `SlidingWindowRateLimiter.consume_multi()` in `backend/app/core/rate_limit.py`. All active-row counts, expiry timestamps, and `Retry-After` calculations now use fresh post-lock timestamps. | **Red:** `test_rate_limit_samples_time_after_waiting_on_advisory_lock_across_window_boundary` returned `allowed=False` for a waiter blocked past window expiry. **Green:** Waiter observes expired window using post-lock timestamp and succeeds (`allowed=True`). |
| **F-02** | Upload Resource Protection | **RESOLVED** | Synchronous PostgreSQL rate limiting ran on the asyncio event loop; auth DB transaction remained open during rate-limit/precheck; `parse_bounded_image_upload` double-buffered request bodies in memory without a read deadline or concurrency cap and did not reject truncated multipart streams missing a closing `--boundary--`; `write_validated_image_bytes` wrote directly to final path; pre-commit revalidation did not re-check supplier role or `RevokedToken.jti`. | In `backend/app/api/v1/supplier.py`, `backend/app/core/uploads.py`, `backend/app/db/session.py`, and `backend/app/services/marketplace_service.py`: (1) capture scalar auth context and immediately call `db.rollback()` releasing auth DB tx before blocking calls; (2) run `upload_rate_limiter.consume_multi` off the event loop via `run_in_threadpool`; (3) enforce bounded concurrency (`upload_concurrency_slot()`, `UPLOAD_MAX_CONCURRENT_REQUESTS=8`, returning `503` + `Retry-After: 5`); (4) perform single-pass bounded streaming with `asyncio.timeout(UPLOAD_READ_TIMEOUT_SECONDS)` (`408`) and rolling ~256-byte tail verification for RFC 7578 closing `--boundary--` (`400`); (5) run precheck and commit in independent short-lived worker DB sessions (`get_worker_session_factory()`); (6) stage disk writes to temp file + `flush()` + `os.fsync()` + atomic `os.replace()` with cleanup on error; (7) lock `User` (`FOR SHARE OF users`) -> `Product` (`FOR UPDATE`) to revalidate active user, `SUPPLIER` role, `RevokedToken.jti`, ownership, and image count before commit (deleting stored image on error). | **Red:** `test_upload_rate_limiter_runs_off_event_loop_and_releases_auth_tx_first` (`on_event_loop=True`), `test_upload_rejects_stalled_stream_with_408_and_enforces_concurrency_limit` (hung/no `408`), `test_upload_rejects_incomplete_multipart_missing_final_boundary` (`201` on truncated multipart), `test_upload_staged_write_cleans_up_partial_tmp_file_on_write_failure` (left orphan file), and `test_upload_revalidates_token_revocation_and_role_demotion_before_commit` (`201` after mid-upload token revocation & role demotion). **Green:** All 5 pass (`408`, `503` + `Retry-After`, `400`, zero orphan files, `401`/`403` with `0` saved rows). |
| **F-03** | Pillow JPEG/MPO Caveat | **RESOLVED (WITH DOCUMENTED CAVEAT)** | In Pillow `13.0.0`, `Image.OPEN["JPEG"]` delegates to `jpeg_factory`, which inspects APP2 MPF headers and can open multi-frame MPO bytes as `MpoImageFile` (`format="MPO"`, `n_frames=2`) even when `formats=("JPEG", "PNG", "WEBP")` is passed. | Kept Pillow `13.0.0` + `formats=("JPEG", "PNG", "WEBP")`, explicitly rejected `MpoImageFile`, non-allowlisted `img.format`, `is_animated`, and `n_frames > 1` *before* `img.load()` in `backend/app/core/uploads.py`, and documented the unavoidable Pillow `jpeg_factory` header-inspection behavior in code comments and Section 4 below. | `test_mpo_multi_frame_jpeg_is_safely_rejected_with_400` verifies multi-frame MPO uploaded as `image/jpeg` is rejected cleanly with `400` and `0` saved images. |
| **F-04** | Production Configuration | **RESOLVED** | Production startup accepted the checked-in `.env.example` `JWT_SECRET_KEY`, placeholder keywords, and low-entropy strings, and allowed `ENABLE_HSTS=false` without an explicitly verified HTTPS reverse-proxy edge. | Tightened `enforce_production_invariants` in `backend/app/core/config.py` to reject `.env.example`'s default secret, known placeholder tokens (`change_me`, `placeholder`, `example`, `default`, `secret_key`, `dev_secret`, `test_secret`, etc.), and low-entropy secrets (`< 12` unique chars; refined in Round 3 to also require `>= 2` character classes, preferring `secrets.token_urlsafe(48)`) when `APP_ENV=production`. Disabling `ENABLE_HSTS` in production now fails startup unless *both* `TRUSTED_HTTPS_EDGE=true` and non-empty `TRUSTED_PROXY_IPS` are configured. Documented secure secret generation (`python -c "import secrets; print(secrets.token_urlsafe(48))"`) in `.env.example`. `development`/`test` remain functional. | **Red:** `test_production_rejects_example_placeholder_weak_jwt_secrets_and_unverified_hsts_disable` accepted `.env.example` key and `ENABLE_HSTS=False`. **Green:** All unsafe secrets and unverified HSTS disable fail with `ValidationError`; valid high-entropy production and `TRUSTED_HTTPS_EDGE` configs succeed. |
| **F-05** | Frontend Session Race Conditions | **RESOLVED** | Delayed explicit `logout()` network response cleared local storage and React state unconditionally in `finally`, wiping a newer login; cross-tab `storage` handler trusted stale `event.newValue` instead of live `getStoredToken()`; `apiRequest()` awaited `response.json()` before processing HTTP `401`. | Updated `frontend/src/lib/api.ts` to invalidate matching sessions immediately from `response.status === 401` *before* awaiting `response.json()` and added explicit-token `api.logout(explicitToken)`. Updated `frontend/src/context/AuthContext.tsx` so `logout()` clears only its own captured token immediately without a destructive `finally` block, and `handleStorage` reconciles strictly against live `getStoredToken()`. Preserved HTTP `403` and transient network-error behavior. | **Red:** All 3 frontend race tests in `Step2FixRound2.test.tsx` failed (delayed logout wiped session 2; stale `StorageEvent` wiped live token; hanging `401` JSON body stalled invalidation). **Green:** All 3 pass deterministically in `< 1s`, along with all existing auth tests (`Step2IndependentSecurityReview.test.tsx`, `AuthSessionHardening.test.tsx`, `ProtectedRoutes.test.tsx`). |
| **F-06** | Proxy Trust & Rate-Limit Deadlocks | **RESOLVED** | Uvicorn defaults to `proxy_headers=True` (`forwarded_allow_ips="127.0.0.1"`), rewriting `scope["client"]` from `X-Forwarded-For` on loopback before `get_client_ip()` ran; global expiry `DELETE` inside `consume_multi()` created cross-bucket row-lock deadlock risk under concurrency. | Standardized `--no-proxy-headers` across `scripts/run-backend.cmd`, `scripts/dev-launcher.ps1`, `.github/workflows/ci.yml`, `README.md`, and created authoritative `backend/app/server.py` (`proxy_headers=False`). Removed global expiry `DELETE` from `consume_multi()`; added bounded `cleanup_expired_rate_limit_events(batch_size=1000)` using `pg_try_advisory_xact_lock` + `ORDER BY id LIMIT :batch_size FOR UPDATE SKIP LOCKED` scheduled via `_rate_limit_cleanup_loop` in `backend/app/main.py` lifespan (`RATE_LIMIT_CLEANUP_INTERVAL_SECONDS=300`). Preserved fail-closed `503`. | **Red:** `test_concurrent_rate_limit_requests_and_bounded_cleanup_never_deadlock` failed (`cleanup_expired_rate_limit_events` missing). **Green:** 8-thread concurrent cleanup + `consume_multi` runs with zero deadlocks while preserving active in-flight reservations; real running Uvicorn server test (`test_real_uvicorn_server_enforces_single_authoritative_proxy_trust_policy`) verifies untrusted XFF is ignored and trusted multi-hop XFF resolves right-to-left. |
| **Admin Pagination** | Frontend + E2E Admin Directory | **RESOLVED** | `AdminDashboardPage.tsx` rendered only the capped `dashboard.buyers` / `dashboard.suppliers` slices without calling paginated backend endpoints, displaying capped badge counts instead of full totals. | Added `api.getAdminBuyersPage()` and `api.getAdminSuppliersPage()` in `frontend/src/lib/api.ts` (reading CORS-exposed `X-Total-Count`). Updated `frontend/src/pages/AdminDashboardPage.tsx` to display accurate totals (`Buyers (N)` / `Suppliers (N)`), server-side search, `Previous`/`Next` pagination (`Page X of Y`, `Showing A–B of N`), empty-page state, directory loading state, and error banner with `Retry`, while preserving `ProtectedRoutes.test.tsx` compatibility. | **Red:** `Step2FixRound2.test.tsx` failed (`Buyers (20)` shown instead of `Buyers (25)`, no `Next` button). **Green:** Frontend unit test and new Playwright Chrome E2E test (`tests/e2e/step2_admin_pagination.spec.ts`) verify live `X-Total-Count`, server-side search, empty state, Next/Previous navigation, and 500 error Retry recovery. |

---

## 3. Direct & Transitive Dependency Security Verification

### 3.1 Backend Python Environment (Direct + All Transitive Packages)
- **Tool:** `pip list --format=json` queried against OSV.dev `POST https://api.osv.dev/v1/querybatch` (`PyPI` ecosystem).
- **Coverage:** **`47` installed packages** (all 16 direct + 31 transitive dependencies in `backend/.venv`, including `Pillow==13.0.0`, `pytest==9.2.0`, `fastapi==0.165.0`, `starlette==1.10.0`, `uvicorn==0.54.0`, `python-multipart==0.0.34`, `sqlalchemy==2.1.9`, `psycopg==3.3.9`, `pyjwt==2.15.1`, `argon2-cffi==25.1.0`, `bcrypt==4.3.0`).
- **Result:** **`0` vulnerabilities** across all 47 direct and transitive packages.

### 3.2 Frontend & E2E Node Environments (`npm audit`)
- **`tests/e2e`:** **`0` vulnerabilities** (`info: 0, low: 0, moderate: 0, high: 0, critical: 0`).
- **`frontend` production runtime (`npm audit --omit=dev`):** **`2 moderate`** (`react-router` / `react-router-dom@6.30.6`: `GHSA-wrjc-x8rr-h8h6` open redirect via backslash & `GHSA-337j-9hxr-rhxg` SSR hydration; remediation requires breaking SemVer major upgrade to `react-router-dom@7.18.7`; SSR hydration is unused in this client-side Vite SPA and navigation targets are fixed role routes).
- **`frontend` full (including `devDependencies`):** **`8 total`** (`5 moderate, 1 high, 2 critical` — the 2 moderate runtime advisories above plus 6 dev/test-only advisories in `vitest@2.1.9` / transitive `tinypool@1.1.1` / nested `vite@5.4.21` / `esbuild@0.21.5`, none shipped in the production bundle; remediation requires breaking `vitest@5.x` major upgrade).

---

## 4. Explicit Caveats & Operational Limitations

1. **Pillow `13.0.0` `jpeg_factory` / MPO Header-Inspection Caveat:** Even with `formats=("JPEG", "PNG", "WEBP")`, Pillow's built-in `JPEG` plugin factory (`PIL.JpegImagePlugin.jpeg_factory`) inspects JPEG APP2 MPF markers during `Image.open()` and may instantiate `MpoImageFile` before our validation code inspects `img`. Our upload validator rejects `MpoImageFile`, any non-allowlisted `img.format`, `is_animated`, and `n_frames > 1` **before `img.load()`** (preventing multi-frame pixel decode), while strictly bounding input size, concurrency, and read timeouts. Header-level inspection inside Pillow's JPEG plugin cannot be bypassed without replacing Pillow or isolating image transcoding in an external sandboxed worker process.
2. **Reverse-Proxy Verification Scope:** The real Uvicorn HTTP test (`test_real_uvicorn_server_enforces_single_authoritative_proxy_trust_policy`) verified a real Uvicorn server (`proxy_headers=False`) on `127.0.0.1` with direct loopback TCP sockets and synthetic `X-Forwarded-For` chains. **No live production multi-hop load balancer or external TLS-terminating reverse proxy was tested in this environment.** Operators deploying behind Nginx / ALB / Cloudflare must verify:
   - Backend starts with `--no-proxy-headers` or `python -m app.server`.
   - `TRUSTED_PROXY_IPS` contains *only* the private IP/CIDR range of the immediate proxy hop(s).
   - If `ENABLE_HSTS=false` is used with `TRUSTED_HTTPS_EDGE=true`, the TLS edge itself emits `Strict-Transport-Security`.
3. **Out-of-Scope Pre-Existing Risks:** Browser `localStorage` JWT storage vs HttpOnly cookies, React Router v7 / Vitest v5 major upgrades, and **OPEN GitHub Issue `#3`** (Stage 3B migration `0008` downgrade concurrency lock) remain explicitly tracked and unchanged.

---

## 5. Verification Summary

| Suite / Check | Command / Scope | Result |
|---|---|---|
| **TDD Red Phase (Backend)** | `pytest -v tests/test_step2_fix_round2.py` on `575cc131` | `8 failed, 2 passed` (all 8 new defect reproductions confirmed) |
| **TDD Red Phase (Frontend)** | `vitest run src/__tests__/Step2FixRound2.test.tsx` on `575cc131` | `4 failed (4)` (all 4 frontend defect reproductions confirmed) |
| **Full Backend Pytest** | `pytest -q` on isolated `TEST_DATABASE_URL` (with `test_step2_fix_round1.py` + `test_step2_fix_round2.py` re-verified `23/23`) | **`243 passed`** |
| **Alembic Head** | `alembic heads` | `0011_step2_security_hardening (head)` |
| **Full Frontend Vitest** | `npm test -- --run` (`17` test files) | **`85 passed (85)`** |
| **TypeScript & Vite Build** | `npx tsc --noEmit` & `npm run build` | **Passed** (`1614` modules transformed) |
| **Playwright Chrome E2E** | Isolated `TEST_DATABASE_URL`, ephemeral `UPLOAD_DIR`, Uvicorn `--no-proxy-headers`, Chrome | **`9 passed`** (including live `step2_admin_pagination.spec.ts` + zero-query log assertions) |
| **Dependency Scans** | OSV.dev (`47` direct+transitive Python pkgs) + `npm audit` (`frontend`, `tests/e2e`) | Backend: **`0` vulns**; E2E: **`0` vulns**; Frontend: `2 mod` prod / `8` total (dev-heavy, major upgrades deferred) |

---

## 6. Files Changed in Fix Round 2

- **Backend Core & API:**
  - `backend/app/core/config.py` — Production JWT entropy/placeholder rejection, mandatory HSTS unless `TRUSTED_HTTPS_EDGE=true` + `TRUSTED_PROXY_IPS`, upload timeout/concurrency & rate-limit cleanup settings.
  - `backend/app/db/session.py` — `get_worker_session_factory()` / `set_worker_session_factory()` for independent worker-thread DB sessions.
  - `backend/app/core/rate_limit.py` — Post-lock timestamp sampling, removal of global expiry delete from request transactions, bounded `cleanup_expired_rate_limit_events()` (`pg_try_advisory_xact_lock` + `FOR UPDATE SKIP LOCKED`).
  - `backend/app/core/uploads.py` — `upload_concurrency_slot()` (`503` + `Retry-After`), single-pass bounded streaming with `UPLOAD_READ_TIMEOUT_SECONDS` (`408`) & closing-boundary check (`400`), explicit `MpoImageFile`/multi-frame rejection before `img.load()`, staged atomic `write_validated_image_bytes()` (`tmp` + `fsync` + `os.replace`).
  - `backend/app/api/v1/supplier.py` — Immediate `db.rollback()` releasing auth tx, off-loop `run_in_threadpool` rate-limit enforcement, `upload_concurrency_slot()`, token `jti` propagation.
  - `backend/app/services/marketplace_service.py` — Independent worker DB sessions for precheck & commit, `User` (`FOR SHARE OF users`) -> `Product` (`FOR UPDATE`) revalidating active status, `SUPPLIER` role, `RevokedToken.jti`, ownership, and image count with compensating file cleanup.
  - `backend/app/main.py` — Scheduled `_rate_limit_cleanup_loop` in FastAPI lifespan.
  - `backend/app/server.py` *(new)* — Authoritative Uvicorn launcher enforcing `proxy_headers=False`.
- **Frontend:**
  - `frontend/src/lib/api.ts` — Immediate HTTP `401` session invalidation prior to body parsing, token-specific `api.logout(explicitToken)`, paginated `getAdminBuyersPage()` / `getAdminSuppliersPage()` (`X-Total-Count`).
  - `frontend/src/context/AuthContext.tsx` — Token-specific `logout()` and live `getStoredToken()` reconciliation in cross-tab `storage` listener.
  - `frontend/src/pages/AdminDashboardPage.tsx` — Backend-paginated buyers & suppliers directory with accurate totals, server-side search, Next/Previous pagination, empty/loading states, and error Retry.
- **Launchers, Config & CI:**
  - `.env.example`, `README.md`, `scripts/run-backend.cmd`, `scripts/dev-launcher.ps1`, `.github/workflows/ci.yml` — Standardized `--no-proxy-headers`, secure JWT secret generation docs, and new Round 2 configuration options.
- **Permanent Tests & Reports:**
  - `backend/tests/conftest.py` — Wires `set_worker_session_factory(TestingSessionLocal)`.
  - `backend/tests/test_step2_fix_round1.py` — Aligned Round 1 production config fixture to F-04 high-entropy secret / `TRUSTED_HTTPS_EDGE` invariants and realistic multipart header preamble for single-pass chunked `413` streaming.
  - `backend/tests/test_step2_fix_round2.py` *(new)* — 10 backend security regression tests.
  - `frontend/src/__tests__/Step2FixRound2.test.tsx` *(new)* — 4 frontend session-race & admin pagination regression tests.
  - `tests/e2e/step2_admin_pagination.spec.ts` *(new)* — Playwright Chrome E2E admin pagination & CORS `X-Total-Count` test.
  - `docs/hardening/STEP2_FIX_ROUND2_REPORT.md` *(new)* & `docs/hardening/STEP2_SECURITY_REPORT.md` *(updated)*.
