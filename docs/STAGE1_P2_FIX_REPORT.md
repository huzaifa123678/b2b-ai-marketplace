# Stage 1 Codex P2 Fix Report

**Project:** AI-Powered B2B E-Commerce & Supplier Marketplace  
**Scope:** Targeted remediation of two P2 defects identified in [`docs/STAGE1_CODEX_REVIEW.md`](STAGE1_CODEX_REVIEW.md)  
**Date:** 2026-11-21  
**Status:** **FIXED & VERIFIED (Ready for Independent Codex Re-Review)**

---

## 1. Summary of Targeted Fixes

### Fix 1 — Sensitive Information in Validation Errors & Logs
- **Root Cause:** FastAPI's default `RequestValidationError` handler serialized Pydantic v2's `input` and `ctx` fields directly in HTTP `422` responses, echoing rejected passwords and credentials back to callers and response logs.
- **Correction:**
  - Added [`backend/app/core/validation.py`](../backend/app/core/validation.py) with `sanitize_validation_errors()`, which strips `input` and `ctx` from all `RequestValidationError` items, normalizes malformed JSON (`json_invalid`) to `"Request body must be valid JSON."`, and restricts sensitive field locations (`password`, `token`, `secret`, `authorization`, `api_key`, `credential`, etc.) to static safe validation messages while preserving `loc`, `type`, and readable `msg`.
  - Registered a custom `@application.exception_handler(RequestValidationError)` in [`backend/app/main.py`](../backend/app/main.py) returning `HTTP 422` with sanitized details and logging only HTTP method, path, and failing field locations (never raw payloads).
  - Added `SensitiveDataFilter` and `redact_sensitive_text()` in [`backend/app/core/logging_config.py`](../backend/app/core/logging_config.py) to scrub Bearer tokens and password/secret key-value pairs from application log records.
- **Regression Coverage:** Added `test_buyer_registration_validation_errors_never_echo_passwords`, `test_supplier_and_login_validation_errors_never_echo_credentials`, and `test_sensitive_log_filter_redacts_passwords_and_tokens` in [`backend/tests/test_security_regressions.py`](../backend/tests/test_security_regressions.py). Tested weak passwords, invalid emails with unique passwords, forbidden extra `role` fields, non-string nested password objects, malformed JSON containing secrets, and log filtering — verifying zero secret echoes in HTTP `422` response bodies or logs.

### Fix 2 — bcrypt 72-Byte Password Truncation (Migrated to Argon2id)
- **Root Cause:** Pydantic accepted passwords up to 128 characters while `bcrypt` silently truncated inputs beyond 72 UTF-8 bytes, allowing distinct passwords sharing the same 72-byte prefix to verify against the same hash.
- **Correction:**
  - Added `argon2-cffi>=23.1.0,<26.0.0` to [`backend/requirements.txt`](../backend/requirements.txt) and installed `argon2-cffi 25.1.0` in `backend/.venv`.
  - Updated [`backend/app/core/security.py`](../backend/app/core/security.py) to hash all new passwords using **Argon2id** (`Type.ID`, `time_cost=3`, `memory_cost=65536`, `parallelism=4`, `hash_len=32`, `salt_len=16`), which supports full 128-character ASCII and multi-byte Unicode passwords without truncation and fits cleanly inside existing `users.password_hash VARCHAR(255)` (no schema migration change required).
  - Preserved safe backward compatibility for existing legacy `bcrypt` hashes (`$2a$`, `$2b$`, `$2y$`): `verify_password()` explicitly rejects any candidate >72 UTF-8 bytes against legacy bcrypt hashes (eliminating silent truncation collisions), and `password_needs_rehash()` marks all legacy bcrypt hashes for automatic upgrade.
  - Updated `authenticate_user()` in [`backend/app/services/auth_service.py`](../backend/app/services/auth_service.py) to transparently rehash verified legacy bcrypt accounts to Argon2id on login.
