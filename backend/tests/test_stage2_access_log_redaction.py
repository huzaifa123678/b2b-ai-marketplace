"""Regression tests for Uvicorn access-log URL & query-parameter credential redaction.

Verifies structured URL parsing with fail-closed fallback for:
- Percent-encoded (single, full, and double-encoded) sensitive parameter names
- Credential values containing commas, quotes, brackets, braces, equals, and encoded delimiters
- Uncertain/malformed query strings (semicolons, invalid percent-encoding, keyless blobs, nested '?')
- Embedded secrets inside non-sensitive query values and URL fragments/userinfo
- Full preservation of normal Uvicorn AccessFormatter output and 5-tuple argument shape
"""

from io import StringIO
import logging

import pytest
from uvicorn.logging import AccessFormatter

from app.core.logging_config import SensitiveDataFilter


def _format_access_record(
    full_path: str,
    *,
    method: str = "GET",
    status_code: int = 200,
    client_addr: str = "127.0.0.1:54321",
    apply_filter_twice: bool = False,
) -> tuple[str, logging.LogRecord]:
    class StrictAccessHandler(logging.StreamHandler):
        def handleError(self, record: logging.LogRecord) -> None:
            raise RuntimeError("AccessFormatter failed to format the redacted access record") from None

    stream = StringIO()
    handler = StrictAccessHandler(stream)
    handler.setFormatter(
        AccessFormatter(
            fmt='%(levelprefix)s %(client_addr)s - "%(request_line)s" %(status_code)s',
            use_colors=True,
        )
    )
    log_filter = SensitiveDataFilter()
    handler.addFilter(log_filter)

    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=(client_addr, method, full_path, "1.1", status_code),
        exc_info=None,
    )
    if apply_filter_twice:
        log_filter.filter(record)
    handler.handle(record)
    return stream.getvalue(), record


@pytest.mark.parametrize(
    ("target", "leaked_markers", "expected_preserved"),
    [
        # Single, full, and double percent-encoded parameter names
        (
            "/api/v1/auth/login?%70assword=EncHead99&page=2",
            ["EncHead99"],
            ["/api/v1/auth/login", "page=2", "[REDACTED]"],
        ),
        (
            "/api/v1/auth/login?%70%61%73%73%77%6f%72%64=FullEncSecret88&sort_by=newest",
            ["FullEncSecret88"],
            ["/api/v1/auth/login", "sort_by=newest", "[REDACTED]"],
        ),
        (
            "/api/v1/auth/login?%2570assword=DoubleEncSecret77&page=1",
            ["DoubleEncSecret77"],
            ["/api/v1/auth/login", "page=1", "[REDACTED]"],
        ),
        (
            "/api/v1/products?access%5Ftoken=TokSecret66&api%2Dkey=KeySecret55&page=3",
            ["TokSecret66", "KeySecret55"],
            ["/api/v1/products", "page=3", "[REDACTED]"],
        ),
        # Punctuation and delimiter characters inside credential values (commas, quotes, brackets, equals)
        (
            "/api/v1/auth/login?password=CommaHead11,CommaTail22&page=4",
            ["CommaHead11", "CommaTail22"],
            ["/api/v1/auth/login", "page=4", "[REDACTED]"],
        ),
        (
            "/api/v1/auth/login?password=PartA'PartB\"PartC]PartD}PartE=PartF%2CPartG&sort_by=newest",
            ["PartA", "PartB", "PartC", "PartD", "PartE", "PartF", "PartG"],
            ["/api/v1/auth/login", "sort_by=newest", "[REDACTED]"],
        ),
        (
            "/api/v1/products?token=TokHead33,TokTail44.Mid/End&category_id=cat-1",
            ["TokHead33", "TokTail44", "Mid/End"],
            ["/api/v1/products", "category_id=cat-1", "[REDACTED]"],
        ),
        # Embedded secrets in non-sensitive query parameters, path segments, userinfo, and fragments
        (
            "/api/v1/marketplace/products?q=Bearer%20eyJhbGciOiJIUzI1NiJ9.SecretPayload.SecretSig&page=1",
            ["eyJhbGciOiJIUzI1NiJ9", "SecretPayload", "SecretSig"],
            ["/api/v1/marketplace/products", "page=1", "[REDACTED]"],
        ),
        (
            "/api/v1/marketplace/products?q=password%3DEmbeddedPass91&page=1",
            ["EmbeddedPass91"],
            ["/api/v1/marketplace/products", "page=1", "[REDACTED]"],
        ),
        (
            "/api/v1/marketplace/products?page=1#access_token=FragmentSecret92",
            ["FragmentSecret92"],
            ["/api/v1/marketplace/products", "page=1", "[REDACTED]"],
        ),
        (
            "http://user:ProxyPass93@example.com/api/v1/auth/login?%70assword=QueryPass94",
            ["ProxyPass93", "QueryPass94"],
            ["example.com/api/v1/auth/login", "[REDACTED]"],
        ),
        (
            "/api/v1/auth/login;password=MatrixSecret95",
            ["MatrixSecret95"],
            ["/api/v1/auth/login;[REDACTED]"],
        ),
        (
            "/api/v1/auth/Bearer%20TokPathHead96,TokPathTail97",
            ["TokPathHead96", "TokPathTail97"],
            ["/api/v1/auth/[REDACTED]"],
        ),
    ],
)
def test_access_log_redacts_encoded_names_punctuation_and_embedded_secrets(
    capsys: pytest.CaptureFixture[str],
    target: str,
    leaked_markers: list[str],
    expected_preserved: list[str],
) -> None:
    logged, record = _format_access_record(target, status_code=401)
    assert capsys.readouterr().err == ""
    assert isinstance(record.args, tuple) and len(record.args) == 5
    assert "127.0.0.1:54321" in logged
    assert "GET" in logged
    assert "401 Unauthorized" in logged
    for expected in expected_preserved:
        assert expected in logged
    for marker in leaked_markers:
        assert marker not in logged


