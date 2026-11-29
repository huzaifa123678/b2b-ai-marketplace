# Hardening Step 4 — Fix Round 1 Report (Order Polling Overlap & Error Recovery)

## Baseline and review status

| Item | Value |
| --- | --- |
| Repository | `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace` |
| Branch | `hardening-step4-rfq-orders` |
| Starting local and remote HEAD | `bf5666fc63d390ba13433ee676b7a46b61544c12` |
| Red-phase regression commit | `f0317d4778d5954766c0ebcea4a6a8d87cd1e552` |
| Green implementation commit | `b73f3a4d9d3444a995ba4cc02550cb50187879a2` |
| Verified implementation local & remote HEAD | `b73f3a4d9d3444a995ba4cc02550cb50187879a2` |
| Review status | Ready for independent non-author review. No independent approval is claimed by the author. |

No verified backend code, business policies, or database migrations were modified in this round.

## Root causes and resolutions

### P2 — Polling Request Overlap (Stalled Loading on Slow Responses)

**Affected files:** `frontend/src/pages/BuyerOrdersPage.tsx`, `frontend/src/pages/SupplierOrdersPage.tsx`

**Root cause:**
Both pages used a fixed `window.setInterval(..., 15_000)` to invoke `loadOrders` unconditionally. Each call incremented `requestSeqRef.current`, invalidating any earlier in-flight request. When an order read took longer than `15_000ms` (for example, `16_000ms`), the next interval tick bumped `requestSeqRef.current` before the first response settled. The slow response was discarded by `seq !== requestSeqRef.current`, and `setLoading(false)` never ran. Repeated ticks created an unbounded livelock where slow reads never rendered and the loading spinner never settled.

**Resolution:**
- Replaced `window.setInterval` with single-flight recursive `window.setTimeout` scheduling (`scheduleNextPoll`), scheduled `15_000ms` *after* the current-generation request settles in `finally`.
- Tracked the active in-flight generation in `inFlightSeqRef` and guarded background polls (`isPoll: true`) so a poll never overlaps or invalidates an active read request.
- Preserved explicit request-generation superseding (`++requestSeqRef.current`) for filter changes, search submits, pagination, manual Refresh/Retry, and post-mutation reloads, cancelling any pending poll timer (`clearPollTimer`) and active timeout (`clearRequestTimeout`) when a new foreground request starts.
- Added a bounded `30_000ms` request timeout (`REQUEST_TIMEOUT_MS`) racing the active read promise, with detached `.catch(() => undefined)` on superseded/timed-out promises to prevent unhandled rejections. When a stalled request times out, loading settles, a retryable read error is surfaced, and subsequent polling or manual Retry recovers automatically.
- Paused background polling while drafts or mutations are active (`hasActiveDraftRef` / `hasActiveMutationRef`) and cleaned up both `pollTimerRef` and `requestTimeoutRef` on component unmount.

### P3 — Automatic Error Recovery Blocked by Shared Error State

**Affected files:** `frontend/src/pages/BuyerOrdersPage.tsx`, `frontend/src/pages/SupplierOrdersPage.tsx`

**Root cause:**
Both pages stored read errors and mutation errors in a single `error` state variable. To avoid wiping out mutation conflict errors (such as HTTP 409) during background refreshes, polling passed `{ silent: true, preserveError: true }`. Because `preserveError: true` prevented clearing `error` on read success, a transient HTTP 503 read failure stayed permanently displayed even after subsequent background polling succeeded. Furthermore, the empty-state guard (`error && orders.length === 0 ? null : ...`) suppressed the recovered empty view permanently.

**Resolution:**
- Split error state into `readError` (owned exclusively by `loadOrders`) and `mutationError` (owned exclusively by order action handlers: cancel, start processing, ship, deliver).
- Any successful current-generation read (`mountedRef.current && seq === requestSeqRef.current`) unconditionally clears `readError` (`setReadError(null)`), allowing both empty and populated results to render immediately upon recovery.
- Outdated responses (`seq !== requestSeqRef.current`) return early and cannot overwrite newer data or clear a newer `readError`.
- Mutation-specific errors (`mutationError`) are preserved across background polls and post-409 refreshes, while `readError` keeps its dedicated manual `Retry` action.
- Preserved the Step 4 protection against obsolete order action buttons: any current-generation read failure still clears `orders`, `total`, and `totalPages`, and HTTP 409 conflicts mark affected rows stale (`staleConflictIds`) and close obsolete drafts.

## Polling lifecycle invariants

1. **Single-flight background polling:** At most one read request is active at any time unless explicitly superseded by a user action (filter/search/page change, Retry/Refresh, or post-mutation reload).
2. **Post-settlement cadence:** The next `15_000ms` poll timer is only scheduled after the current-generation request settles, preventing overlapping duplicate API calls.
3. **Generation monotonicity:** Every read increments `requestSeqRef`; only responses matching `seq === requestSeqRef.current && mountedRef.current` may mutate `orders`, `readError`, `loading`, or `refreshing`.
4. **Bounded stall recovery:** Any read exceeding `30_000ms` settles via timeout with an HTTP 408 `ApiError`, stops loading, exposes manual `Retry`, and schedules the next recovery poll.
5. **Separated error domains:** `readError` is cleared automatically by any current-generation read success; `mutationError` is never cleared by background polling.
6. **Unmount cleanup:** Component unmount invalidates `requestSeqRef`, clears `inFlightSeqRef`, and cancels both `pollTimerRef` and `requestTimeoutRef`.

