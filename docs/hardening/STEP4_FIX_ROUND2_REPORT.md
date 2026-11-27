# Hardening Step 4 — Fix Round 2 Report (Order Read Request Cancellation via AbortController)

## Baseline and review status

| Item | Value |
| --- | --- |
| Repository | `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace` |
| Branch | `hardening-step4-rfq-orders` |
| Starting local and remote HEAD | `4e54d84475c03264cbd3e8e0ddccee78f06ffdec` |
| Red-phase regression commit | `afe34f940c575fb4991950c746b1e1a1f29f3889` |
| Green implementation commit | `82ef89387059ca7c0edf7c6456aef4860664f89b` |
| Verified implementation local & remote HEAD | `82ef89387059ca7c0edf7c6456aef4860664f89b` |
| Review status | Ready for review by a separate non-author reviewer. No independent approval is claimed by the author. |

No verified backend business logic, business policies, or database migrations were modified in this round.

## Root cause and implementation (S4-FR1-01)

### Root cause
In Fix Round 1, `BuyerOrdersPage.tsx` and `SupplierOrdersPage.tsx` enforced a `30_000ms` timeout using `Promise.race([requestPromise, timeoutPromise])` without attaching an `AbortController` / `AbortSignal` to the underlying `fetch()` request. When the backend stalled, the UI settled after 30 seconds and scheduled the next poll 15 seconds later, leaving each timed-out `fetch()` open indefinitely. Repeated timeouts leaked one pending network request every 45 seconds (and on superseding filter/retry actions or component unmount), risking exhaustion of the browser's per-origin HTTP/1.1 connection pool. In addition, `apiRequestWithHeaders` in `frontend/src/lib/api.ts` converted `fetch()` rejections into generic network errors and caught `response.json()` errors as `null` without distinguishing `AbortError` or cancelling stalled response-body reads.

### Implementation
- **`frontend/src/lib/api.ts`**:
  - Added `isAbortError(err)` and `withRequestSignal(signal, fn)` so order read calls receive an `AbortSignal` while preserving 100% backward compatibility with existing single-argument call signatures (`getBuyerOrders`, `getBuyerOrder`, `getSupplierOrders`, `getSupplierOrder`) and also supporting an explicit optional `requestOptions?: { signal?: AbortSignal }` parameter.
  - Updated `apiRequestWithHeaders` to forward `signal` to `fetch()`, immediately reject if `signal.aborted`, rethrow `AbortError` instead of misclassifying intentional cancellation as a server connectivity error, and wrap JSON response-body reading (`response.json()`) with an abort listener that calls `response.body?.cancel?.()` and rejects with `AbortError` if aborted mid-stream.
  - Write endpoints (`cancelBuyerOrder`, `processSupplierOrder`, `shipSupplierOrder`, `deliverSupplierOrder`, `cancelSupplierOrder`) remain untouched and are never automatically cancelled or replayed.
- **`frontend/src/pages/BuyerOrdersPage.tsx` & `frontend/src/pages/SupplierOrdersPage.tsx`**:
  - Added `activeControllerRef` and `abortActiveRequest()`.
  - Each `loadOrders` invocation aborts any previous active read controller before starting, creates a fresh `AbortController` for the new generation, and binds `controller.signal` via `withRequestSignal(controller.signal, ...)` across both list (`getBuyerOrders` / `getSupplierOrders`) and single-order (`getBuyerOrder` / `getSupplierOrder`) reads.
  - On `30_000ms` timeout, marks `timedOut = true` and calls `controller.abort()` so the underlying `fetch()` and response-body stream are actually cancelled before rejecting with HTTP 408 timeout feedback.
  - On component unmount (including React StrictMode simulated unmount), calls `abortActiveRequest()` alongside `clearPollTimer()` and `clearRequestTimeout()`.
  - In `catch`, ignores intentional non-timeout `AbortError`s while preserving genuine timeout errors (retryable) and server/network errors; in `finally`, guards cleanup by both controller identity (`activeControllerRef.current === controller`) and request generation (`seq === requestSeqRef.current`) so older request cleanup never interferes with newer requests.

## Cancellation lifecycle invariants

