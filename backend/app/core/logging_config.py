"""Safe application logging setup that scrubs credentials, URL queries, escaped JSON, and tokens."""

from collections.abc import Mapping
import logging
import re
from typing import Any
from urllib.parse import unquote_to_bytes, urlsplit, urlunsplit

_SENSITIVE_KEYS = (
    r"password|passwd|passphrase|access_token|refresh_token|"
    r"jwt_secret_key|secret|authorization|api_key|token"
)

_SENSITIVE_KEY_EXACT_RE = re.compile(rf"^(?:{_SENSITIVE_KEYS})$", re.IGNORECASE)
_ANSI_SGR = r"(?:\x1b\[[0-9;]*m)*"
_INVALID_PCT_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")
_JWT_TOKEN_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\b")
_URL_WITH_QUERY_OR_FRAGMENT_RE = re.compile(
    r"(?:https?://[^\s\"'<>]*[?#][^\s\"'<>]*|(?:^|(?<=[\s\"'(]))/[^\s\"'<>]*[?#][^\s\"'<>]*)"
)

_SENSITIVE_PARAM_TOKENS = frozenset(
    {
        "password",
        "passwd",
        "passphrase",
        "pwd",
        "pass",
        "secret",
        "token",
        "authorization",
        "auth",
        "bearer",
        "jwt",
        "apikey",
        "credential",
        "credentials",
        "cookie",
        "sessionid",
        "privatekey",
    }
)
_SENSITIVE_PARAM_SUBSTRINGS = (
    "password",
    "passwd",
    "passphrase",
    "secret",
    "token",
    "apikey",
    "authorization",
    "bearer",
    "jwt",
    "credential",
    "privatekey",
)

_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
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
    # Unquoted values for sensitive keys
    (
        re.compile(
            rf'((?:["\']?(?:{_SENSITIVE_KEYS})["\']?){_ANSI_SGR}\s*[:=]\s*{_ANSI_SGR})([^\s"\',}}\]]+)',
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
]


def _redact_free_text(text: str) -> str:
    redacted = text
    for pattern, replacement in _REDACTION_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def _strict_unquote_iter(raw: str, *, plus: bool = True, max_passes: int = 3) -> str | None:
    """Strictly validate and percent-decode a URL component, iteratively unwrapping nested encodings.

    Returns None when the raw input contains malformed percent-encoding or invalid UTF-8 so callers
    can fail closed.
    """
    if _INVALID_PCT_RE.search(raw):
        return None
    first_input = raw.replace("+", " ") if plus else raw
    try:
        current = unquote_to_bytes(first_input).decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return None

    # Unwrap valid double/triple percent-encoding (e.g. %2570assword -> %70assword -> password)
    # without failing on legitimate decoded literal '%' characters (e.g. "100% cotton").
    for _ in range(max_passes - 1):
        if "%" not in current or _INVALID_PCT_RE.search(current):
            break
        try:
            decoded = unquote_to_bytes(current).decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            break
        if decoded == current:
            break
        current = decoded
    return current


def _is_sensitive_param_name(decoded_key: str) -> bool:
    lowered = decoded_key.strip().lower()
    tokens = [tok for tok in re.split(r"[^a-z0-9]+", lowered) if tok]
    compact = "".join(tokens)
    if not compact:
        return True
    if any(tok in _SENSITIVE_PARAM_TOKENS for tok in tokens):
        return True
    return any(sub in compact for sub in _SENSITIVE_PARAM_SUBSTRINGS)


def _value_contains_secret(decoded_val: str) -> bool:
    return _redact_free_text(decoded_val) != decoded_val or bool(_JWT_TOKEN_RE.search(decoded_val))


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def _has_control_or_whitespace(text: str) -> bool:
    return any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in text)


def _sanitize_query_string(raw_query: str) -> str:
    """Parse and redact sensitive URL query parameters; fail closed on uncertain/malformed queries."""
    if not raw_query:
        return ""
    if raw_query == "[REDACTED]":
        return "[REDACTED]"
    # Fail closed on ambiguous delimiters (';', '?'), whitespace, or control chars.
    if ";" in raw_query or "?" in raw_query or _has_control_or_whitespace(raw_query):
        return "[REDACTED]"

    sanitized_pairs: list[str] = []
    for raw_pair in raw_query.split("&"):
        if "=" not in raw_pair:
            return "[REDACTED]"
        raw_key, raw_val = raw_pair.split("=", 1)
        if not raw_key:
            return "[REDACTED]"

        decoded_key = _strict_unquote_iter(raw_key, plus=True)
        decoded_val = _strict_unquote_iter(raw_val, plus=True)
        if (
            decoded_key is None
            or decoded_val is None
            or _has_control_chars(decoded_key)
            or _has_control_chars(decoded_val)
        ):
            return "[REDACTED]"

        if _is_sensitive_param_name(decoded_key):
            safe_key = re.sub(r"[^A-Za-z0-9_.\-]", "", decoded_key) or "param"
            sanitized_pairs.append(f"{safe_key}=[REDACTED]")
        elif _value_contains_secret(decoded_val):
            sanitized_pairs.append(f"{raw_key}=[REDACTED]")
        else:
            sanitized_pairs.append(raw_pair)

    return "&".join(sanitized_pairs)


