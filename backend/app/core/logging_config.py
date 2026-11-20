"""Safe application logging setup that scrubs credentials and bearer tokens."""

import logging
import re

_SENSITIVE_KEYS = (
    r"password|passwd|passphrase|access_token|refresh_token|"
    r"jwt_secret_key|secret|authorization|api_key|token"
)

_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Bearer JWT or opaque bearer tokens (inside quotes or unquoted)
    (
        re.compile(r"(Bearer\s+)[^\s\"',}\]]+", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    # Double-quoted values for sensitive keys, including whitespace inside quotes
    (
        re.compile(
            rf'((?:["\']?(?:{_SENSITIVE_KEYS})["\']?)\s*[:=]\s*)"[^"]*"',
            re.IGNORECASE,
        ),
        r'\1"[REDACTED]"',
    ),
    # Single-quoted values for sensitive keys, including whitespace inside quotes
    (
        re.compile(
            rf"((?:[\"']?(?:{_SENSITIVE_KEYS})[\"']?)\s*[:=]\s*)'[^']*'",
            re.IGNORECASE,
        ),
        r"\1'[REDACTED]'",
    ),
    # Unquoted values for sensitive keys
    (
        re.compile(
            rf'((?:["\']?(?:{_SENSITIVE_KEYS})["\']?)\s*[:=]\s*)([^\s"\',}}\]]+)',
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


class SensitiveDataFilter(logging.Filter):
    """Logging filter that redacts credentials and bearer tokens from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Preserve uvicorn.access's 5-tuple args shape required by AccessFormatter
        if record.name == "uvicorn.access" and isinstance(record.args, tuple):
            record.args = tuple(
                redact_sensitive_text(arg) if isinstance(arg, str) else arg
                for arg in record.args
            )
            if isinstance(record.msg, str):
                record.msg = redact_sensitive_text(record.msg)
            return True

        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        scrubbed = redact_sensitive_text(rendered)
        record.msg = scrubbed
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
