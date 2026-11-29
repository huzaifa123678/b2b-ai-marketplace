# Hardening Step 4 — RFQ, Quotations, Orders and Fulfillment

## Baseline and review status

| Item | Value |
| --- | --- |
| Repository | `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace` |
| Verified Step 3 local and remote baseline | `0617cfc2c4923d4fb0518d81be14d32729d62691` |
| Dedicated branch | `hardening-step4-rfq-orders` |
| Red regression commit | `812930db1383beec6871e27385386eb23287a01a` |
| Green implementation commit | `0852bdd9fa294f98eacfbb1b9976958a7b8e3003` |
| Step 3 status | Technical PASS. The reviewing agent also authored the implementation, limiting reviewer independence. |
| Step 2 independent approval | Pending |

The baseline was verified against the live remote before branch creation. The existing workflow specifications and implementation reports for Stages 3A, 3B, 3C and 3D govern this review. The delivered-stock policy described below remains the current business rule.

## Workflow verification matrix

| Workflow area | Invariant and verified behavior | Coverage |
| --- | --- | --- |
| RFQ creation | An authenticated buyer creates an OPEN inquiry for a buyer-visible product. Quantity meets MOQ and strict integer bounds. Server-derived ownership and product snapshots survive later listing edits. Inquiry creation reserves no stock. | `test_stage3a_rfq.py`, `test_stage3a_rfq_independent.py`, `stage3a_rfq.spec.ts` |
| RFQ input and availability | Empty, malformed, NUL-containing and out-of-range input is rejected. Inactive, suspended and unavailable products cannot start inquiries. | RFQ suites plus Step 2 and Step 3 security and marketplace suites |
| RFQ lifecycle | Buyer cancellation and primary supplier decline enforce ownership and legal transitions under row locks. Terminal states remain terminal. Invited suppliers receive the documented visibility and invitation permissions. | RFQ suites, multi-supplier quotation suites, new locked-state regression |
| RFQ duplicate and concurrent requests | Generated references remain unique. Competing lifecycle requests serialize and reject invalid second transitions. Distinct inquiry creation remains permitted by the existing contract. | RFQ concurrency tests and PostgreSQL uniqueness |
| Quotations | Only eligible suppliers can submit. One active pending offer per supplier/RFQ and one accepted offer per RFQ are enforced. Rejection and expiry permit replacement offers under the documented rules. | `test_stage3b_quotations.py`, Stage 3B independent suites |
| Price and comparison | Exact JSON Decimal validation, two-decimal PKR values, bounded totals, deterministic pagination and accurate comparison remain enforced. | Quotation precision tests, frontend comparison suites, quotation browser journey |
| Acceptance | Only the owning buyer may accept a pending, valid quotation on a QUOTED RFQ. Acceptance freezes terms and rejects competing pending offers atomically. Concurrent acceptance selects at most one winner. | Quotation acceptance and contention suites; new retained rejection-state regression |
| Order creation and retry | An accepted agreement creates at most one order. A matching idempotent replay returns the existing order. Cross-request key reuse is rejected. Snapshots come from server-side agreement fields. | `test_stage3c_orders.py`, Stage 3C independent suites, `stage3c_orders.spec.ts` |
| Inventory and rollback | Catalog-backed orders move available stock to reserved stock atomically. Competing orders cannot oversell. Insufficient inventory and conflicting writes roll back. External supplier orders leave catalog stock untouched. | Reservation, capacity, rollback, cancellation-versus-placement and overselling tests |
| Cancellation | Only CONFIRMED orders can cancel. The release validates aggregate reserved balances and restores stock once. Duplicate and concurrent cancellation cannot create stock. | Order cancellation and inventory accounting suites; new fresh-state regression |
| Fulfillment and audit | Owning suppliers follow CONFIRMED → PROCESSING → SHIPPED → DELIVERED. Invalid, repeated, backward and unauthorized actions return conflicts or permission errors. Every committed transition records history atomically. | `test_stage3d_stage4.py`, fulfillment and tracking browser journey |
| Dashboards | Buyer and supplier metrics and history reflect committed state within their tenant scope. | Dashboard integration and frontend suites, end-to-end fulfillment journey |
| Frontend state | Loading, empty, failure, Retry, duplicate-submit guards, pagination, filters and delayed responses follow the existing workflow. Failed post-action reads now clear unverified rows and actions. | RFQ, quotation, order and dashboard Vitest suites; `Step4OrderRefresh.test.tsx`; all nine browser tests |

## Confirmed defects and fixes

### S4-01 — Medium — Cached lifecycle state can bypass a locked transition check

A row lock acquired through SQLAlchemy does not automatically replace an already-loaded object's values in the session identity map. A deterministic HTTP regression retained a CONFIRMED order in the request session, then used an independent PostgreSQL session to commit PROCESSING through the normal service. Buyer cancellation returned 200, changed the order to CANCELLED, released inventory and appended a contradictory CONFIRMED → CANCELLED event. A second test retained an OPEN RFQ, independently committed DECLINED through the service, and then observed cancellation overwrite it.

