# Hardening Step 2 — Security Fix Round 4 Report

**Date:** 2026-11-27  
**Branch:** `hardening-step2-auth-api-security`  
**Starting HEAD:** `b999d02a521fabcf00a4569acf08831026fb2425`  
**Methodology:** Invariant-Driven Development + TDD (Red -> Green -> Refactor)  
**Repository:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`

---

## 1. Executive Summary

Step 2 Security Fix Round 4 resolves all **8 independently reproduced regression failures** (`7` backend in `backend/tests/test_step2_fix_round3_independent.py` and `1` frontend in `frontend/src/__tests__/Step2FixRound3Independent.test.tsx`) across `R2-NEW-01` through `R2-NEW-06` by addressing the full upload lifecycle, transaction-outcome semantics, distributed capacity permit state machine, temporary file ownership, and frontend directory request generation invariants.

All 8 independent tests were preserved completely unchanged, reproduced **Red** at `b999d02a521fabcf00a4569acf08831026fb2425`, committed permanently alongside `7` new deterministic backend invariant tests (`backend/tests/test_step2_fix_round4.py`) and `2` new frontend invariant tests (`frontend/src/__tests__/Step2FixRound4.test.tsx`), and verified **Green** across all local suites and GitHub Actions CI.

---

## 2. Mandatory Security Invariants & Test Mapping

| # | Security Invariant | Finding | Enforcement Mechanism | Deterministic Regression Tests |
|---|---|---|---|---|
| **INV-1** | Upload authorization is valid at the defined persistence decision point strictly **after** all relevant blocking locks (`auth_token:{jti}`, `User FOR SHARE`, `Product FOR UPDATE`). | `R2-NEW-01` | `_persist_supplier_product_image_sync()` revalidates `token_exp`, `RevokedToken`, `User.is_active`, `SUPPLIER` role, product ownership, and upload lease liveness after acquiring all 3 lock levels in deterministic order. | `test_expiry_is_checked_after_the_product_lock_wait` *(independent)*, `test_r4_real_pg_product_lock_wait_crossing_token_expiry_blocks_persistence`, `test_r4_logout_advisory_lock_serializes_with_upload_decision_point` |
| **INV-2** | Committed image records always retain their backing files. | `R2-NEW-02` | Explicit `TransactionOutcome.DEFINITELY_COMMITTED` state guarantees post-commit exceptions never delete `storage_filename`; orphan reconciliation verifies `product_images` references before unlinking. | `test_unsettled_commit_keeps_the_file_until_the_outcome_is_known` *(independent)*, `test_r3_precommit_integrity_error_deletes_uncommitted_file_and_postcommit_serialization_preserves_file`, `test_r4_orphan_reconciliation_preserves_unsettled_transactions_and_deletes_safe_orphans` |
| **INV-3** | Uncertain/unsettled transaction outcomes never trigger destructive cleanup. | `R2-NEW-02` | Explicit `TransactionOutcome.UNKNOWN_OR_UNSETTLED` state preserves files when `commit()` raises ambiguous errors (e.g., `OperationalError`) without treating an absent row in another session as proof of rollback. `reconcile_orphaned_upload_files()` checks `pg_stat_activity` for the oldest open `xact_start` plus grace window (`UPLOAD_ORPHAN_RECONCILE_MIN_AGE_SECONDS=900`) and fails closed on DB errors. | `test_unsettled_commit_keeps_the_file_until_the_outcome_is_known` *(independent)*, `test_r4_orphan_reconciliation_preserves_unsettled_transactions_and_deletes_safe_orphans` |
| **INV-4** | Active uploads cannot lose their concurrency permits prematurely. | `R2-NEW-06` | `DistributedUploadConcurrencyLimiter` binds each active reservation to a worker-level autocommit PostgreSQL session advisory lock (`upload_slot_owner:{reservation_id}`) plus periodic lease renewal. Expired rows are reclaimed only when `pg_try_advisory_xact_lock` confirms the owning worker is no longer alive. | `test_cleanup_and_acquisition_preserve_a_slot_while_its_upload_is_active` *(independent)*, `test_r4_separate_process_holds_slot_past_lease_and_crash_recovers_slot`, `test_r4_distributed_capacity_limit_under_concurrent_contention_and_cleanup` |
| **INV-5** | Cancelled requests cannot leak local or distributed permits. | `R2-NEW-06` | `upload_concurrency_slot()` wraps local `asyncio.Semaphore` in an unconditional outer `try/finally`, reconciles late threadpool `acquire()` completions under a `threading.Lock` + `done_callback`, and protects `release()` against cancellation and DB exceptions. | `test_cancellation_during_slot_release_frees_the_local_semaphore` *(independent)*, `test_cancellation_during_acquisition_settles_a_late_reservation` *(independent)*, `test_r4_lease_loss_aborts_protected_work_and_db_release_failure_frees_semaphore` |
| **INV-6** | Upload reading uses one absolute monotonic deadline across multipart parsing and spool reading. | `R2-NEW-03` | `parse_bounded_image_upload()` establishes `time.monotonic() + UPLOAD_READ_TIMEOUT_SECONDS` and attaches `_upload_read_deadline` onto the returned `UploadFile`; `validate_and_reencode_product_image()` consumes only the remaining time budget and returns HTTP `408` on expiry while preserving genuine external `CancelledError`. | `test_parse_and_spool_reads_share_one_deadline` *(independent)*, `test_r3_spool_read_timeout_returns_408_and_external_cancellation_propagates_and_releases_slots` |
| **INV-7** | Every allocated temporary resource is eventually released and closed. | `R2-NEW-04` | `_StrictCompletionMultiPartParser` records every `UploadFile` and `SpooledTemporaryFile` immediately on `on_headers_finished()` and closes all non-returned handles synchronously/asynchronously on truncation, malformed input, timeout, disconnect, or cancellation. | `test_truncated_file_closes_the_incomplete_spool` *(independent)*, `test_r4_spool_closed_on_timeout_disconnect_and_external_cancellation` |
| **INV-8** | Stale frontend responses cannot overwrite current search state. | `R2-NEW-05` | `AdminDashboardPage.tsx` tracks current normalized search (`searchQueryRef`) and per-tab `{id, query, page}` request generations; changing the search invalidates pending requests on **all** tabs (including inactive tabs), discards mismatched responses/errors, and refreshes tabs whenever loaded or pending queries differ from current search. | `Step2FixRound3Independent.test.tsx` *(independent)*, `Step2Round2IndependentAdminReview.test.tsx` *(independent)*, `Step2FixRound3.test.tsx`, `Step2FixRound4.test.tsx` |

---

## 3. Eight Independent Regressions — Red-to-Green Results

| # | Independent Test | Finding | Baseline (`b999d02a`) Red Failure | Post-Fix Green Result |
|---|---|---|---|---|
| 1 | `test_expiry_is_checked_after_the_product_lock_wait` | `R2-NEW-01` | `AssertionError`: Image committed after product lock wait crossed `token_exp`. | **PASSED** (`HTTP 401`, `0` rows saved) |
| 2 | `test_unsettled_commit_keeps_the_file_until_the_outcome_is_known` | `R2-NEW-02` | `AssertionError`: Unsettled commit lost its backing file after fresh-session probe saw absent row. | **PASSED** (file preserved; committed row retains file) |
| 3 | `test_parse_and_spool_reads_share_one_deadline` | `R2-NEW-03` | `Failed: DID NOT RAISE HTTPException` (timeout reset between parse and spool read). | **PASSED** (`HTTP 408` when combined duration exceeds `0.30s`) |
| 4 | `test_truncated_file_closes_the_incomplete_spool` | `R2-NEW-04` | `AssertionError`: Incomplete part's `SpooledTemporaryFile` left open (`closed == False`) after HTTP 400. | **PASSED** (`HTTP 400` and `spools[0].closed is True`) |
| 5 | `test_cleanup_and_acquisition_preserve_a_slot_while_its_upload_is_active` | `R2-NEW-06` | `AssertionError`: Second worker stole the only slot after `now` exceeded fixed `lease_seconds`. | **PASSED** (active slot preserved across cleanup and contention) |
| 6 | `test_cancellation_during_slot_release_frees_the_local_semaphore` | `R2-NEW-06` | `AssertionError`: Cancellation during distributed `release()` leaked local `asyncio.Semaphore`. | **PASSED** (`not semaphore.locked()`) |
| 7 | `test_cancellation_during_acquisition_settles_a_late_reservation` | `R2-NEW-06` | `AssertionError`: Late threadpool `acquire()` completion after task cancellation was never released. | **PASSED** (`late-review-slot` reconciled and released) |
| 8 | `Step2FixRound3Independent.test.tsx` | `R2-NEW-05` | `Expected Buyers (1), Received Buyers (0)` when delayed `"z"` buyers filter resolved after clearing search on Suppliers and switching back. | **PASSED** (`Buyers (1)` and `Buyer directory company` preserved) |

---

## 4. Transaction & Distributed Permit Lifecycle Architecture

### 4.1 Three-State Upload Transaction Outcome & Orphan Reconciliation (`R2-NEW-02`)
`_persist_supplier_product_image_sync()` models persistence outcomes using `TransactionOutcome`:
1. **`DEFINITELY_ROLLED_BACK`**: Any failure before `worker_session.commit()` is invoked, or an explicit PostgreSQL constraint rejection (`IntegrityError`) during `commit()`. Because PostgreSQL definitively rejected or never received `COMMIT`, the staged file in `UPLOAD_DIR` is immediately deleted.
2. **`DEFINITELY_COMMITTED`**: `worker_session.commit()` returned cleanly. Any subsequent refresh or response-serialization error leaves the stored file untouched.
3. **`UNKNOWN_OR_UNSETTLED`**: `worker_session.commit()` raised an ambiguous error (e.g., `OperationalError` / connection loss). The worker never probes another session to treat an absent row as proof of rollback; it logs `upload_commit_outcome_unknown` and preserves the file on disk.

**Bounded Orphan Reconciliation (`reconcile_orphaned_upload_files()`):**
- Serialized across workers via non-blocking `pg_try_advisory_xact_lock(hashtextextended('upload:orphan_reconcile', 0))`.
- Enforces minimum file age (`UPLOAD_ORPHAN_RECONCILE_MIN_AGE_SECONDS`, default `900s`).
- Queries `pg_stat_activity` for `MIN(xact_start)` of all other open transactions in the current database and skips any file with `mtime >= oldest_xact_start - clock_skew_margin` so active or unsettled transactions can never lose files.
- Deletes only files absent from `product_images`, bounded by `batch_size`, using idempotent `unlink(missing_ok=True)`, and fails closed (deletes nothing) if PostgreSQL or `pg_stat_activity` is unavailable.

### 4.2 Distributed Upload Capacity Permit State Machine (`R2-NEW-06`)
`DistributedUploadConcurrencyLimiter` + `upload_concurrency_slot()` implement a complete, deadlock-free permit lifecycle:
- **Acquisition & Liveness Ownership:** Each worker maintains at most one lazy `AUTOCOMMIT` PostgreSQL connection (never holding an open transaction or snapshot) while uploads are active. Before inserting a `rate_limit_events` row (`scope='upload_slot'`), the worker acquires a session-level advisory lock `pg_try_advisory_lock(hashtextextended('upload_slot_owner:' || reservation_id, 0))`.
- **Safe Abandoned-Slot Recovery:** Both `acquire()` and `cleanup_expired_rate_limit_events()` reclaim expired `upload_slot` rows **only** when non-blocking `pg_try_advisory_xact_lock(hashtextextended('upload_slot_owner:' || reservation_id, 0))` succeeds—proving the owning worker crashed or dropped its connection. Live workers never lose active reservations even if execution exceeds `lease_seconds`.
- **Lease Renewal & Stale-Owner Protection:** `upload_concurrency_slot()` runs a background renewal loop calling `renew(slot_id)` to verify liveness and extend `expires_at`. If renewal fails, a per-request `threading.Event` (`_current_upload_lease_lost`) is set; `assert_upload_lease_active()` and the persistence decision point abort stale owners with HTTP `503`.
- **Cancellation & Fault Tolerance:** Local semaphore release is guaranteed in an outer `try/finally` independent of DB release failures or cancellation. Cancellation during threadpool `acquire()` sets `cancelled_before_handoff` under a `threading.Lock` and registers a `done_callback` so late acquisitions are always released idempotently.

---

## 5. Remaining Limitations & Production Deployment Requirements

1. **Shared Storage & Crash Recovery (`R2-NEW-02`):** Multi-worker deployments must mount `UPLOAD_DIR` on shared POSIX/NFS storage (or migrate to object storage in a future stage) with synchronized host clocks (NTP/chrony) relative to PostgreSQL so `reconcile_orphaned_upload_files()` file `mtime` comparisons against `pg_stat_activity.xact_start` remain accurate. Long-running idle-in-transaction database sessions should be bounded via PostgreSQL `idle_in_transaction_session_timeout` so orphan reconciliation is not indefinitely deferred.
2. **PostgreSQL `pg_stat_activity` Visibility:** The application DB role must retain standard `pg_stat_activity` visibility for its own database connections (default for same-role connections in PostgreSQL) for active-transaction reconciliation guards; otherwise reconciliation fails closed and preserves files.
3. **Preserved Deferred Items (Out of Scope for Step 2):**
   - Frontend dependency major upgrades (`react-router-dom` v7 / `vitest` v5).
   - Browser JWT storage architecture (`localStorage` vs `HttpOnly` cookies).
   - Out-of-process image decoder sandboxing (Pillow `jpeg_factory` header inspection before `img.load()`).
   - Actual production TLS/HSTS and reverse-proxy `X-Forwarded-For` verification in the live deployment environment.
   - **GitHub Issue `#3`** (Stage 3B migration `0008` downgrade concurrency window).

