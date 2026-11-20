"""Safe application logging setup that scrubs credentials and tokens."""

import logging
import re

_REDACTION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"(Bearer\s+)[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"(Bearer\s+)\S+", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    (
        re.compile(
            r'(["\']?(?:password|passwd|passphrase|access_token|refresh_token|jwt_secret_key|secret|authorization)["\']?\s*[:=]\s*)(["\']?)([^"\'\s,}\]]+)\2',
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
        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        scrubbed = redact_sensitive_text(rendered)
        record.msg = scrubbed
        record.args = ()
        return True


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    root_logger = logging.getLogger()
    sensitive_filter = SensitiveDataFilter()
    for handler in root_logger.handlers:
        if not any(isinstance(f, SensitiveDataFilter) for f in handler.filters):
            handler.addFilter(sensitive_filter)

    # Keep SQLAlchemy engine quiet so parameter values (such as emails/hashes) aren't dumped.
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
