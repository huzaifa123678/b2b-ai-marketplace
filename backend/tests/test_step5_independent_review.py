"""Independent checks for migration 0014's retained-index precondition."""

from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep

from alembic import command
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from tests.conftest import TEST_DB_URL
from tests.test_step5_database_hardening import _make_alembic_config, _url_with_search_path


@pytest.fixture
def schema_at_0013(monkeypatch):
    schema = "step5_independent_index_guard"
    bootstrap_url = _url_with_search_path(TEST_DB_URL, f"{schema},public")
    schema_url = _url_with_search_path(TEST_DB_URL, schema)
    admin = create_engine(TEST_DB_URL)
    isolated = create_engine(schema_url)

    try:
        with admin.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
            connection.execute(text(
                f"CREATE TABLE {schema}.alembic_version (version_num VARCHAR(32) PRIMARY KEY)"
            ))

        config = _make_alembic_config(monkeypatch, bootstrap_url)
        command.upgrade(config, "0013_step3_category_collation")
        config = _make_alembic_config(monkeypatch, schema_url)
        yield isolated, config
    finally:
        isolated.dispose()
        try:
            with admin.begin() as connection:
                connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
        finally:
            admin.dispose()


@pytest.mark.parametrize(
    "replacement",
    ["(email) WHERE is_active", "(email, id)"],
    ids=["partial-email-index", "composite-index"],
)
def test_0014_refuses_incompatible_retained_index(schema_at_0013, replacement):
    isolated, config = schema_at_0013
    with isolated.begin() as connection:
        connection.execute(text("DROP INDEX ix_users_email"))
        connection.execute(text(f"CREATE UNIQUE INDEX ix_users_email ON users {replacement}"))

    with pytest.raises(DBAPIError, match="ix_users_email"):
        command.upgrade(config, "0014_step5_db_schema_hardening")

    with isolated.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == (
            "0013_step3_category_collation"
        )
        assert connection.scalar(text(
            "SELECT EXISTS (SELECT 1 FROM pg_constraint "
            "WHERE conrelid = 'users'::regclass AND conname = 'uq_users_email')"
        ))


def test_0014_preserves_uniqueness_during_concurrent_index_ddl(schema_at_0013):
    isolated, config = schema_at_0013
    with ThreadPoolExecutor(max_workers=1) as pool, isolated.connect() as gate:
        gate.execute(text("LOCK TABLE roles IN ACCESS SHARE MODE"))
        gate_pid = gate.scalar(text("SELECT pg_backend_pid()"))
        migration = pool.submit(command.upgrade, config, "0014_step5_db_schema_hardening")
        try:
            with isolated.begin() as ddl:
                deadline = monotonic() + 10
                while monotonic() < deadline:
                    if ddl.scalar(text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks "
                        "WHERE NOT granted AND :gate = ANY(pg_blocking_pids(pid)))"
                    ), {"gate": gate_pid}):
                        break
                    assert not migration.done(), "Migration finished while its roles lock was held"
                    sleep(0.02)
                else:
                    pytest.fail("Migration did not wait for the roles lock")

                ddl.execute(text("SET LOCAL lock_timeout = '500ms'"))
                try:
                    with ddl.begin_nested():
                        ddl.execute(text("DROP INDEX ix_users_email"))
                except DBAPIError as error:
                    # A migration that already holds the users lock prevents the index drop.
                    assert error.orig.sqlstate == "55P03"
        finally:
            gate.rollback()

        try:
            migration.result(timeout=10)
        except DBAPIError as error:
            # If the drop won the race, the migration must reject the missing index.
            assert "ix_users_email" in str(error)

    with isolated.connect() as connection:
        assert connection.scalar(text(
            "SELECT to_regclass('ix_users_email') IS NOT NULL OR EXISTS ("
            "SELECT 1 FROM pg_constraint WHERE conrelid = 'users'::regclass "
            "AND conname = 'uq_users_email')"
        )), "Upgrade committed with neither uniqueness mechanism on users.email"
