# Step 6 — Frontend and dashboard quality

## Baseline and governance

- Branch `hardening-step6-frontend-dashboards` started at local and remote `0b1ddf66e3f3ef55c09b9711c1c4c2234902ea9f` on `hardening-step5-database`. The baseline CI run passed 314 Pytest, 138 Vitest, and 9 Playwright tests. [Step 5 baseline CI](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/46149468221)
- Step 5 has technical approval for this baseline from shared-context verification. The verification shares implementation context. Independent non-author approval remains pending for Step 5 and for Step 2 security. [Step 5 fix report](STEP5_FIX_ROUND1_REPORT.md) · [Step 2 security report](STEP2_SECURITY_REPORT.md)
- Alembic remains at `0015_step5_recover_order_history`. Step 3 query-consistency and Step 4 polling/cancellation regressions remain in the suites. Issue #3 remains open. [Step 3 report](STEP3_FIX_ROUND3_REPORT.md) · [Step 4 report](STEP4_FIX_ROUND2_REPORT.md) · [Issue #3](https://github.com/huzaifa123678/b2b-ai-marketplace/issues/3)

## Confirmed defects and fixes

| Severity | Observed failure | Root cause and fix |
| --- | --- | --- |
| Medium | The supplier dashboard counted two pending quotations while the quotation list correctly treated one as expired. The same lapsed quotation appeared pending in recent lists on both dashboards. | Dashboard queries used the stored status. Recent cards and the supplier aggregate now use the existing effective-expiry rule. Date-of-expiry offers remain pending and source history stays intact. |
| Medium | An order at the start of a UTC month was counted in the previous month when the database connection used Pacific time. | SQL bucketed timestamps using the connection time zone while the dashboard window used UTC. Both boundaries and bucket keys now use UTC. |
| Medium | A failed dashboard refresh retained the previous KPI cards. StrictMode requested the dashboard twice, and an indefinitely stalled response kept the screen loading. | The role dashboards share a read lifecycle with one committed StrictMode setup, a 12-second deadline, abort on unmount or supersession, and request identity checks. Pending refreshes mark current data busy. Failure clears cards and exposes Retry. |
| Medium | Initial admin read failures lacked Retry. Failed directory searches still showed previous rows under the failed query. | The admin bootstrap uses the shared read lifecycle and can retry. Directory failures hide rows, the failed tab's count, empty state, and pagination. Retry keeps the attempted query and page, and the existing per-tab request protections remain. |
| Medium | After a supplier URL change failed, the old storefront remained visible. Product-detail errors had no in-page Retry. | Storefront and product reads are keyed to the route. A failed load gives Retry, and content only renders for the active route. |
| Medium | Entering `1.5` in the bulk calculator requested a quote for `1`. | The calculator validates a safe positive integer before requesting pricing. It clears superseded results and aborts the previous calculation. |
| Medium | The supplier page was 1,168 px wide at 768 px. A populated buyer quotation page became 459 px wide at 360 px. | The fuller role navigation switches to its disclosure below 1,280 px. Long labels in the RFQ filter can shrink inside the viewport. The comparison table scrolls within its own labelled, keyboard-focusable region. |
| Medium | Linux Chromium measured 361 px of content in the 360 px marketplace and 406 px in the 390 px admin category form. Longer valid option names reproduced widths of 654 px and 730 px locally. | Native selects expanded implicit one-column grids to the intrinsic width of their options. Both forms now define bounded columns and size their controls to those columns. |
| Medium | Deleting a product image executed without confirmation. Duplicate category submissions sent two requests. | Image deletion now requires native confirmation, disables duplicate deletion, and reports success. The category form prevents a second submission while a write is active and retains the draft on failure. |
| Low | Escape left mobile navigation focus inactive, and admin tabs lacked arrow-key navigation. | The mobile disclosure owns its controlled navigation region and restores trigger focus. Admin tabs support roving focus, left/right arrows, Home and End, and a labelled active panel. |
| Low | axe found five low-contrast text labels on the buyer dashboard. The monthly empty-state copy said the chart was populated after completion. | Dashboard label contrast was increased within the existing palette. The trend copy now matches the non-cancelled order definition. Loading indicators respect reduced motion. |

