# Stage 3B Plan & Risk Review — Supplier Quotations & Buyer Comparison

**Repository:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`  
**Branch:** `stage3b-quotations` (branched from verified `main` @ `539ff081e4bfdd8d25af0e037cf92ccd5208a94c`)  
**Scope:** Stage 3B (Supplier Quotations & Buyer Comparison/Decision) ONLY.  
**Explicit Exclusions:** No bulk order creation, no inventory reservation, no payment processing, and no AI features (reserved for Stage 3C/3D/4/5).

---

## 1. Quotation Lifecycle & Valid Status Transitions

### 1.1 `QuotationStatus` Enum
`PENDING`, `ACCEPTED`, `REJECTED`, `WITHDRAWN`, `EXPIRED`

| Event | Quotation Transition | Parent RFQ Transition | Actor | Notes |
|---|---|---|---|---|
| Supplier submits quotation | *(new)* → `PENDING` | `OPEN` → `QUOTED` | `SUPPLIER` (RFQ owner) | Only allowed when `RFQ.status == OPEN` and no active (`PENDING`/`ACCEPTED`) quotation exists |
| Buyer accepts quotation | `PENDING` → `ACCEPTED` | `QUOTED` → `ACCEPTED` | `BUYER` (RFQ owner) | Rejected (`409`) if expired (`valid_until < today`), non-`PENDING`, or RFQ not `QUOTED`; freezes agreement snapshot for Stage 3C |
| Buyer rejects quotation | `PENDING` → `REJECTED` | `QUOTED` → `OPEN` | `BUYER` (RFQ owner) | Re-opens RFQ so supplier may submit a revised quotation or decline, or buyer may cancel |
| Buyer cancels `QUOTED` RFQ | `PENDING` → `WITHDRAWN` | `QUOTED` → `CANCELLED` | `BUYER` (RFQ owner) | Atomically withdraws active `PENDING` quotation inside same transaction |

### 1.2 Invariants Enforced
- **Single Active Offer per RFQ:** Enforced both in service locking and at PostgreSQL level via partial unique index `ix_quotations_one_active_per_rfq` on `(rfq_id) WHERE status IN ('PENDING', 'ACCEPTED')`.
- **No Unauthorized Edits:** Submitted quotations are immutable; suppliers cannot mutate a submitted offer in place. A new revised quotation is only permitted if the buyer rejects a prior offer (returning the RFQ to `OPEN`).
- **No Stock Mutation:** Accepting a quotation freezes price, quantity, and delivery terms for Stage 3C without touching `inventory_records`.

---

## 2. Role & Permission Matrix

| Endpoint | BUYER | SUPPLIER | ADMIN | Unauth |
|---|:---:|:---:|:---:|:---:|
| `POST /api/v1/supplier/rfqs/{rfq_id}/quotations` | `403` | Own `OPEN` RFQ (`201`), other supplier's (`403`), non-`OPEN` (`409`), missing (`404`) | `403` | `401` |
| `GET /api/v1/supplier/quotations` | `403` | Own quotations only (`200`) | `403` | `401` |
| `GET /api/v1/supplier/quotations/{id}` | `403` | Own (`200`), other supplier's (`403`), missing (`404`) | `403` | `401` |
| `GET /api/v1/buyer/quotations` | Own RFQs' quotations only (`200`) | `403` | `403` | `401` |
| `GET /api/v1/buyer/quotations/{id}` | Own (`200`), other buyer's (`403`), missing (`404`) | `403` | `403` | `401` |
| `POST /api/v1/buyer/quotations/{id}/accept` | Own `PENDING` non-expired (`200`), other buyer's (`403`), invalid/expired (`409`) | `403` | `403` | `401` |
| `POST /api/v1/buyer/quotations/{id}/reject` | Own `PENDING` (`200`), other buyer's (`403`), invalid (`409`) | `403` | `403` | `401` |
| `GET /api/v1/admin/quotations` | `403` | `403` | Platform read-only (`200`) | `401` |

---

## 3. Database Schema & Reversible Migration (`0007_stage3b_quotations`)

- **Revision:** `0007_stage3b_quotations`, `down_revision = "0006_stage3a_rfq_uniq_idx"`.
- **Table `quotations`:**
  - `id` (`UUID` PK), `quotation_number` (`VARCHAR(40)` unique index `ix_quotations_quotation_number` — single unique index, zero duplicate constraint drift)
  - FKs (`ON DELETE RESTRICT`): `rfq_id -> rfqs.id`, `buyer_id -> buyer_profiles.id`, `supplier_id -> supplier_profiles.id`, `product_id -> products.id`
  - Frozen agreement snapshots: `product_name_snapshot`, `product_sku_snapshot`, `unit_of_measure_snapshot`
  - Exact monetary & delivery terms: `quoted_quantity` (`INT >= 1`), `unit_price_pkr` (`NUMERIC(12,2) > 0`), `total_price_pkr` (`NUMERIC(14,2) > 0`), `currency` (`'PKR'`), `delivery_lead_time_days` (`INT 1..365`), `valid_until` (`DATE NULL`), `supplier_notes` (`TEXT NULL`)
  - Lifecycle: `status` (`PENDING|ACCEPTED|REJECTED|WITHDRAWN|EXPIRED`), `decision_reason` (`TEXT NULL`), `accepted_at` (`TIMESTAMPTZ NULL`), `rejected_at` (`TIMESTAMPTZ NULL`), `created_at`, `updated_at`
  - Partial unique index: `ix_quotations_one_active_per_rfq` (`rfq_id`) `WHERE status IN ('PENDING', 'ACCEPTED')`
  - Composite indexes: `ix_quotations_buyer_status_created`, `ix_quotations_supplier_status_created`.

---

## 4. Pricing, Concurrency, Authorization & Validation Risks

| Risk | Mitigation |
|---|---|
| **Floating-point money drift** | Backend uses `Decimal` exclusively (`(unit_price_pkr * Decimal(quoted_quantity)).quantize(Decimal("0.01"), ROUND_HALF_UP)`). Client-supplied `total_price_pkr` is forbidden (`extra="forbid"`). Total overflow > `999,999,999,999.99` rejected cleanly with HTTP `422`. |
| **Simultaneous duplicate submissions** | Owner-scoped `SELECT RFQ ... FOR UPDATE` + PostgreSQL partial unique index `ix_quotations_one_active_per_rfq`; concurrent race returns `[201, 409]` with exactly 1 row persisted. |
| **Simultaneous accept / reject / double-accept races** | Owner-scoped `SELECT RFQ ... FOR UPDATE` + `SELECT Quotation ... FOR UPDATE` in deterministic lock order (`RFQ` then `Quotation`); concurrent races return `[200, 409]` with consistent final state and zero partial mutations. |
| **Cross-tenant lock contention** | Every `FOR UPDATE` query filters by `supplier_id == supplier.id` or `buyer_id == buyer.id`; non-matching rows trigger a non-locking existence check (`403` vs `404`). |
| **Expired offer acceptance** | Server checks `valid_until is not None and valid_until < date.today()` under lock and returns `409 Conflict` without modifying the RFQ or quotation row. |
| **NUL bytes & page overflow** | Reject `\x00` in `supplier_notes` and `decision_reason` with HTTP `422`; enforce `page: ge=1, le=100_000` on all quotation list endpoints + empty short-circuit in `_paginate_quotations`. |
| **Frontend stale closures, races & input truncation** | Full-string numeric parsing (`Number(trimmed)` + `Number.isSafeInteger`), monotonic `requestSeqRef`, live `statusFilterRef`/`pageRef` refs, and `Previous`/`Next` pagination on both Buyer and Supplier quotation pages. |
| **Log leakage** | Allowlisted structured events (`quotation_submitted`, `quotation_accepted`, `quotation_rejected`) on logger `app.quotation` containing only `quotation_id`, `rfq_id`, `user_id`, `role`, `outcome`. |

---

## 5. Stage 3B Test Matrix

- **Normal paths:** Supplier submits quotation (`201`, exact Decimal total, RFQ `OPEN -> QUOTED`), supplier lists own quotations, buyer lists/compares quotations, buyer accepts (`200`, RFQ `QUOTED -> ACCEPTED`, immutable snapshot preserved, inventory untouched), buyer rejects (`200`, RFQ `QUOTED -> OPEN`, supplier submits revised quotation).
- **Exact decimal arithmetic:** Fractional PKR prices like `1234.56 × 33 = 40740.48`, `0.10 × 3 = 0.30` (exact, no float drift `0.30000000000000004`).
- **Invalid / boundary inputs:** Zero/negative/boolean/float quantity (`422`), zero/negative/>2-decimal price (`422`), extreme total overflow (`422`), lead time `0`/`366`/boolean (`422`), past `valid_until` (`422`), `\x00` NUL bytes in notes/reason (`422`), extra forbidden fields (`422`, unknown field masked), extreme `page=2**63` (`422`).
- **RBAC & cross-tenant isolation:** Unauthenticated (`401`), wrong role (`403`), Supplier B cannot quote/view Supplier A's RFQ/quotation (`403`), Buyer B cannot view/accept/reject Buyer A's quotation (`403`), Admin read-only overview (`200`, non-admin `403`).
- **Invalid transitions & expiry:** Duplicate quotation on `QUOTED`/`ACCEPTED`/`CANCELLED`/`DECLINED` RFQ (`409`), accepting expired quotation (`409`, DB unchanged), accepting/rejecting already `ACCEPTED`/`REJECTED`/`WITHDRAWN` quotation (`409`), buyer cancelling `QUOTED` RFQ withdraws `PENDING` quotation cleanly.
- **Concurrency (two-session PostgreSQL threads):** Simultaneous duplicate quotation submissions (`[201, 409]`), simultaneous double-accept (`[200, 409]`), simultaneous accept vs reject (`[200, 409]`).
- **Schema & uniqueness:** Alembic `0001 -> 0007 -> base -> 0007` round-trip, zero Alembic `compare_metadata` drift on `quotations`, DB partial unique index enforces single active quotation per RFQ.
- **Frontend Vitest & Playwright E2E:** Supplier quotation form (strict quantity/price validation + live submission), Supplier quotations list (pagination & race guard), Buyer quotations comparison & accept/reject (including expired offer disabled state, live-ref action timing, and pagination), plus full real-browser Playwright journey!
