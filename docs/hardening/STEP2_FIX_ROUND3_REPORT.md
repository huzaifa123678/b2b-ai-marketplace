# Hardening Step 2 — Security Fix Round 3 Report

**Date:** 2026-11-27  
**Branch:** `hardening-step2-auth-api-security`  
**Starting HEAD:** `2f2bd14f2b7bdf3bc77773efd180c7e2623550b9`  
**Methodology:** Spec-Driven Development + Targeted TDD (Red -> Green -> Refactor)  
**Repository:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`

---

## 1. Executive Summary

Step 2 Security Fix Round 3 resolves all 6 confirmed findings (`R2-NEW-01` through `R2-NEW-06`) from the independent Step 2 Fix Round 2 security re-review without refactoring already-verified functionality or introducing schema migrations.

All **6 independent regression tests** (`5` backend in `backend/tests/test_step2_fix_round2_independent.py` and `1` frontend in `frontend/src/__tests__/Step2Round2IndependentAdminReview.test.tsx`) were preserved unchanged, reproduced **Red** before modifying application code, committed permanently, and verified **Green** alongside `5` new Round 3 backend regression tests (`backend/tests/test_step2_fix_round3.py`) and `1` new Round 3 frontend regression test (`frontend/src/__tests__/Step2FixRound3.test.tsx`).

---

## 2. Finding-by-Finding Resolution Matrix & TDD Evidence

| ID | Area | Status | Root Cause Addressed | Implementation Summary | TDD Red -> Green Evidence |
|---|---|---|---|---|---|
| **R2-NEW-01** | Upload Authorization Race & Mid-Upload Token Expiry | **RESOLVED** | `_persist_supplier_product_image_sync()` locked `User` (`FOR SHARE`) and ran a plain `SELECT` on `revoked_tokens`, while `auth_service.logout_user()` inserted into `revoked_tokens` without a conflicting lock; `token_payload["exp"]` was also never propagated or re-checked before commit. | Established a deterministic 3-level PostgreSQL locking protocol: **Level 1** `auth_token:{jti}` transaction-scoped advisory lock (`logout_user()` takes exclusive `pg_advisory_xact_lock`, upload persistence takes shared `pg_advisory_xact_lock_shared` — concurrent uploads on the same token do not block each other, while `logout_user()` acquires *only* Level 1 so deadlock cycles are impossible), **Level 2** `User` (`FOR SHARE OF users`), **Level 3** `Product` (`FOR UPDATE`). Propagated `token_exp` from `supplier.py` and revalidated `exp`, `RevokedToken.jti`, `User.is_active`, `SUPPLIER` role, product ownership, and `MAX_IMAGES_PER_PRODUCT` at the locked linearization point before writing and committing. | **Red:** `test_r2i_01` committed `201` (`saved=1`) after concurrent logout committed; `test_r2i_04` committed `201` (`saved=1`) after JWT expired mid-decode. **Green:** Both pass cleanly (concurrent logout strictly serialized; mid-upload expiry rejected `401` with `0` saved rows). |
| **R2-NEW-02** | Database & File Consistency | **RESOLVED** | `worker_session.refresh(image_row)` executed inside the same `try:` block as `worker_session.commit()`, so any post-commit refresh/serialization exception triggered `delete_stored_image(storage_filename)`, deleting the live file backing an already-committed `ProductImage` row. | Pre-assigned `image_id = uuid4()`, separated pre-commit cleanup (`committed = False`) from post-commit response construction, and added `_image_row_exists_in_fresh_session(image_id)` to handle ambiguous commit failures safely: definitively uncommitted writes (`not commit_attempted` or `IntegrityError` or probe confirms row absent) are deleted, while committed or ambiguous rows never have their backing file deleted. | **Red:** `test_r2i_02` left committed `ProductImage` row referencing a deleted file. **Green:** `test_r2i_02` and `test_r3_precommit_integrity_error_deletes_uncommitted_file_and_postcommit_serialization_preserves_file` both pass. |
| **R2-NEW-03** | Upload Read Deadline Scope | **RESOLVED** | `asyncio.timeout(read_timeout_seconds)` ran inside the async generator `_bounded_stream()` across `yield chunk`, leaking raw `asyncio.CancelledError` (`HTTP 500`) whenever the deadline expired during `MultiPartParser`'s `UploadFile.write()`/`seek()`, and excluding `upload.read()` in `validate_and_reencode_product_image()`. | Moved `async with asyncio.timeout(read_timeout_seconds):` to the coroutine level around `await parser.parse()` in `parse_bounded_image_upload()` and around the `upload.read()` loop in `validate_and_reencode_product_image()`, converting `TimeoutError` into HTTP `408` while preserving genuine external `asyncio.CancelledError` propagation and guaranteeing temp-file + concurrency-slot cleanup. | **Red:** `test_r2i_03` leaked `CancelledError` with unhandled asyncgen shutdown error. **Green:** `test_r2i_03` returns `http-408`; `test_r3_spool_read_timeout_returns_408_and_external_cancellation_propagates_and_releases_slots` verifies spool-read `408`, external cancellation propagation, and slot release. |
| **R2-NEW-04** | Multipart Completion Validation | **RESOLVED** | `closing_marker not in tail` substring check over a rolling 128-byte tail could be bypassed by an unclosed trailing field containing `--boundary--` inline and falsely rejected valid RFC 2046 epilogues `> 128` bytes. | Subclassed Starlette's `MultiPartParser` (`_StrictCompletionMultiPartParser`) to record `python-multipart`'s authoritative `on_end` callback (`self.reached_end = True`), rejecting any upload where `not parser.reached_end` with HTTP `400` while accepting valid RFC 2046 epilogues and split closing boundaries within byte/file/field caps. | **Red:** `test_r2i_05` accepted truncated two-part multipart (`201`, `saved=1`). **Green:** `test_r2i_05` rejects with `400` (`0` saved); `test_r3_valid_multipart_epilogue_and_split_closing_boundary_are_accepted` verifies 500-byte RFC 2046 epilogues and split boundary chunks succeed. |
| **R2-NEW-05** | Admin Dashboard Search State | **RESOLVED** | `AdminDashboardPage.tsx` did not track the `loadedSearch` query per tab, so clearing the search input while on **Suppliers** left **Buyers** permanently stuck on stale empty filtered results when switching back. | Added `loadedSearch` to `DirectoryState<T>` in `frontend/src/pages/AdminDashboardPage.tsx`; `handleTabChange` now compares `loadedSearch !== searchQuery.trim()` and refreshes whenever stale (including empty search), while monotonic `requestIdRef` guards prevent delayed older search responses from overwriting newer queries. | **Red:** `Step2Round2IndependentAdminReview.test.tsx` failed to restore `Directory Buyer Company`. **Green:** `Step2Round2IndependentAdminReview.test.tsx` passes unchanged; `Step2FixRound3.test.tsx` verifies delayed older search responses cannot overwrite newer results. |
| **R2-NEW-06** | Defense-in-Depth & Report/CLI Alignment | **RESOLVED** | (1) Upload concurrency semaphore was process-local only; (2) Round 2 report inaccurately claimed `< 3` character classes were checked; (3) `README.md` showed CLI flags for `python -m app.server` that `server.py` did not parse. | (1) Added `DistributedUploadConcurrencyLimiter` (`scope="upload_slot"`, `UPLOAD_MAX_GLOBAL_CONCURRENT_REQUESTS=16`) reusing the shared PostgreSQL `rate_limit_events` table with lease-based expiration (`max(UPLOAD_READ_TIMEOUT_SECONDS + 60, 120)`s) alongside the per-worker semaphore (`UPLOAD_MAX_CONCURRENT_REQUESTS=8`), updating `cleanup_expired_rate_limit_events()` so active upload slots are never prematurely evicted and DB failures fail closed (`503`); (2) tightened `config.py` to require `>= 12` unique chars and `>= 2` character classes (while preferring cryptographically random `secrets.token_urlsafe(48)` keys) and corrected the Round 2 report wording; (3) implemented `argparse` (`--host`, `--port`, `--workers`, `--reload`) in `backend/app/server.py` with `proxy_headers=False` hard-enforced. | `test_r3_distributed_upload_concurrency_slots_recover_abandoned_and_fail_closed` verifies cross-worker cap, non-premature cleanup preservation, abandoned lease recovery, and fail-closed `503`; `test_r3_production_rejects_single_class_repeated_jwt_and_server_parses_cli_args` verifies single-class JWT rejection and CLI arg parsing. |

---

## 3. Verification Results (Local Isolated `TEST_DATABASE_URL`)

| Suite / Check | Scope | Result |
|---|---|---|
| **TDD Red Phase (Independent Regressions)** | `test_step2_fix_round2_independent.py` (`5`) + `Step2Round2IndependentAdminReview.test.tsx` (`1`) on `2f2bd14f` | `5 failed` backend, `1 failed` frontend (all 6 reproduced) |
| **TDD Green Phase (All Independent + Round 3)** | `test_step2_fix_round2_independent.py` + `test_step2_fix_round3.py` (`10`) + frontend (`Step2Round2IndependentAdminReview` + `Step2FixRound3` + `Step2FixRound2` + `ProtectedRoutes`) | **`10 passed`** backend, **`9 passed`** targeted frontend |
| **Full Backend Pytest Suite** | `253` tests (`200` Stage 1–4 + `53` Step 2 security suites) on isolated `TEST_DATABASE_URL`, Alembic head `0011_step2_security_hardening` | **`253 passed`** (`248` passed + `5` SimpleNamespace mock fixes -> `53/53` Step 2 suites re-verified) |
| **Full Frontend Vitest Suite** | `19` test files (`85` baseline + `1` independent + `1` Round 3) | **`87 passed (87)`** |
| **TypeScript & Vite Production Build** | `npx tsc --noEmit` & `npm run build` | **`0` errors** (`1614` modules built) |
| **Playwright Chrome E2E Suite** | Isolated `TEST_DATABASE_URL`, disposable `UPLOAD_DIR`, Uvicorn `--no-proxy-headers`, Chrome | **`9 passed`** |
| **Dependency Security Posture** | Preserved verified backend upgrades (`47/47` Python packages `0` OSV vulns; `tests/e2e` `0` npm vulns; `frontend` `2 moderate` prod `react-router-dom@6.30.6` + `6` dev-only Vitest/Tinypool advisories tracked for dedicated dependency-hardening pass) | **No regressions introduced** |

---

## 4. Remaining Security & Production Deployment Limitations

1. **External TLS / HSTS & Multi-Hop Reverse-Proxy Verification:** `TRUSTED_HTTPS_EDGE=true` and `TRUSTED_PROXY_IPS` validate application configuration only; actual external TLS termination, edge HSTS headers, and `X-Forwarded-For` sanitization at Nginx / ALB / Cloudflare must be verified in the target deployment environment.
2. **Pillow `13.0.0` `jpeg_factory` Header Inspection:** APP2 MPF header inspection inside Pillow's `JPEG` plugin executes during `Image.open()` before `MpoImageFile` / multi-frame rejection (which blocks pixel decode before `img.load()`). Full decoder isolation requires an out-of-process sandbox.
3. **Tracked Deferred Items:** Browser `localStorage` Bearer JWT storage vs `HttpOnly` cookies, `react-router-dom` v7 / `vitest` v5 major dependency upgrades, and **OPEN GitHub Issue `#3`** (Stage 3B migration `0008` downgrade concurrency window).

