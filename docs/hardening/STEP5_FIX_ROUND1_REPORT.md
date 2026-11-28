# Step 5 Fix Round 1 — Database migration and recovery

Branch `hardening-step5-database` started at `bf2013e7a026cea2ca213bb5389470a80b21790b`. The new Alembic head is `0015_step5_recover_order_history`.

## Migration 0014 and the forward reconciliation

The original guard checked the index name and its unique, valid, and ready flags. It accepted incompatible partial and composite indexes. It also inspected the indexes before obtaining the locks used to drop the old constraints. A concurrent index drop could therefore leave a committed upgrade with no email uniqueness enforcement.

0014 now acquires `ACCESS EXCLUSIVE` locks in this order and holds them through transaction completion: `roles`, `users`, `buyer_profiles`, `supplier_profiles`, `revoked_tokens`, `categories`, `inventory_records`, and `order_status_events`. The guard resolves the exact migration schema and table, rejects search-path shadowing, and requires `READ COMMITTED`. Both 0014 directions use the same lock order. For each of the seven pairs it verifies a ready, valid, live, immediate B-tree unique index on the exact single non-null column, with no predicate or expression and the expected collation and default operator class. The column's `NOT NULL` constraint makes the two PostgreSQL null treatment modes equivalent here. The old constraint must be an immediate unique constraint on the same key with matching collation and operator class, backed by a different index. The migration checks incoming foreign-key dependencies and uses PostgreSQL's restrictive constraint drop.

The 0014 edit protects a database at 0013 before it runs the unsafe transition. Repository deployment records were empty, and Actions confirmed the original revision ran in disposable CI. Other installations remain unverified. Databases already at the original 0014 have a forward path through 0015. It locks and validates the same seven indexes, recreates a missing one when existing rows permit it, and aborts atomically on duplicates. An incompatible same-name index also stops the migration. In that case, an operator should inspect its identity and dependencies, preserve the object under a reviewed name if needed, and establish the expected full unique index before retrying. Duplicate business records require a separate, authorized resolution. Migration 0015 does not edit them.

## Historical order events

The original offline 0010 created the audit table without writing baseline order history. Migration 0015 locks `orders` before `order_status_events` and fills missing confirmation and cancellation events from the existing order timestamps, role, and cancellation reason. Reconstructed events carry an explicit note and leave `actor_user_id` null. `SYSTEM` identifies reconstruction when the original actor role is unavailable. Confirmation and cancellation were the only relevant states in 0009. Events with unavailable or inconsistent cancellation timestamps stay unresolved and produce a warning for manual review. The migration preserves existing event rows, order statuses, and inventory. Its existence checks run under the same transaction locks, and downgrading to 0014 retains recovered records and restored uniqueness.

| Populated upgrade path | Result |
| --- | --- |
| Original 0010 offline SQL from the pre-Step-5 commit | 0 → 3 events across one confirmed and one cancelled order. Recorded timestamps and cancellation reason preserved. |
| Original 0010 online | 3 → 3 events, all original rows preserved. |
| Revised 0010 offline and online | 3 → 3 events in each mode, all original rows preserved. |
| Existing 0014 | History repair preserved original events and stock. Reapplying kept the same event IDs. Missing-index repair succeeded on clean data, including after running the original 0014 file. A duplicate conflict rolled back earlier index creation while preserving both rows. A forced cancellation-event insert failure rolled back the earlier confirmation inserts and left the revision at 0014. |
| Clean installation and full Alembic round-trip | Reached `0015_step5_recover_order_history` with zero Alembic drift. |

## Backup authentication and compatibility

Backup commands use libpq connection settings with the password removed from their arguments. The test passes a URL-supplied password to the child process through `PGPASSWORD`, keeps the parent environment unchanged, and redacts raw and URL-encoded forms from failures. A PostgreSQL service or a protected `PGPASSFILE` remains available when libpq credentials are supplied outside the URL. The helper creates no credential file. A deterministic fault that included both password forms and an actual failing `pg_dump` with a synthetic password preserved the failure diagnostic without exposing the password.

The Windows SQL replay probe showed `pg_restore` text output adding a carriage return to the category whitespace literal. The carriage return was already a member of the trim set. The supported drill now uses matched client and server major versions, custom-format dumps, and native `pg_restore` without text replay. The populated test compares both restored category index definitions, rejects a Unicode-whitespace duplicate, and checks reservation totals, revision, drift, and pricing-tier exclusions. A separate whole-database PostgreSQL 18 restore into an empty database preserved the index definitions and `btree_gist`. PostgreSQL 16 is the CI target. Hold cross-major restores to a separately tested procedure. Capture product image files in a coordinated backup with the database.

