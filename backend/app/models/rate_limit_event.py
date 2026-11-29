"""Shared PostgreSQL-backed rate-limit event table for multi-worker atomic enforcement."""

from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, Index, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class RateLimitEvent(Base):
    """Durable sliding-window rate-limit slot shared across all workers and instances."""

    __tablename__ = "rate_limit_events"
    __table_args__ = (
        Index("ix_rate_limit_events_scope_bucket_expires", "scope", "bucket_key", "expires_at"),
        Index("ix_rate_limit_events_expires_at", "expires_at"),
        Index(
            "ix_rate_limit_events_reservation_id",
            "reservation_id",
            postgresql_where=text("reservation_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    bucket_key: Mapped[str] = mapped_column(String(160), nullable=False)
    reservation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_in_flight: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
