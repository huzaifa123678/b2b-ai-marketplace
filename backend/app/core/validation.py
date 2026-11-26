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

# Explicit allowlist of known API schema / parameter locations.
# Any client-supplied key not in this set is masked to "unknown_field".
ALLOWED_LOC_SEGMENTS: set[str] = {
    "body",
    "query",
    "path",
    "header",
    "cookie",
    # Auth & profile fields
    "email",
    "password",
    "full_name",
    "company_name",
    "industry",
    "phone",
    "city",
    "country",
    "website",
    "tax_id",
    "address",
    "procurement_notes",
    "business_type",
    "registration_number",
    "contact_email",
    "description",
    "user_id",
    "search",
    # Stage 2 marketplace fields
    "name",
    "slug",
    "parent_id",
    "category_id",
    "subcategory_id",
    "product_id",
    "supplier_id",
    "image_id",
    "sku",
    "unit_of_measure",
    "base_price_pkr",
    "min_order_quantity",
    "available_quantity",
    "low_stock_threshold",
    "is_active",
    "is_suspended",
    "reason",
    "pricing_tiers",
    "tiers",
    "min_quantity",
    "max_quantity",
    "unit_price_pkr",
    "quantity",
    "q",
    "min_price",
    "max_price",
    "sort_by",
    "status_filter",
    "stock_status",
    "page",
    "page_size",
    "limit",
    "offset",
    "file",
    # Stage 3A RFQ fields
    "rfq_id",
    "requested_quantity",
    "target_unit_price_pkr",
    "requirements",
    "delivery_city",
    "delivery_address",
    "required_delivery_date",
    "status",
    # Stage 3B Quotation fields
    "quotation_id",
    "quoted_quantity",
    "delivery_lead_time_days",
    "valid_until",
    "supplier_notes",
    "invited_supplier_ids",
    "supplier_ids",
    # Stage 3C / 3D Order & Fulfillment Tracking fields
    "order_id",
    "buyer_notes",
    "idempotency-key",
    "Idempotency-Key",
    "carrier_name",
    "tracking_number",
    "shipment_notes",
    "note",
}


def reject_nul_chars(value: str) -> str:
    """Reject embedded NUL bytes (\\x00) that cause PostgreSQL UTF-8 DataError crashes."""
    if "\x00" in value:
        raise ValueError("Text fields cannot contain NUL characters.")
    return value


def reject_nul_chars_optional(value: str | None) -> str | None:
    """Reject embedded NUL bytes in optional query/body string parameters."""
    if value is None:
        return None
    return reject_nul_chars(value)


def escape_like_pattern(raw: str) -> str:
    """Escape SQL LIKE/ILIKE wildcards (\\, %, _) so user searches match literally."""
    return raw.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

SAFE_SENSITIVE_ERROR_TYPES = {
    "missing": "Field required",
    "string_type": "Input should be a valid string",
    "string_too_short": "Password does not meet the minimum length requirement.",
    "string_too_long": "Password exceeds the maximum allowed length.",
    "value_error": None,
}

STATIC_GENERIC_MESSAGES: dict[str, str] = {
    "extra_forbidden": "Unexpected field is not permitted.",
    "json_invalid": "Request body must be valid JSON.",
    "missing": "Field required.",
    "int_type": "Input must be a valid integer.",
    "int_parsing": "Input must be a valid integer.",
    "decimal_type": "Input must be a valid decimal amount.",
    "decimal_parsing": "Input must be a valid decimal amount.",
    "bool_type": "Input must be a valid boolean.",
    "uuid_parsing": "Input must be a valid UUID.",
}


def _sanitize_loc(raw_loc: Sequence[Any]) -> tuple[list[str | int], bool]:
    cleaned: list[str | int] = []
    had_unknown = False
    for part in raw_loc:
        if isinstance(part, int) and part >= 0:
            cleaned.append(part)
        else:
            text = str(part)
            if text in ALLOWED_LOC_SEGMENTS:
                cleaned.append(text)
            else:
                cleaned.append("unknown_field")
                had_unknown = True
    return cleaned, had_unknown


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
    """Strip raw inputs, unsafe context, and untrusted location keys from validation errors."""
    sanitized: list[dict[str, Any]] = []
    for err in errors:
        err_dict = dict(err) if isinstance(err, dict) else {}
        raw_loc = list(err_dict.get("loc", []))
        loc, had_unknown = _sanitize_loc(raw_loc)
        err_type = str(err_dict.get("type", "value_error"))
        raw_msg = str(err_dict.get("msg", "Invalid value."))

        if err_type in STATIC_GENERIC_MESSAGES:
            msg = STATIC_GENERIC_MESSAGES[err_type]
        elif had_unknown:
            msg = "Invalid request field."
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