Locked RFQ and order lifecycle reads now use `populate_existing=True` so authorization and transition checks use the values returned by the locked statement. Order placement and cancellation refresh their locked product, quotation and inventory rows using the same mechanism. Owner scoping and lock acquisition order are preserved. Both new HTTP regressions return 409 and preserve the independently committed states.

The trigger requires an object already loaded in the same ORM session. The tests exercise this through the existing shared test request dependency and an independent writer. A fresh request session with no cached target object already fetched current values. The fix also protects service callers that read a target before performing a lifecycle write.

### S4-02 — Low — Failed refresh after successful order mutation leaves obsolete actions

Buyer and supplier order pages used `silent` reads after mutations and polling. A failed silent read kept previously loaded rows and counts. After successful supplier processing, the page could still display Start Processing. After successful buyer cancellation, it could still display Cancel Order, alongside the refresh error.

Both pages now clear unverified rows and counts after every current-generation read failure. Error feedback and Retry remain available. Request sequence and mount guards still discard outdated responses, and mutations reload the current filter and page through the existing live references.

## TDD and test integrity

The separate Red commit preserved two failing backend tests and two failing frontend tests before implementation changes. It also includes a passing quotation rejection/acceptance guard that checked the adjacent decision path. The Green implementation changed four application files. Existing tests and assertions were retained. No migration change was needed.

| Evidence | Red | Green |
| --- | --- | --- |
| Cached order cancellation after independent PROCESSING commit | Returned 200 and released inventory | Returns 409, state remains PROCESSING |
| Cached RFQ cancellation after independent DECLINED commit | Returned 200 and overwrote terminal state | Returns 409, state remains DECLINED |
| Supplier processing followed by failed refresh | Start Processing remained visible | Obsolete action removed |
| Buyer cancellation followed by failed refresh | Cancel Order remained visible | Obsolete action removed |
| Acceptance after independently rejected quotation | Passed at baseline | Passed |

## Verification results

All database tests used disposable PostgreSQL 18 databases. Browser verification used a separate disposable database, upload directory and loopback services. GitHub Actions uses ephemeral PostgreSQL 16 services.

| Check | Result |
| --- | --- |
| Focused backend workflow suites | 62 passed |
| Full Pytest | 294 passed |
| Full Vitest | 108 passed across 28 files |
| Full Chrome Playwright | 9 passed |
| TypeScript and Vite production build | Passed, 1614 modules built |
| PostgreSQL concurrency | Included in focused and full backend suites |
| Alembic head → base → head | Passed, ending at `0013_step3_category_collation` |
| Alembic metadata check | Seven existing differences deferred to Step 5 |
| GitHub Actions | All three jobs passed on the Green SHA in [implementation run 46068211455](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/46068211455) |

The seven existing differences are `uq_buyer_profiles_user_id`, `uq_categories_slug`, `uq_inventory_records_product_id`, `uq_revoked_tokens_jti`, `uq_roles_name`, `uq_supplier_profiles_user_id` and `uq_users_email`. The metadata check remains nonzero for those items.

## Existing policies and remaining limitations

- Delivered catalog-backed orders retain their reserved stock. Only cancellation from CONFIRMED releases it. This is the documented policy. Operational consumption and inventory reconciliation for delivered stock need a separate business decision.
- RFQs are submitted directly as OPEN inquiries. Draft editing and a separate submission endpoint are outside the existing contract. The required delivery date is a procurement requirement. Automatic RFQ expiry sweeping remains deferred.
- Quotation revision follows the existing reject/expire-and-replace rules. Buyer RFQ cancellation withdraws pending offers. Accepted commercial terms remain frozen for ordering.
- Successful order mutations followed by an unavailable read show committed-action feedback and a read error. The user must Retry to obtain a confirmed current snapshot.
- Actual deployment TLS, proxy configuration, shared upload storage and the existing security limitations remain deployment responsibilities. Step 2 independent approval remains pending.
- [Issue #3](https://github.com/huzaifa123678/b2b-ai-marketplace/issues/3) remains open. Migration 0013 and historical migrations are preserved. Step 5 owns the seven existing metadata differences.

## Changed files and publication

- `backend/app/services/rfq_service.py`
- `backend/app/services/order_service.py`
- `frontend/src/pages/BuyerOrdersPage.tsx`
- `frontend/src/pages/SupplierOrdersPage.tsx`
- `backend/tests/test_step4_rfq_orders.py`
- `frontend/src/__tests__/Step4OrderRefresh.test.tsx`
- `docs/hardening/STEP4_RFQ_ORDERS_REPORT.md`

The implementation SHA above was verified as both local HEAD and the live `origin/hardening-step4-rfq-orders` HEAD before report publication. The report-only publication SHA is resolved by `git log -1 --format=%H -- docs/hardening/STEP4_RFQ_ORDERS_REPORT.md` on that branch. [Branch history](https://github.com/huzaifa123678/b2b-ai-marketplace/commits/hardening-step4-rfq-orders/) · [Branch CI](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/workflows/ci.yml?query=branch%3Ahardening-step4-rfq-orders)

Implementation is ready for a reviewer or model that did not author these changes.