## Red and Green TDD evidence

The existing regression file `frontend/src/__tests__/Step4OrderPollingReview.test.tsx` was preserved verbatim and committed separately in the Red phase before any production edits.

| Regression case (`Step4OrderPollingReview.test.tsx`) | Red (`f0317d4`) | Green (`b73f3a4`) |
| --- | --- | --- |
| `shows the recovered 'buyer' order view after polling succeeds` | Failed (`Orders temporarily unavailable` remained in DOM) | Passed |
| `shows the recovered 'supplier' order view after polling succeeds` | Failed (`Orders temporarily unavailable` remained in DOM) | Passed |
| `lets a slow 'buyer' order read complete while polling` | Failed (`No orders found` never rendered) | Passed |
| `lets a slow 'supplier' order read complete while polling` | Failed (`No orders received yet` never rendered) | Passed |

Additional targeted regressions were added in `frontend/src/__tests__/Step4FixRound1Polling.test.tsx` (14 tests) covering slow responses (>15s), populated HTTP 503 recovery, manual Retry timer reset, filter changes during active requests, outdated response/error guards, mutations during active polling, separate 409 mutation error preservation, unmount timer cleanup, and 30s timeout with automatic recovery.

## Actual verification results

All local database and browser runs used the isolated test PostgreSQL database (`b2b_ai_marketplace_test`, never `b2b_ai_marketplace_dev`) and a disposable temporary upload directory removed after execution.

| Check | Minimum expected | Actual result |
| --- | --- | --- |
| Full backend Pytest | 294 | **294 passed** (1 warning, 171.61s) |
| Full frontend Vitest | 112 | **126 passed** across 30 files (36.40s) |
| Full Playwright Chrome E2E (`PLAYWRIGHT_CHANNEL=chrome`) | 9 | **9 passed** (46.5s) |
| TypeScript check (`npx tsc --noEmit`) | 0 errors | **Passed** (exit code 0) |
| Vite production build (`npm run build`) | Pass | **Passed** (1614 modules transformed, 7.47s) |
| Alembic round-trip (`upgrade head -> downgrade base -> upgrade head -> current`) | Head at `0013` | **Passed** (`0013_step3_category_collation (head)`) |
| GitHub Actions CI (`b73f3a4`) | All jobs pass | **Passed** — [Run 46076093057](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/46076093057) |

### GitHub Actions CI job breakdown (`b73f3a4`, Run 46076093057)

- **Backend Migrations & Pytest** (ID `140764040439`): Passed in `2m58s`
- **Frontend Vitest & Production Build** (ID `140764040718`): Passed in `1m22s`
- **End-to-End Playwright Browser Tests** (ID `140765041495`): Passed in `1m49s`

## Changed files

- `frontend/src/pages/BuyerOrdersPage.tsx`
- `frontend/src/pages/SupplierOrdersPage.tsx`
- `frontend/src/__tests__/Step4OrderPollingReview.test.tsx` (Red-phase commit `f0317d4`, unchanged in Green phase)
- `frontend/src/__tests__/Step4FixRound1Polling.test.tsx`
- `docs/hardening/STEP4_FIX_ROUND1_REPORT.md`

## Preserved policies and remaining limitations

- All previous Step 1–4 fixes, business policies (including delivered catalog-backed orders retaining reserved stock), and migration `0013_step3_category_collation` are preserved unchanged.
- [Issue #3](https://github.com/huzaifa123678/b2b-ai-marketplace/issues/3) remains open.
- The seven pre-existing Alembic metadata differences (`uq_buyer_profiles_user_id`, `uq_categories_slug`, `uq_inventory_records_product_id`, `uq_revoked_tokens_jti`, `uq_roles_name`, `uq_supplier_profiles_user_id`, `uq_users_email`) remain deferred to Step 5.
- Bounded timeout recovery uses a client-side `Promise.race` timeout (`30_000ms`) so existing `api.getBuyerOrders` / `api.getSupplierOrders` call signatures remain unchanged; underlying browser `fetch` cancellation via `AbortSignal` is not wired into `api.ts` in this minimal fix round.
- Step 2 independent approval remains pending; no AI or payment features were added; Step 5 was not started; branch has not been merged into `main`.

## Publication and HEAD tracking

- Verified Green implementation local and remote HEAD before report publication: `b73f3a4d9d3444a995ba4cc02550cb50187879a2`
- Report publication commit SHA on `hardening-step4-rfq-orders` is resolved by `git log -1 --format=%H -- docs/hardening/STEP4_FIX_ROUND1_REPORT.md`.
- Branch CI history: [Branch CI](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/workflows/ci.yml?query=branch%3Ahardening-step4-rfq-orders)

Stopped for focused review by a non-author.
