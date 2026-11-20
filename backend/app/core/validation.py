"""Sanitization helpers for FastAPI/Pydantic validation errors."""

from collections.abc import Sequence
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

# Static messages produced by our own password validator and safe Pydantic type/length rules
SAFE_SENSITIVE_ERROR_TYPES = {
    "missing": "Field required",
    "string_type": "Input should be a valid string",
    "string_too_short": "Password does not meet the minimum length requirement.",
    "string_too_long": "Password exceeds the maximum allowed length.",
    "value_error": None,  # Handled carefully below
}


def _is_sensitive_location(loc: Sequence[Any]) -> bool:
    for part in loc:
        lowered = str(part).lower()
        if any(token in lowered for token in SENSITIVE_FIELD_TOKENS):
            return True
    return False


def _sanitize_sensitive_message(err_type: str, raw_msg: str) -> str:
    if err_type in SAFE_SENSITIVE_ERROR_TYPES and SAFE_SENSITIVE_ERROR_TYPES[err_type] is not None:
        return SAFE_SENSITIVE_ERROR_TYPES[err_type]  # type: ignore[return-value]

    # Allow only known static messages from our own password strength validator
    allowed_prefixes = (
        "Value error, Password must ",
        "Password must ",
    )
    if raw_msg.startswith(allowed_prefixes):
        return raw_msg.removeprefix("Value error, ")

    return "Invalid value for sensitive field."


def sanitize_validation_errors(errors: Sequence[Any]) -> list[dict[str, Any]]:
    """Strip raw submitted inputs and unsafe context from Pydantic/FastAPI validation errors.

    Preserves field locations (`loc`), error `type`, and human-readable `msg`
    while guaranteeing passwords, tokens, and credentials are never echoed.
    """
    sanitized: list[dict[str, Any]] = []
    for err in errors:
        err_dict = dict(err) if isinstance(err, dict) else {}
        loc = list(err_dict.get("loc", []))
        err_type = str(err_dict.get("type", "value_error"))
        raw_msg = str(err_dict.get("msg", "Invalid value."))

        if err_type == "json_invalid":
            msg = "Request body must be valid JSON."
        elif _is_sensitive_location(loc):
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
