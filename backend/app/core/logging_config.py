"""Systematic, allowlist-first security logging for FastAPI and Uvicorn.

Security Policy
---------------
1. HTTP Access Logs NEVER retain URL query strings (`?...`), fragments (`#...`),
   URL userinfo (`user:pass@host`), or path matrix parameters (`;...`). Only the
   HTTP method, sanitized URL path, response status, and timing (when recorded by
   middleware) are logged.
2. Application audit and diagnostic logs use `log_structured_event()` with an
   explicit field allowlist (`ALLOWED_STRUCTURED_LOG_FIELDS`). Passwords, tokens,
   Authorization headers, query strings, and HTTP request/response bodies are
   never emitted.
3. Defense-in-depth `SensitiveDataFilter` is attached consistently to root, `app`,
   `fastapi`, `uvicorn`, `uvicorn.error`, and `uvicorn.access` loggers and all of
   their handlers:
   - Standard 5-tuple `uvicorn.access` records keep the exact 5-tuple shape
     required by `AccessFormatter` with `full_path` reduced strictly to a
     sanitized query-free path (`sanitize_access_path`).
   - All other log records render `msg` and optional `color_message` before
     scrubbing, pre-format and scrub `exc_info` into `exc_text`, and ALWAYS clear
     `record.args = ()` so logging/formatting failures can never print raw
     credential arguments to stderr.
4. `SafeStreamHandler` suppresses raw `record.msg` / `record.args` dumps if a
   stream or formatter error ever occurs.
"""

from __future__ import annotations

from collections.abc import Mapping
import json
import logging
import re
import sys
import traceback
from typing import Any
from urllib.parse import unquote_to_bytes, urlsplit, urlunsplit

from sqlalchemy.exc import SQLAlchemyError, StatementError

# Explicit allowlist of safe structured log fields for application events.
ALLOWED_STRUCTURED_LOG_FIELDS: frozenset[str] = frozenset(
    {
        "event",
        "method",
        "path",
        "route",
        "status_code",
        "duration_ms",
        "user_id",
        "role",
        "outcome",
        "reason",
        "fields",
        "client_ip",
        "retry_after_seconds",
        "rfq_id",
        "quotation_id",
        "order_id",
    }
)

_SENSITIVE_KEYS = (
    r"password_hash|password|passwd|passphrase|pwd|access_token|refresh_token|"
    r"jwt_secret_key|secret|authorization|api_key|apikey|token"
)

_SENSITIVE_KEY_EXACT_RE = re.compile(rf"^(?:{_SENSITIVE_KEYS})$", re.IGNORECASE)
_ANSI_SGR = r"(?:\x1b\[[0-9;]*m)*"
_INVALID_PCT_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_VALID_PCT_RE = re.compile(r"%[0-9A-Fa-f]{2}")
_JWT_TOKEN_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b")
_PASSWORD_HASH_RE = re.compile(
    r"(?:\$argon2(?:id|i|d)\$[^\s\"',}\]]+|\$2[aby]\$\d{2}\$[^\s\"',}\]]+)"
)
_URL_WITH_QUERY_OR_FRAGMENT_RE = re.compile(
    r"(?:https?://[^\s\"'<>]*[?#@;][^\s\"'<>]*|(?:^|(?<=[\s\"'(]))/[^\s\"'<>]*[?#;][^\s\"'<>]*)"
)