@pytest.mark.parametrize(
    ("malformed_target", "leaked_markers"),
    [
        # Semicolon query delimiter
        ("/api/v1/auth/login?page=1;password=SemiSecret101", ["SemiSecret101"]),
        # Invalid percent-encoding or non-UTF-8 byte sequences in parameter name or value
        ("/api/v1/auth/login?%ZZ=InvalidPctSecret102", ["InvalidPctSecret102"]),
        ("/api/v1/auth/login?foo=%E0%A4%A&password=InvalidUtf8Secret103", ["InvalidUtf8Secret103"]),
        ("/api/v1/auth/login?foo=%FF%FE&password=InvalidBytesSecret107", ["InvalidBytesSecret107"]),
        # Percent-encoded CRLF / control characters
        ("/api/v1/auth/login?foo=bar%0d%0aForgedLine&password=CrLfSecret108", ["ForgedLine", "CrLfSecret108"]),
        # Keyless / unstructured query blob
        ("/api/v1/auth/login?RawSecretTokenWithoutEquals104", ["RawSecretTokenWithoutEquals104"]),
        # Empty parameter name
        ("/api/v1/auth/login?=EmptyNameSecret105", ["EmptyNameSecret105"]),
        # Nested '?' inside query string
        ("/api/v1/auth/login?a=1?password=NestedQSecret106", ["NestedQSecret106"]),
    ],
)
def test_access_log_fails_closed_for_malformed_or_uncertain_query_strings(
    capsys: pytest.CaptureFixture[str],
    malformed_target: str,
    leaked_markers: list[str],
) -> None:
    logged, record = _format_access_record(malformed_target, status_code=400)
    assert capsys.readouterr().err == ""
    assert isinstance(record.args, tuple) and len(record.args) == 5
    assert "/api/v1/auth/login?[REDACTED]" in logged
    assert "400 Bad Request" in logged
    for marker in leaked_markers:
        assert marker not in logged


def test_access_log_preserves_normal_marketplace_queries_and_is_idempotent(
    capsys: pytest.CaptureFixture[str],
) -> None:
    normal_target = "/api/v1/marketplace/products?q=100%25+ProBook+B2B+Laptop&sort_by=newest&page=1&page_size=9"
    logged, record = _format_access_record(
        normal_target,
        method="GET",
        status_code=200,
        apply_filter_twice=True,
    )
    assert capsys.readouterr().err == ""
    assert isinstance(record.args, tuple) and len(record.args) == 5
    assert record.args[2] == normal_target
    assert "127.0.0.1:54321" in logged
    assert f"GET {normal_target} HTTP/1.1" in logged
    assert "200 OK" in logged

    # Also verify double-filtering idempotency on redacted and fail-closed URLs
    logged_redacted, _ = _format_access_record(
        "/api/v1/auth/login?%70assword=DoublePass1,DoublePass2&page=2",
        status_code=401,
        apply_filter_twice=True,
    )
    assert "DoublePass1" not in logged_redacted and "DoublePass2" not in logged_redacted
    assert "page=2" in logged_redacted and "[REDACTED]" in logged_redacted

    logged_malformed, _ = _format_access_record(
        "/api/v1/auth/login?a=1;password=DoubleSemi3",
        status_code=400,
        apply_filter_twice=True,
    )
    assert "DoubleSemi3" not in logged_malformed
    assert "/api/v1/auth/login?[REDACTED]" in logged_malformed
