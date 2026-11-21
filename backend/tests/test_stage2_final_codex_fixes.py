"""Reproduction & regression tests for final Stage 2 Codex review findings.

Covers:
1. Concurrent overlapping product edits & pricing-tier replacements across independent PostgreSQL sessions.
2. Combined edit with duplicate SKU returning HTTP 409 (not 500) with full rollback.
3. Log redaction of JSON-encoded passwords containing escaped quotes, backslashes, and special chars.
4. Uvicorn formatter compatibility (`color_message` + tuple `args`) without `%s` placeholder corruption.
"""

from concurrent.futures import ThreadPoolExecutor
import json
import logging
import threading

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.logging_config import SensitiveDataFilter, redact_sensitive_text
from app.db.session import get_db
from app.main import app
from app.models import ProductPricingTier
from tests.conftest import TestingSessionLocal

CAT_ELECTRONICS = "10000000-0000-4000-8000-000000000001"
SUB_LAPTOPS = "10000000-0000-4000-8000-000000000101"


def _register_supplier(client: TestClient, email: str, company: str) -> dict[str, str]:
    res = client.post(
        "/api/v1/auth/register/supplier",
        json={
            "email": email,
            "password": "SupplierPassword123",
            "full_name": f"Rep {company}",
            "company_name": company,
            "business_type": "Manufacturer",
        },
    )
    assert res.status_code == 201
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _create_product(
    client: TestClient,
    headers: dict[str, str],
    *,
    name: str,
    sku: str | None = None,
) -> dict:
    res = client.post(
        "/api/v1/supplier/products",
        headers=headers,
        json={
            "name": name,
            "description": "Enterprise wholesale hardware for concurrency and conflict tests.",
            "category_id": CAT_ELECTRONICS,
            "subcategory_id": SUB_LAPTOPS,
            "sku": sku,
            "base_price_pkr": "25000.00",
            "min_order_quantity": 1,
            "available_quantity": 200,
            "low_stock_threshold": 15,
            "pricing_tiers": [
                {"min_quantity": 1, "max_quantity": 49, "unit_price_pkr": "25000.00"},
                {"min_quantity": 50, "max_quantity": None, "unit_price_pkr": "23000.00"},
            ],
        },
    )
    assert res.status_code == 201, res.text
    return res.json()


def _assert_tiers_valid_and_non_overlapping(tiers: list[ProductPricingTier]) -> None:
    ordered = sorted(tiers, key=lambda t: t.min_quantity)
    assert len(ordered) >= 1
    prev: ProductPricingTier | None = None
    for tier in ordered:
        if prev is not None:
            assert prev.max_quantity is not None, (
                f"Found multiple tiers after open-ended tier {prev.min_quantity}+: "
                f"{[(t.min_quantity, t.max_quantity) for t in ordered]}"
            )
            assert tier.min_quantity > prev.max_quantity, (
                f"Found overlapping persisted tiers: {prev.min_quantity}-{prev.max_quantity} "
                f"and {tier.min_quantity}-{tier.max_quantity}"
            )
        prev = tier


