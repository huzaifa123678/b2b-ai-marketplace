# Hardening Step 3 — Fix Round 3

| Item | Verified value |
| --- | --- |
| Branch | `hardening-step3-marketplace` |
| Starting local and remote HEAD | `5348684b6099c5d9ec15bbdb4bd59484f988e714` |
| Red commit | `e04313dacac691d0958a52abe1a0495cb7116e7d` |
| Green implementation commit, verified locally and on origin | `6c482ff05cd8c0070e40c8b64c9a8e60d28c3819` |
| Implementation CI | All three jobs passed in [GitHub Actions run 46065362800](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/46065362800) |

This round addresses the four failures from the independent Round 2 re-review and adds a corrective migration for installations that already applied the original `0012`. Step 2 independent approval remains pending. [Issue #3 remains open](https://github.com/huzaifa123678/b2b-ai-marketplace/issues/3).

## Red and Green evidence

The Red commit added the two existing independent test files without editing any assertions. The same Git blobs passed on the Green implementation.

| Regression | Red result | Green result |
| --- | --- | --- |
| Category API and PostgreSQL index agreement | API returned `409` for a name the index allowed | API and index agreed |
| Delayed Admin category creation | Successful creation fetched `all` while the current filter was `suspended` | The refresh used `suspended` and kept its result |
| Category refresh after a successful write | A failed refresh left the old enabled `Active` control and count | Stale category controls and counts disappeared, and Retry showed the updated status |
| Delayed Supplier deactivation | The active write completed without rereading the current Inactive filter | The current filter refreshed and showed the deactivated product |

## PostgreSQL category comparison

The API still trims the declared set of leading and trailing characters on input and preserves internal whitespace. PostgreSQL now applies `lower(btrim(value::text, trim_chars))` to both the stored value and the bound candidate. The category column and parameter use the database default collation, which is also the collation of the indexed expression. The contract follows each database's lowercase mapping. Unicode canonical normalization and full Unicode case folding remain outside that contract.

The root index covers rows with no parent. The child index keys on parent ID and normalized name, so identical names remain valid under different parents. Existing conflict responses and transaction rollback are preserved. The unchanged Unicode regression passed under PostgreSQL 18 with `C` and ICU `tr-TR`. For example, PostgreSQL returned `i` for ASCII capital I under `C` and dotless `ı` under `tr-TR`. It handled stored and candidate values identically within each database.

## Corrective migration 0013

`0013_step3_category_collation` verifies `READ COMMITTED`, acquires the category table lock, and inspects the existing index definitions. It acquires `ACCESS EXCLUSIVE` before inspection or conflict detection because a regular index drop requires that lock. This avoids escalating the lock midway through the transaction. Valid, matching indexes keep their OIDs. Missing or outdated indexes are recreated under the same transaction with the intended root and per-parent predicates.

The conflict query uses the intended index expression and reports the parent, normalized key, and count for up to ten conflicting groups. If it finds a conflict, it aborts before any index DDL and preserves all categories. The contention test observed the migration waiting on a writer's category table lock, then confirmed that the writer's newly committed conflict left the database stamped at `0012`, both old indexes intact, and both original names unchanged.

I replayed the original `0012` directly from Git commit `cee926b11e91a1bc0241e76dfa4bdabab7d45f74` in a disposable database. After upgrading to `0013`, both repaired index definitions matched those of a clean installation. A database with updated `0012` kept both indexes and their OIDs. The downgrade to the repository's updated `0012` retains those same indexes. Further downgrade through `0012` removes them as before. The migration file for `0012` stayed unchanged.

## Catalog query consistency

Admin moderation, category creation, category status changes, and Supplier listing toggles reload the query that is current when a successful write completes. Request IDs and query keys guard read results. Mutation IDs and query checks continue to guard responses that only update action feedback. Pagination still clamps to a valid page when the result count shrinks.

Read and write errors remain separate. A failed write leaves loaded tables available. On a failed Admin refresh, the page keeps the navigation and Retry controls and hides rows, status actions, and counts for the unavailable snapshot. Supplier refresh failures clear the unavailable result and offer Retry.

## Verification

Local checks used disposable PostgreSQL databases and upload directories. Playwright used a separate database and loopback services. The first full Pytest run used a database name that triggered two existing isolation assertions. The rerun used a name accepted by those guards, with the assertions unchanged.

| Check | Local result |
| --- | --- |
| Independent Red regressions | 1 Pytest and 3 Vitest failures reproduced |
| Focused marketplace suites | 20 Pytest and 16 Vitest passed |
| Migration `0013` on PostgreSQL 18 with `C` collation | 4 passed |
| Unicode and migration checks on PostgreSQL 18 with ICU `tr-TR` | 7 passed |
| Full Pytest | 291 passed |
| Full Vitest | 106 passed in 27 files |
| Full Playwright Chrome | 9 passed |
| TypeScript and Vite production build | Passed |
| Alembic online round-trips | `head → 0012 → head` and `head → base → head` passed at `0013_step3_category_collation` |
| `alembic check` | Seven pre-existing constraint differences. Neither category normalization index was flagged. |

GitHub Actions on the Green SHA repeated the full verification with 291 Pytest, 106 Vitest, and 9 Playwright passes. The TypeScript and Vite build passed, and the online Alembic round-trip on PostgreSQL 16 ended at `0013_step3_category_collation`. [Implementation CI](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/46065362800)

## Step 5 schema metadata follow-up

`alembic check` continues to report these seven pre-existing unique-constraint differences. They remain open for Step 5, independently of the category index alignment.

| Table | Existing database constraint |
| --- | --- |
| `buyer_profiles` | `uq_buyer_profiles_user_id` |
| `categories` | `uq_categories_slug` |
| `inventory_records` | `uq_inventory_records_product_id` |
| `revoked_tokens` | `uq_revoked_tokens_jti` |
| `roles` | `uq_roles_name` |
| `supplier_profiles` | `uq_supplier_profiles_user_id` |
| `users` | `uq_users_email` |

## Changed files

- Category comparison and corrective migration in `backend/app/models/category.py`, `backend/app/services/marketplace_service.py`, and `backend/alembic/versions/0013_step3_category_collation.py`.
- Catalog refresh and visibility in `frontend/src/pages/AdminCatalogPage.tsx` and `frontend/src/pages/SupplierProductsPage.tsx`.
- Preserved independent tests in `backend/tests/test_step3_fix_round2_independent.py` and `frontend/src/__tests__/Step3FixRound2Independent.test.tsx`.
- New migration coverage in `backend/tests/test_step3_fix_round3.py`.
- Current-head lookup in `backend/tests/conftest.py`, with historical rollback checks still asserting their expected database state in `test_stage3c_fix_round1_independent.py`, `test_stage3c_independent_review.py`, `test_stage3c_orders.py`, and `test_step2_fix_round1.py`.
- Release evidence in `docs/hardening/STEP3_FIX_ROUND3_REPORT.md`.

## Remaining limitations and publication

The `0013` upgrade requires an online connection and temporarily blocks category access while holding its table lock. Existing conflicting records require an operator decision before migration can complete. Additional deployment collations beyond the tested databases were outside this verification.

The published local HEAD and `origin` both use `refs/heads/hardening-step3-marketplace`. The verified implementation SHA is recorded above. The report-only publication SHA can be resolved with `git log -1 --format=%H -- docs/hardening/STEP3_FIX_ROUND3_REPORT.md` on the published branch. [Branch history](https://github.com/huzaifa123678/b2b-ai-marketplace/commits/hardening-step3-marketplace/) · [Branch CI](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/workflows/ci.yml?query=branch%3Ahardening-step3-marketplace)