---

## 6. Files Changed in Fix Round 4

- **Backend Application:**
  - `backend/app/core/config.py` — Added `UPLOAD_ORPHAN_RECONCILE_MIN_AGE_SECONDS` (`900`).
  - `backend/app/core/rate_limit.py` — Upgraded `DistributedUploadConcurrencyLimiter` with autocommit session-level advisory liveness locks, non-blocking crash-only reclamation, `renew()`, idempotent ownership-specific `release()`, and `close_liveness_connection()`; hardened `cleanup_expired_rate_limit_events()` against evicting live upload slots.
  - `backend/app/core/uploads.py` — Implemented unified monotonic read deadline propagation across `parse_bounded_image_upload()` and `validate_and_reencode_product_image()`, immediate temporary file/spool tracking and guaranteed closure in `_StrictCompletionMultiPartParser`, and cancellation-safe / lease-renewing `upload_concurrency_slot()`.
  - `backend/app/services/marketplace_service.py` — Enforced post-lock persistence authorization decision point (`R2-NEW-01`), explicit three-state `TransactionOutcome` model and safe `reconcile_orphaned_upload_files()` (`R2-NEW-02`), and `populate_existing=True` on `_get_owned_product_or_error()` eager reads.
  - `backend/app/core/security.py` — Handled `OverflowError`/`ValueError` from PyJWT on non-finite numeric claims as `InvalidTokenError`.
  - `backend/app/api/v1/supplier.py` — Aligned upload endpoint with unified deadline propagation.
  - `backend/app/main.py` — Wired bounded `reconcile_orphaned_upload_files()` into periodic cleanup loop and safe shutdown hook.