def test_concurrent_product_updates_never_persist_overlapping_pricing_tiers(
    client: TestClient,
) -> None:
    """Two simultaneous product PUTs with different open-ended tier sets must serialize cleanly."""
    sup_headers = _register_supplier(client, "sup.conctier@example.com", "ConcTier Co")
    product = _create_product(client, sup_headers, name="Concurrent Pricing Laptop")
    pid = product["id"]

    # Two independently valid open-ended tier payloads that would overlap if merged
    payload_a = {
        "name": "Concurrent Edit A",
        "available_quantity": 180,
        "pricing_tiers": [
            {"min_quantity": 10, "max_quantity": None, "unit_price_pkr": "24000.00"},
        ],
    }
    payload_b = {
        "name": "Concurrent Edit B",
        "available_quantity": 160,
        "pricing_tiers": [
            {"min_quantity": 20, "max_quantity": None, "unit_price_pkr": "21500.00"},
        ],
    }

    def _per_request_db():
        s = TestingSessionLocal()
        try:
            yield s
        finally:
            s.close()

    prev_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _per_request_db
    try:
        # Repeat across multiple concurrent waves to reliably catch race conditions
        for _ in range(5):
            barrier = threading.Barrier(2)

            def _send_put(body: dict) -> int:
                with TestClient(app) as worker_client:
                    barrier.wait()
                    resp = worker_client.put(
                        f"/api/v1/supplier/products/{pid}",
                        headers=sup_headers,
                        json=body,
                    )
                    return resp.status_code

            with ThreadPoolExecutor(max_workers=2) as pool:
                fut_a = pool.submit(_send_put, payload_a)
                fut_b = pool.submit(_send_put, payload_b)
                status_a, status_b = fut_a.result(), fut_b.result()

            assert status_a == 200
            assert status_b == 200

            # Fresh independent session must NEVER observe mutually overlapping tiers
            with TestingSessionLocal() as verify_db:
                persisted = list(
                    verify_db.scalars(
                        select(ProductPricingTier)
                        .where(ProductPricingTier.product_id == pid)
                        .order_by(ProductPricingTier.min_quantity.asc())
                    ).all()
                )
                _assert_tiers_valid_and_non_overlapping(persisted)
                assert len(persisted) == 1
                assert persisted[0].min_quantity in (10, 20)
    finally:
        if prev_override is not None:
            app.dependency_overrides[get_db] = prev_override


def test_concurrent_standalone_tier_replacements_serialize_cleanly(
    client: TestClient,
) -> None:
    """Simultaneous calls to PUT /pricing-tiers must never merge overlapping ranges."""
    sup_headers = _register_supplier(client, "sup.conctier2@example.com", "ConcTier Two")
    pid = _create_product(client, sup_headers, name="Standalone Tier Laptop")["id"]

    tiers_a = {
        "tiers": [
            {"min_quantity": 1, "max_quantity": 29, "unit_price_pkr": "25000.00"},
            {"min_quantity": 30, "max_quantity": None, "unit_price_pkr": "22500.00"},
        ]
    }
    tiers_b = {
        "tiers": [
            {"min_quantity": 5, "max_quantity": 59, "unit_price_pkr": "24500.00"},
            {"min_quantity": 60, "max_quantity": None, "unit_price_pkr": "20500.00"},
        ]
    }

    def _per_request_db():
        s = TestingSessionLocal()
        try:
            yield s
        finally:
            s.close()

    prev_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = _per_request_db
    try:
        for _ in range(5):
            barrier = threading.Barrier(2)

            def _replace(body: dict) -> int:
                with TestClient(app) as worker_client:
                    barrier.wait()
                    r = worker_client.put(
                        f"/api/v1/supplier/products/{pid}/pricing-tiers",
                        headers=sup_headers,
                        json=body,
                    )
                    return r.status_code

            with ThreadPoolExecutor(max_workers=2) as pool:
                fa = pool.submit(_replace, tiers_a)
                fb = pool.submit(_replace, tiers_b)
                assert fa.result() == 200
                assert fb.result() == 200

            with TestingSessionLocal() as verify_db:
                persisted = list(
                    verify_db.scalars(
                        select(ProductPricingTier)
                        .where(ProductPricingTier.product_id == pid)
                        .order_by(ProductPricingTier.min_quantity.asc())
                    ).all()
                )
                _assert_tiers_valid_and_non_overlapping(persisted)
                assert len(persisted) == 2
    finally:
        if prev_override is not None:
            app.dependency_overrides[get_db] = prev_override