1. **True network cancellation on timeout:** Exceeding `30_000ms` aborts the active `AbortController`, cancelling both the `fetch()` request and any in-progress JSON response-body read (`response.body?.cancel?.()`).
2. **No pending request accumulation:** Repeated timeouts abort each stalled `fetch()` before scheduling the next `15_000ms` recovery poll, keeping concurrent pending order-read fetches bounded to at most 1 (0 after unmount).
3. **Superseded read cancellation:** Filter changes, search submits, pagination, manual Refresh/Retry, and post-mutation reloads abort any earlier in-flight read immediately without displaying misleading abort errors.
4. **Unmount & StrictMode safety:** Unmounting (including StrictMode's dev remount cycle) aborts active list and single-order fetches, clears timers, and prevents duplicate polling.
5. **Generation & controller isolation:** Older request cleanup checks `activeControllerRef.current === controller` and `seq === requestSeqRef.current` so late settlements never clear or overwrite newer requests.
6. **Preserved error separation & write safety:** Successful polling still clears `readError`, `mutationError` remains separate, failed refreshes still clear obsolete rows/actions, and write mutations are never auto-cancelled or replayed.

## Red and Green commit evidence

`frontend/src/__tests__/Step4FixRound1IndependentReview.test.tsx` was preserved unchanged and committed separately in the Red phase.

| Regression case (`Step4FixRound1IndependentReview.test.tsx`) | Red (`afe34f9`) | Green (`82ef893`) |
| --- | --- | --- |
| `aborts timed-out 'buyer' order network requests so repeated timeouts cannot accumulate pending fetches` | Failed (`expected 0 to be >= 3`) | Passed |
| `aborts timed-out 'supplier' order network requests so repeated timeouts cannot accumulate pending fetches` | Failed (`expected 0 to be >= 3`) | Passed |

Additional abort-aware regression tests were added in `frontend/src/__tests__/Step4FixRound2Cancellation.test.tsx` (10 tests) covering stalled response-body cancellation and recovery, filter-change superseding cancellation without misleading errors, single-order unmount cancellation, React StrictMode double-mount abort and single-flight polling, post-mutation refresh aborting active polls without cancelling write POSTs, and direct optional `{ signal }` API compatibility.

## Actual verification results

All local database and browser runs used the isolated test PostgreSQL database (`b2b_ai_marketplace_test`, never `b2b_ai_marketplace_dev`) and a disposable temporary upload directory cleaned up after execution.

| Check | Minimum expected | Actual result |
| --- | --- | --- |
| Full backend Pytest | 294 | **294 passed** (1 warning, 173.03s) |
| Full frontend Vitest | 128 | **138 passed** across 32 files (43.00s) |
| Full Playwright Chrome E2E (`PLAYWRIGHT_CHANNEL=chrome`) | 9 | **9 passed** (45.1s) |
| TypeScript check (`npx tsc --noEmit`) | 0 errors | **Passed** (exit code 0) |
| Vite production build (`npm run build`) | Pass | **Passed** (1614 modules transformed, 5.63s) |
| Alembic round-trip (`upgrade head -> downgrade base -> upgrade head -> current`) | Head at `0013` | **Passed** (`0013_step3_category_collation (head)`) |
| GitHub Actions CI (`82ef893` Green commit) | All jobs pass | **Passed** — [Run 46077935470](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/46077935470) |

### GitHub Actions CI job breakdown (`82ef893`, Run 46077935470)

- **Backend Migrations & Pytest** (ID `140769957535`): Passed in `2m50s`
- **Frontend Vitest & Production Build** (ID `140769957842`): Passed in `1m15s`
- **End-to-End Playwright Browser Tests** (ID `140770846013`): Passed in `1m41s`

## Changed files

- `frontend/src/lib/api.ts`
- `frontend/src/pages/BuyerOrdersPage.tsx`
- `frontend/src/pages/SupplierOrdersPage.tsx`
- `frontend/src/__tests__/Step4FixRound1IndependentReview.test.tsx` (Red-phase commit `afe34f9`, unchanged in Green phase)
- `frontend/src/__tests__/Step4FixRound2Cancellation.test.tsx`
- `docs/hardening/STEP4_FIX_ROUND2_REPORT.md`

## Preserved policies and remaining limitations

- All previous Step 1–4 fixes, business policies (including delivered catalog-backed orders retaining reserved stock), and migration `0013_step3_category_collation` are preserved unchanged.
- [Issue #3](https://github.com/huzaifa123678/b2b-ai-marketplace/issues/3) remains open.
- The seven pre-existing Alembic metadata differences (`uq_buyer_profiles_user_id`, `uq_categories_slug`, `uq_inventory_records_product_id`, `uq_revoked_tokens_jti`, `uq_roles_name`, `uq_supplier_profiles_user_id`, `uq_users_email`) remain deferred to Step 5.
- Abort cancellation is scoped to order read endpoints (`getBuyerOrders`, `getBuyerOrder`, `getSupplierOrders`, `getSupplierOrder`) as requested; non-order pages were intentionally left untouched in this minimal fix round.
- True independent non-author review is still required before approving Step 4 or merging into `main`; Step 5 was not started.

## Publication and HEAD tracking

- Verified Green implementation local and remote HEAD before report publication: `82ef89387059ca7c0edf7c6456aef4860664f89b`
- Report publication commit SHA on `hardening-step4-rfq-orders` is resolved by `git log -1 --format=%H -- docs/hardening/STEP4_FIX_ROUND2_REPORT.md`.
- Branch CI history: [Branch CI](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/workflows/ci.yml?query=branch%3Ahardening-step4-rfq-orders)

Stopped for review by a separate non-author reviewer.