- **Regression Coverage:** Added `test_argon2id_distinguishes_passwords_across_72_and_128_byte_boundaries`, `test_argon2id_handles_multibyte_unicode_passwords_beyond_72_bytes`, `test_api_73_and_128_char_passwords_no_truncation_and_129_rejected_safely`, and `test_legacy_bcrypt_hash_verifies_rejects_truncation_and_rehashes_to_argon2id` in [`backend/tests/test_security_regressions.py`](../backend/tests/test_security_regressions.py), plus updated [`backend/tests/test_auth.py`](../backend/tests/test_auth.py) to assert `$argon2id$` hashes on new registrations.

---

## 2. Files Created and Modified in This Fix Pass

**Created:**
- `backend/app/core/validation.py`
- `backend/tests/test_security_regressions.py`
- `docs/STAGE1_P2_FIX_REPORT.md`

**Modified:**
- `backend/requirements.txt`
- `backend/app/core/security.py`
- `backend/app/core/logging_config.py`
- `backend/app/main.py`
- `backend/app/services/auth_service.py`
- `backend/tests/test_auth.py`
- `frontend/src/pages/LandingPage.tsx` (updated copy from `bcrypt` to `Argon2id`)
- `README.md` (updated password hashing description)
- `docs/STAGE1_COMPLETION_REPORT.md` (updated security details and post-fix verification evidence)

**Untouched / Preserved Pre-Existing Uncommitted File:**
- `docs/STAGE1_CODEX_REVIEW.md` — preserved completely untouched and untracked so it remains distinct from our fix commit.

---

## 3. Executed Verification Results

All database checks and browser tests ran exclusively against the dedicated PostgreSQL test database (`b2b_ai_marketplace_test`), which was verified empty (`roles=3, users=0, buyers=0, suppliers=0, revoked=0`) after completion. No unrelated databases were touched.

| Verification Check | Command | Result |
| --- | --- | --- |
| **Alembic Migrations (Test DB)** | `cd backend && $env:DATABASE_URL=$testDbUrl; .\.venv\Scripts\alembic.exe upgrade head && alembic downgrade base && alembic upgrade head && alembic current` | **PASS** (`0001_stage1_foundation (head)`, schema compatible with Argon2id hashes) |
| **Backend Pytest** | `cd backend && .\.venv\Scripts\pytest.exe -v` | **21 passed, 0 failed** (5.49s) |
| **Frontend Vitest** | `cd frontend && npm test` | **6 passed, 0 failed** across 2 files (5.46s) |
| **Frontend TypeScript + Vite Build** | `cd frontend && npm run build` | **PASS** (`tsc -b && vite build`, 0 errors, 3.60s) |
| **Playwright E2E (Chrome)** | `cd tests/e2e && PLAYWRIGHT_CHANNEL=chrome npx playwright test` | **2 passed, 0 failed** (5.3s) |

**Total Automated Tests Passed:** **29 / 29** (21 Pytest + 6 Vitest + 2 Playwright E2E).

---

## 4. Remaining Issues / Out-of-Scope Review Items

- **Both requested P2 defects are resolved and covered by automated regression tests.**
- Other non-targeted items noted in `docs/STAGE1_CODEX_REVIEW.md` (rejecting `.env.example` placeholder `JWT_SECRET_KEY`, login rate limiting, surfacing server-side logout failure in `AuthContext.tsx`, explicit local-env check for `bootstrap_admin.py`, and database identity check in `conftest.py`) were intentionally left untouched in this pass to honor the instruction *"Implement targeted corrections only"* and can be addressed in a separate hardening pass if requested.
- Stage 2 has **not** been started.

---

## 5. Repository Identity (Before Final Commit)

- **Absolute Repository Path:** `C:\Users\Huzai\OneDrive\Desktop\b2b-ai-marketplace`
- **Git Branch:** `main`
- **Base HEAD Before Fixes:** `e07893790e3f88fd4e794b8721a07be9a4d01850`
- **Preserved Untracked File:** `docs/STAGE1_CODEX_REVIEW.md` (untouched)