## Verification matrix

| Area | Verified behavior and coverage |
| --- | --- |
| Landing, login, registration, unauthorized and profile | Existing Chrome journeys and auth tests covered API connectivity, buyer and supplier registration, login/logout, role enforcement, and saved profile changes. Existing session tests covered expiry responses, cross-tab synchronization, and racing 401/logout responses. Unknown routes retain the existing landing redirect. |
| Buyer dashboard | Committed order counts and status distribution, cancelled-order exclusion from value, owner scoping, finished-order tracking, expiry and UTC edge cases, zero activity, stale refresh, and Retry. |
| Buyer marketplace, product details and supplier storefront | Search and filters, bounded product pages, published images, bulk-price preview, linked supplier, stale record prevention, failed reads, and RFQ submission. |
| Buyer RFQs, quotations and orders | Real RFQ creation and cancellation, multiple supplier offers, order placement and reservation, direct tracking URLs, back and forward navigation, and viewport containment with populated data. Existing regressions cover delayed requests, retries, failed refreshes, and cancellation. |
| Supplier dashboard, products, creation/edit and inventory | Owner-scoped response and inventory totals, listing mutations and image handling, product-form widths, RFQ opportunities, quotation submission, low-stock and reservation figures, and order handling. Delivered orders retain reserved stock under the existing policy. |
| Supplier RFQs, quotations and orders | Real quotation submission/revision and fulfillment through confirmed, processing, shipped and delivered. Existing tests exercise invalid transitions, alternate owners, duplicate actions, and order polling cleanup. |
| Admin dashboard and catalog | Metrics are SQL counts of users, roles, and pending supplier verifications. Chrome exercised the account directory, search and pagination, category creation, and product moderation. Registered account directories are read-only in the existing admin UI. |

The amount labelled order value is the total of non-cancelled orders. The test fixtures observed separate buyer/supplier accounts, confirmed and delivered orders, cancellations, and reserved inventory. Dashboard query results continue to come from committed database rows. Aggregates assembled by multiple queries retain the existing transaction visibility behavior.

## Responsive design and accessibility