def sanitize_request_target(target: str) -> str:
    """Structurally parse and redact credentials from an HTTP request target or URL."""
    if not target or _has_control_or_whitespace(target):
        return "[REDACTED]"
    try:
        parts = urlsplit(target)
    except ValueError:
        return "[REDACTED]"

    netloc = parts.netloc
    if "@" in netloc:
        _, hostport = netloc.rsplit("@", 1)
        netloc = f"[REDACTED]@{hostport}"

    path = parts.path
    if ";" in path:
        path = f"{path.split(';', 1)[0]};[REDACTED]"
    elif path:
        decoded_path = _strict_unquote_iter(path, plus=False)
        if decoded_path is None or _has_control_chars(decoded_path):
            path = "/[REDACTED]"
        elif _value_contains_secret(decoded_path):
            sanitized_segments: list[str] = []
            for seg in path.split("/"):
                decoded_seg = _strict_unquote_iter(seg, plus=False)
                if decoded_seg is None or _value_contains_secret(decoded_seg):
                    sanitized_segments.append("[REDACTED]")
                else:
                    sanitized_segments.append(seg)
            path = "/".join(sanitized_segments)

    query = _sanitize_query_string(parts.query) if parts.query else ""
    fragment = "[REDACTED]" if parts.fragment else ""
    return urlunsplit((parts.scheme, netloc, path, query, fragment))


def redact_sensitive_text(text: str) -> str:
    url_scrubbed = _URL_WITH_QUERY_OR_FRAGMENT_RE.sub(
        lambda m: sanitize_request_target(m.group(0)),
        text,
    )
    return _redact_free_text(url_scrubbed)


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
    """Return True only for standard 5-tuple uvicorn.access records whose AccessFormatter unpacks args."""
    return (
        record.name == "uvicorn.access"
        and isinstance(record.args, tuple)
        and len(record.args) == 5
        and isinstance(record.msg, str)
        and redact_sensitive_text(record.msg) == record.msg
    )


class SensitiveDataFilter(logging.Filter):
    """Logging filter that renders and redacts credentials while keeping Uvicorn formatters safe."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Preserve the 5-tuple args shape required by Uvicorn's AccessFormatter while applying
        # structured URL parsing to the request target and scrubbing remaining string fields.
        if _is_uvicorn_access_record(record):
            client_addr, method, full_path, http_version, status_code = record.args
            record.args = (
                redact_sensitive_text(client_addr) if isinstance(client_addr, str) else client_addr,
                redact_sensitive_text(method) if isinstance(method, str) else method,
                sanitize_request_target(full_path) if isinstance(full_path, str) else full_path,
                redact_sensitive_text(http_version) if isinstance(http_version, str) else http_version,
                redact_sensitive_text(status_code) if isinstance(status_code, str) else status_code,
            )
            color_msg = record.__dict__.get("color_message")
            if isinstance(color_msg, str) and redact_sensitive_text(color_msg) != color_msg:
                record.color_message = record.msg
            return True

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

        record.msg = scrubbed_msg
        record.args = ()
        return True


def install_sensitive_filter(target_logger: logging.Logger | None = None) -> None:
    """Attach SensitiveDataFilter to the target logger and all its handlers."""
    logger_obj = target_logger or logging.getLogger()
    if not any(isinstance(f, SensitiveDataFilter) for f in logger_obj.filters):
        logger_obj.addFilter(SensitiveDataFilter())
    for handler in logger_obj.handlers:
        if not any(isinstance(f, SensitiveDataFilter) for f in handler.filters):
            handler.addFilter(SensitiveDataFilter())


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    install_sensitive_filter(logging.getLogger())
    for name in ("app", "uvicorn", "uvicorn.error", "uvicorn.access"):
        install_sensitive_filter(logging.getLogger(name))

    # Keep SQLAlchemy engine quiet so parameter values (such as emails/hashes) aren't dumped.
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