- **Frontend Application:**
  - `frontend/src/pages/AdminDashboardPage.tsx` — Added synchronized `searchQueryRef` and per-tab `{id, query, page}` request tracking, cross-tab pending request invalidation on search changes, stale-response/error rejection, and tab-switch refresh when loaded or pending query differs.
- **Configuration, Tests & Report:**
  - `.env.example` — Documented `UPLOAD_ORPHAN_RECONCILE_MIN_AGE_SECONDS=900`.
  - `backend/tests/test_step2_fix_round3_independent.py` *(preserved unchanged & committed permanently)* — 7 independent backend regressions.
  - `backend/tests/test_step2_fix_round4.py` *(new)* — 7 deterministic PostgreSQL lock, reconciliation, spool cleanup, subprocess crash-recovery, lease-loss, and contention tests.
  - `backend/tests/test_step2_fix_round3.py` — Added `worker_a.close_liveness_connection()` to simulate a real worker crash in abandoned-slot recovery test.
  - `frontend/src/__tests__/Step2FixRound3Independent.test.tsx` *(preserved unchanged & committed permanently)* — 1 independent frontend regression.
  - `frontend/src/__tests__/Step2FixRound4.test.tsx` *(new)* — 2 frontend cross-tab stale invalidation and retry tests.
  - `docs/hardening/STEP2_FIX_ROUND4_REPORT.md` *(new)*.

