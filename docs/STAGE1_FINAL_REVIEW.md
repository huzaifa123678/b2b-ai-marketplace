# Stage 1 final security re-review

**Date** 2026-11-21  
**Verdict** CHANGES REQUIRED  
**Stage 2** Hold until the credential-exposure gap is closed and any existing bcrypt accounts affected by the old password limit have a recovery path.

## Repository and scope

- Repository `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`
- Branch `main`, HEAD `2c17ce67007cedb70f8c91c95e4fa65f4bda0048`
- The fix commit changes credential validation and log handling, password hashing and login rehashing, dependencies, tests, documentation, and a landing-page text string. It contains no schema or migration change.
- The working tree initially contained only the untracked [original Codex review](STAGE1_CODEX_REVIEW.md). Its SHA-256 was `88349ACFE31B78B1EA32DB99F4C63FDDD96A8F96DEFA25F97C3AF7796E10B749` and was rechecked after writing this report. Both reports are untracked. No application code was modified and Stage 2 was not started.
- Reviewed the [original Codex review](STAGE1_CODEX_REVIEW.md), [Gemini's fix report](STAGE1_P2_FIX_REPORT.md), and [Stage 1 completion report](STAGE1_COMPLETION_REPORT.md). The completion report retains older bcrypt and test-count references in some sections. The results below are from this re-review.

## Targeted fixes

**P2, open — Validation data can still reach responses and logs.** The new handler strips validation `input` and `ctx`. The normal credential-field checks and malformed JSON tests passed. An independent local TestClient check with a synthetic marker confirmed that the validation location can still carry client-supplied text into both the HTTP 422 response and the application warning. The sanitizer copies location components from Pydantic and also retains non-sensitive messages and prefix-matched password messages. The warning records the concrete request path and rendered field locations. Use known schema field names and static error messages, and log route templates with safe summaries. Add regression coverage for untrusted locations. [Validation sanitizer](../backend/app/core/validation.py#L36), [exception handler](../backend/app/main.py#L29)

**P2, open — Log redaction does not enforce the claimed guarantee.** A filter check using a synthetic quoted, whitespace-bearing password showed that the credential text survived in the resulting log record. The regex covers only certain text shapes and the filter attaches to root handlers present at configuration time. The independent check established a filter coverage gap. It did not establish routine credential-value logging by the authentication service or audit external log collectors. Keep raw credentials out of log inputs and test the actual configured logging sinks with representative formats. [Log filter](../backend/app/core/logging_config.py#L6), [handler registration](../backend/app/core/logging_config.py#L46)

**Verified — New-password hashing and valid legacy upgrade.** New hashes use Argon2id with a 64 MiB memory cost, three iterations, and four lanes. The API regression suite verified 73- and 128-character cases, 129-character rejection, and multibyte Unicode login. An independent helper check verified a 128-character Unicode password spanning 503 UTF-8 bytes, including rejection after a change to its final character. The stored bcrypt test verified successful login at the 72-byte boundary, rejection of a longer candidate, persistence of the Argon2id hash, and subsequent login. Only active accounts with a verified password reach the rehash and commit. [Password helpers](../backend/app/core/security.py#L16), [login upgrade](../backend/app/services/auth_service.py#L162), [regression tests](../backend/tests/test_security_regressions.py#L173)

**P2, conditional — Legacy compatibility stops at 72 UTF-8 bytes.** Prior releases could register or bootstrap passwords up to 128 characters and bcrypt silently truncated their bytes. The new verifier rejects an original legacy password longer than 72 bytes before it can be upgraded. BCrypt hashes cannot reveal which original inputs exceeded that limit. Preserve the rejection and provide a reset or operator recovery path if any existing users may be affected. The dedicated test database was empty at entry and cannot establish whether real users are affected. [Previous behavior and original finding](STAGE1_CODEX_REVIEW.md), [legacy verifier](../backend/app/core/security.py#L42)

## Remaining security observations

| Priority | Observation | Stage 2 disposition |
| --- | --- | --- |
| P2 | The sample JWT key meets the startup minimum. The effective local key compared unequal to the placeholder, and the live browser run used a generated key. [Config](../backend/app/core/config.py#L31), [sample](../.env.example#L11) | Block shared or public deployment until placeholder rejection or equivalent deployment enforcement is verified. |
| P2 | Authentication remains unthrottled in the application. Argon2id adds CPU and memory cost per hash on login and public registration. No infrastructure controls were available for verification. [Auth routes](../backend/app/api/v1/auth.py#L24), [hash cost](../backend/app/core/security.py#L19) | Block shared or public exposure until effective limits and resource controls are verified. |
| P2 | Browser logout still suppresses server revocation errors and redirects after clearing local auth. An unrevoked token remains valid until expiry. [Auth context](../frontend/src/context/AuthContext.tsx#L92) | Resolve before shared or public rollout that relies on server-side logout. |
| P3 | Bootstrap still defaults to an allowed development environment when `APP_ENV` is omitted. Explicit production remains covered. [Config](../backend/app/core/config.py#L24), [bootstrap](../backend/scripts/bootstrap_admin.py#L88) | Hardening item for local development. Require explicit environment selection for deployment. |
| P3 | The fixture still compares URL strings before deleting all test user data. [Fixture guard](../backend/tests/conftest.py#L19), [cleanup](../backend/tests/conftest.py#L56) | Block unattended use against any database that lacks a verified distinct test identity. This review verified the actual target before writes. |
| P3 | Browser token storage is still script-readable, and expired revocations have no scheduled cleanup. [Browser storage](../frontend/src/lib/api.ts#L30), [revocation](../backend/app/services/auth_service.py#L186) | Track as hardening. These did not independently block local Stage 2 work. |

## Independent verification

Before migrations or fixture writes, the effective PostgreSQL connection returned `b2b_ai_marketplace_test`, role `b2b_marketplace_user`, and loopback `::1` on the configured port 5432. The primary URL named a different database. Pytest used the verified test URL and a dummy primary URL. Chrome used a temporary local stack and synthetic admin credentials. Both services stopped after the run. Users, buyer profiles, supplier profiles, and revoked tokens were empty before and after. No other database was used.

| Check | Invocation | Result |
| --- | --- | --- |
| Backend | `.\.venv\Scripts\python.exe -m pytest -v` from `backend` | 21 passed, 7.40s, one Starlette TestClient deprecation warning |
| Frontend | `npm.cmd test` from `frontend` | 6 passed in 2 files, 8.52s, React Router future-flag warnings |
| Browser | `node node_modules/@playwright/test/cli.js test --workers=1` from `tests/e2e` with Chrome and the live test stack | 2 passed, zero skipped, 7.9s |
| Build | `npm.cmd run build` from `frontend` | Exit 0, TypeScript passed, Vite built in 8.98s |
| Migrations | Alembic API `upgrade head → downgrade base → upgrade head → current` from `backend` with the verified test URL | Exit 0, `0001_stage1_foundation (head)` |

All **29 repository tests** passed. Existing coverage found no unrelated regression in registration, sign-in, admin bootstrap, role authorization, cross-user isolation, profile updates, CORS, or successful logout. Live Chrome covered both registrations, profile persistence, role routing, logout, and the admin directory. Failure-path logout, live deployment logging and gateway configuration, and real legacy-account inventory remain unverified.