def test_combined_edit_with_duplicate_sku_returns_409_and_rolls_back_all_changes(
    client: TestClient,
) -> None:
    sup_headers = _register_supplier(client, "sup.dupsku@example.com", "DupSKU Co")
    _create_product(client, sup_headers, name="Product One", sku="SKU-TAKEN-01")
    prod_two = _create_product(client, sup_headers, name="Product Two", sku="SKU-ORIG-02")
    pid = prod_two["id"]

    # Combined edit: duplicate SKU + new name + new stock + new tiers -> MUST return 409 (not 500)
    conflict = client.put(
        f"/api/v1/supplier/products/{pid}",
        headers=sup_headers,
        json={
            "name": "Should Roll Back Completely",
            "sku": "SKU-TAKEN-01",
            "available_quantity": 5,
            "pricing_tiers": [
                {"min_quantity": 1, "max_quantity": None, "unit_price_pkr": "19000.00"},
            ],
        },
    )
    assert conflict.status_code == 409

    # Verify original product, stock, and tiers are untouched
    after = client.get(f"/api/v1/supplier/products/{pid}", headers=sup_headers).json()
    assert after["name"] == "Product Two"
    assert after["sku"] == "SKU-ORIG-02"
    assert after["inventory"]["available_quantity"] == 200
    assert len(after["pricing_tiers"]) == 2


