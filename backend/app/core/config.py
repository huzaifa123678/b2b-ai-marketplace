"""Application settings loaded strictly from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]
ROOT_ENV_FILE = PROJECT_ROOT / ".env"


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

    CORS_ORIGINS: str = Field(default="http://localhost:5173,http://127.0.0.1:5173")
    UPLOAD_DIR: str = Field(default=str(PROJECT_ROOT / "backend" / "storage" / "uploads"))
    MAX_IMAGE_UPLOAD_BYTES: int = Field(default=5 * 1024 * 1024, ge=1024, le=20 * 1024 * 1024)

    # Login rate limiting (failed attempts within a sliding window)
    LOGIN_RATE_LIMIT_MAX_ATTEMPTS: int = Field(default=5, ge=1, le=100)
    LOGIN_RATE_LIMIT_IP_MAX_ATTEMPTS: int = Field(default=20, ge=1, le=500)
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=900, ge=10, le=86400)

    # Registration & expensive-endpoint sliding-window rate limits
    REGISTER_RATE_LIMIT_MAX_ATTEMPTS: int = Field(default=30, ge=1, le=200)
    REGISTER_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=900, ge=10, le=86400)
    UPLOAD_RATE_LIMIT_MAX_ATTEMPTS: int = Field(default=30, ge=1, le=500)
    UPLOAD_RATE_LIMIT_WINDOW_SECONDS: int = Field(default=900, ge=10, le=86400)

    @field_validator("JWT_ALGORITHM")
    @classmethod
    def validate_algorithm(cls, value: str) -> str:
        allowed = {"HS256", "HS384", "HS512"}
        if value not in allowed:
            raise ValueError(f"Unsupported JWT algorithm '{value}'. Allowed: {sorted(allowed)}")
        return value

    @property
    def cors_origins_list(self) -> List[str]:
        origins = [origin.strip() for origin in self.CORS_ORIGINS.split(",") if origin.strip()]
        # Never allow wildcard origins when credentials are enabled
        return [origin for origin in origins if origin != "*"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
