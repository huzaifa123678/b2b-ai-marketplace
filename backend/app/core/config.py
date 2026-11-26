"""Application settings loaded strictly from environment variables."""

from functools import lru_cache
import ipaddress
from pathlib import Path
from typing import List

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
ROOT_ENV_FILE = PROJECT_ROOT / ".env"

ALLOWED_APP_ENVS: frozenset[str] = frozenset({"development", "test", "staging", "production"})
ALLOWED_RATE_LIMIT_FAILURE_POLICIES: frozenset[str] = frozenset({"fail_closed", "fail_open"})


class Settings(BaseSettings):
    """Typed runtime configuration. Never hardcode production secrets."""

    model_config = SettingsConfigDict(
        env_file=str(ROOT_ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    APP_ENV: str = Field(default="development")
    APP_NAME: str = Field(default="NexusB2B AI Marketplace")
    API_V1_PREFIX: str = Field(default="/api/v1")

    DATABASE_URL: str = Field(..., min_length=1)
    TEST_DATABASE_URL: str | None = Field(default=None)

    JWT_SECRET_KEY: str = Field(..., min_length=32)
    JWT_ALGORITHM: str = Field(default="HS256")
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=60, ge=1, le=1440)
    JWT_ISSUER: str = Field(default="nexusb2b-api", min_length=1, max_length=120)
    JWT_AUDIENCE: str = Field(default="nexusb2b-web", min_length=1, max_length=120)
    # Temporary rollout flag for accepting legacy tokens issued before iss/aud enforcement.
    # Must remain False outside a bounded rolling deployment window.
    JWT_ALLOW_LEGACY_UNSCOPED_TOKENS: bool = Field(default=False)

    # TLS / HSTS assumption: production deployments terminate HTTPS at a reverse proxy/load balancer.
    ENABLE_HSTS: bool = Field(default=True)

    CORS_ORIGINS: str = Field(default="http://localhost:5173,http://127.0.0.1:5173")
    UPLOAD_DIR: str = Field(default=str(PROJECT_ROOT / "backend" / "storage" / "uploads"))
    MAX_IMAGE_UPLOAD_BYTES: int = Field(default=5 * 1024 * 1024, ge=1024, le=20 * 1024 * 1024)

    # Login rate limiting (failed/in-flight attempts within a sliding window)
    LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = Field(default=5, ge=1, le=100)
    LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS: int = Field(default=20, ge=1, le=500)
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=900, ge=10, le=86400)

    # Registration & expensive-endpoint sliding-window rate limits (PostgreSQL shared store)
    REGISTER_RATE_LIMIT_MAX_ATTEMPTS: int = Field(default=30, ge=1, le=200)
    REGISTER_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=900, ge=10, le=86400)
    UPLOAD_RATE_LIMIT_MAX_ATTEMPTS: int = Field(default=30, ge=1, le=500)
    UPLOAD_RATE_LIMIT_IP_MAX_ATTEMPTS: int = Field(default=60, ge=1, le=2000)
    UPLOAD_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=900, ge=10, le=86400)

    # Shared rate-limit store failure policy ("fail_closed" required in production)
    RATE_LIMIT_FAILURE_POLICY: str = Field(default="fail_closed")

    # Comma-separated trusted reverse-proxy IPs or CIDRs (e.g., "10.0.0.0/8,127.0.0.1/32").
    # Empty means X-Forwarded-For is never trusted and direct peer IP is always used.
    TRUSTED_PROXY_IPS: str = Field(default="")

    @field_validator("APP_ENV")
    @classmethod
    def validate_app_env(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in ALLOWED_APP_ENVS:
            raise ValueError(
                f"Invalid APP_ENV '{value}'. Allowed values: {sorted(ALLOWED_APP_ENVS)}"
            )
        return normalized

    @field_validator("JWT_ALGORITHM")
    @classmethod
    def validate_algorithm(cls, value: str) -> str:
        allowed = {"HS256", "HS384", "HS512"}
        if value not in allowed:
            raise ValueError(f"Unsupported JWT algorithm '{value}'. Allowed: {sorted(allowed)}")
        return value

    @field_validator("RATE_LIMIT_FAILURE_POLICY")
    @classmethod
    def validate_rate_limit_failure_policy(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in ALLOWED_RATE_LIMIT_FAILURE_POLICIES:
            raise ValueError(
                f"Invalid RATE_LIMIT_FAILURE_POLICY '{value}'. "
                f"Allowed: {sorted(ALLOWED_RATE_LIMIT_FAILURE_POLICIES)}"
            )
        return normalized

    @field_validator("TRUSTED_PROXY_IPS")
    @classmethod
    def validate_trusted_proxy_ips(cls, value: str) -> str:
        cleaned_entries: list[str] = []
        for raw_entry in value.split(","):
            entry = raw_entry.strip()
            if not entry:
                continue
            try:
                ipaddress.ip_network(entry, strict=False)
            except ValueError as exc:
                raise ValueError(
                    f"Invalid IP or CIDR entry '{entry}' in TRUSTED_PROXY_IPS."
                ) from exc
            cleaned_entries.append(entry)
        return ",".join(cleaned_entries)

    @model_validator(mode="after")
    def enforce_production_invariants(self) -> "Settings":
        if self.APP_ENV == "production" and self.RATE_LIMIT_FAILURE_POLICY != "fail_closed":
            raise ValueError(
                "RATE_LIMIT_FAILURE_POLICY must be 'fail_closed' when APP_ENV is 'production'."
            )
        return self

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"

    @property
    def trusted_proxy_networks(
        self,
    ) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
        if not self.TRUSTED_PROXY_IPS:
            return ()
        return tuple(
            ipaddress.ip_network(entry.strip(), strict=False)
            for entry in self.TRUSTED_PROXY_IPS.split(",")
            if entry.strip()
        )

    @property
    def cors_origins_list(self) -> List[str]:
        origins = [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]
        # Never allow wildcard origins when credentials are enabled
        return [origin for origin in origins if origin != "*"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