_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Password hashes (Argon2 / bcrypt) anywhere in free text
    (
        _PASSWORD_HASH_RE,
        "[REDACTED]",
    ),
    # Escape-aware double-quoted values for sensitive keys (handles \", \\, whitespace, ANSI, JSON)
    (
        re.compile(
            rf'((?:["\']?(?:{_SENSITIVE_KEYS})["\']?){_ANSI_SGR}\s*[:=]\s*{_ANSI_SGR})"(?:\\.|[^"\\])*"',
            re.IGNORECASE | re.DOTALL,
        ),
        r'\1"[REDACTED]"',
    ),
    # Escape-aware single-quoted values for sensitive keys (handles \', \\, whitespace, ANSI)
    (
        re.compile(
            rf"((?:[\"']?(?:{_SENSITIVE_KEYS})[\"']?){_ANSI_SGR}\s*[:=]\s*{_ANSI_SGR})'(?:\\.|[^'\\])*'",
            re.IGNORECASE | re.DOTALL,
        ),
        r"\1'[REDACTED]'",
    ),
    # Bearer JWT or opaque bearer tokens (inside quotes or unquoted)
    (
        re.compile(rf"(Bearer\s+{_ANSI_SGR})[^\s\"',}}\]]+", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    # Bare JWT tokens anywhere in free text
    (
        _JWT_TOKEN_RE,
        "[REDACTED]",
    ),
    # Unquoted values for sensitive keys
    (
        re.compile(
            rf'((?:["\']?(?:{_SENSITIVE_KEYS})["\']?){_ANSI_SGR}\s*[:=]\s*{_ANSI_SGR})([^\s"\',}}\]]+)',
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
]


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def _has_control_or_whitespace(text: str) -> bool:
    return any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def _redact_free_text(text: str) -> str:
    redacted = text
    for pattern, replacement in _REDACTION_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def _strict_decode_path_segment(segment: str, *, max_passes: int = 3) -> str | None:
    """Strictly validate and percent-decode a URL path segment.

    Returns None (fail closed) on malformed percent-encoding, invalid UTF-8,
    decoded control characters, or unresolved nested percent-encoding remaining
    after the pass budget is exhausted.
    """
    if _INVALID_PCT_RE.search(segment):
        return None
    try:
        current = unquote_to_bytes(segment).decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None
    if _has_control_chars(current):
        return None

    for _ in range(max_passes - 1):
        if not _VALID_PCT_RE.search(current):
            return current
        if _INVALID_PCT_RE.search(current):
            return current
        try:
            decoded = unquote_to_bytes(current).decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            return None
        if _has_control_chars(decoded):
            return None
        if decoded == current:
            return current
        current = decoded

    # Fail closed if still percent-encoded after exhausting the decode budget.
    if _VALID_PCT_RE.search(current):
        return None
    return current


def _sanitize_path_only(raw_path: str) -> str:
    """Sanitize a URL path without query/fragment, redacting malformed or secret-bearing segments."""
    # Strip any matrix parameters (e.g. /login;password=secret -> /login)
    cleaned = raw_path.split(";", 1)[0]
    if not cleaned:
        return "/"

    sanitized_segments: list[str] = []
    for seg in cleaned.split("/"):
        if not seg:
            sanitized_segments.append("")
            continue
        decoded = _strict_decode_path_segment(seg)
        if decoded is None or _redact_free_text(decoded) != decoded:
            sanitized_segments.append("[REDACTED]")
        else:
            sanitized_segments.append(seg)
    result = "/".join(sanitized_segments)
    return result or "/"


def sanitize_access_path(raw_target: str) -> str:
    """Return ONLY the sanitized URL path for HTTP access logs.

    Unconditionally strips query strings, fragments, URL userinfo, and matrix
    parameters so credentials in URL queries can never appear in access logs.
    """
    if not raw_target or _has_control_or_whitespace(raw_target):
        return "/[REDACTED]"
    try:
        parts = urlsplit(raw_target)
    except ValueError:
        return "/[REDACTED]"
    return _sanitize_path_only(parts.path)


def sanitize_url_for_logs(raw_url: str) -> str:
    """Strip userinfo, query strings, fragments, and matrix params from a URL in free-text logs."""
    if not raw_url or _has_control_or_whitespace(raw_url):
        return "[REDACTED]"
    try:
        parts = urlsplit(raw_url)
    except ValueError:
        return "[REDACTED]"

    netloc = parts.netloc
    if "@" in netloc:
        _, hostport = netloc.rsplit("@", 1)
        netloc = hostport

    safe_path = _sanitize_path_only(parts.path) if parts.path else ""
    return urlunsplit((parts.scheme, netloc, safe_path, "", ""))


def redact_sensitive_text(text: str) -> str:
    """Defense-in-depth scrubber for free-text log strings and exception messages."""
    url_scrubbed = _URL_WITH_QUERY_OR_FRAGMENT_RE.sub(
        lambda match: sanitize_url_for_logs(match.group(0)),
        text,
    )
    return _redact_free_text(url_scrubbed)


def _sanitize_structured_value(key: str, value: Any) -> Any:
    if key == "path" and isinstance(value, str):
        return sanitize_access_path(value)
    if isinstance(value, str):
        cleaned = re.sub(r"[\x00-\x1f\x7f]+", " ", value).strip()
        return redact_sensitive_text(cleaned)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_sanitize_structured_value(key, item) for item in value]
    return redact_sensitive_text(re.sub(r"[\x00-\x1f\x7f]+", " ", str(value)))


def format_structured_event(event: str, **fields: Any) -> str:
    """Serialize a structured JSON log payload containing ONLY allowlisted fields."""
    payload: dict[str, Any] = {"event": _sanitize_structured_value("event", event)}
    for key, value in fields.items():
        if key not in ALLOWED_STRUCTURED_LOG_FIELDS or key == "event":
            continue
        payload[key] = _sanitize_structured_value(key, value)
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=True)


def log_structured_event(
    logger_obj: logging.Logger,
    level: int,
    event: str,
    **fields: Any,
) -> None:
    """Emit a safe, allowlisted structured log event with zero raw format arguments."""
    logger_obj.log(level, format_structured_event(event, **fields))


def _scrub_mapping_args(args: Mapping[Any, Any]) -> dict[Any, Any]:
    return {
        k: (
            "[REDACTED]"
            if _SENSITIVE_KEY_EXACT_RE.match(str(k))
            else (redact_sensitive_text(v) if isinstance(v, str) else v)
        )
        for k, v in args.items()
    }


def _render_template(template: Any, args: Any) -> str:
    text = str(template)
    if args:
        return text % args
    return text


def _is_uvicorn_access_record(record: logging.LogRecord) -> bool:
    """Return True only for standard 5-tuple uvicorn.access records unpacked by AccessFormatter."""
    return (
        record.name == "uvicorn.access"
        and isinstance(record.args, tuple)
        and len(record.args) == 5
        and isinstance(record.msg, str)
        and _redact_free_text(record.msg) == record.msg
    )


class SafeStreamHandler(logging.StreamHandler):
    """StreamHandler whose handleError never prints raw record.msg or record.args to stderr."""

    def handleError(self, record: logging.LogRecord) -> None:
        if logging.raiseExceptions and sys.stderr:
            try:
                sys.stderr.write(
                    "Logging formatting error suppressed to protect sensitive fields.\n"
                )
            except OSError:
                pass


def _iter_exception_chain(exc: BaseException | None) -> list[BaseException]:
    """Walk an exception graph across __cause__, __context__, and nested BaseExceptionGroups."""
    chain: list[BaseException] = []
    visited: set[int] = set()
    stack: list[BaseException | None] = [exc]
    while stack:
        current = stack.pop()
        if current is None or id(current) in visited:
            continue
        visited.add(id(current))
        chain.append(current)
        if isinstance(current, BaseExceptionGroup):
            for sub_exc in reversed(current.exceptions):
                stack.append(sub_exc)
        if current.__context__ is not None:
            stack.append(current.__context__)
        if current.__cause__ is not None:
            stack.append(current.__cause__)
    return chain


def _format_safe_database_exception(exc_value: BaseException) -> str:
    """Emit ONLY trusted diagnostic metadata for SQLAlchemy/DB errors (never SQL or bound params)."""
    chain = _iter_exception_chain(exc_value)
    class_chain = [f"{type(item).__module__}.{type(item).__qualname__}" for item in chain]

    sa_code: str | None = None
    sqlstate: str | None = None
    for item in chain:
        if isinstance(item, StatementError):
            code = getattr(item, "code", None)
            if isinstance(code, str) and code:
                sa_code = sa_code or code
            orig = getattr(item, "orig", None)
            if orig is not None:
                state = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
                if isinstance(state, str) and state:
                    sqlstate = sqlstate or state
        elif isinstance(item, SQLAlchemyError):
            code = getattr(item, "code", None)
            if isinstance(code, str) and code:
                sa_code = sa_code or code

    diagnostic = {
        "event": "database_exception",
        "exception_chain": class_chain,
        "sqlalchemy_code": sa_code,
        "sqlstate": sqlstate,
        "detail": "SQL statement and bound parameters omitted for security.",
    }
    return json.dumps(diagnostic, separators=(",", ":"), ensure_ascii=True)


def _format_redacted_exc_info(exc_info: Any) -> str:
    """Safely format record.exc_info, redacting DB parameters and credentials."""
    if not isinstance(exc_info, tuple) or len(exc_info) != 3:
        return "Exception traceback suppressed during safe redaction."
    exc_type, exc_value, exc_tb = exc_info
    if isinstance(exc_value, BaseException):
        chain = _iter_exception_chain(exc_value)
        if any(isinstance(item, SQLAlchemyError) for item in chain):
            return _format_safe_database_exception(exc_value)
    formatted_exc = "".join(traceback.format_exception(exc_type, exc_value, exc_tb)).rstrip("\n")
    return redact_sensitive_text(formatted_exc)


class SensitiveDataFilter(logging.Filter):
    """Defense-in-depth filter enforcing query-free access logs and safe credential scrubbing."""

    def filter(self, record: logging.LogRecord) -> bool:
        # 1. Standard 5-tuple Uvicorn access records: preserve tuple shape for AccessFormatter,
        #    strip query strings/fragments/userinfo/matrix params completely from full_path.
        if _is_uvicorn_access_record(record):
            client_addr, method, full_path, http_version, status_code = record.args
            record.args = (
                redact_sensitive_text(client_addr) if isinstance(client_addr, str) else client_addr,
                redact_sensitive_text(method) if isinstance(method, str) else method,
                sanitize_access_path(full_path) if isinstance(full_path, str) else full_path,
                redact_sensitive_text(http_version) if isinstance(http_version, str) else http_version,
                redact_sensitive_text(status_code) if isinstance(status_code, str) else status_code,
            )
            color_msg = record.__dict__.get("color_message")
            if isinstance(color_msg, str) and _redact_free_text(color_msg) != color_msg:
                record.color_message = record.msg
            return True

        # 2. All other records (including uvicorn, uvicorn.error, fastapi, app, root):
        #    render and redact message + color_message + exc_info, then clear raw args.
        original_args = record.args
        render_args = (
            _scrub_mapping_args(original_args)
            if isinstance(original_args, Mapping)
            else original_args
        )

        try:
            rendered_msg = _render_template(record.msg, render_args)
        except Exception:
            rendered_msg = str(record.msg)
        scrubbed_msg = redact_sensitive_text(rendered_msg)

        if "color_message" in record.__dict__ and isinstance(record.__dict__["color_message"], str):
            try:
                rendered_color = _render_template(record.__dict__["color_message"], render_args)
                scrubbed_color = redact_sensitive_text(rendered_color)
            except Exception:
                scrubbed_color = scrubbed_msg
            record.color_message = scrubbed_color

        if record.exc_info:
            try:
                record.exc_text = _format_redacted_exc_info(record.exc_info)
            except Exception:
                record.exc_text = "Exception traceback suppressed during safe redaction."
            record.exc_info = None
        elif isinstance(record.exc_text, str) and record.exc_text:
            record.exc_text = redact_sensitive_text(record.exc_text)

        record.msg = scrubbed_msg
        record.args = ()
        return True


def install_sensitive_filter(target_logger: logging.Logger | None = None) -> None:
    """Attach SensitiveDataFilter to the target logger and all of its handlers."""
    logger_obj = target_logger or logging.getLogger()
    logger_obj.disabled = False
    if not any(isinstance(f, SensitiveDataFilter) for f in logger_obj.filters):
        logger_obj.addFilter(SensitiveDataFilter())
    for handler in logger_obj.handlers:
        if not any(isinstance(f, SensitiveDataFilter) for f in handler.filters):
            handler.addFilter(SensitiveDataFilter())


def configure_logging() -> None:
    """Configure FastAPI, application, and Uvicorn loggers consistently."""
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        safe_handler = SafeStreamHandler()
        safe_handler.setFormatter(
            logging.Formatter("%(asctime)s | %(levelname)s | %(name)s | %(message)s")
        )
        root_logger.addHandler(safe_handler)
    root_logger.setLevel(logging.INFO)

    install_sensitive_filter(root_logger)
    for name in (
        "app",
        "app.access",
        "app.auth",
        "app.rfq",
        "app.quotation",
        "app.order",
        "fastapi",
        "uvicorn",
        "uvicorn.error",
        "uvicorn.access",
    ):
        install_sensitive_filter(logging.getLogger(name))

    # Keep SQLAlchemy engine quiet so parameter values (such as emails/hashes) aren't dumped.
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
