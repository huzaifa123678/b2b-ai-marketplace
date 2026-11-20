"""Password hashing (Argon2id with legacy bcrypt verification) and JWT helpers."""

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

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
    """Create a signed JWT access token and return (token, jti, expires_at)."""
    settings = get_settings()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES))
    jti = str(uuid4())

    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "jti": jti,
        "type": "access",
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    token = jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return token, jti, expire


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate a JWT access token. Raises InvalidTokenError on failure."""
    settings = get_settings()
    payload = jwt.decode(
        token,
        settings.JWT_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
        options={"require": ["sub", "role", "jti", "exp", "iat", "type"]},
    )
    if payload.get("type") != "access":
        raise InvalidTokenError("Invalid token type")
    return payload
