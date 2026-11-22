# Stage 3B Completion & Independent Review Handoff Report — Supplier Quotations (Fix Round 2)

**Repository:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`  
**Branch:** `stage3b-quotations` (branched cleanly from verified `main` @ `539ff081e4bfdd8d25af0e037cf92ccd5208a94c`)  
**Scope:** Stage 3B (Supplier Quotations & Buyer Comparison/Decision) ONLY. Order placement, inventory reservation, payment processing, and AI features remain excluded.

---

## 1. Implemented Features (Baseline + Fix Rounds 1 & 2)

### Database & Reversible Migrations
- **ORM Models:**
  - `backend/app/models/rfq.py`: `RFQInvitedSupplier` (`rfq_invited_suppliers` table with `ON DELETE CASCADE` on `rfq_id`, `ON DELETE RESTRICT` on `supplier_id`, and single unique index `ix_rfq_invited_suppliers_rfq_supplier`).
  - `backend/app/models/quotation.py`: PostgreSQL partial unique indexes `ix_quotations_one_pending_per_rfq_supplier` on `(rfq_id, supplier_id) WHERE status = 'PENDING'` and `ix_quotations_one_accepted_per_rfq` on `(rfq_id) WHERE status = 'ACCEPTED'`.
- **Migrations:**
  - `backend/alembic/versions/0007_stage3b_quotations.py` (`down_revision = "0006_stage3a_rfq_uniq_idx"`): creates `quotations`.
  - `backend/alembic/versions/0008_stage3b_multi_supplier.py` (`down_revision = "0007_stage3b_quotations"`): creates `rfq_invited_suppliers`, backfills existing RFQs via `gen_random_uuid()`, swaps partial unique indexes, and enforces a documented, lossless, deterministic rollback policy:
    - Never deletes quotation rows or modifies `ACCEPTED` agreements.
    - Aborts safely with an explicit `RuntimeError` if duplicate `ACCEPTED` rows were ever introduced manually.
    - Deterministically retains one canonical `PENDING` offer per RFQ (primary supplier first, then earliest `created_at ASC, id ASC`) and archives extra competing `PENDING` rows as `WITHDRAWN` with an audit `decision_reason` before restoring `ix_quotations_one_active_per_rfq`.

### All 8 Confirmed Fix Round 2 Findings Resolved
1. **P2 — Populated Migration Rollback (`0008_stage3b_multi_supplier.py`):**
   - Implemented lossless, deterministic downgrade reconciliation preserving 100% of quotation history and frozen accepted agreements on populated databases.
2. **P2 — Expired Offers and RFQ Cancellation (`quotation_service.py`, `rfq_service.py`):**
   - Added `reconcile_expired_quotations_for_rfq` executed under the `RFQ` `FOR UPDATE` row lock during quotation submission, buyer accept, and buyer reject so lapsed `PENDING` offers transition cleanly to `EXPIRED`, allowing suppliers to submit valid replacement quotations while preserving original history.
   - `cancel_buyer_rfq` unconditionally terminates ALL `PENDING` quotations for the RFQ (including lapsed ones, whether the RFQ is `OPEN` or `QUOTED`) to `WITHDRAWN`.
   - `accept_buyer_quotation` and `reject_buyer_quotation` explicitly block decisions with `409 Conflict` once the parent RFQ is in any terminal state (`CANCELLED`, `ACCEPTED`, `DECLINED`, `EXPIRED`).
3. **P2 — Missing Browser Supplier Invitations (`ProductDetailPage.tsx`, `BuyerRfqsPage.tsx`, `marketplace_service.py`):**
   - Filtered `list_public_suppliers` to active users (`User.is_active == True`).
   - Added an optional active-supplier picker on `ProductDetailPage.tsx` when creating an RFQ (`invited_supplier_ids`).
   - Added an **Invite Suppliers** button and per-RFQ inline invitation panel on `BuyerRfqsPage.tsx` for `OPEN` and `QUOTED` RFQs wired to `POST /api/v1/buyer/rfqs/{rfq_id}/invite-suppliers` with non-empty selection validation and clear feedback.
4. **P2 — Incorrect Quotation Comparison (`BuyerQuotationsPage.tsx`):**
   - Grouped `Lowest` and `Fastest` rankings strictly per `rfq_id` among eligible active `PENDING` non-expired offers, never comparing unrelated RFQs or products, and suppressing partial-page rankings whenever `totalPages > 1`.
5. **P2 — Stale Decision Controls After 409 (`BuyerQuotationsPage.tsx`, `BuyerRfqsPage.tsx`, `SupplierRfqsPage.tsx`):**
   - Added `staleConflictIds` locks that immediately disable affected action controls on `409 Conflict` while refreshing server state, re-enabling only after verified fresh server data arrives while preserving visible error alerts.
6. **P3 — URL and Filter Synchronization (`BuyerQuotationsPage.tsx`):**
   - Derived `rfqFilter` directly from `useSearchParams()` (`searchParams.get("rfq_id") || ""`) so navbar navigation, links, and browser history stay continuously synchronized with the `Compare by RFQ` dropdown and API requests.
7. **P3 — Supplier Action Permissions (`rfq.py`, `rfq_service.py`, `SupplierRfqsPage.tsx`):**
   - Computed server-side `can_decline` and `has_active_quotation` on supplier RFQ responses and combined with `eligible_supplier_ids` + `getSupplierQuotations` in `SupplierRfqsPage.tsx` so **Decline RFQ** is never shown to invited/unauthorized suppliers and **Submit Quotation** is replaced by an **Active Quotation Submitted** link whenever the supplier already has a non-expired `PENDING` offer.
8. **P3 — Valid Sub-Rupee Pricing (`SupplierRfqsPage.tsx`, `ProductDetailPage.tsx`):**
   - Normalized leading-dot decimal inputs (e.g., `.50` → `0.50`) before exact `BigInt` paisa preview, validation, and API submission while preserving all upper/lower price and total bounds.

---

## 2. TDD & Verification Evidence

### TDD Red Phase (Before Fix Round 2 Implementation)
- `pytest tests/test_stage3b_fix_round1_independent.py`: **3 failed, 4 passed** (exact reproduction of populated `0008` rollback, lapsed offer replacement, and late decision after cancellation).
- `vitest run src/__tests__/Stage3BFixRound1Independent.test.tsx`: **7 failed, 0 passed** (exact reproduction of all 7 frontend findings).

### Final Local Verification (Isolated `b2b_ai_marketplace_test` DB Only)
| Check | Result |
|---|---|
| **Alembic Migration Round-Trip** (`upgrade head → downgrade base → upgrade head → current`) | **PASS** — `0008_stage3b_multi_supplier (head)` (empty + populated upgrade/downgrade verified, zero ORM/DB drift on `rfqs`, `rfq_invited_suppliers`, and `quotations`) |
| **Backend Pytest Suite** (`pytest -v`) | **141 passed, 0 failed** (91 Stage 1/2 + 21 Stage 3A + 15 Stage 3B + 7 Round 1 independent + 7 Round 2 independent) |
| **Frontend Vitest Suite** (`npm test -- --run`) | **58 passed, 0 failed** across 9 files (11 Stage 1/2 + 18 Stage 3A + 13 Stage 3B + 9 Round 1 independent + 7 Round 2 independent) |
| **Frontend Production Build** (`tsc -b && vite build`) | **PASS** (0 TypeScript or Vite build errors) |
| **Playwright Real-Browser E2E** (Chrome: `stage1`, `stage2`, `stage3a_rfq`, `stage3b_quotations`) | **5 passed, 0 failed** + live Uvicorn zero-query structured log assertions passed |

---

## 3. Remaining Limitations & Deferred Scope
- **Stage 3C (Bulk Orders & Stock Reservation):** Accepting a quotation freezes the commercial agreement snapshot only; order creation and atomic inventory reservation (`available_quantity → reserved_quantity`) remain deferred to Stage 3C.
- **Stage 3D (Order Tracking):** Supplier dispatch/tracking updates and buyer order timelines remain deferred to Stage 3D.
- **Background Expiry Sweep:** Lapsed offers are deterministically filtered (`?status=EXPIRED`/`?status=PENDING`), serialized (`is_expired`), and reconciled under the `RFQ` transaction lock during lifecycle mutations; a separate background sweep worker is deferred.
