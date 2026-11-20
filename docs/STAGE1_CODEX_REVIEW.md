# Stage 1 independent Codex review

**Date** 2026-11-21  
**Verdict** CHANGES REQUIRED — Defects must be corrected.

All 22 reported tests passed independently. Two additional checks confirmed password exposure in an authentication validation response and silent bcrypt truncation. The existing suites missed both defects.

## Repository handoff

| Item | Observed |
| --- | --- |
| Absolute repository path | `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace` |
| Branch | `main` |
| HEAD | `e07893790e3f88fd4e794b8721a07be9a4d01850` |
| Stage 1 implementation | `33d0e4013d5007592c26c01a978085bc686a6380` |
| Working tree before review | Clean, with `git status --short --branch` reporting only `## main` |
| Working tree after review | This new review report is untracked |
| Existing unrelated changes | None reported by Git. The ignored local environment and installed dependencies were present. |

The implementation commit introduced 85 files. The inventory covers root environment and startup documentation, FastAPI routes and services, SQLAlchemy models and the initial Alembic revision, the admin bootstrap CLI, backend test fixtures and suites, React routes and pages, the authentication context and typed API client, frontend configuration and Vitest suites, and Playwright configuration and specs. The subsequent commit added [Gemini's completion report](STAGE1_COMPLETION_REPORT.md), which was reviewed. The original requirements PDF could not be located in the checkout, nearby Desktop folders, or Downloads. Scope was assessed against the review request and completion report. Application source was untouched.

## Findings

P0 denotes a critical defect, P1 high severity, P2 moderate severity, and P3 low severity. No P0 or P1 finding was confirmed.

| Priority | Finding | Evidence and correction |
| --- | --- | --- |
| P2 | Authentication validation responses echo submitted passwords | FastAPI's default request validation handler applies to the credential bodies in [auth.py](../backend/app/api/v1/auth.py#L24) and the password validators in [schemas/auth.py](../backend/app/schemas/auth.py#L35). A local TestClient request with a synthetic rejected password returned HTTP 422 containing that password. Response capture can consequently retain credentials. Sanitize authentication validation errors and cover registration and login with regression assertions. |
| P2 | Accepted passwords can be silently truncated | [schemas/auth.py](../backend/app/schemas/auth.py#L10) accepts up to 128 characters, while [security.py](../backend/app/core/security.py#L14) feeds UTF-8 bytes directly to bcrypt. The installed bcrypt 4.3.0 accepted distinct synthetic passwords sharing their first 72 bytes against the same hash. Align password validation and hashing, and account for existing hashes when changing verification semantics. |
| P2 | Sample JWT signing key passes startup validation | The placeholder in [.env.example](../.env.example#L11) satisfies the only key-strength check in [config.py](../backend/app/core/config.py#L31). If deployed with that placeholder, the service would use publicly documented signing material. Reject the placeholder and require deployment-provisioned random keys. The review used fresh ephemeral signing material for the browser run. |
| P2 | Login has no application-level throttling | The [login route](../backend/app/api/v1/auth.py#L50) invokes credential verification directly, and [auth_service.py](../backend/app/services/auth_service.py#L157) has no attempt budget. This leaves password guessing and bcrypt resource use unbounded at the application layer. No deployed gateway controls were available for review. |
| P2 | Browser reports logout even when server revocation fails | [AuthContext.tsx](../frontend/src/context/AuthContext.tsx#L92) suppresses logout errors, clears local state, and resolves. [Navbar.tsx](../frontend/src/components/Navbar.tsx#L13) then redirects to login. When the backend never commits revocation, the old token can remain valid until expiry. Surface the failure while clearing local state. |
| P3 | Bootstrap treats an omitted environment as development | [config.py](../backend/app/core/config.py#L24) defaults to development and [bootstrap_admin.py](../backend/scripts/bootstrap_admin.py#L88) trusts that value. Explicit production is rejected, but a misconfigured deployment with an omitted environment can run the CLI if an operator has database access. Require an explicit local environment for bootstrap. |
| P3 | Test database guard compares URL strings | [conftest.py](../backend/tests/conftest.py#L21) accepts different URL spellings that can resolve to the same database, while its fixtures delete all token, profile, and user rows at [conftest.py](../backend/tests/conftest.py#L56). Validate server/database identity before cleanup or use a disposable database. The target was independently verified before this review's writes. |

## Implementation and test coverage

- Buyer and supplier registration select the role server-side and create the user and associated profile in one transaction. Public auth schemas reject extra fields. The admin bootstrap uses a local CLI, hashes the password, refuses explicit production, and rejects promotion of existing non-admin accounts. Backend tests cover password hashing, duplicate registrations, public admin route absence and role injection, weak passwords, login, and bootstrap behavior. See [auth_service.py](../backend/app/services/auth_service.py#L57), [test_auth.py](../backend/tests/test_auth.py#L19), and [test_admin_bootstrap.py](../backend/tests/test_admin_bootstrap.py#L11).
- JWT signing uses the configured HMAC algorithm. Protected requests check required claims, token type, revocation, UUID subject, database account status and role. Logout writes a revocation row keyed by a unique token ID. Tests cover missing, invalid and expired credentials plus rejection after successful logout. Concurrent logout, failed revocation, inactive accounts, and role changes were not independently exercised. Expired revocations have no cleanup in Stage 1. See [security.py](../backend/app/core/security.py#L32), [deps.py](../backend/app/api/deps.py#L20), and [auth_service.py](../backend/app/services/auth_service.py#L178).
- Buyer and supplier dashboard and self-profile routes require their respective roles. All admin routes require ADMIN. Profile writes derive ownership from the authenticated identity and accept only schema-listed fields. Profile lookup by ID checks ownership or admin access before loading the row. The RBAC suite exercises buyer denial at the supplier dashboard, supplier denial at the admin dashboard, cross-user lookup denial, and persistence of own-profile updates. Cross-user write isolation follows from the route shape and service query. The suite lacks an explicit attempt to submit another user's ID on update and does not assert the full role-by-endpoint matrix. See [buyer.py](../backend/app/api/v1/buyer.py#L21), [supplier.py](../backend/app/api/v1/supplier.py#L21), [admin.py](../backend/app/api/v1/admin.py#L19), [profile_service.py](../backend/app/services/profile_service.py#L85), and [test_rbac_and_profiles.py](../backend/tests/test_rbac_and_profiles.py#L63).
- The five PostgreSQL models and the migration define user roles, user accounts, buyer and supplier profiles, and revocations. The revision seeds three roles and defines unique emails, one profile per user per profile table, unique supplier registration numbers and revocation IDs, and foreign keys. Downgrade drops all five Stage 1 tables and their data. The migration round-trip ran only on the dedicated test database after an empty-table check. See [models](../backend/app/models), [initial migration](../backend/alembic/versions/0001_stage1_foundation.py#L20), and [downgrade](../backend/alembic/versions/0001_stage1_foundation.py#L196).
- CORS uses configured origins, filters the wildcard, and passes the allowed and rejected origin tests. Git excludes the local `.env`. Tracked documentation and sample configuration contain illustrative values. The review did not audit deployment credentials or logging infrastructure. Profile website fields accept strings with length limits and the dashboards render them as text. See [config.py](../backend/app/core/config.py#L44), [main.py](../backend/app/main.py#L23), [buyer schema](../backend/app/schemas/buyer.py#L38), and [supplier schema](../backend/app/schemas/supplier.py#L45).
- React registration, login, and session restoration call FastAPI. Protected routes redirect unauthenticated users and users with a mismatched role. The successful logout flow calls the server and clears browser auth state. Buyer and supplier dashboard profile data and admin counts and directories come from FastAPI and PostgreSQL. Product, order, and quotation counters are explicit zero placeholders. The bearer token resides in localStorage and is readable by same-origin scripts. See [AuthContext.tsx](../frontend/src/context/AuthContext.tsx#L37), [ProtectedRoute.tsx](../frontend/src/components/ProtectedRoute.tsx#L16), [api.ts](../frontend/src/lib/api.ts#L92), [profile_service.py](../backend/app/services/profile_service.py#L135), and [admin_service.py](../backend/app/services/admin_service.py#L92).

## Independent execution

Before any database writes, the effective URL and PostgreSQL connection identified the loopback database `b2b_ai_marketplace_test` on port 5432 under `b2b_marketplace_user`. The configured primary database had a different database name. The four test data tables started empty and ended empty. The browser run used a temporary FastAPI instance on port 8011, Vite on 5179, and randomly generated admin credentials. The instances were stopped and their test accounts cleaned up afterward. No unrelated database was modified.

| Check | Invocation | Result |
| --- | --- | --- |
| Alembic | Backend venv Python, Alembic API `upgrade head → downgrade base → upgrade head → current`, with `DATABASE_URL` set to the verified test URL | Exit 0, `0001_stage1_foundation (head)` |
| Backend Pytest | From `backend`, `.\.venv\Scripts\python.exe -m pytest -v` | 14 passed, 1 Starlette TestClient deprecation warning, 14.26s |
| Frontend Vitest | From `frontend`, `npm.cmd test` | 6 passed in 2 files, 10.52s, React Router future-flag warnings |
| Production build | From `frontend`, `npm.cmd run build` | Exit 0, `tsc -b` passed, Vite built 1,597 modules in 9.16s |
| Browser E2E | From `tests/e2e`, `node node_modules/@playwright/test/cli.js test --workers=1` with `PLAYWRIGHT_CHANNEL=chrome` and a bootstrapped test admin | 2 passed, 0 skipped, 9.7s |
| Credential validation spot check | FastAPI TestClient with a synthetic invalid registration password | HTTP 422 included the submitted password |
| Password hashing spot check | Local bcrypt 4.3.0 using synthetic inputs | Both distinct strings with the same first 72 bytes matched one hash |

The initial sandboxed Vitest launch failed at esbuild subprocess creation with `EPERM`. The permitted rerun completed. In Chrome, Playwright verified live health, both role registrations and dashboards, buyer profile persistence on reload, a buyer-to-admin route redirect, browser logout redirects, and admin login and directory rendering. Vitest uses mocked network responses. Pytest independently checks server-side revocation and API authorization.

The original PDF, deployed-environment controls, migration against a populated production database, buyer and supplier sign-in after logout in Chrome, supplier profile editing in Chrome, and responsive layouts across device sizes remain unverified. The browser suite covers a desktop Chrome configuration. Stage 2 was outside this review.
