"""Pydantic schemas for Stage 2 marketplace, products, bulk pricing, inventory, and images."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

from app.core.validation import reject_nul_chars
from app.models.category import strip_category_name
from app.schemas.auth import normalize_optional_str

# Strict integer types reject JSON booleans (true/false) and fractional floats
PositiveStrictInt = Annotated[StrictInt, Field(ge=1, le=1_000_000)]
NonNegativeStrictInt = Annotated[StrictInt, Field(ge=0, le=10_000_000)]
ThresholdStrictInt = Annotated[StrictInt, Field(ge=0, le=1_000_000)]


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


class SubcategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    slug: str
    parent_id: UUID | None = None
    description: str | None = None
    is_active: bool


class CategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    slug: str
    parent_id: UUID | None = None
    description: str | None = None
    is_active: bool
    subcategories: list[SubcategoryResponse] = Field(default_factory=list)


class CategoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=2, max_length=120)
    parent_id: UUID | None = None
    description: str | None = Field(default=None, max_length=1000)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        reject_nul_chars(value)
        cleaned = strip_category_name(value)
        if len(cleaned) < 2:
            raise ValueError("Category name must be at least 2 characters.")
        return cleaned

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str | None) -> str | None:
        return normalize_optional_str(value)


class CategoryUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        reject_nul_chars(value)
        cleaned = strip_category_name(value)
        if len(cleaned) < 2:
            raise ValueError("Category name must be at least 2 characters.")
        return cleaned

    @field_validator("description")
    @classmethod
    def clean_description(cls, value: str | None) -> str | None:
        return normalize_optional_str(value)

    @model_validator(mode="after")
    def reject_explicit_null_on_required_fields(self) -> "CategoryUpdateRequest":
        for field_name in ("name", "is_active"):
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"Field '{field_name}' cannot be null.")
        return self


# ---------------------------------------------------------------------------
# Bulk Pricing Tiers (Exact Decimal PKR Arithmetic, Strict Integer Quantities)
# ---------------------------------------------------------------------------


class PricingTierInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    min_quantity: PositiveStrictInt
    max_quantity: PositiveStrictInt | None = None
    unit_price_pkr: Decimal = Field(..., gt=Decimal("0"), max_digits=12, decimal_places=2)

    @model_validator(mode="after")
    def validate_bounds(self) -> "PricingTierInput":
        if self.max_quantity is not None and self.max_quantity < self.min_quantity:
            raise ValueError("max_quantity must be greater than or equal to min_quantity.")
        return self


class PricingTierResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    min_quantity: int
    max_quantity: int | None = None
    unit_price_pkr: Decimal
    label: str


class PricingTiersReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tiers: list[PricingTierInput] = Field(..., max_length=20)


class PriceCalculationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: PositiveStrictInt


class PriceCalculationResponse(BaseModel):
    product_id: UUID
    currency: str = "PKR"
    quantity: int
    unit_price_pkr: Decimal
    total_amount_pkr: Decimal
    base_unit_price_pkr: Decimal
    savings_pkr: Decimal
    applied_tier_id: UUID | None = None
    applied_tier_label: str
    available_stock: int


# ---------------------------------------------------------------------------
# Product Images
# ---------------------------------------------------------------------------


class ProductImageResponse(BaseModel):
    id: UUID
    original_filename: str
    content_type: str
    file_size_bytes: int
    is_primary: bool
    sort_order: int
    url: str


# ---------------------------------------------------------------------------
# Inventory
# ---------------------------------------------------------------------------


class InventoryResponse(BaseModel):
    available_quantity: int
    reserved_quantity: int
    low_stock_threshold: int
    stock_status: str


class InventoryUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    available_quantity: NonNegativeStrictInt
    low_stock_threshold: ThresholdStrictInt | None = None


# ---------------------------------------------------------------------------
# Products
# ---------------------------------------------------------------------------


class ProductCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=2, max_length=200)
    description: str = Field(..., min_length=5, max_length=5000)
    category_id: UUID
    subcategory_id: UUID | None = None
    sku: str | None = Field(default=None, max_length=80)
    unit_of_measure: str = Field(default="unit", min_length=1, max_length=40)
    base_price_pkr: Decimal = Field(..., gt=Decimal("0"), max_digits=12, decimal_places=2)
    min_order_quantity: PositiveStrictInt = 1
    available_quantity: NonNegativeStrictInt
    low_stock_threshold: ThresholdStrictInt = 10
    pricing_tiers: list[PricingTierInput] = Field(default_factory=list, max_length=20)

    @field_validator("name", "description", "unit_of_measure")
    @classmethod
    def clean_required(cls, value: str) -> str:
        reject_nul_chars(value)
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank.")
        return cleaned

    @field_validator("sku")
    @classmethod
    def clean_sku(cls, value: str | None) -> str | None:
        return normalize_optional_str(value)


class ProductUpdateRequest(BaseModel):
    """Atomic supplier product update supporting details, inventory, and bulk pricing together.

    Never exposes admin moderation flags (`is_admin_suspended`).
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=2, max_length=200)
    description: str | None = Field(default=None, min_length=5, max_length=5000)
    category_id: UUID | None = None
    subcategory_id: UUID | None = None
    sku: str | None = Field(default=None, max_length=80)
    unit_of_measure: str | None = Field(default=None, min_length=1, max_length=40)
    base_price_pkr: Decimal | None = Field(
        default=None,
        gt=Decimal("0"),
        max_digits=12,
        decimal_places=2,
    )
    min_order_quantity: PositiveStrictInt | None = None
    is_active: bool | None = None
    available_quantity: NonNegativeStrictInt | None = None
    low_stock_threshold: ThresholdStrictInt | None = None
    pricing_tiers: list[PricingTierInput] | None = Field(default=None, max_length=20)

    @field_validator("name", "description", "unit_of_measure")
    @classmethod
    def clean_optional_non_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        reject_nul_chars(value)
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field cannot be blank.")
        return cleaned

    @field_validator("sku")
    @classmethod
    def clean_sku(cls, value: str | None) -> str | None:
        return normalize_optional_str(value)

    @model_validator(mode="after")
    def reject_explicit_null_on_non_nullable_fields(self) -> "ProductUpdateRequest":
        non_nullable = (
            "name",
            "description",
            "category_id",
            "unit_of_measure",
            "base_price_pkr",
            "min_order_quantity",
            "is_active",
            "available_quantity",
            "low_stock_threshold",
            "pricing_tiers",
        )
        for field_name in non_nullable:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"Field '{field_name}' cannot be null.")
        return self