- The browser matrix covers 360, 390, 768, 1,024, and 1,440 px for the supplier dashboard and product form and for populated buyer catalog, product detail, RFQ, comparison, and tracking views. The admin workflow adds a 390 px directory, category form, and moderation check. Wide comparison and admin tables use local horizontal scroll.
- Chrome and axe-core 4.14.1 exercised the mobile buyer dashboard empty state against applicable WCAG A and AA rule tags through 2.2. The scan went from five contrast nodes in one rule to zero violations in the tested state. The separate keyboard and visual inspection checked disclosure operation at 390 px, a visible 2 px focus outline, focus return on Escape, a static loading indicator under reduced-motion emulation, and the desktop dashboard at 1,440 px. React tests also exercised the admin tab panel and confirmation response.
- These are targeted checks. Full WCAG conformance, a screen-reader/device compatibility matrix, and all possible populated/error states at every viewport remain outside the measured coverage. [WCAG 2.2](https://www.w3.org/TR/WCAG22/) · [WAI-ARIA tabs guidance](https://www.w3.org/WAI/ARIA/apg/patterns/tabs/)

## Performance

| Vite production asset | Baseline | Step 6 | Change |
| --- | ---: | ---: | ---: |
| Initial JavaScript, raw | 476.30 kB | 387.09 kB | −18.7% |
| Initial JavaScript, gzip | 114.41 kB | 97.78 kB | −14.5% |
| Entry CSS, gzip | 5.77 kB | 5.93 kB | +0.16 kB |

Five heavier protected screens now load only when their matching route is rendered. The generated HTML references one JavaScript entry and one stylesheet. The entry improvement applies to initial load. Transfer size over every workflow and perceived latency require different measurements.

The baseline StrictMode regression observed two dashboard requests. The revised unit and Chrome checks each observed one dashboard request per mount. The unit test also confirmed the abort signal and cancellation on unmount. Separate auth bootstrap requests are outside that measurement. Existing bounded catalog and admin pagination and Step 4 polling were retained. The audit did not collect production latency, image transfer, or React render profiles.

## Red and Green evidence

- `7bbe55a178302c80fff1a978ef282e783e670418` reproduced 2 Pytest, 7 Vitest, and 3 Chrome failures before the corresponding fixes.
- `6c13e13fc5a603a7a29b54f5f9f290379f330de5` reproduced the duplicate category submit, missing admin tab keyboard behavior, and unconfirmed image deletion.
- `95e148a92d522fb722298c113b2c66c1654ed14f` recorded the populated quotation reflow failure and the incorrect trend wording from the visual check. The admin workflow in that browser extension was already passing.
- Green `ca09623fa5a59fc641dbe6a27c6e1633073315e1` implements the fixes. The Red assertions and the baseline regression files are intact.
- The first publication run passed backend and frontend checks, then found two Linux Chromium layout failures. `a1f6450f478f75dd30728530c641ff659b4e662e` recorded long-label fixtures that reproduced both failures locally. `dedb9e3b2f5022cbb7a3ed66b7b2dc962b2ae888` corrected the layout. Both strengthened browser cases passed unchanged. [First publication CI](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/46152337349)

## Verification and publication

- PostgreSQL 18 local Pytest passed **316** cases, including two new dashboard regressions. The local Alembic upgrade, downgrade to base, re-upgrade, and drift check passed at 0015. All data and upload files used for these checks were disposable.
- The full local Vitest suite passed **149** cases across 34 files. The complete local Chrome suite passed **14** cases, including all five Step 6 browser cases. TypeScript and the Vite production build passed.
- Resolve the publication SHA with `git log -1 --format=%H -- docs/hardening/STEP6_FRONTEND_DASHBOARD_REPORT.md`. Verify it against the live remote with `git ls-remote origin refs/heads/hardening-step6-frontend-dashboards` and find the exact run with `gh run list --commit <publication-sha>`. The final handoff records the verified SHA and run. [Step 6 CI](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/workflows/ci.yml?query=branch%3Ahardening-step6-frontend-dashboards)

## Changed files

- Backend reporting and tests in `backend/app/services/dashboard_service.py`, `backend/app/services/quotation_service.py`, and `backend/tests/test_step6_dashboard_accuracy.py`.
- Frontend route loading and network lifecycle in `frontend/src/App.tsx`, `frontend/src/index.css`, `frontend/src/lib/api.ts`, and `frontend/src/hooks/usePageRead.ts`.
- Shared UI in `frontend/src/components/DashboardAnalytics.tsx`, `DashboardLayout.tsx`, `LoadingSpinner.tsx`, `Navbar.tsx`, `ReadError.tsx`, and `tabKeyboard.ts`.
- Screens in `frontend/src/pages/AdminCatalogPage.tsx`, `AdminDashboardPage.tsx`, `BuyerDashboardPage.tsx`, `BuyerQuotationsPage.tsx`, `MarketplaceCatalogPage.tsx`, `ProductDetailPage.tsx`, `SupplierDashboardPage.tsx`, `SupplierProductFormPage.tsx`, and `SupplierStorefrontPage.tsx`.
- Regression suites in `frontend/src/__tests__/Step6FormSafety.test.tsx`, `frontend/src/__tests__/Step6WorkspaceReliability.test.tsx`, and `tests/e2e/step6_workspace_quality.spec.ts`, with the axe test dependency in `tests/e2e/package.json` and its lockfile.

Step 6 is awaiting independent non-author review. Legacy pages retain their individual request patterns where the audit did not establish a concrete failure. Recoverable page-read failures on the changed non-polling screens use explicit Retry. Deployment should keep dynamically loaded assets available for clients still using the preceding HTML entry.
