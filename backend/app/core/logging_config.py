"""Safe application logging setup that scrubs credentials, escaped JSON strings, and bearer tokens."""

import logging
import re

_SENSITIVE_KEYS = (
    r"password|passwd|passphrase|access_token|refresh_token|"
    r"jwt_secret_key|secret|authorization|api_key|token"
)

_SENSITIVE_KEY_EXACT_RE = re.compile(rf"^(?:{_SENSITIVE_KEYS})$", re.IGNORECASE)

_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # Escape-aware double-quoted values for sensitive keys (handles \", \\, whitespace, JSON)
    (
        re.compile(
            rf'((?:["\']?(?:{_SENSITIVE_KEYS})["\']?)\s*[:=]\s*)"(?:\\.|[^"\\])*"',
            re.IGNORECASE,
        ),
        r'\1"[REDACTED]"',
    ),
    # Escape-aware single-quoted values for sensitive keys (handles \', \\, whitespace)
    (
        re.compile(
            rf"((?:[\"']?(?:{_SENSITIVE_KEYS})[\"']?)\s*[:=]\s*)'(?:\\.|[^'\\])*'",
            re.IGNORECASE,
        ),
        r"\1'[REDACTED]'",
    ),
    # Bearer JWT or opaque bearer tokens (inside quotes or unquoted)
    (
        re.compile(r"(Bearer\s+)[^\s\"',}\]]+", re.IGNORECASE),
        r"\1[REDACTED]",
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
    """Logging filter that redacts credentials and bearer tokens while preserving formatter templates."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Preserve tuple/dict args shape for Uvicorn loggers so AccessFormatter & DefaultFormatter
        # (including `color_message`) stay synchronized without `%s` placeholder corruption.
        if record.name.startswith("uvicorn"):
            if isinstance(record.args, tuple):
                record.args = tuple(
                    redact_sensitive_text(arg) if isinstance(arg, str) else arg
                    for arg in record.args
                )
            elif isinstance(record.args, dict):
                record.args = {
                    k: (
                        "[REDACTED]"
                        if _SENSITIVE_KEY_EXACT_RE.match(str(k))
                        else (redact_sensitive_text(v) if isinstance(v, str) else v)
                    )
                    for k, v in record.args.items()
                }
            if isinstance(record.msg, str):
                record.msg = redact_sensitive_text(record.msg)
            color_msg = getattr(record, "color_message", None)
            if isinstance(color_msg, str):
                record.color_message = redact_sensitive_text(color_msg)
            return True

        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        scrubbed = redact_sensitive_text(rendered)
        record.msg = scrubbed
        record.args = ()
        if hasattr(record, "color_message"):
            record.color_message = scrubbed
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