class ProductSupplierSummary(BaseModel):
    id: UUID
    company_name: str
    business_type: str | None = None
    city: str | None = None
    country: str | None = None
    verification_status: str


class ProductDetailResponse(BaseModel):
    id: UUID
    supplier_id: UUID
    supplier: ProductSupplierSummary
    category_id: UUID
    category_name: str
    subcategory_id: UUID | None = None
    subcategory_name: str | None = None
    sku: str | None = None
    name: str
    description: str
    unit_of_measure: str
    currency: str
    base_price_pkr: Decimal
    lowest_unit_price_pkr: Decimal
    min_order_quantity: int
    is_active: bool
    is_admin_suspended: bool
    admin_suspension_reason: str | None = None
    inventory: InventoryResponse
    pricing_tiers: list[PricingTierResponse] = Field(default_factory=list)
    images: list[ProductImageResponse] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class PaginatedProductsResponse(BaseModel):
    items: list[ProductDetailResponse]
    total: int
    page: int
    page_size: int
    total_pages: int


# ---------------------------------------------------------------------------
# Supplier Inventory Dashboard
# ---------------------------------------------------------------------------


class SupplierInventoryMetrics(BaseModel):
    total_products: int
    active_products: int
    total_available_units: int
    low_stock_products: int
    out_of_stock_products: int


class SupplierInventoryItem(BaseModel):
    product_id: UUID
    name: str
    sku: str | None = None
    category_name: str
    is_active: bool
    is_admin_suspended: bool
    base_price_pkr: Decimal
    available_quantity: int
    reserved_quantity: int
    low_stock_threshold: int
    stock_status: str
    updated_at: datetime


class SupplierInventoryDashboardResponse(BaseModel):
    metrics: SupplierInventoryMetrics
    items: list[SupplierInventoryItem]


# ---------------------------------------------------------------------------
# Public Supplier Storefront (Safe Public Fields Only)
# ---------------------------------------------------------------------------


class PublicSupplierSummary(BaseModel):
    id: UUID
    company_name: str
    business_type: str | None = None
    city: str | None = None
    country: str | None = None
    verification_status: str
    active_products_count: int


class PublicSupplierStorefrontResponse(BaseModel):
    id: UUID
    company_name: str
    business_type: str | None = None
    description: str | None = None
    city: str | None = None
    country: str | None = None
    website: str | None = None
    verification_status: str
    active_products_count: int
    products: list[ProductDetailResponse]


# ---------------------------------------------------------------------------
# Admin Catalog Moderation & Overview
# ---------------------------------------------------------------------------


class AdminProductStatusUpdateRequest(BaseModel):
    """Explicit admin moderation payload, completely separated from supplier is_active."""

    model_config = ConfigDict(extra="forbid")

    is_suspended: bool
    reason: str | None = Field(default=None, max_length=500)

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str | None) -> str | None:
        return normalize_optional_str(value)


class AdminCatalogMetrics(BaseModel):
    total_products: int
    active_products: int
    inactive_products: int
    suspended_products: int
    low_stock_products: int
    out_of_stock_products: int
    total_categories: int


class AdminCatalogOverviewResponse(BaseModel):
    metrics: AdminCatalogMetrics
    products: PaginatedProductsResponse
