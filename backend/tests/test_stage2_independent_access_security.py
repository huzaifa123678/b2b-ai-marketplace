"""Independent regression checks for credentials in Uvicorn access logs."""

from io import StringIO
import logging
from urllib.parse import quote, urlencode

import pytest
from uvicorn.logging import AccessFormatter
from uvicorn.protocols.utils import get_path_with_query_string

from app.core.logging_config import SensitiveDataFilter


def _make_query(case: str, marker: str) -> str:
    if case == "decode_budget":
        encoded_key = "%70assword"
        for _ in range(3):
            encoded_key = quote(encoded_key, safe="")
        return f"{encoded_key}={marker}"
    return urlencode({"q": f"pwd={marker}"})


@pytest.mark.parametrize("case", ["decode_budget", "embedded_alias"])
def test_access_formatter_does_not_log_encoded_credentials(case: str, capsys) -> None:
    marker = "SyntheticAccessCredential"
    scope = {
        "path": "/api/v1/health",
        "raw_path": b"/api/v1/health",
        "query_string": _make_query(case, marker).encode("ascii"),
    }
    output = StringIO()
    handler = logging.StreamHandler(output)
    handler.setFormatter(
        AccessFormatter(fmt='%(client_addr)s "%(request_line)s" %(status_code)s')
    )
    handler.addFilter(SensitiveDataFilter())
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:10000", "GET", get_path_with_query_string(scope), "1.1", 200),
        None,
    )

    handler.handle(record)

    assert capsys.readouterr().err == ""
    logged = output.getvalue()
    assert "GET /api/v1/health" in logged
    assert "200 OK" in logged
    assert marker not in logged, "The access log retained a synthetic credential"
