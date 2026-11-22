# Stage 3B Completion & Independent Review Handoff Report — Supplier Quotations (Fix Round 1)

**Repository:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`  
**Branch:** `stage3b-quotations` (branched cleanly from verified `main` @ `539ff081e4bfdd8d25af0e037cf92ccd5208a94c`)  
**Scope:** Stage 3B (Supplier Quotations & Buyer Comparison/Decision) ONLY. Order placement, inventory reservation, payment processing, and AI features remain excluded.

---

## 1. Implemented Features (Baseline + Fix Round 1)

### Database & Reversible Migrations
- **ORM Models:**
  - `backend/app/models/rfq.py`: added `RFQInvitedSupplier` (`rfq_invited_suppliers` table with `ON DELETE CASCADE` on `rfq_id`, `ON DELETE RESTRICT` on `supplier_id`, and single unique index `ix_rfq_invited_suppliers_rfq_supplier`).
  - `backend/app/models/quotation.py`: replaced single-offer `ix_quotations_one_active_per_rfq` with two PostgreSQL partial unique indexes:
    - `ix_quotations_one_pending_per_rfq_supplier` on `(rfq_id, supplier_id) WHERE status = 'PENDING'` (allows multiple competing suppliers on the same RFQ while enforcing at most one active pending offer per supplier).
    - `ix_quotations_one_accepted_per_rfq` on `(rfq_id) WHERE status = 'ACCEPTED'` (guarantees at most one winning accepted offer per RFQ at the database level).
- **Migrations:**
  - `backend/alembic/versions/0007_stage3b_quotations.py` (`down_revision = "0006_stage3a_rfq_uniq_idx"`): creates `quotations`.
  - `backend/alembic/versions/0008_stage3b_multi_supplier.py` (`down_revision = "0007_stage3b_quotations"`): creates `rfq_invited_suppliers`, backfills existing RFQs via `gen_random_uuid()`, and swaps partial unique indexes on `quotations` with full `downgrade()` support.

### All 9 Confirmed Codex Findings Resolved (Fix Round 1)
1. **P1 — Multiple Supplier Quotations Per RFQ:**
   - Explicit supplier eligibility via `rfq_invited_suppliers` (`invited_supplier_ids` on `POST /api/v1/buyer/rfqs` and `POST /api/v1/buyer/rfqs/{rfq_id}/invite-suppliers`).
   - Multiple eligible suppliers can submit competing `PENDING` offers on `OPEN` or `QUOTED` RFQs; uninvited suppliers receive `403`.
   - Strict supplier privacy: suppliers only see themselves in `eligible_supplier_ids` and receive `403` when attempting to read competing suppliers' quotations.
   - Accepting one competing offer acquires row locks in deterministic order (`RFQ` then `Quotation`s), marks the winner `ACCEPTED`, atomically marks remaining competing `PENDING` offers `REJECTED`, and prevents concurrent competing acceptances (`[200, 409]`).
   - Rejecting one competing offer keeps the RFQ `QUOTED` while other non-expired `PENDING` offers exist, reopening to `OPEN` only when zero non-expired `PENDING` offers remain.
   - Buyer-facing RFQ-scoped comparison view (`/buyer/quotations?rfq_id=...`) with `Compare by RFQ` dropdown and `Lowest` total / `Fastest` lead-time comparison badges.
2. **P2 — RFQ Cancellation UI:**
   - `BuyerRfqsPage.tsx` exposes **Cancel RFQ** for both `OPEN` and `QUOTED` RFQs, informs buyers that cancelling a quoted RFQ withdraws pending supplier quotations, refreshes state in place, and atomically sets all competing `PENDING` quotations to `WITHDRAWN`.
3. **P2 — Expired Quotation Filtering:**
   - `_apply_effective_status_filter` in `backend/app/services/quotation_service.py` applies effective expiry consistently across buyer, supplier, and admin list endpoints (`?status=EXPIRED` includes lapsed `PENDING` offers with `valid_until < date.today()`; `?status=PENDING` excludes them; `total` and pagination remain exact; expired offers still fail acceptance with `409`).
4. **P2 — Quotation Draft State Corruption:**
   - Replaced shared scalar draft state with per-item maps (`draftActions`/`submittingIds` in `BuyerQuotationsPage.tsx`, `quoteDrafts`/`declineDrafts`/`submittingIds` in `SupplierRfqsPage.tsx`, `cancelDrafts`/`submittingIds` in `BuyerRfqsPage.tsx`) plus in-place silent post-action reloads so finishing one card's request never wipes another card's unsent draft.
5. **P2 — Stale Frontend Results After API Errors & 409 Conflict Refresh:**
   - `BuyerQuotationsPage.tsx`, `SupplierQuotationsPage.tsx`, `BuyerRfqsPage.tsx`, and `SupplierRfqsPage.tsx` clear stale cards when a filter/page request fails.
   - On `409 Conflict` during buyer accept/reject (or RFQ cancel/submit/decline), stale confirmation UI is cleared and the active view reloads while preserving the visible error alert.
6. **P2 — Monetary Precision Validation:**
   - Added `ExactDecimalAPIRoute` (`backend/app/core/exact_json.py`) parsing JSON floats directly as `Decimal` (`json.loads(..., parse_float=Decimal)`) on buyer and supplier routers, paired with strict Pydantic validation so values like `999999999.9900000001` are never rounded by IEEE-754 float parsing and return HTTP `422`.
7. **P3 — Unstable Pagination:**
   - Added deterministic secondary sort key `id DESC` after `created_at DESC` across RFQ and quotation pagination queries so tied timestamps never repeat or skip records across pages.
8. **P3 — Quotation Reference Collision:**
   - `submit_supplier_quotation` inspects PostgreSQL constraint names inside nested savepoints (`begin_nested()`), retrying `ix_quotations_quotation_number` collisions up to `MAX_QUOTATION_NUMBER_RETRIES = 5`, returning `503` on retry exhaustion, and preserving `409` for active-offer conflicts.
9. **P3 — Supplier Form Validation:**
   - `SupplierRfqsPage.tsx` validates max unit price (`<= Rs. 999,999,999.99`), max total (`<= Rs. 999,999,999,999.99`) using exact `BigInt` paisa arithmetic, and strict `YYYY-MM-DD` calendar date bounds (`today .. +365 days`) client-side before sending any API call.

---

## 2. TDD & Verification Evidence

### TDD Red Phase (Before Fix Round 1 Implementation)
- Independent Codex backend tests (`backend/tests/test_stage3b_independent_review.py`): **7 failed, 0 passed** (reproducing all 5 backend findings).
- Independent Codex frontend tests (`frontend/src/__tests__/Stage3BIndependentReview.test.tsx`): **9 failed, 0 passed** (reproducing all 4 frontend findings).

### Final Local Verification (Isolated `b2b_ai_marketplace_test` DB Only)
| Check | Result |
|---|---|
| **Alembic Migration Round-Trip** (`upgrade head → downgrade base → upgrade head → current`) | **PASS** — `0008_stage3b_multi_supplier (head)` (zero ORM/DB drift on `rfqs`, `rfq_invited_suppliers`, and `quotations`) |
| **Backend Pytest Suite** (`pytest -v`) | **133 passed, 0 failed** (91 Stage 1/2 + 21 Stage 3A + 14 committed Stage 3B + 7 independent Codex Stage 3B tests) |
| **Frontend Vitest Suite** (`npm test -- --run`) | **48 passed, 0 failed** (11 Stage 1/2 + 18 Stage 3A + 10 committed Stage 3B + 9 independent Codex Stage 3B tests) |
| **Frontend Production Build** (`tsc -b && vite build`) | **PASS** (0 TypeScript or Vite build errors) |
| **Playwright Real-Browser E2E** (Chrome: `stage1`, `stage2`, `stage3a_rfq`, `stage3b_quotations`) | **5 passed, 0 failed** (27.5s) + live Uvicorn zero-query structured log assertions passed |

---

## 3. Remaining Limitations & Deferred Scope
- **Stage 3C (Bulk Orders & Stock Reservation):** Accepting a quotation freezes the commercial agreement snapshot only; order creation and atomic inventory reservation (`available_quantity → reserved_quantity`) remain deferred to Stage 3C.
- **Stage 3D (Order Tracking):** Supplier dispatch/tracking updates and buyer order timelines remain deferred to Stage 3D.
- **Background Expiry Sweep:** Effective expiry is enforced deterministically on list filters (`?status=EXPIRED` / `?status=PENDING`), serialization (`is_expired`), and acceptance (`409 Conflict`); a background sweep job updating stored statuses is not required for Stage 3B correctness.