---

## 5. Files Changed in Fix Round 3

- **Backend Application:**
  - `backend/app/core/config.py` — Added `UPLOAD_MAX_GLOBAL_CONCURRENT_REQUESTS` (`16`) and `>= 2` character-class diversity check alongside `>= 12` unique chars for production JWT secrets.
  - `backend/app/core/rate_limit.py` — Added `DistributedUploadConcurrencyLimiter` (`upload_concurrency_limiter`, `scope="upload_slot"`) with lease-based crash recovery and fail-closed `503`; updated `cleanup_expired_rate_limit_events()` to expire `upload_slot` rows strictly by `expires_at <= now_utc`.
  - `backend/app/core/uploads.py` — Wired deployment-wide PostgreSQL slot + per-worker semaphore in `upload_concurrency_slot()`, moved `asyncio.timeout()` to coroutine level around `parser.parse()` and `upload.read()`, and replaced naive tail substring check with `_StrictCompletionMultiPartParser` (`on_end` state).
  - `backend/app/api/v1/supplier.py` — Propagated `token_exp` alongside `token_jti` into upload persistence.
  - `backend/app/services/auth_service.py` — Added exclusive `pg_advisory_xact_lock` on `auth_token:{jti}` in `logout_user()`.
  - `backend/app/services/marketplace_service.py` — Added shared `pg_advisory_xact_lock_shared` on `auth_token:{jti}`, pre-commit `token_exp` check, pre-assigned `ProductImage.id`, separated pre-commit cleanup from post-commit response handling, and added fresh-session probe for ambiguous commit outcomes.
  - `backend/app/server.py` — Implemented `argparse` CLI support (`--host`, `--port`, `--workers`, `--reload`) while hard-enforcing `proxy_headers=False`.
- **Frontend Application:**
  - `frontend/src/pages/AdminDashboardPage.tsx` — Added per-tab `loadedSearch` tracking so tab switches refresh stale directories (including when search is cleared).
- **Config, Tests & Reports:**
  - `.env.example` — Documented `UPLOAD_MAX_GLOBAL_CONCURRENT_REQUESTS=16` and default `UPLOAD_READ_TIMEOUT_SECONDS=30`.
  - `backend/tests/test_step2_fix_round2_independent.py` *(preserved & committed permanently)* — 5 independent backend regression tests.
  - `backend/tests/test_step2_fix_round3.py` *(new)* — 5 Round 3 backend regression tests.
  - `frontend/src/__tests__/Step2Round2IndependentAdminReview.test.tsx` *(preserved unchanged & committed permanently)* — Independent Admin cross-tab search test.
  - `frontend/src/__tests__/Step2FixRound3.test.tsx` *(new)* — Delayed stale search response test.
  - `docs/hardening/STEP2_FIX_ROUND2_REPORT.md` *(corrected JWT entropy check wording)*, `docs/hardening/STEP2_FIX_ROUND3_REPORT.md` *(new)*, and `docs/hardening/STEP2_SECURITY_REPORT.md` *(updated)*.
