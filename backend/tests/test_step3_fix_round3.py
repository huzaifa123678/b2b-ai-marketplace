"""PostgreSQL integration coverage for corrective category migration 0013."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from psycopg import connect
import pytest
from sqlalchemy import make_url, text

from tests.conftest import TEST_DB_URL, test_engine

REVISION_0012 = "0012_step3_category_uniqueness"
REVISION_0013 = "0013_step3_category_collation"
MIGRATION_APPLICATION = "category-migration-0013-test"
INDEXES = {
    "uq_categories_root_normalized_name",
    "uq_categories_child_parent_normalized_name",
}
INSERT_ROOT = text(
    "INSERT INTO categories (id, name, slug, is_active) VALUES (:id, :name, :slug, true)"
)


@pytest.fixture
def migration_config(db_session, monkeypatch):
    backend_dir = Path(__file__).resolve().parents[1]
    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "alembic"))
    migration_url = make_url(TEST_DB_URL).update_query_dict({"application_name": MIGRATION_APPLICATION})
    monkeypatch.setenv("DATABASE_URL", migration_url.render_as_string(hide_password=False))
    db_session.rollback()
    command.downgrade(config, REVISION_0013)
    return config


def category_indexes(connection):
    rows = connection.execute(
        text(
            """
            SELECT idx.relname, idx.oid, pg_get_indexdef(idx.oid)
            FROM pg_index AS i
            JOIN pg_class AS idx ON idx.oid = i.indexrelid
            WHERE i.indrelid = 'categories'::regclass
            """
        )
    )
    return {name: (oid, definition) for name, oid, definition in rows if name in INDEXES}


def restore_original_0012_indexes(connection):
    # These were the definitions published by the first version of 0012.
    connection.execute(text("DROP INDEX uq_categories_root_normalized_name"))
    connection.execute(text("DROP INDEX uq_categories_child_parent_normalized_name"))
    connection.execute(
        text(
            "CREATE UNIQUE INDEX uq_categories_root_normalized_name ON categories "
            "(lower(btrim(name))) WHERE parent_id IS NULL"
        )
    )
    connection.execute(
        text(
            "CREATE UNIQUE INDEX uq_categories_child_parent_normalized_name ON categories "
            "(parent_id, lower(btrim(name))) WHERE parent_id IS NOT NULL"
        )
    )


@pytest.mark.parametrize("original_0012", [True, False], ids=["original-0012", "updated-0012"])
def test_0013_converges_from_both_0012_definitions(migration_config, original_0012):
    with test_engine.connect() as connection:
        expected = category_indexes(connection)
        assert expected.keys() == INDEXES
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == REVISION_0013

    command.downgrade(migration_config, REVISION_0012)
    category_id = uuid4()
    name = "\tR3 Retained Category\u00a0"
    with test_engine.begin() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == REVISION_0012
        assert category_indexes(connection) == expected
        if original_0012:
            restore_original_0012_indexes(connection)
        before = category_indexes(connection)
        connection.execute(INSERT_ROOT, {"id": category_id, "name": name, "slug": "r3-retained"})

    command.upgrade(migration_config, REVISION_0013)
    with test_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == REVISION_0013
        after = category_indexes(connection)
        assert {name: value[1] for name, value in after.items()} == {
            name: value[1] for name, value in expected.items()
        }
        if original_0012:
            assert all(after[name][0] != before[name][0] for name in INDEXES)
        else:
            assert after == before
        assert connection.scalar(
            text("SELECT name FROM categories WHERE id = :id"), {"id": category_id}
        ) == name


def test_0013_waits_for_category_writer_and_keeps_conflicting_data(migration_config):
    command.downgrade(migration_config, REVISION_0012)
    original_id, concurrent_id = uuid4(), uuid4()
    original_name, concurrent_name = "R3 Collision", "\tR3 Collision\n"
    with test_engine.begin() as connection:
        restore_original_0012_indexes(connection)
        old_indexes = category_indexes(connection)
        connection.execute(
            INSERT_ROOT, {"id": original_id, "name": original_name, "slug": "r3-first"}
        )

    dsn = make_url(TEST_DB_URL).set(drivername="postgresql").render_as_string(hide_password=False)
    try:
        with connect(dsn, autocommit=True) as observer, connect(dsn) as writer, ThreadPoolExecutor(1) as pool:
            writer.execute(
                "INSERT INTO categories (id, name, slug, is_active) VALUES (%s, %s, %s, true)",
                (concurrent_id, concurrent_name, "r3-second"),
            )
            migration = pool.submit(command.upgrade, migration_config, REVISION_0013)
            try:
                deadline = monotonic() + 10
                while monotonic() < deadline and not migration.done():
                    waiting = observer.execute(
                        """
                        SELECT EXISTS (
                            SELECT 1 FROM pg_locks AS l
                            JOIN pg_stat_activity AS a ON a.pid = l.pid
                            WHERE l.relation = 'categories'::regclass
                              AND l.mode = 'AccessExclusiveLock' AND NOT l.granted
                              AND a.application_name = %s
                              AND %s = ANY(pg_blocking_pids(a.pid))
                        )
                        """,
                        (MIGRATION_APPLICATION, writer.info.backend_pid),
                    ).fetchone()[0]
                    if waiting:
                        break
                    sleep(0.02)
                else:
                    pytest.fail("Migration did not wait for its category table lock")
                writer.commit()
            finally:
                writer.rollback()
            with pytest.raises(RuntimeError, match="parent=root, name='r3 collision', count=2"):
                migration.result(timeout=10)

        with test_engine.connect() as connection:
            assert connection.scalar(text("SELECT version_num FROM alembic_version")) == REVISION_0012
            assert category_indexes(connection) == old_indexes
            rows = connection.execute(
                text("SELECT id, name FROM categories WHERE id IN (:first, :second)"),
                {"first": original_id, "second": concurrent_id},
            )
            assert dict(rows.all()) == {original_id: original_name, concurrent_id: concurrent_name}
    finally:
        with test_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM categories WHERE id IN (:first, :second)"),
                {"first": original_id, "second": concurrent_id},
            )
        command.upgrade(migration_config, REVISION_0013)


def test_0013_refuses_a_repeatable_read_snapshot(migration_config):
    migration = ScriptDirectory.from_config(migration_config).get_revision(REVISION_0013).module
    with test_engine.connect() as connection:
        connection = connection.execution_options(isolation_level="REPEATABLE READ")
        with Operations.context(MigrationContext.configure(connection)):
            with pytest.raises(RuntimeError, match="Migration 0013 requires READ COMMITTED"):
                migration.upgrade()