def test_log_redactor_scrubs_json_escaped_quotes_backslashes_and_special_chars() -> None:
    # Password containing double quotes, backslashes, spaces, colons, single quotes
    tricky_pw = 'Alpha"LeakSuffix99\\Tail\'End:123 !@#'
    json_payload = json.dumps({"email": "user@example.com", "password": tricky_pw})
    scrubbed_json = redact_sensitive_text(json_payload)

    assert "Alpha" not in scrubbed_json
    assert "LeakSuffix99" not in scrubbed_json
    assert "Tail" not in scrubbed_json
    assert "End:123" not in scrubbed_json
    assert "user@example.com" in scrubbed_json

    # Single-quoted string with escaped single quote and backslash
    single_quoted_log = r"auth payload password='Single\'LeakPart\\Suffix88' status=401"
    scrubbed_sq = redact_sensitive_text(single_quoted_log)
    assert "Single" not in scrubbed_sq
    assert "LeakPart" not in scrubbed_sq
    assert "Suffix88" not in scrubbed_sq
    assert "status=401" in scrubbed_sq

    # Verify through a real configured logging handler
    captured: list[str] = []

    class _Sink(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            captured.append(self.format(record))

    handler = _Sink()
    handler.addFilter(SensitiveDataFilter())
    logger = logging.getLogger("test.escaped.redaction")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    logger.addHandler(handler)
    try:
        logger.warning("Failed payload=%s", json_payload)
    finally:
        logger.removeHandler(handler)

    assert len(captured) == 1
    assert "LeakSuffix99" not in captured[0]
    assert "Tail" not in captured[0]


def test_uvicorn_color_message_does_not_leak_format_placeholders() -> None:
    """SensitiveDataFilter must keep Uvicorn's color_message & args synchronized."""
    log_filter = SensitiveDataFilter()
    record = logging.LogRecord(
        name="uvicorn.error",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Uvicorn running on %s://%s:%d (Press CTRL+C to quit)",
        args=("http", "127.0.0.1", 8000),
        exc_info=None,
    )
    record.color_message = "Uvicorn running on \x1b[1m%s://%s:%d\x1b[0m (Press CTRL+C to quit)"

    assert log_filter.filter(record) is True
    formatted_default = record.getMessage()
    formatted_color = record.color_message % record.args
    assert "%s" not in formatted_default
    assert "%d" not in formatted_default
    assert "http://127.0.0.1:8000" in formatted_default
    assert "%s" not in formatted_color
    assert "%d" not in formatted_color
    assert "http://127.0.0.1:8000" in formatted_color


def test_postgres_exclusion_constraint_blocks_overlapping_tiers_at_database_level(
    client: TestClient,
    db_session: Session,
) -> None:
    """PostgreSQL GiST exclusion constraint physically blocks overlapping tiers even on raw inserts."""
    from decimal import Decimal
    from uuid import UUID
    import pytest
    from sqlalchemy.exc import IntegrityError

    sup_headers = _register_supplier(client, "sup.excl@example.com", "Excl Guard Co")
    pid = UUID(_create_product(client, sup_headers, name="DB Guarded Laptop")["id"])

    # Existing tiers are [1..49] and [50..∞); inserting [25..75] MUST raise IntegrityError in PostgreSQL
    db_session.add(
        ProductPricingTier(
            product_id=pid,
            min_quantity=25,
            max_quantity=75,
            unit_price_pkr=Decimal("24000.00"),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_uvicorn_error_formatter_redacts_ansi_and_never_leaks_to_fallback_stderr(
    capsys,
) -> None:
    """Uvicorn DefaultFormatter must never leak secrets via ANSI color_message or fallback handleError."""
    from io import StringIO
    from uvicorn.logging import DefaultFormatter

    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(DefaultFormatter(fmt="%(levelprefix)s %(message)s", use_colors=True))
    handler.addFilter(SensitiveDataFilter())

    # 1. Valid record with ANSI styling around a separate password argument
    secret_encoded = json.dumps('AnsiStart"AnsiTail\\end%s')
    rec_ok = logging.LogRecord(
        name="uvicorn.error",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg='Auth {"password": %s} status=%d',
        args=(secret_encoded, 401),
        exc_info=None,
    )
    rec_ok.color_message = 'Auth {"password": \x1b[1m%s\x1b[0m} status=\x1b[31m%d\x1b[0m'
    handler.handle(rec_ok)

    # 2. Malformed format string with secret positional argument must NEVER fall back to printing raw args
    rec_bad = logging.LogRecord(
        name="uvicorn.error",
        level=logging.ERROR,
        pathname=__file__,
        lineno=2,
        msg='Broken status=%d {"password": %s}',
        args=("not-an-int", '"FallbackLeakSecret99"'),
        exc_info=None,
    )
    rec_bad.color_message = rec_bad.msg
    handler.handle(rec_bad)

    # 3. Idempotent double filtering with literal %s must not raise formatting errors
    rec_double = logging.LogRecord(
        name="uvicorn.error",
        level=logging.INFO,
        pathname=__file__,
        lineno=3,
        msg="Literal %%s user=%(user)s sent %(password)s",
        args={"user": "alice", "password": "DictSecretValue77"},
        exc_info=None,
    )
    rec_double.color_message = rec_double.msg
    SensitiveDataFilter().filter(rec_double)
    handler.handle(rec_double)

    captured_err = capsys.readouterr().err
    logged = stream.getvalue()

    assert captured_err == ""
    assert "401" in logged
    assert "[REDACTED]" in logged
    assert "AnsiStart" not in logged and "AnsiTail" not in logged
    assert "FallbackLeakSecret99" not in logged and "FallbackLeakSecret99" not in captured_err
    assert "DictSecretValue77" not in logged
    assert "alice" in logged


def test_uvicorn_access_formatter_preserves_tuple_shape_and_strips_query_string(
    capsys,
) -> None:
    """Uvicorn AccessFormatter requires a 5-tuple args shape and strips all URL query strings.

    Updated under the systematic HTTP access-log security policy: query strings are
    removed unconditionally instead of partially retained with per-parameter redaction.
    """
    from io import StringIO
    from uvicorn.logging import AccessFormatter

    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(
        AccessFormatter(
            fmt='%(levelprefix)s %(client_addr)s - "%(request_line)s" %(status_code)s',
            use_colors=True,
        )
    )
    handler.addFilter(SensitiveDataFilter())

    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=(
            "127.0.0.1:54321",
            "GET",
            "/api/v1/auth/login?password=QuerySecret99&token=QueryTok88",
            "1.1",
            401,
        ),
        exc_info=None,
    )
    handler.handle(record)

    captured_err = capsys.readouterr().err
    logged = stream.getvalue()

    assert captured_err == ""
    assert "127.0.0.1:54321" in logged
    assert "GET /api/v1/auth/login HTTP/1.1" in logged
    assert "401 Unauthorized" in logged
    assert "?" not in logged
    assert "QuerySecret99" not in logged
    assert "QueryTok88" not in logged
