# Hardening Step 2 — Security Fix Round 1 Report

**Date:** 2026-11-26  
**Branch:** `hardening-step2-auth-api-security`  
**Starting HEAD:** `732d6042fe0104516219739c36589e51743b2623`  
**Methodology:** Spec-Driven Development + TDD (Red -> Green -> Refactor)  
**Repository:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`

---

## 1. Executive Summary

Step 2 Security Fix Round 1 resolves **all 6 confirmed findings (`F-01` through `F-06`)** and **all 6 defense-in-depth (`P3`) recommendations** raised by the independent Step 2 security review, while upgrading backend `Pillow` (`12.3.0` -> `13.0.0`, 62 -> `0` OSV advisories) and `pytest` (`8.4.2` -> `9.2.0`, 2 -> `0` OSV advisories).

All 5 originally failing independent regression tests (`4` backend in `backend/tests/test_step2_independent_security_review.py` + `1` frontend in `frontend/src/__tests__/Step2IndependentSecurityReview.test.tsx`) were reproduced **Red** before modifying code, preserved unchanged, committed permanently, and verified **Green** alongside `13` new backend and `2` new frontend Fix Round 1 security regression tests.

---

## 2. Finding-by-Finding Resolution Matrix & TDD Evidence

| ID | Severity | Status | Root Cause | Implementation Summary | TDD Red -> Green Evidence |
|---|---|---|---|---|---|
| **F-01** | **P2** | **RESOLVED** | `upload_rate_limiter` keyed uploads by compound `f"{user_id}:{ip}"`, allowing IP rotation by one supplier to reset its budget and multi-account same-IP bursts to bypass IP caps. | Added `SlidingWindowRateLimiter.consume_multi()` in `backend/app/core/rate_limit.py` using sorted PostgreSQL `pg_advisory_xact_lock` to check and consume independent `user:{id}` (`30/15m`) and `ip:{ip}` (`60/15m`) budgets atomically (`UPLOAD_RATE_LIMIT_IP_MAX_ATTEMPTS`). Rejections consume zero slots and return `429` + `Retry-After`. | **Red:** `test_upload_rate_limit_cannot_be_bypassed_by_rotating_source_ip` returned `201` on 3rd rotated-IP upload. **Green:** Returns `429` + `Retry-After`; multi-account shared-IP and 6-thread concurrent burst tests (`2` admitted, `4` throttled) pass. |
| **F-02** | **P2** | **RESOLVED** | `POST /api/v1/supplier/products/{id}/images` declared `file: UploadFile = File(...)`, causing FastAPI/Starlette to parse and spool multipart bodies *before* rate-limit enforcement (and auth), and held an open DB read transaction across async network streaming and Pillow CPU decoding. | Removed automatic `File(...)` binding from `supplier.py` (preserving OpenAPI schema via `openapi_extra`). Endpoint now executes strictly in order: (1) JWT/role auth (`require_roles(SUPPLIER)`), (2) atomic per-user + per-IP rate limiting (`429`), (3) short ownership precheck with explicit `db.rollback()` releasing the DB transaction/connection before I/O, (4) `parse_bounded_image_upload(request)` enforcing `Content-Length`, actual streamed byte cap (`5 MiB + 128 KiB`), `ClientDisconnect` handling, and bounded `MultiPartParser(max_files=1, max_fields=5)` with `finally: await upload.close()`, (5) off-loop Pillow decode/re-encode, (6) fresh `FOR UPDATE` revalidation of active user, ownership, and image count before disk write + commit (deleting stored file on error). | **Red:** `test_throttled_image_upload_rejects_before_parsing_multipart_body` observed `StarletteRequest.form()` called `1` time before `429`. **Green:** `0` form-parse calls on `401`, `403`, `413`, and `429`; `db_session.in_transaction()` verified `False` during decode; mid-upload supplier deactivation blocked with `403` and `0` rows committed. |
| **F-03** | **P1 / P2** | **RESOLVED** | `Image.open(BytesIO(raw_bytes))` omitted `formats=`, probing ~40 unused Pillow format decoders on untrusted uploads; runtime `Pillow==12.3.0` (capped `<13.0.0`) carried 62 OSV advisories including October 2026 Critical/High CVEs (`CVE-2026-96639`, `CVE-2026-112900`, `CVE-2026-112398`, `CVE-2026-128066`, `CVE-2026-96643`). | Upgraded `Pillow` to **`13.0.0`** (`Pillow>=13.0.0,<14.0.0` in `backend/requirements.txt`), verified **`0` OSV advisories**. Restricted `Image.open(..., formats=ALLOWED_PILLOW_FORMATS)` (`("JPEG", "PNG", "WEBP")`) in `backend/app/core/uploads.py`, enforced magic/MIME agreement, dimensions/pixel/single-frame caps, and copied raw pixel bytes via `Image.frombytes(...)` before re-encoding to strip EXIF/XMP/ICC/tEXt metadata. | **Red:** `test_image_upload_restricts_pillow_image_open_to_allowlisted_formats` observed `formats=None`. **Green:** `formats == ("JPEG", "PNG", "WEBP")`; disguised GIF/TIFF/BMP, truncated PNG, and garbage rejected with `400`; PNG text metadata stripped; JPEG/PNG/WEBP verified functional. |
| **F-04** | **P2** | **RESOLVED** | `backend/app/main.py` compared `app_settings.APP_ENV == "production"` case-sensitively, failing open (serving `/docs`, `/redoc`, `/openapi.json` and omitting HSTS) for `PRODUCTION` / `Production` / whitespace-padded values, and accepted arbitrary unknown `APP_ENV` strings. | Added explicit allowlist `ALLOWED_APP_ENVS = {"development", "test", "staging", "production"}` with `.strip().lower()` normalization in `backend/app/core/config.py` (failing closed at startup on unknown values), `is_production` property, `ENABLE_HSTS` flag (documenting TLS-terminating reverse proxy assumption), and production invariant forbidding `RATE_LIMIT_FAILURE_POLICY="fail_open"`. | **Red:** `test_production_env_detection_is_case_insensitive_for_openapi_and_hsts` saw `200 OK` on `/docs` for `APP_ENV="PRODUCTION"`. **Green:** `404` on `/docs`, `/redoc`, `/openapi.json` and HSTS emitted for `PRODUCTION`, `Production`, `" production "`; invalid envs raise `ValidationError`. |
| **F-05** | **P2** | **RESOLVED** | `AuthenticatedImage.tsx` called raw `fetch()` and silently swallowed HTTP `401`, leaving revoked/expired tokens in `localStorage` and React auth state active; no race guard existed for delayed `401` responses from older tokens; no cross-tab logout sync existed. | Added `invalidateSessionIfTokenMatches(requestToken)` and shared `fetchAuthenticatedBlob()` in `frontend/src/lib/api.ts`; refactored `AuthenticatedImage.tsx` to use `fetchAuthenticatedBlob()` (zero raw `fetch()` calls remain outside `api.ts`). Updated `AuthContext.tsx` to ignore stale `401` events belonging to replaced tokens, preserve tokens on `403` (non-`/auth/me`) and transient network failures, and listen to `window` `storage` events for cross-tab logout synchronization. | **Red:** `Step2IndependentSecurityReview.test.tsx` rendered fallback icon without clearing token or redirecting on image `401`. **Green:** Clears token and redirects to `/login`; new tests verify delayed old-token `401` does not wipe new session, `403`/network error do not log out, and cross-tab `StorageEvent` logs out immediately. |
| **F-06** | **P2** | **RESOLVED** | Rate limiters used process-local in-memory Python dicts (multiplied by worker count) and `get_client_ip()` lacked trusted reverse-proxy support (causing platform-wide IP lockout behind proxies). | **Architecture Choice (PostgreSQL over Redis):** Evaluated PostgreSQL vs Redis against existing infrastructure (PostgreSQL is already deployed across dev, CI, test, and production; zero Redis infrastructure exists). Implemented PostgreSQL-backed `rate_limit_events` table (Alembic migration `0011_step2_security_hardening`) with deterministic sorted `pg_advisory_xact_lock(hashtextextended(...))` in an independent short-lived DB transaction, automatic expired-row & stale-in-flight cleanup, strict `fail_closed` (`HTTP 503`, mandatory in production — zero silent in-memory fallback), and startup-validated `TRUSTED_PROXY_IPS` CIDR allowlist with right-to-left `X-Forwarded-For` chain resolution. | Verified independent `LoginRateLimiter` & `SlidingWindowRateLimiter` instances share PostgreSQL state, expired rows recover cleanly, broken store returns `503` (fail-closed), untrusted client XFF spoofing is ignored, and multi-hop proxy chains extract rightmost untrusted IP. |

---

## 3. Additional Defense-in-Depth (`P3`) Resolutions

1. **`revoked_tokens.expires_at` Index:** Added `ix_revoked_tokens_expires_at` via Alembic migration `0011_step2_security_hardening.py` and `index=True` in `backend/app/models/revoked_token.py`. Verified in `pg_indexes` and full upgrade/downgrade round-trip.
2. **`Cache-Control: no-store` on Sensitive Authenticated Endpoints:** Extended `security_headers_middleware` in `backend/app/main.py` to emit `Cache-Control: no-store` and `Pragma: no-cache` on `/api/v1/auth/*`, `/api/v1/buyer/*`, `/api/v1/supplier/*`, and `/api/v1/admin/*` (preserving `private, no-store` on protected image routes).
3. **Finite Numeric JWT Claims + `iss` & `aud` Validation with Migration Policy:**
   - Added `math.isfinite()` validation for `exp` and `iat` in `backend/app/core/security.py`.
   - Access tokens now always emit `iss=JWT_ISSUER` (`nexusb2b-api`) and `aud=JWT_AUDIENCE` (`nexusb2b-web`) and strictly enforce both on decode by default.
   - **Existing-Token Rollout Migration Policy:** For zero-downtime rolling deployments with active pre-upgrade sessions (max TTL 60 min by default), operators may temporarily set `JWT_ALLOW_LEGACY_UNSCOPED_TOKENS=true` for one token-TTL window (60 min) to accept legacy tokens missing `iss`/`aud` (while *still* rejecting any token carrying a mismatched `iss`/`aud`), then unset/set `false` once all legacy tokens have expired. Default is `false` (strict fail-closed).
4. **Inactive Buyer Dashboard Count:** Updated `build_supplier_dashboard()` in `backend/app/services/dashboard_service.py` to join `User` and filter `User.is_active.is_(True)` for `registered_buyers_count`.
5. **Bounded Admin Directory Pagination (Frontend Compatible):** Added bounded `limit` (default `200`, `1..500`) and `offset` (`0..100_000`) query parameters to `GET /api/v1/admin/buyers` and `GET /api/v1/admin/suppliers` with `X-Total-Count` response header (exposed in CORS `expose_headers`), preserving exact JSON array response shape for existing frontend consumers.
6. **Cross-Tab Auth Sync:** Implemented `window.addEventListener("storage", ...)` in `frontend/src/context/AuthContext.tsx` synchronized on `TOKEN_STORAGE_KEY`.

---

## 4. Dependency Versions & Authoritative Advisory Verification

### 4.1 Backend Dependencies (Verified via OSV.dev API against installed `backend/.venv`)

| Package | Before | After | Constraint (`requirements.txt`) | OSV Advisories (Post-Upgrade) | Status |
|---|---|---|---|---|---|
| **Pillow** | `12.3.0` (`62` OSV vulns) | **`13.0.0`** | `Pillow>=13.0.0,<14.0.0` | **`0`** | **RESOLVED** |
| **pytest** | `8.4.2` (`2` OSV vulns: `CVE-2025-71176` / `GHSA-6w46-j5rx-g56g`) | **`9.2.0`** | `pytest>=9.0.3,<10.0.0` | **`0`** | **RESOLVED** |
| All other 14 direct backend packages (`fastapi 0.165.0`, `starlette 1.10.0`, `pydantic 2.14.4`, `pydantic-settings 2.16.3`, `pyjwt 2.15.1`, `sqlalchemy 2.1.9`, `argon2-cffi 25.1.0`, `bcrypt 4.3.0`, `python-multipart 0.0.34`, `uvicorn 0.54.0`, `alembic 1.20.1`, `psycopg 3.3.9`, `httpx 0.28.1`, `email-validator 2.4.0`) | Unchanged | Unchanged | Unchanged | **`0`** | **CLEAN** |

### 4.2 Frontend & E2E Dependencies (Evaluated — No Breaking Major Upgrades Forced)

| Package | Locked Version | Scope | Advisories | Production Exposure & Disposition |
|---|---|---|---|---|
| **react-router / react-router-dom** | `6.30.6` | Runtime (Frontend) | `GHSA-wrjc-x8rr-h8h6` (Mod, open redirect via backslash), `GHSA-337j-9hxr-rhxg` (Mod, SSR hydration) | **Unresolved (Documented, Low Current Risk):** Patched only in breaking major `v7.18.0+`. App is a client-only Vite SPA (SSR hydration unused -> `GHSA-337j` not reachable) and `LoginPage.tsx` navigates only to hardcoded role dashboard paths (`getDashboardPathForRole`). Schedule dedicated React Router v7 migration PR before exposing any user-controlled redirect paths. |
| **vitest / @vitest/mocker / vite-node** | `2.1.9` (bundles nested `vite@5.4.21`, `esbuild@0.21.5`) | Dev / Test Only | `GHSA-5xrq-8626-4rwp` (Crit, Vitest UI), `GHSA-82fw-gwwq-j7x9`, `GHSA-qxg6-89mg-rqv8`, nested `vite`/`esbuild` advisories | **Unresolved (Dev-Only, Zero Production Bundle Exposure):** Patched in breaking major `vitest@5.1.2`. Top-level `vite@6.4.6` and `esbuild@0.25.12` are already patched. Never shipped in production assets. Schedule dedicated Vitest v5 tooling upgrade PR. |
| **tinypool** | `1.1.1` (transitive via `vitest@2.1.9`) | Dev / Test Only | `CVE-2026-104848` / `GHSA-5gmw-xhrv-c9v3` (Crit), `CVE-2026-104849` / `GHSA-85c8-ppgw-ccpr` (Crit) | **Unresolved (Dev-Only, Zero Production Bundle Exposure):** Transitive Vitest worker dependency; resolved automatically when upgrading to `vitest >= 5.1.2`. |
| **tests/e2e** | All locked | Dev / Test Only | `0` vulnerabilities (`npm audit`) | **CLEAN** |

---

## 5. Deployment Configuration Notes (F-04 & F-06)

Added to `.env.example`:
- `APP_ENV`: Strictly validated against `{development, test, staging, production}` (case-insensitive, trimmed).
- `ENABLE_HSTS`: Defaults to `true`; emits `Strict-Transport-Security: max-age=31536000; includeSubDomains` when `APP_ENV=production` (assumes TLS termination at a reverse proxy/load balancer).
- `TRUSTED_PROXY_IPS`: Comma-separated IPs/CIDRs (e.g., `10.0.0.0/8,127.0.0.1/32`). Leave empty when directly exposed; when set, `X-Forwarded-For` is walked right-to-left only if the direct peer matches a configured CIDR.
- `RATE_LIMIT_FAILURE_POLICY`: Defaults to `fail_closed` (HTTP `503` if PostgreSQL rate-limit store is unreachable); `fail_open` is rejected at startup when `APP_ENV=production`.
- `UPLOAD_RATE_LIMIT_MAX_ATTEMPTS` (`30`) and `UPLOAD_RATE_LIMIT_IP_MAX_ATTEMPTS` (`60`) per `UPLOAD_RATE_LIMIT_WINDOW_SECONDS` (`900`).
- `JWT_ISSUER` (`nexusb2b-api`), `JWT_AUDIENCE` (`nexusb2b-web`), and `JWT_ALLOW_LEGACY_UNSCOPED_TOKENS` (`false`).

---

## 6. Remaining Security Risks (Explicitly Tracked)

1. **Browser JWT Storage (`localStorage`) vs HttpOnly Cookies:** Still uses `Authorization: Bearer` tokens stored in `localStorage` (mitigated by strict React XSS hygiene, zero dangerous DOM sinks, and strict API CSP; cookie migration remains an out-of-scope architectural change).
2. **React Router v6 -> v7 & Vitest v2 -> v5 Major Upgrades:** Documented in Section 4.2; deferred to dedicated major-upgrade PRs to avoid breaking changes in Fix Round 1.
3. **PostgreSQL Rate-Limit Table Contention at Extreme Scale:** PostgreSQL advisory locks + `rate_limit_events` safely support multi-worker and multi-instance production scale for B2B workloads; if future traffic scales to tens of thousands of RPS, migrating the shared backend behind the same `rate_limit.py` interface to Redis is straightforward.
4. **Out-of-Scope Pre-Existing Items:** GitHub Issue `#3` (Migration `0008` concurrent downgrade lock — remains `OPEN`), Stage 3D inventory consumption on `DELIVERED`, and Step 3+ hardening tracks.

---

## 7. Files Changed in Fix Round 1

- **Backend Config, Security, Rate Limiting & Uploads:**
  - `backend/requirements.txt` (`Pillow>=13.0.0,<14.0.0`, `pytest>=9.0.3,<10.0.0`)
  - `backend/app/core/config.py`
  - `backend/app/core/rate_limit.py`
  - `backend/app/core/security.py`
  - `backend/app/core/uploads.py`
  - `backend/app/core/validation.py`
  - `backend/app/main.py`
- **Backend Models & Alembic Migration `0011`:**
  - `backend/app/models/rate_limit_event.py` *(new)*
  - `backend/app/models/revoked_token.py`
  - `backend/app/models/__init__.py`
  - `backend/alembic/env.py`
  - `backend/alembic/versions/0011_step2_security_hardening.py` *(new)*
- **Backend Routers & Services:**
  - `backend/app/api/v1/supplier.py`
  - `backend/app/services/marketplace_service.py`
  - `backend/app/services/dashboard_service.py`
  - `backend/app/api/v1/admin.py`
  - `backend/app/services/admin_service.py`
- **Frontend Session Hardening:**
  - `frontend/src/lib/api.ts`
  - `frontend/src/components/AuthenticatedImage.tsx`
  - `frontend/src/context/AuthContext.tsx`
- **Tests & Documentation:**
  - `backend/tests/conftest.py`
  - `backend/tests/test_step2_independent_security_review.py` *(committed unchanged from independent review)*
  - `backend/tests/test_step2_fix_round1.py` *(new — 13 permanent Fix Round 1 tests)*
  - `backend/tests/test_step2_security_hardening.py` *(updated logout test helper to decode via `decode_access_token` with `iss`/`aud`)*
  - `backend/tests/test_stage3c_independent_review.py`, `test_stage3c_fix_round1_independent.py`, `test_stage3c_orders.py` *(updated expected Alembic head revision string to `0011_step2_security_hardening`, matching Stage 3D precedent)*
  - `frontend/src/__tests__/Step2IndependentSecurityReview.test.tsx` *(committed unchanged from independent review)*
  - `frontend/src/__tests__/AuthSessionHardening.test.tsx` *(expanded with 2 race/cross-tab/non-401 tests)*
  - `.env.example`
  - `docs/hardening/STEP2_SECURITY_REPORT.md`
  - `docs/hardening/STEP2_FIX_ROUND1_REPORT.md` *(new)*

---

## 8. Complete Local & CI Verification Results

| Suite | Exact Result |
|---|---|
| **Backend Alembic Migrations** | `0011_step2_security_hardening (head)` — online & offline downgrade/upgrade verified |
| **Backend Independent Review Suite (`test_step2_independent_security_review.py`)** | **`6 passed, 0 failed`** (`4` Red -> Green + `2` passing invariants) |
| **Backend Fix Round 1 Suite (`test_step2_fix_round1.py`)** | **`13 passed, 0 failed`** |
| **Full Backend Pytest Suite (`29` test files, isolated `TEST_DATABASE_URL`)** | **`233 passed, 0 failed`** |
| **Frontend Independent Review Suite (`Step2IndependentSecurityReview.test.tsx`)** | **`1 passed, 0 failed`** (`1` Red -> Green) |
| **Full Frontend Vitest Suite (`16` test files)** | **`81 passed, 0 failed`** |
| **Frontend TypeScript Check & Vite Production Build** | **`0 errors`** (`1614` modules built) |
| **Playwright Chrome E2E Suite (isolated `TEST_DATABASE_URL`)** | **`8 passed, 0 failed`** |
| **Backend OSV.dev Vulnerability Scan (`16` direct packages)** | **`0 vulnerabilities`** (`Pillow 13.0.0`, `pytest 9.2.0`) |
| **GitHub Actions CI (Implementation Commit `00b416f13189da28af88b93e6a5bc9f7cabc206f`)** | **`completed / success`** — Run `45875612352` (`https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/45875612352`) — Frontend Vitest & Build (`140101799431`: success), Backend Migrations & Pytest (`140101800186`: success), Playwright E2E (`140102985291`: success) |

---

## 9. Final Git & CI State

- **Branch:** `hardening-step2-auth-api-security` (NOT merged into `main`)
- **Starting HEAD:** `732d6042fe0104516219739c36589e51743b2623`
- **Fix Round 1 Code & Tests Commits:**
  - `6ca71bd29176fef582e49656f961293a1d9ae773` (Fix Round 1 implementation, migration `0011`, Pillow `13.0.0` & pytest `9.2.0`, permanent independent & Fix Round 1 regression tests)
  - `00b416f13189da28af88b93e6a5bc9f7cabc206f` (Isolated concurrent registration burst test strictly to `TEST_DATABASE_URL`)
- **Verified GitHub Actions CI Run:** `45875612352` (`https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/45875612352`) — **`completed / success`** (all 3 jobs green)
- **Preserved Artifacts:** All 6 untracked Stage 2 review reports (`docs/STAGE2_*.md`), demo launchers, and **OPEN GitHub Issue #3** preserved untouched.
- **Status:** Committed and pushed to `origin/hardening-step2-auth-api-security`; ready for independent Codex re-review. Step 3 has NOT been started.
