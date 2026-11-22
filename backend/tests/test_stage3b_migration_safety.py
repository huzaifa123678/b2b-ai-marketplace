"""Permanent Stage 3B migration 0008 safety regression tests:
- Non-public schema (`search_path=review_schema`) populated round-trip & cross-schema isolation
- Exact invitation identity (UUID + created_at/updated_at) preservation across 0008 -> 0007 -> 0008
- Deleted-reference safety, accepted agreement immutability, offline SQL execution & atomic rollback
"""

from datetime import date, timedelta
from io import StringIO
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect as sa_inspect, select, text, update
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Quotation, RFQ, RFQInvitedSupplier
from tests.conftest import TEST_DB_URL
from tests.test_stage3a_rfq import _create_product, _register_buyer, _register_supplier
from tests.test_stage3b_fix_round1_independent import (
    CompetingRfq,
    competing_rfq,  # noqa: F401
    invite,
    migration_config,  # noqa: F401
    quote,
    submit_competing_offers,
)
from tests.test_stage3b_quotations import _create_open_rfq


def _url_with_search_path(base_url: str, search_path: str) -> str:
    parts = urlsplit(base_url)
    params = dict(parse_qsl(parts.query))
    params["options"] = f"-csearch_path={search_path}"
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))


def _make_alembic_config(monkeypatch: pytest.MonkeyPatch, db_url: str) -> Config:
    backend = Path(__file__).resolve().parents[1]
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "alembic"))
    monkeypatch.setenv("DATABASE_URL", db_url)
    return cfg


def test_0008_round_trip_preserves_exact_invitation_identity_and_timestamps(
    client: TestClient,
    db_session: Session,
    competing_rfq: CompetingRfq,
    migration_config: Config,
) -> None:
    """Populated 0008 -> 0007 -> 0008 preserves exact UUIDs and timestamps for primary, quoted, and unquoted invitees."""
    rfq = competing_rfq
    primary_q_id, invitee_q_id = submit_competing_offers(client, rfq)
    unquoted_headers, unquoted_id = _register_supplier(client, "mig4-unquoted@example.com")
    assert invite(client, rfq, [unquoted_id], rfq.buyer).status_code == 200

    # Reject primary quote so invitee's PENDING quote stays active across downgrade
    assert client.post(f"/api/v1/buyer/quotations/{primary_q_id}/reject", headers=rfq.buyer).status_code == 200

    before_rows = {
        (row.rfq_id, row.supplier_id): (row.id, row.created_at, row.updated_at)
        for row in db_session.scalars(
            select(RFQInvitedSupplier).where(RFQInvitedSupplier.rfq_id == UUID(rfq.id))
        ).all()
    }
    assert set(before_rows.keys()) == {
        (UUID(rfq.id), UUID(rfq.primary_id)),
        (UUID(rfq.id), UUID(rfq.invitee_id)),
        (UUID(rfq.id), UUID(unquoted_id)),
    }

    db_session.rollback()
    try:
        command.downgrade(migration_config, "0007_stage3b_quotations")
    finally:
        command.upgrade(migration_config, "head")

    db_session.expire_all()
    after_rows = {
        (row.rfq_id, row.supplier_id): (row.id, row.created_at, row.updated_at)
        for row in db_session.scalars(
            select(RFQInvitedSupplier).where(RFQInvitedSupplier.rfq_id == UUID(rfq.id))
        ).all()
    }

    assert after_rows == before_rows, (
        "Original rfq_invited_suppliers UUIDs/timestamps were overwritten during 0008 round-trip:\n"
        f"before={before_rows}\nafter={after_rows}"
    )

    # Archive table must be removed and zero Alembic metadata drift must remain
    conn = db_session.connection()
    inspector = sa_inspect(conn)
    assert "rfq_invited_suppliers_0008_archive" not in inspector.get_table_names()

    ctx = MigrationContext.configure(conn, opts={"compare_type": True})
    stage3b_tables = {"quotations", "rfq_invited_suppliers"}
    diffs = [
        d
        for d in compare_metadata(ctx, Base.metadata)
        if any(
            getattr(getattr(part, "table", None), "name", None) in stage3b_tables
            or getattr(part, "name", None) in stage3b_tables
            for part in (d if isinstance(d, tuple) else (d,))
        )
    ]
    assert diffs == [], f"Unexpected schema drift after populated round-trip: {diffs}"

    # Verify retained invitee quotation and supplier RFQ access still work
    assert client.get(f"/api/v1/supplier/quotations/{invitee_q_id}", headers=rfq.invitee).json()["status"] == "PENDING"
    assert client.get(f"/api/v1/supplier/rfqs/{rfq.id}", headers=rfq.invitee).status_code == 200
    assert client.get(f"/api/v1/supplier/rfqs/{rfq.id}", headers=unquoted_headers).status_code == 200


