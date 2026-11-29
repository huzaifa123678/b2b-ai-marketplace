# Step 7 — Final Security Fix Round 1

Branch `hardening-step7-security` starts at `3ecbcc8daf2763a6d4dcae662d87365c45149e57`. The live Step 6 remote matched that baseline. Baseline CI passed **488 tests**. [Baseline CI](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/46159004238)

## S7-SEC-01 — Shared upload owner session

The limiter acquired a PostgreSQL session advisory lock before counting the reservation as a user of that session. A sibling upload could finish or be rejected in that gap. Its cleanup saw an idle session and closed it, which dropped the pending reservation's advisory lock. The independent tests observed failed renewal and capacity becoming available while the first upload still owned work.

The limiter now records each advisory lock under the same mutex used to acquire it. A reservation holds a reference to its PostgreSQL session while its row is pending, during active work, and through release. Database row transactions run outside that mutex.

| Lifecycle operation | Invariant |
| --- | --- |
| Acquire and hand off | Pending ownership protects the shared connection. The PostgreSQL bucket lock still serializes the global count and row insertion. A committed row is handed off only after the owning session is confirmed live. |
| Reject or cancel | The rejected acquirer relinquishes only its own owner lock. The existing coroutine cleanup can release a successful reservation that arrives after cancellation. |
| Renew | An active reservation must belong to a healthy session at the start and still belong to that same session after the row update. A replacement connection starts with an empty ownership map. |
| Release and graceful shutdown | Release claims ownership once and retains its session lock until the database delete finishes. The last owner invalidates the underlying connection before closing it. Graceful shutdown checks for pending as well as active owners. |
| Database connection loss and cleanup | Losing a session clears its ownership map. An unsettled row may still count against capacity until its lease expires. Existing PostgreSQL cleanup requires both expiry and an obtainable owner lock, and active uploads observe ownership loss through the existing lease checks. Production keeps its fail-closed store policy. |

The fix targets healthy shared-session contention and detects loss of session ownership before handoff and during renewal. Genuine database connection loss can still interrupt an upload, and its durable row can temporarily reduce capacity until expiry. The existing release-readiness review remains the authority for deployment and independent approval decisions.

## Red, Green, and refactor

| Phase | Evidence |
| --- | --- |
| Red `18c78bb8e1b73e45a2eec9b05621ef57b116fb5a` | Five failures on disposable PostgreSQL. The two independent tests reproduced the sibling release and rejected contender failures. The three new checks reproduced premature graceful close, successful handoff after owner-session loss, and successful renewal from a replacement session. |
| Green `ee10f552426041b57301e1cf98e4291c32c75b32` | All five Step 7 checks passed. The focused suite, including the Step 2 Round 3 and Round 4 upload lifecycle regressions, passed 19 tests. |
| Refactor `281696fe78c12983d6e3f479f5a72f7e0dbd8094` | Clarified the connection probe and release branches. All five Step 7 checks passed again. |

Both independent regressions are preserved in the same test file with Git blob `8d693801e106e88481d050ef90c8e7332b5f3df8`. Existing coverage includes cancellation during acquisition and release, a lease-loss abort, independent workers, and reclaiming an abandoned reservation.

## Verification and publication

Local verification passed **493 tests** across Pytest (321), Vitest (158), and Playwright in Chrome (14). TypeScript and the production Vite build passed. Verification used PostgreSQL 18 with disposable databases and upload storage. The migration round-trip returned to `0015_step5_recover_order_history` and `alembic check` reported zero drift.

Resolve the publication SHA with `git log -1 --format=%H -- docs/hardening/STEP7_FIX_ROUND1_REPORT.md`. Compare with `git ls-remote origin refs/heads/hardening-step7-security`. Query the exact commit with `gh run list --workflow ci.yml --commit <publication-sha> --json headSha,conclusion,url`. [Step 7 branch CI](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/workflows/ci.yml?query=branch%3Ahardening-step7-security)

## Changed files and review status

- `backend/app/core/rate_limit.py`
- `backend/tests/test_step7_independent_security_review.py` preserved from the independent reviewer
- `backend/tests/test_step7_upload_liveness.py`
- `docs/hardening/STEP7_FIX_ROUND1_REPORT.md`

Step 7 Fix Round 1 awaits independent non-author review. Step 2 independent approval remains withheld and Issue #3 remains open. [Issue #3](https://github.com/huzaifa123678/b2b-ai-marketplace/issues/3)