---

## 7. Verification Results

| Suite / Check | Scope | Result |
|---|---|---|
| **TDD Red Phase (Independent Regressions)** | `test_step2_fix_round3_independent.py` (`7`) + `Step2FixRound3Independent.test.tsx` (`1`) on `b999d02a` | `7 failed` backend, `1 failed` frontend (all 8 reproduced) |
| **Full Backend Pytest Suite** | `267` tests (isolated `TEST_DATABASE_URL`, disposable `UPLOAD_DIR`, including PostgreSQL concurrency, subprocess crash recovery, and fault injection) | **`267 passed`** (`0` failed) |
| **Full Frontend Vitest Suite** | `21` test files (`90` tests including Round 3 independent + Round 4) | **`90 passed (90)`** |
| **TypeScript & Vite Production Build** | `tsc -b && vite build` | **`0` errors** (`1614` modules built) |
| **Alembic Verification** | `upgrade head` -> `downgrade base` -> `upgrade head` -> `current` on `TEST_DATABASE_URL` | **`0011_step2_security_hardening (head)`** |
| **Playwright Chrome E2E Suite** | Isolated `TEST_DATABASE_URL`, disposable `UPLOAD_DIR`, Uvicorn `--no-proxy-headers`, Chrome | **`9 passed`** |
| **GitHub Actions CI** | Run `46044600961` on `f8ad8e112bf2afa10ebbd8673cbe417d6c45bffe`: `Frontend Vitest & Production Build` (44s), `Backend Migrations & Pytest` (2m34s), `End-to-End Playwright Browser Tests` (1m40s) | **`3/3` jobs passed** |

---

## 8. Git & CI Handoff

- **Branch:** `hardening-step2-auth-api-security` (NOT merged into `main`)
- **Starting HEAD:** `b999d02a521fabcf00a4569acf08831026fb2425`
- **Verified Implementation Commit:** `f8ad8e112bf2afa10ebbd8673cbe417d6c45bffe`
- **GitHub Actions CI Run:** `46044600961` — **SUCCESS** (`Frontend Vitest & Production Build` ✓, `Backend Migrations & Pytest` ✓, `End-to-End Playwright Browser Tests` ✓)
