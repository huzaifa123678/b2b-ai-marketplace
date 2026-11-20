"""Sanitization helpers for FastAPI/Pydantic validation errors."""

from collections.abc import Sequence
import re
from typing import Any

SENSITIVE_FIELD_TOKENS = (
    "password",
    "passwd",
    "passphrase",
    "secret",
    "token",
    "authorization",
    "api_key",
    "apikey",
    "credential",
)

SAFE_SENSITIVE_ERROR_TYPES = {
    "missing": "Field required",
    "string_type": "Input should be a valid string",
    "string_too_short": "Password does not meet the minimum length requirement.",
    "string_too_long": "Password exceeds the maximum allowed length.",
    "value_error": None,
}

# Only allow safe schema-like identifier segments or list indexes in error locations
_SAFE_LOC_SEGMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")


def _sanitize_loc(raw_loc: Sequence[Any]) -> list[str | int]:
    cleaned: list[str | int] = []
    for part in raw_loc:
        if isinstance(part, int) and part >= 0:
            cleaned.append(part)
        else:
            text = str(part)
            if _SAFE_LOC_SEGMENT_RE.match(text):
                cleaned.append(text)
            else:
                cleaned.append("field")
    return cleaned


def _is_sensitive_location(loc: Sequence[Any]) -> bool:
    for part in loc:
        lowered = str(part).lower()
        if any(token in lowered for token in SENSITIVE_FIELD_TOKENS):
            return True
    return False


def _sanitize_sensitive_message(err_type: str, raw_msg: str) -> str:
    if err_type in SAFE_SENSITIVE_ERROR_TYPES and SAFE_SENSITIVE_ERROR_TYPES[err_type] is not None:
        return SAFE_SENSITIVE_ERROR_TYPES[err_type]  # type: ignore[return-value]

    allowed_prefixes = (
        "Value error, Password must ",
        "Password must ",
    )
    if raw_msg.startswith(allowed_prefixes):
        return raw_msg.removeprefix("Value error, ")

    return "Invalid value for sensitive field."


def sanitize_validation_errors(errors: Sequence[Any]) -> list[dict[str, Any]]:
    """Strip raw submitted inputs, unsafe context, and untrusted location strings."""
    sanitized: list[dict[str, Any]] = []
    for err in errors:
        err_dict = dict(err) if isinstance(err, dict) else {}
        raw_loc = list(err_dict.get("loc", []))
        loc = _sanitize_loc(raw_loc)
        err_type = str(err_dict.get("type", "value_error"))
        raw_msg = str(err_dict.get("msg", "Invalid value."))

        if err_type == "json_invalid":
            msg = "Request body must be valid JSON."
        elif _is_sensitive_location(raw_loc) or _is_sensitive_location(loc):
            msg = _sanitize_sensitive_message(err_type, raw_msg)
        else:
            msg = raw_msg.removeprefix("Value error, ")

        sanitized.append(
            {
                "type": err_type,
                "loc": loc,
                "msg": msg,
            }
        )
    return sanitized
