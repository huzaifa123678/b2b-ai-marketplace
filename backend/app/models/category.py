"""Product category & subcategory hierarchy ORM model."""

from uuid import UUID, uuid4

from sqlalchemy import Boolean, ForeignKey, Index, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

# Single source of truth for leading/trailing whitespace trimmed identically in Python and PostgreSQL.
# Explicit character set guarantees identical IMMUTABLE, locale-independent behavior across OS/collations.
CATEGORY_TRIM_CHARS = (
    " \t\n\r\v\f\u00a0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000"
)
CATEGORY_NORMALIZED_NAME_SQL = f"lower(btrim(name::text, '{CATEGORY_TRIM_CHARS}'::text))"


def strip_category_name(name: str) -> str:
    """Trim leading/trailing ASCII and Unicode whitespace using the shared DB normalization set."""
    return name.strip(CATEGORY_TRIM_CHARS)


def normalize_category_name(name: str) -> str:
    """Normalize a category name identically to PostgreSQL CATEGORY_NORMALIZED_NAME_SQL."""
    return strip_category_name(name).lower()


class Category(Base, TimestampMixin):
    __tablename__ = "categories"
    __table_args__ = (
        UniqueConstraint("parent_id", "name", name="uq_categories_parent_name"),
        Index(
            "uq_categories_root_normalized_name",
            text(CATEGORY_NORMALIZED_NAME_SQL),
            unique=True,
            postgresql_where=text("parent_id IS NULL"),
        ),
        Index(
            "uq_categories_child_parent_normalized_name",
            "parent_id",
            text(CATEGORY_NORMALIZED_NAME_SQL),
            unique=True,
            postgresql_where=text("parent_id IS NOT NULL"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    slug: Mapped[str] = mapped_column(String(140), unique=True, nullable=False, index=True)
    parent_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("categories.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true", nullable=False)

    parent = relationship("Category", remote_side="Category.id", back_populates="subcategories")
    subcategories = relationship(
        "Category",
        back_populates="parent",
        order_by="Category.name",
    )
