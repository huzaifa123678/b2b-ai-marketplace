"""Safe application logging setup that scrubs credentials, escaped JSON strings, and bearer tokens."""

from collections.abc import Mapping
import logging
import re
from typing import Any

_SENSITIVE_KEYS = (
    r"password|passwd|passphrase|access_token|refresh_token|"
    r"jwt_secret_key|secret|authorization|api_key|token"
)

_SENSITIVE_KEY_EXACT_RE = re.compile(rf"^(?:{_SENSITIVE_KEYS})$", re.IGNORECASE)
_ANSI_SGR = r"(?:\x1b\[[0-9;]*m)*"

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


def redact_sensitive_text(text: str) -> str:
    redacted = text
    for pattern, replacement in _REDACTION_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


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
        # Preserve the 5-tuple args shape required by Uvicorn's AccessFormatter while scrubbing
        # each string element (e.g. query parameters containing tokens or passwords).
        if _is_uvicorn_access_record(record):
            record.args = tuple(
                redact_sensitive_text(arg) if isinstance(arg, str) else arg
                for arg in record.args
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