def test_0008_round_trip_in_non_public_schema_preserves_invitations_and_isolates_public(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Populated 0008 -> 0007 -> 0008 inside search_path=review_schema preserves invitations, IDs, access, and isolates public."""
    assert "test" in TEST_DB_URL
    admin_engine = create_engine(TEST_DB_URL, pool_pre_ping=True, future=True)
    schema_name = "review_schema"
    bootstrap_url = _url_with_search_path(TEST_DB_URL, f"{schema_name},public")
    strict_schema_url = _url_with_search_path(TEST_DB_URL, schema_name)

    with admin_engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))
        # Create empty alembic_version inside review_schema so search_path=review_schema,public
        # tracks revisions independently of public.alembic_version during 0001..0008 bootstrap.
        conn.execute(
            text(
                f'CREATE TABLE "{schema_name}".alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)'
            )
        )
        # Sentinel table in public proves non-public migration never touches or drops public tables
        conn.execute(text("DROP TABLE IF EXISTS public.rfq_invited_suppliers_0008_archive"))
        conn.execute(
            text(
                """
                CREATE TABLE public.rfq_invited_suppliers_0008_archive (
                    sentinel_marker TEXT PRIMARY KEY
                )
                """
            )
        )
        conn.execute(
            text(
                "INSERT INTO public.rfq_invited_suppliers_0008_archive (sentinel_marker) VALUES ('keep-public-safe')"
            )
        )

    schema_engine = create_engine(strict_schema_url, pool_pre_ping=True, future=True)
    SchemaSessionLocal = sessionmaker(
        bind=schema_engine, autoflush=False, autocommit=False, expire_on_commit=False, class_=Session
    )

    def _override_schema_db():
        db = SchemaSessionLocal()
        try:
            yield db
        finally:
            db.close()

    original_overrides = dict(app.dependency_overrides)
    try:
        # 1) Bring isolated non-public schema up to head (using review_schema,public so btree_gist in public resolves on 0004)
        bootstrap_cfg = _make_alembic_config(monkeypatch, bootstrap_url)
        command.upgrade(bootstrap_cfg, "0008_stage3b_multi_supplier")

        # 2) Populate review_schema via live API endpoints scoped strictly to review_schema
        app.dependency_overrides[get_db] = _override_schema_db
        with TestClient(app) as schema_client:
            primary_h, primary_id = _register_supplier(schema_client, "nonpub.primary@example.com", "NonPub Primary")
            invitee_h, invitee_id = _register_supplier(schema_client, "nonpub.invitee@example.com", "NonPub Invitee")
            unquoted_h, unquoted_id = _register_supplier(schema_client, "nonpub.unquoted@example.com", "NonPub Unquoted")
            buyer_h, _ = _register_buyer(schema_client, "nonpub.buyer@example.com", "NonPub Buyer")
            product = _create_product(schema_client, primary_h)

            # RFQ 1: primary + quoted invitee + unquoted invitee
            rfq1 = _create_open_rfq(schema_client, buyer_h, product["id"])
            assert (
                schema_client.post(
                    f"/api/v1/buyer/rfqs/{rfq1['id']}/invite-suppliers",
                    headers=buyer_h,
                    json={"supplier_ids": [invitee_id, unquoted_id]},
                ).status_code
                == 200
            )
            q_primary = schema_client.post(
                f"/api/v1/supplier/rfqs/{rfq1['id']}/quotations",
                headers=primary_h,
                json={"quoted_quantity": 25, "unit_price_pkr": "1200.00", "delivery_lead_time_days": 5},
            )
            q_invitee = schema_client.post(
                f"/api/v1/supplier/rfqs/{rfq1['id']}/quotations",
                headers=invitee_h,
                json={"quoted_quantity": 25, "unit_price_pkr": "1150.00", "delivery_lead_time_days": 4},
            )
            assert (q_primary.status_code, q_invitee.status_code) == (201, 201)

            # RFQ 2: accepted agreement must remain byte-for-byte intact
            rfq2 = _create_open_rfq(schema_client, buyer_h, product["id"])
            q_acc_sub = schema_client.post(
                f"/api/v1/supplier/rfqs/{rfq2['id']}/quotations",
                headers=primary_h,
                json={"quoted_quantity": 25, "unit_price_pkr": "999.50", "delivery_lead_time_days": 3},
            ).json()
            accepted_before = schema_client.post(
                f"/api/v1/buyer/quotations/{q_acc_sub['id']}/accept",
                headers=buyer_h,
                json={"reason": "Frozen before non-public round-trip"},
            ).json()

            # Verify access before downgrade
            assert schema_client.get(f"/api/v1/supplier/rfqs/{rfq1['id']}", headers=invitee_h).status_code == 200
            assert schema_client.get(f"/api/v1/supplier/rfqs/{rfq1['id']}", headers=unquoted_h).status_code == 200

        with SchemaSessionLocal() as db:
            before_invitations = {
                (row.rfq_id, row.supplier_id): (row.id, row.created_at, row.updated_at)
                for row in db.scalars(
                    select(RFQInvitedSupplier).where(RFQInvitedSupplier.rfq_id == UUID(rfq1["id"]))
                ).all()
            }
            assert len(before_invitations) == 3

        # 3) Run 0008 -> 0007 -> 0008 strictly under search_path=review_schema (NO public on search_path!)
        strict_cfg = _make_alembic_config(monkeypatch, strict_schema_url)
        command.downgrade(strict_cfg, "0007_stage3b_quotations")

        with admin_engine.connect() as conn:
            # Archive must exist in review_schema during 0007 and sentinel in public must be untouched
            review_tables_at_0007 = sa_inspect(conn).get_table_names(schema=schema_name)
            assert "rfq_invited_suppliers_0008_archive" in review_tables_at_0007
            sentinel = conn.execute(
                text("SELECT sentinel_marker FROM public.rfq_invited_suppliers_0008_archive")
            ).scalar_one()
            assert sentinel == "keep-public-safe"

        command.upgrade(strict_cfg, "head")

        # 4) Verify exact preservation in review_schema, archive cleanup, and untouched public sentinel
        with admin_engine.connect() as conn:
            review_tables_after = sa_inspect(conn).get_table_names(schema=schema_name)
            assert "rfq_invited_suppliers_0008_archive" not in review_tables_after
            sentinel_after = conn.execute(
                text("SELECT sentinel_marker FROM public.rfq_invited_suppliers_0008_archive")
            ).scalar_one()
            assert sentinel_after == "keep-public-safe"

        with SchemaSessionLocal() as db:
            after_invitations = {
                (row.rfq_id, row.supplier_id): (row.id, row.created_at, row.updated_at)
                for row in db.scalars(
                    select(RFQInvitedSupplier).where(RFQInvitedSupplier.rfq_id == UUID(rfq1["id"]))
                ).all()
            }
            assert after_invitations == before_invitations

        with TestClient(app) as schema_client:
            owner_rfq1 = schema_client.get(f"/api/v1/buyer/rfqs/{rfq1['id']}", headers=buyer_h).json()
            assert set(owner_rfq1["eligible_supplier_ids"]) == {primary_id, invitee_id, unquoted_id}
            assert schema_client.get(f"/api/v1/supplier/rfqs/{rfq1['id']}", headers=invitee_h).status_code == 200
            assert schema_client.get(f"/api/v1/supplier/rfqs/{rfq1['id']}", headers=unquoted_h).status_code == 200
            accepted_after = schema_client.get(
                f"/api/v1/buyer/quotations/{q_acc_sub['id']}", headers=buyer_h
            ).json()
            assert accepted_after == accepted_before
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
        schema_engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
            conn.execute(text("DROP TABLE IF EXISTS public.rfq_invited_suppliers_0008_archive"))
        admin_engine.dispose()


def test_0008_deleted_rfq_reference_safety_and_offline_sql_execution(
    client: TestClient,
    db_session: Session,
    competing_rfq: CompetingRfq,
    migration_config: Config,
) -> None:
    """Deleted references during 0007 are skipped cleanly on re-upgrade, and offline downgrade SQL executes validly."""
    rfq = competing_rfq
    submit_competing_offers(client, rfq)

    # Create a second RFQ with an invited supplier that will be deleted while downgraded at 0007
    product = _create_product(client, rfq.primary, sku="MIG4-DEL-SKU")
    rfq_deleted = _create_open_rfq(client, rfq.buyer, product["id"])
    assert (
        client.post(
            f"/api/v1/buyer/rfqs/{rfq_deleted['id']}/invite-suppliers",
            headers=rfq.buyer,
            json={"supplier_ids": [rfq.invitee_id]},
        ).status_code
        == 200
    )

    surviving_before = {
        (row.rfq_id, row.supplier_id): (row.id, row.created_at, row.updated_at)
        for row in db_session.scalars(
            select(RFQInvitedSupplier).where(RFQInvitedSupplier.rfq_id == UUID(rfq.id))
        ).all()
    }

    db_session.rollback()
    try:
        command.downgrade(migration_config, "0007_stage3b_quotations")
        # Delete the second RFQ while at 0007 so its archived invitation points to a deleted rfq_id
        db_session.execute(text("DELETE FROM rfqs WHERE id = :rid"), {"rid": UUID(rfq_deleted["id"])})
        db_session.commit()
    finally:
        db_session.rollback()
        command.upgrade(migration_config, "head")

    db_session.expire_all()
    surviving_after = {
        (row.rfq_id, row.supplier_id): (row.id, row.created_at, row.updated_at)
        for row in db_session.scalars(
            select(RFQInvitedSupplier).where(RFQInvitedSupplier.rfq_id == UUID(rfq.id))
        ).all()
    }
    assert surviving_after == surviving_before
    deleted_after = db_session.scalars(
        select(RFQInvitedSupplier).where(RFQInvitedSupplier.rfq_id == UUID(rfq_deleted["id"]))
    ).all()
    assert deleted_after == []
    assert "rfq_invited_suppliers_0008_archive" not in sa_inspect(db_session.connection()).get_table_names()

    # Verify offline SQL generated for downgrade/upgrade avoids hardcoded `public.` schema references
    down_sql = StringIO()
    migration_config.output_buffer = down_sql
    command.downgrade(
        migration_config,
        "0008_stage3b_multi_supplier:0007_stage3b_quotations",
        sql=True,
    )
    up_sql = StringIO()
    migration_config.output_buffer = up_sql
    command.upgrade(
        migration_config,
        "0007_stage3b_quotations:0008_stage3b_multi_supplier",
        sql=True,
    )
    assert "public.rfq_invited_suppliers_0008_archive" not in up_sql.getvalue()
    assert "public.rfq_invited_suppliers_0008_archive" not in down_sql.getvalue()
    assert "RAISE EXCEPTION" in down_sql.getvalue()
    assert "COMMIT;" in down_sql.getvalue()
    assert "COMMIT;" in up_sql.getvalue()


def test_0008_offline_sql_executes_and_aborts_atomically_on_duplicate_accepted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Offline-generated downgrade/upgrade SQL executes cleanly in an isolated schema and aborts atomically on duplicate ACCEPTED rows."""
    assert "test" in TEST_DB_URL
    admin_engine = create_engine(TEST_DB_URL, pool_pre_ping=True, future=True)
    schema_name = "offline_exec_schema"
    bootstrap_url = _url_with_search_path(TEST_DB_URL, f"{schema_name},public")
    strict_schema_url = _url_with_search_path(TEST_DB_URL, schema_name)

    with admin_engine.begin() as conn:
        conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))
        conn.execute(
            text(
                f'CREATE TABLE "{schema_name}".alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)'
            )
        )

    schema_engine = create_engine(strict_schema_url, pool_pre_ping=True, future=True)
    SchemaSessionLocal = sessionmaker(
        bind=schema_engine, autoflush=False, autocommit=False, expire_on_commit=False, class_=Session
    )

    def _override_schema_db():
        db = SchemaSessionLocal()
        try:
            yield db
        finally:
            db.close()

    original_overrides = dict(app.dependency_overrides)
    try:
        bootstrap_cfg = _make_alembic_config(monkeypatch, bootstrap_url)
        command.upgrade(bootstrap_cfg, "0008_stage3b_multi_supplier")

        # Populate schema with primary + quoted invitee + unquoted invitee
        app.dependency_overrides[get_db] = _override_schema_db
        with TestClient(app) as schema_client:
            primary_h, _ = _register_supplier(schema_client, "off.primary@example.com", "Off Primary")
            invitee_h, invitee_id = _register_supplier(schema_client, "off.invitee@example.com", "Off Invitee")
            _, unquoted_id = _register_supplier(schema_client, "off.unquoted@example.com", "Off Unquoted")
            buyer_h, _ = _register_buyer(schema_client, "off.buyer@example.com", "Off Buyer")
            product = _create_product(schema_client, primary_h)
            rfq = _create_open_rfq(schema_client, buyer_h, product["id"])
            assert (
                schema_client.post(
                    f"/api/v1/buyer/rfqs/{rfq['id']}/invite-suppliers",
                    headers=buyer_h,
                    json={"supplier_ids": [invitee_id, unquoted_id]},
                ).status_code
                == 200
            )
            assert (
                schema_client.post(
                    f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
                    headers=primary_h,
                    json={"quoted_quantity": 25, "unit_price_pkr": "500.00", "delivery_lead_time_days": 5},
                ).status_code
                == 201
            )
            assert (
                schema_client.post(
                    f"/api/v1/supplier/rfqs/{rfq['id']}/quotations",
                    headers=invitee_h,
                    json={"quoted_quantity": 25, "unit_price_pkr": "480.00", "delivery_lead_time_days": 4},
                ).status_code
                == 201
            )

        with SchemaSessionLocal() as db:
            before_rows = {
                (row.rfq_id, row.supplier_id): (row.id, row.created_at, row.updated_at)
                for row in db.scalars(select(RFQInvitedSupplier)).all()
            }
            assert len(before_rows) == 3

        # Generate offline SQL for downgrade and upgrade, then execute both scripts directly via raw psycopg
        down_buf = StringIO()
        down_cfg = _make_alembic_config(monkeypatch, strict_schema_url)
        down_cfg.output_buffer = down_buf
        command.downgrade(down_cfg, "0008_stage3b_multi_supplier:0007_stage3b_quotations", sql=True)

        up_buf = StringIO()
        up_cfg = _make_alembic_config(monkeypatch, strict_schema_url)
        up_cfg.output_buffer = up_buf
        command.upgrade(up_cfg, "0007_stage3b_quotations:0008_stage3b_multi_supplier", sql=True)

        raw_conn = schema_engine.raw_connection()
        try:
            raw_conn.autocommit = True
            with raw_conn.cursor() as cur:
                cur.execute(down_buf.getvalue())
                cur.execute(up_buf.getvalue())
        finally:
            raw_conn.close()

        with SchemaSessionLocal() as db:
            after_rows = {
                (row.rfq_id, row.supplier_id): (row.id, row.created_at, row.updated_at)
                for row in db.scalars(select(RFQInvitedSupplier)).all()
            }
            assert after_rows == before_rows

        # Verify atomic rollback on failure: drop partial unique index temporarily to simulate corrupted duplicate ACCEPTED rows
        with schema_engine.begin() as conn:
            conn.execute(text("DROP INDEX ix_quotations_one_accepted_per_rfq"))
            conn.execute(text("UPDATE quotations SET status = 'ACCEPTED' WHERE rfq_id = :rid"), {"rid": UUID(rfq["id"])})

        strict_cfg = _make_alembic_config(monkeypatch, strict_schema_url)
        with pytest.raises(Exception, match="multiple ACCEPTED quotations exist"):
            command.downgrade(strict_cfg, "0007_stage3b_quotations")

        # Database must remain atomically at 0008 with rfq_invited_suppliers intact and no archive created
        with admin_engine.connect() as conn:
            rev = conn.execute(text(f'SELECT version_num FROM "{schema_name}".alembic_version')).scalar_one()
            assert rev == "0008_stage3b_multi_supplier"
            tables = sa_inspect(conn).get_table_names(schema=schema_name)
            assert "rfq_invited_suppliers" in tables
            assert "rfq_invited_suppliers_0008_archive" not in tables
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)
        schema_engine.dispose()
        with admin_engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))
        admin_engine.dispose()

