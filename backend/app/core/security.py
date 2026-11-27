"""Password hashing (Argon2id with legacy bcrypt verification) and JWT helpers."""

from datetime import datetime, timedelta, timezone
import math
from typing import Any
from uuid import UUID, uuid4

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
import bcrypt
import jwt
from jwt import InvalidTokenError

from app.core.config import get_settings

BCRYPT_PREFIXES = ("$2a$", "$2b$", "$2y$")
BCRYPT_MAX_BYTES = 72
ARGON2ID_PREFIX = "$argon2id$"

_argon2_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)

# Pre-computed Argon2id dummy hash executed when an email is not found during login
# so unknown-account and wrong-password attempts perform equivalent work.
DUMMY_PASSWORD_HASH: str = _argon2_hasher.hash("dummy-constant-work-shield-not-a-user-password")


def is_argon2id_hash(password_hash: str) -> bool:
    return password_hash.startswith(ARGON2ID_PREFIX)


def is_bcrypt_hash(password_hash: str) -> bool:
    return password_hash.startswith(BCRYPT_PREFIXES)


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id without byte-length truncation."""
    return _argon2_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id or legacy bcrypt hash.

    Legacy bcrypt hashes reject inputs exceeding bcrypt's 72-byte UTF-8 limit
    to prevent silent truncation collisions.
    """
    if not password_hash:
        return False

    if is_argon2id_hash(password_hash):
        try:
            return _argon2_hasher.verify(password_hash, plain_password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    if is_bcrypt_hash(password_hash):
        password_bytes = plain_password.encode("utf-8")
        if len(password_bytes) > BCRYPT_MAX_BYTES:
            return False
        try:
            return bcrypt.checkpw(password_bytes, password_hash.encode("utf-8"))
        except ValueError:
            return False

    return False


def password_needs_rehash(password_hash: str) -> bool:
    """Return True if a stored hash should be upgraded to current Argon2id parameters."""
    if is_bcrypt_hash(password_hash):
        return True
    if is_argon2id_hash(password_hash):
        try:
            return _argon2_hasher.check_needs_rehash(password_hash)
        except InvalidHashError:
            return True
    return True


def create_access_token(
    *,
    subject: str,
    role: str,
    expires_delta: timedelta | None = None,
) -> tuple[str, str, datetime]:
    """Create a signed JWT access token with strict iss/aud claims and return (token, jti, expires_at)."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES))
    jti = str(uuid4())

    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "jti": jti,
        "type": "access",
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    token = jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return token, jti, expire


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and strictly validate a JWT access token. Raises InvalidTokenError on failure.

    Enforces signature algorithm pinning, required claims, finite numeric timestamps,
    UUID `sub`/`jti`, and `iss`/`aud` matching. During a bounded rolling deployment window,
    `JWT_ALLOW_LEGACY_UNSCOPED_TOKENS=True` permits pre-rollout tokens that omit `iss`/`aud`,
    while still rejecting any token carrying a mismatched `iss` or `aud`.
    """
    settings = get_settings()
    allow_legacy = bool(getattr(settings, "JWT_ALLOW_LEGACY_UNSCOPED_TOKENS", False))
    expected_iss = getattr(settings, "JWT_ISSUER", "nexusb2b-api")
    expected_aud = getattr(settings, "JWT_AUDIENCE", "nexusb2b-web")

    required_claims = ["sub", "role", "jti", "exp", "iat", "type"]
    if not allow_legacy:
        required_claims.extend(["iss", "aud"])

    decode_kwargs: dict[str, Any] = {
        "algorithms": [settings.JWT_ALGORITHM],
        "options": {
            "require": required_claims,
            "verify_iss": not allow_legacy,
            "verify_aud": not allow_legacy,
        },
    }
    if not allow_legacy:
        decode_kwargs["issuer"] = expected_iss
        decode_kwargs["audience"] = expected_aud

    try:
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, **decode_kwargs)
    except (OverflowError, ValueError) as exc:
        raise InvalidTokenError("Invalid or non-finite numeric JWT claim") from exc

    # Even during legacy rollover, any present iss/aud claim MUST strictly match.
    if allow_legacy:
        if "iss" in payload and payload.get("iss") != expected_iss:
            raise InvalidTokenError("Invalid issuer claim")
        if "aud" in payload:
            aud_val = payload.get("aud")
            if isinstance(aud_val, str):
                if aud_val != expected_aud:
                    raise InvalidTokenError("Invalid audience claim")
            elif isinstance(aud_val, list):
                if expected_aud not in aud_val:
                    raise InvalidTokenError("Invalid audience claim")
            else:
                raise InvalidTokenError("Invalid audience claim")

    if payload.get("type") != "access":
        raise InvalidTokenError("Invalid token type")

    for claim_name in ("sub", "role", "jti"):
        claim_val = payload.get(claim_name)
        if not isinstance(claim_val, str) or not claim_val.strip() or "\x00" in claim_val:
            raise InvalidTokenError(f"Invalid {claim_name} claim")

    for ts_claim in ("exp", "iat"):
        ts_val = payload.get(ts_claim)
        if (
            isinstance(ts_val, bool)
            or not isinstance(ts_val, (int, float))
            or not math.isfinite(ts_val)
        ):
            raise InvalidTokenError(f"Invalid {ts_claim} claim")

    try:
        UUID(payload["sub"])
        UUID(payload["jti"])
    except ValueError as exc:
        raise InvalidTokenError("Invalid UUID token claim") from exc

    return payload