For a deployment drill, configure libpq service names with protected authentication and use a disposable target:

```text
pg_dump --dbname=service=marketplace_backup --format=custom --no-owner --no-privileges --file=marketplace.dump
pg_restore --list marketplace.dump
pg_restore --dbname=service=marketplace_restore --exit-on-error --no-owner --no-privileges marketplace.dump
```

## Issue #3 rollback operations

The original archive-before-lock invitation-loss defect passed independent verification and Issue #3 remains open. A concurrent quotation transaction can hold `quotations` before requesting `rfqs`, while the 0008 downgrade holds `rfqs` and waits for `quotations`. PostgreSQL can abort a transaction with `40P01`.

1. Enter maintenance mode before rollback, stop request admission, and pause workers and scheduled jobs that access the database.
2. Let active transactions finish or have the database operator terminate approved remaining sessions. Inspect `pg_stat_activity` and blockers for the target database. Run exactly one migration process under `READ COMMITTED`.
3. Capture and verify a matched-tool full database backup and coordinated upload-store backup. Rehearse the exact rollback path on an isolated restore. Review destructive historical downgrade behavior and quotation status changes before authorizing the rollback.
4. Allow migration 0008 to acquire its tables before it validates and archives data. If lock acquisition times out, a deadlock occurs, or a migration statement fails, keep maintenance mode active. Confirm the failed transaction rolled back and inspect the committed Alembic revision and archive state before retrying. Restore from the verified backup if the committed state fails validation.
5. Reopen traffic once the expected migration revision, business records, and application version have been verified.

## Red, Green, and publication

- Red `8837da48a5e4582b4a04e31ba003f0c70e3bdc55` reproduced five failures on disposable PostgreSQL 18. The three independent checks covered partial and composite retained indexes and concurrent schema modification. The two new checks covered missing history and backup credential exposure.
- Green `1f2b04f0ac265d88b7bed2afbac7787aa6908d94` preserved the three independent tests byte-for-byte and kept both new Red assertions. Additional tests cover foreign-key dependency refusal, forward index recreation, and atomic rollback with duplicates.
- The first Green CI run failed before backend tests because `ubuntu-latest` resolved to a release without `postgresql-client-16`. Commit `aa02d4066b658ea609bc96d9ee6d731b6e1acbf2` pins the backend job to Ubuntu 24.04, which provides the matching client. [Initial Green CI](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/46148834721)
- The next CI run passed the PostgreSQL 16 migration round-trip and recovery tests. Two inherited access-log tests failed before their assertions because Uvicorn 0.55 expects `raw_path` in the request scope. The fixture now supplies the raw bytes a real request carries, with the same encoded query payloads and security assertions. [CI with the fixture failure](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/runs/46149135235)
- Resolve the publication SHA with `git log -1 --format=%H -- docs/hardening/STEP5_FIX_ROUND1_REPORT.md`. Compare with `git ls-remote origin refs/heads/hardening-step5-database` at publication, then query Actions with `gh run list --commit <publication-sha>`. The handoff records the verified publication SHA and its exact CI run. [Branch CI](https://github.com/huzaifa123678/b2b-ai-marketplace/actions/workflows/ci.yml?query=branch%3Ahardening-step5-database)

## Local verification

| Check | Observed result |
| --- | --- |
| Full Pytest on isolated PostgreSQL 18 | 314 passed, one deprecation warning, 247.42 seconds |
| Full Vitest | 138 passed across 32 files |
| Playwright Google Chrome on a separate disposable database and upload directory | 9 passed |
| TypeScript and Vite production build | Passed |
| Full Alembic upgrade, downgrade to base, upgrade, current, and check | Passed at 0015 with zero drift |
| Populated migration and recovery probes | All four 0010 paths, original 0014 reconciliation, atomic failure and retry, matched-client schema and whole-database recovery, and synthetic credential failure verified |

## Changed files

- `backend/alembic/versions/0014_step5_db_schema_hardening.py`
- `backend/alembic/versions/0015_step5_recover_order_history.py`
- `backend/tests/test_step5_independent_review.py`
- `backend/tests/test_step5_fix_round1.py`
- `backend/tests/test_step5_integrity_and_recovery.py`
- `backend/tests/test_stage2_independent_access_security.py` (Uvicorn scope fixture)
- `.github/workflows/ci.yml`
- `docs/hardening/STEP5_FIX_ROUND1_REPORT.md`

Step 2 independent approval remains pending. Step 5 is ready for focused non-author review after verification. Allow a migration window for table locks and index builds, audit databases already on 0014 for unexpected schemas or duplicate data, and review any unrecoverable event timestamps before relying on historical audit completeness.
