"""Stage 2 marketplace business logic: categories, products, bulk pricing, inventory, images."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
import logging
import math
import re
import threading
from uuid import UUID, uuid4

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import Text, cast, delete, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased, joinedload, selectinload
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.core.logging_config import log_structured_event
from app.core.uploads import (
    delete_stored_image,
    get_current_upload_lease_lost_event,
    get_upload_dir,
    validate_and_reencode_product_image,
    write_validated_image_bytes,
)
from app.core.validation import escape_like_pattern
from app.db.session import get_worker_session_factory
from app.models import (
    Category,
    InventoryRecord,
    Product,
    ProductImage,
    ProductPricingTier,
    RevokedToken,
    RoleName,
    SupplierProfile,
    User,
)
from app.models.category import CATEGORY_TRIM_CHARS
from app.schemas.marketplace import (
    AdminCatalogMetrics,
    AdminCatalogOverviewResponse,
    CategoryCreateRequest,
    CategoryResponse,
    CategoryUpdateRequest,
    InventoryResponse,
    InventoryUpdateRequest,
    PaginatedProductsResponse,
    PriceCalculationResponse,
    PricingTierInput,
    PricingTierResponse,
    ProductCreateRequest,
    ProductDetailResponse,
    ProductImageResponse,
    ProductSupplierSummary,
    ProductUpdateRequest,
    PublicSupplierStorefrontResponse,
    PublicSupplierSummary,
    SubcategoryResponse,
    SupplierInventoryDashboardResponse,
    SupplierInventoryItem,
    SupplierInventoryMetrics,
)

MAX_IMAGES_PER_PRODUCT = 6
_SLUG_RE = re.compile(r"[^a-z0-9]+")
TWO_PLACES = Decimal("0.01")
ORPHAN_RECONCILE_LOCK_KEY = "upload:orphan_reconcile"
marketplace_logger = logging.getLogger("app.security")


class TransactionOutcome(str, Enum):
    """Explicit three-state transaction outcome model for database + file consistency."""

    DEFINITELY_ROLLED_BACK = "definitely_rolled_back"
    DEFINITELY_COMMITTED = "definitely_committed"
    UNKNOWN_OR_UNSETTLED = "unknown_or_unsettled"


def _quantize_pkr(amount: Decimal) -> Decimal:
    return amount.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def _slugify(text: str) -> str:
    slug = _SLUG_RE.sub("-", text.strip().lower()).strip("-")
    return slug[:120] or "category"


def _format_tier_label(min_qty: int, max_qty: int | None) -> str:
    if max_qty is None:
        return f"{min_qty}+ units"
    if min_qty == max_qty:
        return f"{min_qty} units"
    return f"{min_qty}–{max_qty} units"


def _image_url(image_id: UUID) -> str:
    prefix = get_settings().API_V1_PREFIX.rstrip("/")
    return f"{prefix}/marketplace/images/{image_id}"


def _buyer_visible_products_query():
    """Single source of truth for buyer product visibility across catalog, detail, storefront, counts, and quotes.

    A product is available to buyers if and only if:
    1. Supplier published it (`is_active == True`),
    2. Platform admin has NOT suspended it (`is_admin_suspended == False`),
    3. Owning supplier account is active (`User.is_active == True`),
    4. Available inventory satisfies minimum order quantity (`available_quantity >= min_order_quantity` and `> 0`),
    5. Its parent category is active (`ParentCategory.is_active == True`), and
    6. If assigned a subcategory, that subcategory is also active (`SubCategory.is_active == True`).
    """
    parent_cat = aliased(Category)
    sub_cat = aliased(Category)
    return (
        select(Product)
        .join(InventoryRecord, InventoryRecord.product_id == Product.id)
        .join(SupplierProfile, SupplierProfile.id == Product.supplier_id)
        .join(User, User.id == SupplierProfile.user_id)
        .join(parent_cat, parent_cat.id == Product.category_id)
        .outerjoin(sub_cat, sub_cat.id == Product.subcategory_id)
        .where(
            Product.is_active.is_(True),
            Product.is_admin_suspended.is_(False),
            User.is_active.is_(True),
            InventoryRecord.available_quantity > 0,
            InventoryRecord.available_quantity >= Product.min_order_quantity,
            parent_cat.is_active.is_(True),
            or_(Product.subcategory_id.is_(None), sub_cat.is_active.is_(True)),
        )
    )


def _is_product_buyer_visible(product: Product) -> bool:
    if not product.is_active or product.is_admin_suspended:
        return False
    if product.supplier is None or product.supplier.user is None or not product.supplier.user.is_active:
        return False
    if product.inventory is None:
        return False
    if product.inventory.available_quantity <= 0:
        return False
    if product.inventory.available_quantity < product.min_order_quantity:
        return False
    if product.category is None or not product.category.is_active:
        return False
    if product.subcategory_id is not None:
        if product.subcategory is None or not product.subcategory.is_active:
            return False
    return True


def validate_pricing_tiers(tiers: list[PricingTierInput]) -> list[PricingTierInput]:
    """Validate and sort pricing tiers, rejecting overlaps, invalid ranges, or negative prices."""
    if not tiers:
        return []

    sorted_tiers = sorted(tiers, key=lambda t: t.min_quantity)
    previous: PricingTierInput | None = None
    for tier in sorted_tiers:
        if tier.unit_price_pkr <= Decimal("0"):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Pricing tier unit price must be greater than zero.",
            )
        if tier.min_quantity < 1:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Pricing tier min_quantity must be at least 1.",
            )
        if tier.max_quantity is not None and tier.max_quantity < tier.min_quantity:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Pricing tier max_quantity must be greater than or equal to min_quantity.",
            )
        if previous is not None:
            if previous.max_quantity is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="An open-ended pricing tier (no max_quantity) must be the final tier.",
                )
            if tier.min_quantity <= previous.max_quantity:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Overlapping pricing tiers: {previous.min_quantity}-{previous.max_quantity} "
                        f"overlaps with {tier.min_quantity}-{tier.max_quantity or '+'}."
                    ),
                )
        previous = tier

    return sorted_tiers


def _serialize_product(product: Product) -> ProductDetailResponse:
    inv = product.inventory
    available_qty = inv.available_quantity if inv else 0
    reserved_qty = inv.reserved_quantity if inv else 0
    threshold = inv.low_stock_threshold if inv else 10
    stock_status = inv.stock_status if inv else "OUT_OF_STOCK"

    sorted_tiers = sorted(product.pricing_tiers, key=lambda t: t.min_quantity)
    tier_responses = [
        PricingTierResponse(
            id=t.id,
            min_quantity=t.min_quantity,
            max_quantity=t.max_quantity,
            unit_price_pkr=_quantize_pkr(Decimal(t.unit_price_pkr)),
            label=_format_tier_label(t.min_quantity, t.max_quantity),
        )
        for t in sorted_tiers
    ]

    base_price = _quantize_pkr(Decimal(product.base_price_pkr))
    lowest_price = min([base_price, *[t.unit_price_pkr for t in tier_responses]])

    sorted_images = sorted(product.images, key=lambda img: (not img.is_primary, img.sort_order))
    image_responses = [
        ProductImageResponse(
            id=img.id,
            original_filename=img.original_filename,
            content_type=img.content_type,
            file_size_bytes=img.file_size_bytes,
            is_primary=img.is_primary,
            sort_order=img.sort_order,
            url=_image_url(img.id),
        )
        for img in sorted_images
    ]

    return ProductDetailResponse(
        id=product.id,
        supplier_id=product.supplier_id,
        supplier=ProductSupplierSummary(
            id=product.supplier.id,
            company_name=product.supplier.company_name,
            business_type=product.supplier.business_type,
            city=product.supplier.city,
            country=product.supplier.country,
            verification_status=product.supplier.verification_status,
        ),
        category_id=product.category_id,
        category_name=product.category.name,
        subcategory_id=product.subcategory_id,
        subcategory_name=product.subcategory.name if product.subcategory else None,
        sku=product.sku,
        name=product.name,
        description=product.description,
        unit_of_measure=product.unit_of_measure,
        currency=product.currency,
        base_price_pkr=base_price,
        lowest_unit_price_pkr=lowest_price,
        min_order_quantity=product.min_order_quantity,
        is_active=product.is_active,
        is_admin_suspended=product.is_admin_suspended,
        admin_suspension_reason=product.admin_suspension_reason,
        inventory=InventoryResponse(
            available_quantity=available_qty,
            reserved_quantity=reserved_qty,
            low_stock_threshold=threshold,
            stock_status=stock_status,
        ),
        pricing_tiers=tier_responses,
        images=image_responses,
        created_at=product.created_at,
        updated_at=product.updated_at,
    )


def _product_eager_options():
    return (
        joinedload(Product.supplier).joinedload(SupplierProfile.user),
        joinedload(Product.category),
        joinedload(Product.subcategory),
        joinedload(Product.inventory),
        selectinload(Product.pricing_tiers),
        selectinload(Product.images),
    )


def _get_supplier_profile_or_404(db: Session, current_user: User) -> SupplierProfile:
    supplier = db.scalar(select(SupplierProfile).where(SupplierProfile.user_id == current_user.id))
    if supplier is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier business profile not found.",
        )
    return supplier


def _get_owned_product_or_error(
    db: Session,
    product_id: UUID,
    supplier: SupplierProfile,
    *,
    for_update: bool = False,
) -> Product:
    if for_update:
        # Owner-scoped FOR UPDATE prevents unauthorized rival suppliers from acquiring/waiting on victim row locks
        product = db.scalar(
            select(Product)
            .where(Product.id == product_id, Product.supplier_id == supplier.id)
            .with_for_update()
        )
        if product is None:
            exists_row = db.scalar(select(Product.id).where(Product.id == product_id))
            if exists_row is not None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You are not authorized to access or modify another supplier's product.",
                )
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Product not found.",
            )
        return product

    product = db.scalar(
        select(Product)
        .options(*_product_eager_options())
        .where(Product.id == product_id)
        .execution_options(populate_existing=True)
    )
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found.",
        )
    if product.supplier_id != supplier.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not authorized to access or modify another supplier's product.",
        )
    return product


def _validate_category_pair(
    db: Session,
    category_id: UUID,
    subcategory_id: UUID | None,
) -> tuple[Category, Category | None]:
    category = db.scalar(select(Category).where(Category.id == category_id))
    if category is None or not category.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Selected category does not exist or is inactive.",
        )
    if category.parent_id is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="category_id must reference a top-level category.",
        )

    subcategory: Category | None = None
    if subcategory_id is not None:
        subcategory = db.scalar(select(Category).where(Category.id == subcategory_id))
        if subcategory is None or not subcategory.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Selected subcategory does not exist or is inactive.",
            )
        if subcategory.parent_id != category.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Selected subcategory does not belong to the chosen category.",
            )
    return category, subcategory


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


def list_categories(db: Session, *, include_inactive: bool = False) -> list[CategoryResponse]:
    stmt = (
        select(Category)
        .options(selectinload(Category.subcategories))
        .where(Category.parent_id.is_(None))
        .order_by(Category.name.asc())
    )
    if not include_inactive:
        stmt = stmt.where(Category.is_active.is_(True))

    parents = list(db.scalars(stmt).unique().all())
    result: list[CategoryResponse] = []
    for parent in parents:
        subs = [
            SubcategoryResponse(
                id=sub.id,
                name=sub.name,
                slug=sub.slug,
                parent_id=sub.parent_id,
                description=sub.description,
                is_active=sub.is_active,
            )
            for sub in parent.subcategories
            if include_inactive or sub.is_active
        ]
        result.append(
            CategoryResponse(
                id=parent.id,
                name=parent.name,
                slug=parent.slug,
                parent_id=parent.parent_id,
                description=parent.description,
                is_active=parent.is_active,
                subcategories=subs,
            )
        )
    return result


_CATEGORY_NAME_CONSTRAINTS = (
    "uq_categories_root_normalized_name",
    "uq_categories_child_parent_normalized_name",
    "uq_categories_parent_name",
)
_CATEGORY_SLUG_MAX_RETRIES = 32


def _integrity_constraint_name(exc: IntegrityError) -> str:
    orig = exc.orig
    diag = getattr(orig, "diag", None)
    constraint = getattr(diag, "constraint_name", None)
    if constraint:
        return str(constraint).lower()
    return str(orig or exc).lower()


def _is_category_slug_conflict(exc: IntegrityError) -> bool:
    ident = _integrity_constraint_name(exc)
    return "uq_categories_slug" in ident or "categories_slug_key" in ident or "ix_categories_slug" in ident


def _raise_category_integrity_error(exc: IntegrityError) -> None:
    ident = _integrity_constraint_name(exc)
    if any(name in ident for name in _CATEGORY_NAME_CONSTRAINTS):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A category with this name already exists at this level.",
        )
    if _is_category_slug_conflict(exc):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Category slug conflict detected. Please retry.",
        )
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Category operation conflicted with an existing database constraint.",
    )


def _assert_unique_category_name_at_level(
    db: Session,
    *,
    parent_id: UUID | None,
    name: str,
    exclude_category_id: UUID | None = None,
) -> None:
    """Lock order Level 1: serialize category writes per parent level and enforce normalized uniqueness."""
    level_key = f"category:level:{parent_id if parent_id is not None else 'root'}"
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": level_key},
    )
    stmt = select(Category.id).where(
        Category.parent_id.is_(None) if parent_id is None else Category.parent_id == parent_id,
        # Both expressions use the same database collation as the category name indexes.
        func.lower(func.btrim(cast(Category.name, Text), CATEGORY_TRIM_CHARS))
        == func.lower(func.btrim(cast(name, Text), CATEGORY_TRIM_CHARS)),
    )
    if exclude_category_id is not None:
        stmt = stmt.where(Category.id != exclude_category_id)
    if db.scalar(stmt) is not None:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A category with this name already exists at this level.",
        )


def create_category(db: Session, payload: CategoryCreateRequest) -> CategoryResponse:
    """Create a category with deterministic lock ordering (Level 1: parent level -> Level 2: base slug)
    and savepoint-protected slug retry so cross-parent concurrent creations succeed even under REPEATABLE READ."""
    if payload.parent_id is not None:
        parent = db.scalar(select(Category).where(Category.id == payload.parent_id))
        if parent is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Parent category not found.",
            )
        if parent.parent_id is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Subcategories cannot be nested more than two levels deep.",
            )

    # Lock Level 1: parent level uniqueness
    _assert_unique_category_name_at_level(db, parent_id=payload.parent_id, name=payload.name)

    # Lock Level 2: global base_slug serialization (strictly ordered AFTER Level 1 -> zero deadlocks)
    base_slug = _slugify(payload.name)
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"category:slug:{base_slug}"},
    )

    slug = base_slug
    suffix = 1
    while db.scalar(select(Category.id).where(Category.slug == slug)) is not None:
        suffix += 1
        slug = f"{base_slug}-{suffix}"

    cat: Category | None = None
    for _attempt in range(_CATEGORY_SLUG_MAX_RETRIES):
        candidate = Category(
            name=payload.name,
            slug=slug,
            parent_id=payload.parent_id,
            description=payload.description,
            is_active=True,
        )
        try:
            with db.begin_nested():
                db.add(candidate)
                db.flush()
            cat = candidate
            break
        except IntegrityError as exc:
            if _is_category_slug_conflict(exc):
                suffix += 1
                slug = f"{base_slug}-{suffix}"
                continue
            db.rollback()
            _raise_category_integrity_error(exc)

    if cat is None:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Category slug conflict detected. Please retry.",
        )

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        _raise_category_integrity_error(exc)

    db.refresh(cat)
    return CategoryResponse(
        id=cat.id,
        name=cat.name,
        slug=cat.slug,
        parent_id=cat.parent_id,
        description=cat.description,
        is_active=cat.is_active,
        subcategories=[],
    )


def update_category(
    db: Session,
    category_id: UUID,
    payload: CategoryUpdateRequest,
) -> CategoryResponse:
    cat = db.scalar(
        select(Category)
        .options(selectinload(Category.subcategories))
        .where(Category.id == category_id)
    )
    if cat is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Category not found.",
        )

    update_data = payload.model_dump(exclude_unset=True)
    if "name" in update_data and update_data["name"] is not None:
        _assert_unique_category_name_at_level(
            db,
            parent_id=cat.parent_id,
            name=update_data["name"],
            exclude_category_id=cat.id,
        )
    for field_name, field_value in update_data.items():
        if field_name in {"name", "is_active"} and field_value is None:
            continue
        setattr(cat, field_name, field_value)

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        _raise_category_integrity_error(exc)

    db.refresh(cat)
    return CategoryResponse(
        id=cat.id,
        name=cat.name,
        slug=cat.slug,
        parent_id=cat.parent_id,
        description=cat.description,
        is_active=cat.is_active,
        subcategories=[
            SubcategoryResponse(
                id=s.id,
                name=s.name,
                slug=s.slug,
                parent_id=s.parent_id,
                description=s.description,
                is_active=s.is_active,
            )
            for s in cat.subcategories
        ],
    )


# ---------------------------------------------------------------------------
# Supplier Product Management (Atomic Updates & Strict Moderation Separation)
# ---------------------------------------------------------------------------


def create_supplier_product(
    db: Session,
    current_user: User,
    payload: ProductCreateRequest,
) -> ProductDetailResponse:
    supplier = _get_supplier_profile_or_404(db, current_user)
    _validate_category_pair(db, payload.category_id, payload.subcategory_id)
    validated_tiers = validate_pricing_tiers(payload.pricing_tiers)

    product = Product(
        supplier_id=supplier.id,
        category_id=payload.category_id,
        subcategory_id=payload.subcategory_id,
        sku=payload.sku,
        name=payload.name,
        description=payload.description,
        unit_of_measure=payload.unit_of_measure,
        currency="PKR",
        base_price_pkr=_quantize_pkr(payload.base_price_pkr),
        min_order_quantity=payload.min_order_quantity,
        is_active=True,
        is_admin_suspended=False,
    )
    inventory = InventoryRecord(
        product=product,
        available_quantity=payload.available_quantity,
        reserved_quantity=0,
        low_stock_threshold=payload.low_stock_threshold,
    )
    tier_rows = [
        ProductPricingTier(
            product=product,
            min_quantity=tier.min_quantity,
            max_quantity=tier.max_quantity,
            unit_price_pkr=_quantize_pkr(tier.unit_price_pkr),
        )
        for tier in validated_tiers
    ]

    db.add(product)
    db.add(inventory)
    db.add_all(tier_rows)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A product with this SKU already exists in your catalog.",
        )

    created = db.scalar(
        select(Product).options(*_product_eager_options()).where(Product.id == product.id)
    )
    assert created is not None
    return _serialize_product(created)


def list_supplier_products(
    db: Session,
    current_user: User,
    *,
    q: str | None = None,
    status_filter: str = "all",
    stock_status: str = "all",
    page: int = 1,
    page_size: int = 20,
) -> PaginatedProductsResponse:
    supplier = _get_supplier_profile_or_404(db, current_user)

    base_stmt = (
        select(Product)
        .join(InventoryRecord, InventoryRecord.product_id == Product.id)
        .where(Product.supplier_id == supplier.id)
    )
    if q and q.strip():
        pattern = f"%{escape_like_pattern(q.strip())}%"
        base_stmt = base_stmt.where(
            or_(
                Product.name.ilike(pattern, escape="\\"),
                Product.description.ilike(pattern, escape="\\"),
                Product.sku.ilike(pattern, escape="\\"),
            )
        )
    if status_filter == "active":
        base_stmt = base_stmt.where(Product.is_active.is_(True), Product.is_admin_suspended.is_(False))
    elif status_filter == "inactive":
        base_stmt = base_stmt.where(
            or_(Product.is_active.is_(False), Product.is_admin_suspended.is_(True))
        )

    if stock_status == "out_of_stock":
        base_stmt = base_stmt.where(InventoryRecord.available_quantity == 0)
    elif stock_status == "low_stock":
        base_stmt = base_stmt.where(
            InventoryRecord.available_quantity > 0,
            InventoryRecord.available_quantity <= InventoryRecord.low_stock_threshold,
        )
    elif stock_status == "in_stock":
        base_stmt = base_stmt.where(
            InventoryRecord.available_quantity > InventoryRecord.low_stock_threshold
        )

    total = db.scalar(select(func.count()).select_from(base_stmt.subquery())) or 0
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1

    if total == 0 or page > total_pages:
        return PaginatedProductsResponse(
            items=[],
            total=int(total),
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )

    items_stmt = (
        base_stmt.options(*_product_eager_options())
        .order_by(Product.created_at.desc(), Product.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    products = list(db.scalars(items_stmt).unique().all())

    return PaginatedProductsResponse(
        items=[_serialize_product(p) for p in products],
        total=int(total),
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_supplier_product(
    db: Session,
    current_user: User,
    product_id: UUID,
) -> ProductDetailResponse:
    supplier = _get_supplier_profile_or_404(db, current_user)
    product = _get_owned_product_or_error(db, product_id, supplier)
    return _serialize_product(product)


def update_supplier_product(
    db: Session,
    current_user: User,
    product_id: UUID,
    payload: ProductUpdateRequest,
) -> ProductDetailResponse:
    """Atomically update product details, optional inventory, and optional pricing tiers.

    Serializes concurrent writes per product via PostgreSQL `SELECT ... FOR UPDATE`,
    prevents supplier reactivation of admin-suspended listings, and maps constraint
    conflicts cleanly to HTTP 409 with full transaction rollback.
    """
    supplier = _get_supplier_profile_or_404(db, current_user)
    product = _get_owned_product_or_error(db, product_id, supplier, for_update=True)

    update_data = payload.model_dump(exclude_unset=True)

    # Strict P1 moderation guard: suppliers can NEVER reactivate an admin-suspended product
    if product.is_admin_suspended and update_data.get("is_active") is True:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This product has been suspended by a platform administrator and cannot be reactivated by the supplier.",
        )

    # Validate pricing tiers BEFORE mutating any model state so failed tiers never partially save
    validated_tiers: list[PricingTierInput] | None = None
    if "pricing_tiers" in update_data and payload.pricing_tiers is not None:
        validated_tiers = validate_pricing_tiers(payload.pricing_tiers)

    target_category_id = update_data.get("category_id", product.category_id)
    if "subcategory_id" in update_data:
        target_subcategory_id = update_data["subcategory_id"]
    elif "category_id" in update_data and update_data["category_id"] != product.category_id:
        target_subcategory_id = None
        update_data["subcategory_id"] = None
    else:
        target_subcategory_id = product.subcategory_id

    if "category_id" in update_data or "subcategory_id" in update_data:
        _validate_category_pair(db, target_category_id, target_subcategory_id)

    inventory_fields = {
        k: update_data.pop(k)
        for k in ("available_quantity", "low_stock_threshold")
        if k in update_data
    }
    update_data.pop("pricing_tiers", None)

    for field_name, field_value in update_data.items():
        if field_name == "base_price_pkr" and field_value is not None:
            setattr(product, field_name, _quantize_pkr(field_value))
        elif field_name in {"name", "description", "unit_of_measure", "min_order_quantity", "category_id"} and field_value is None:
            continue
        else:
            setattr(product, field_name, field_value)

    if inventory_fields:
        inv = db.scalar(
            select(InventoryRecord)
            .where(InventoryRecord.product_id == product.id)
            .with_for_update()
        )
        if inv is None:
            db.add(
                InventoryRecord(
                    product_id=product.id,
                    available_quantity=inventory_fields.get("available_quantity") or 0,
                    reserved_quantity=0,
                    low_stock_threshold=(
                        inventory_fields["low_stock_threshold"]
                        if inventory_fields.get("low_stock_threshold") is not None
                        else 10
                    ),
                )
            )
        else:
            if inventory_fields.get("available_quantity") is not None:
                new_available = inventory_fields["available_quantity"]
                if new_available + inv.reserved_quantity > 100_000_000:
                    db.rollback()
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Available quantity plus reserved stock would exceed supported inventory capacity.",
                    )
                inv.available_quantity = new_available
            if inventory_fields.get("low_stock_threshold") is not None:
                inv.low_stock_threshold = inventory_fields["low_stock_threshold"]

    try:
        if validated_tiers is not None:
            # SQL-level delete after FOR UPDATE lock guarantees no stale ORM snapshot overlap
            db.execute(
                delete(ProductPricingTier).where(ProductPricingTier.product_id == product.id)
            )
            db.flush()
            db.add_all(
                [
                    ProductPricingTier(
                        product_id=product.id,
                        min_quantity=tier.min_quantity,
                        max_quantity=tier.max_quantity,
                        unit_price_pkr=_quantize_pkr(tier.unit_price_pkr),
                    )
                    for tier in validated_tiers
                ]
            )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        err_text = str(exc.orig or exc).lower()
        if "uq_products_supplier_sku" in err_text or "sku" in err_text:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A product with this SKU already exists in your catalog.",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conflicting product or pricing-tier update detected. Please retry.",
        )

    db.expire_all()
    refreshed = db.scalar(
        select(Product).options(*_product_eager_options()).where(Product.id == product.id)
    )
    assert refreshed is not None
    return _serialize_product(refreshed)


def deactivate_supplier_product(
    db: Session,
    current_user: User,
    product_id: UUID,
) -> ProductDetailResponse:
    supplier = _get_supplier_profile_or_404(db, current_user)
    product = _get_owned_product_or_error(db, product_id, supplier, for_update=True)
    product.is_active = False
    db.commit()

    db.expire_all()
    refreshed = db.scalar(
        select(Product).options(*_product_eager_options()).where(Product.id == product.id)
    )
    assert refreshed is not None
    return _serialize_product(refreshed)


def replace_product_pricing_tiers(
    db: Session,
    current_user: User,
    product_id: UUID,
    tiers: list[PricingTierInput],
) -> ProductDetailResponse:
    supplier = _get_supplier_profile_or_404(db, current_user)
    validated_tiers = validate_pricing_tiers(tiers)
    product = _get_owned_product_or_error(db, product_id, supplier, for_update=True)

    try:
        db.execute(
            delete(ProductPricingTier).where(ProductPricingTier.product_id == product.id)
        )
        db.flush()
        db.add_all(
            [
                ProductPricingTier(
                    product_id=product.id,
                    min_quantity=tier.min_quantity,
                    max_quantity=tier.max_quantity,
                    unit_price_pkr=_quantize_pkr(tier.unit_price_pkr),
                )
                for tier in validated_tiers
            ]
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Conflicting or overlapping pricing tiers detected. Please retry.",
        )

    db.expire_all()
    refreshed = db.scalar(
        select(Product).options(*_product_eager_options()).where(Product.id == product.id)
    )
    assert refreshed is not None
    return _serialize_product(refreshed)


def update_product_inventory(
    db: Session,
    current_user: User,
    product_id: UUID,
    payload: InventoryUpdateRequest,
) -> ProductDetailResponse:
    supplier = _get_supplier_profile_or_404(db, current_user)
    product = _get_owned_product_or_error(db, product_id, supplier, for_update=True)

    inv = db.scalar(
        select(InventoryRecord)
        .where(InventoryRecord.product_id == product.id)
        .with_for_update()
    )
    if inv is None:
        db.add(
            InventoryRecord(
                product_id=product.id,
                available_quantity=payload.available_quantity,
                reserved_quantity=0,
                low_stock_threshold=payload.low_stock_threshold if payload.low_stock_threshold is not None else 10,
            )
        )
    else:
        if payload.available_quantity + inv.reserved_quantity > 100_000_000:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Available quantity plus reserved stock would exceed supported inventory capacity.",
            )
        inv.available_quantity = payload.available_quantity
        if payload.low_stock_threshold is not None:
            inv.low_stock_threshold = payload.low_stock_threshold

    db.commit()
    db.expire_all()
    refreshed = db.scalar(
        select(Product).options(*_product_eager_options()).where(Product.id == product.id)
    )
    assert refreshed is not None
    return _serialize_product(refreshed)


def get_supplier_inventory_dashboard(
    db: Session,
    current_user: User,
    *,
    stock_status: str = "all",
) -> SupplierInventoryDashboardResponse:
    supplier = _get_supplier_profile_or_404(db, current_user)

    products = list(
        db.scalars(
            select(Product)
            .options(joinedload(Product.inventory), joinedload(Product.category))
            .where(Product.supplier_id == supplier.id)
            .order_by(Product.updated_at.desc())
        )
        .unique()
        .all()
    )

    total_products = len(products)
    active_products = sum(1 for p in products if p.is_active and not p.is_admin_suspended)
    total_available_units = sum(p.inventory.available_quantity if p.inventory else 0 for p in products)
    low_stock_products = sum(
        1 for p in products if p.inventory and p.inventory.stock_status == "LOW_STOCK"
    )
    out_of_stock_products = sum(
        1 for p in products if (not p.inventory or p.inventory.stock_status == "OUT_OF_STOCK")
    )

    items: list[SupplierInventoryItem] = []
    for p in products:
        inv = p.inventory
        status_val = inv.stock_status if inv else "OUT_OF_STOCK"
        if stock_status != "all" and status_val.lower() != stock_status.lower():
            continue
        items.append(
            SupplierInventoryItem(
                product_id=p.id,
                name=p.name,
                sku=p.sku,
                category_name=p.category.name,
                is_active=p.is_active,
                is_admin_suspended=p.is_admin_suspended,
                base_price_pkr=_quantize_pkr(Decimal(p.base_price_pkr)),
                available_quantity=inv.available_quantity if inv else 0,
                reserved_quantity=inv.reserved_quantity if inv else 0,
                low_stock_threshold=inv.low_stock_threshold if inv else 10,
                stock_status=status_val,
                updated_at=inv.updated_at if inv else p.updated_at,
            )
        )

    return SupplierInventoryDashboardResponse(
        metrics=SupplierInventoryMetrics(
            total_products=total_products,
            active_products=active_products,
            total_available_units=total_available_units,
            low_stock_products=low_stock_products,
            out_of_stock_products=out_of_stock_products,
        ),
        items=items,
    )


def _assert_upload_token_valid_under_lock(
    worker_session: Session,
    *,
    token_jti: str | None,
    token_exp: float | None,
) -> None:
    """Validate token expiry and revocation at the lock-protected authorization decision point."""
    if token_exp is not None and datetime.now(timezone.utc).timestamp() >= float(token_exp):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if token_jti:
        revoked = worker_session.scalar(
            select(RevokedToken.id).where(RevokedToken.jti == token_jti)
        )
        if revoked is not None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token has been revoked. Please log in again.",
                headers={"WWW-Authenticate": "Bearer"},
            )


def reconcile_orphaned_upload_files(
    *,
    min_age_seconds: int | None = None,
    batch_size: int = 100,
    clock_skew_margin_seconds: float = 5.0,
) -> int:
    """Safe, bounded, idempotent, multi-worker-safe orphan upload file reconciliation.

    Safety invariants:
    1. Serialized across workers via non-blocking `pg_try_advisory_xact_lock`.
    2. Never deletes files younger than `min_age_seconds`.
    3. Queries `pg_stat_activity` for the oldest open/unsettled transaction in the current database
       and refuses to delete any file whose mtime is at or after `(oldest_xact_start - clock_skew_margin)`,
       so files belonging to active or unsettled transactions can NEVER be deleted.
    4. Queries `product_images` for durable references and deletes ONLY unreferenced files.
    5. Fails closed (deletes nothing, returns 0) if PostgreSQL or `pg_stat_activity` is unavailable.
    """
    if batch_size < 1:
        return 0

    settings = get_settings()
    effective_min_age = (
        int(min_age_seconds)
        if min_age_seconds is not None
        else int(getattr(settings, "UPLOAD_ORPHAN_RECONCILE_MIN_AGE_SECONDS", 900))
    )
    upload_dir = get_upload_dir()

    worker_session: Session | None = None
    try:
        worker_session = get_worker_session_factory()()
        acquired = worker_session.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": ORPHAN_RECONCILE_LOCK_KEY},
        )
        if not acquired:
            worker_session.rollback()
            return 0

        # Query PostgreSQL server time and oldest active/unsettled transaction start time.
        db_now = worker_session.scalar(text("SELECT now()"))
        if db_now is None:
            worker_session.rollback()
            return 0
        if db_now.tzinfo is None:
            db_now = db_now.replace(tzinfo=timezone.utc)

        oldest_active_xact = worker_session.scalar(
            text(
                "SELECT MIN(xact_start) FROM pg_stat_activity "
                "WHERE datname = current_database() "
                "AND pid <> pg_backend_pid() "
                "AND xact_start IS NOT NULL"
            )
        )
        if oldest_active_xact is not None and oldest_active_xact.tzinfo is None:
            oldest_active_xact = oldest_active_xact.replace(tzinfo=timezone.utc)

        age_cutoff = min(
            datetime.now(timezone.utc),
            db_now,
        ) - timedelta(seconds=effective_min_age)
        xact_cutoff = (
            oldest_active_xact - timedelta(seconds=clock_skew_margin_seconds)
            if oldest_active_xact is not None
            else None
        )

        candidates: list[tuple[str, Path]] = []
        try:
            entries = sorted(upload_dir.iterdir(), key=lambda p: p.name)
        except OSError:
            worker_session.rollback()
            return 0

        for entry in entries:
            if len(candidates) >= batch_size:
                break
            try:
                if entry.is_symlink() or not entry.is_file():
                    continue
                resolved = entry.resolve()
                if resolved.parent != upload_dir:
                    continue
                stat_result = resolved.stat()
            except OSError:
                continue

            file_mtime = datetime.fromtimestamp(stat_result.st_mtime, tz=timezone.utc)
            if file_mtime > age_cutoff:
                continue
            if xact_cutoff is not None and file_mtime >= xact_cutoff:
                # An active or unsettled transaction started before/around this file's creation.
                continue
            candidates.append((entry.name, resolved))

        if not candidates:
            worker_session.commit()
            return 0

        candidate_names = [name for name, _ in candidates]
        referenced = set(
            worker_session.scalars(
                select(ProductImage.storage_filename).where(
                    ProductImage.storage_filename.in_(candidate_names)
                )
            ).all()
        )

        deleted_count = 0
        for name, resolved_path in candidates:
            if name in referenced:
                continue
            try:
                resolved_path.unlink(missing_ok=True)
                deleted_count += 1
            except OSError:
                continue

        worker_session.commit()
        return deleted_count
    except Exception as exc:
        if worker_session is not None:
            try:
                worker_session.rollback()
            except Exception:
                pass
        log_structured_event(
            marketplace_logger,
            logging.WARNING,
            "upload_orphan_reconcile_failed",
            error_type=type(exc).__name__,
        )
        return 0
    finally:
        if worker_session is not None:
            worker_session.close()


def _persist_supplier_product_image_sync(
    user_id: UUID,
    product_id: UUID,
    *,
    token_jti: str | None = None,
    token_exp: float | None = None,
    reencoded_bytes: bytes,
    original_name: str,
    content_type: str,
    safe_ext: str,
    lease_lost_event: threading.Event | None = None,
) -> ProductImageResponse:
    """Open an independent worker DB session, revalidate token/user/role/ownership under lock, and commit atomically.

    Deterministic lock order (zero deadlock cycles):
      1. `auth_token:{jti}` shared advisory lock (`logout_user` takes exclusive lock on same key only)
      2. `User` (`FOR SHARE OF users`)
      3. `Product` (`FOR UPDATE`, owner-scoped)

    Persistence authorization decision point:
      Strictly AFTER acquiring ALL blocking locks (Levels 1, 2, and 3), revalidates token expiry,
      token revocation, account activity, supplier role, product ownership, and active capacity lease
      before writing any file or inserting a `ProductImage` row.

    Three-state transaction outcome model:
      - `DEFINITELY_ROLLED_BACK`: Failure occurred before `commit()` was sent, OR PostgreSQL
        explicitly rejected the transaction (e.g., `IntegrityError`). Safe to delete staged file.
      - `DEFINITELY_COMMITTED`: `commit()` returned cleanly. NEVER delete file even if post-commit
        refresh/serialization fails.
      - `UNKNOWN_OR_UNSETTLED`: `commit()` raised an ambiguous error (e.g., `OperationalError` /
        connection loss). NEVER treat an absent row observed by another transaction as proof of
        rollback; preserve the file for safe, bounded orphan reconciliation.
    """
    worker_session = get_worker_session_factory()()
    storage_filename: str | None = None
    image_id = uuid4()
    outcome = TransactionOutcome.DEFINITELY_ROLLED_BACK
    image_row: ProductImage | None = None

    try:
        # Level 1: Shared advisory lock on token jti serializes against concurrent logout_user()
        if token_jti:
            worker_session.execute(
                text("SELECT pg_advisory_xact_lock_shared(hashtextextended(:lock_key, 0))"),
                {"lock_key": f"auth_token:{token_jti}"},
            )

        # Level 2: Shared row lock on User serializes against concurrent deactivation / role changes
        user = worker_session.scalar(
            select(User)
            .options(joinedload(User.role))
            .where(User.id == user_id)
            .with_for_update(read=True, of=User)
        )
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authenticated user account no longer exists.",
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User account is inactive.",
            )
        if user.role_name != RoleName.SUPPLIER.value:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions to access this resource.",
            )

        # Fast-fail token check before contending for the Product row lock
        _assert_upload_token_valid_under_lock(
            worker_session,
            token_jti=token_jti,
            token_exp=token_exp,
        )

        # Level 3: Owner-scoped Product FOR UPDATE lock
        supplier = _get_supplier_profile_or_404(worker_session, user)
        product = _get_owned_product_or_error(worker_session, product_id, supplier, for_update=True)

        # Persistence authorization decision point — strictly AFTER all blocking locks (1, 2, 3):
        if lease_lost_event is not None and lease_lost_event.is_set():
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Image upload capacity reservation was lost before persistence. Please retry.",
                headers={"Retry-After": "5"},
            )
        if not user.is_active or user.role_name != RoleName.SUPPLIER.value:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions to access this resource.",
            )
        if product.supplier_id != supplier.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You are not authorized to access or modify another supplier's product.",
            )
        _assert_upload_token_valid_under_lock(
            worker_session,
            token_jti=token_jti,
            token_exp=token_exp,
        )

        existing_images = list(
            worker_session.scalars(
                select(ProductImage)
                .where(ProductImage.product_id == product.id)
                .order_by(ProductImage.sort_order.asc())
            ).all()
        )
        if len(existing_images) >= MAX_IMAGES_PER_PRODUCT:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"A product can have at most {MAX_IMAGES_PER_PRODUCT} images.",
            )

        has_primary = any(img.is_primary for img in existing_images)
        next_order = max((img.sort_order for img in existing_images), default=-1) + 1
        storage_filename = write_validated_image_bytes(reencoded_bytes, safe_ext)

        image_row = ProductImage(
            id=image_id,
            product_id=product.id,
            storage_filename=storage_filename,
            original_filename=original_name,
            content_type=content_type,
            file_size_bytes=len(reencoded_bytes),
            is_primary=not has_primary,
            sort_order=next_order,
        )
        worker_session.add(image_row)
        outcome = TransactionOutcome.UNKNOWN_OR_UNSETTLED
        worker_session.commit()
        outcome = TransactionOutcome.DEFINITELY_COMMITTED
    except Exception as exc:
        if outcome is TransactionOutcome.UNKNOWN_OR_UNSETTLED and isinstance(exc, IntegrityError):
            # PostgreSQL explicitly rejected the transaction due to a constraint violation.
            outcome = TransactionOutcome.DEFINITELY_ROLLED_BACK

        if outcome is not TransactionOutcome.DEFINITELY_COMMITTED:
            try:
                worker_session.rollback()
            except Exception:
                pass
            if storage_filename is not None:
                if outcome is TransactionOutcome.DEFINITELY_ROLLED_BACK:
                    delete_stored_image(storage_filename)
                else:
                    # Outcome is UNKNOWN_OR_UNSETTLED: preserve the backing file on disk so an
                    # unsettled or delayed commit can NEVER lose its stored image.
                    log_structured_event(
                        marketplace_logger,
                        logging.WARNING,
                        "upload_commit_outcome_unknown",
                        image_id=str(image_id),
                        storage_filename=storage_filename,
                        error_type=type(exc).__name__,
                    )
        worker_session.close()
        raise

    # Post-commit response construction: outcome is DEFINITELY_COMMITTED; NEVER delete storage_filename.
    try:
        assert image_row is not None
        worker_session.refresh(image_row)
        return ProductImageResponse(
            id=image_row.id,
            original_filename=image_row.original_filename,
            content_type=image_row.content_type,
            file_size_bytes=image_row.file_size_bytes,
            is_primary=image_row.is_primary,
            sort_order=image_row.sort_order,
            url=_image_url(image_row.id),
        )
    finally:
        worker_session.close()


async def precheck_supplier_product_upload_access(
    user_id: UUID,
    product_id: UUID,
) -> None:
    """Verify supplier owns product in an independent short-lived worker session closed before I/O."""

    def _precheck_and_close() -> None:
        worker_session = get_worker_session_factory()()
        try:
            supplier = worker_session.scalar(
                select(SupplierProfile).where(SupplierProfile.user_id == user_id)
            )
            if supplier is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Supplier business profile not found.",
                )
            _get_owned_product_or_error(worker_session, product_id, supplier)
        finally:
            worker_session.rollback()
            worker_session.close()

    await run_in_threadpool(_precheck_and_close)


async def upload_supplier_product_image(
    user_id: UUID,
    product_id: UUID,
    upload: UploadFile,
    *,
    token_jti: str | None = None,
    token_exp: float | None = None,
    skip_precheck: bool = False,
) -> ProductImageResponse:
    """Validate, decode, re-encode, and commit image using independent worker-thread DB sessions."""
    if not skip_precheck:
        await precheck_supplier_product_upload_access(user_id, product_id)

    reencoded_bytes, original_name, content_type, safe_ext = (
        await validate_and_reencode_product_image(upload)
    )
    lease_lost_event = get_current_upload_lease_lost_event()

    return await run_in_threadpool(
        _persist_supplier_product_image_sync,
        user_id,
        product_id,
        token_jti=token_jti,
        token_exp=token_exp,
        reencoded_bytes=reencoded_bytes,
        original_name=original_name,
        content_type=content_type,
        safe_ext=safe_ext,
        lease_lost_event=lease_lost_event,
    )


def delete_supplier_product_image(
    db: Session,
    current_user: User,
    product_id: UUID,
    image_id: UUID,
) -> None:
    supplier = _get_supplier_profile_or_404(db, current_user)
    product = _get_owned_product_or_error(db, product_id, supplier, for_update=True)

    target = db.scalar(
        select(ProductImage).where(
            ProductImage.id == image_id,
            ProductImage.product_id == product.id,
        )
    )
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product image not found.",
        )

    storage_filename = target.storage_filename
    was_primary = target.is_primary
    db.delete(target)
    db.flush()

    if was_primary:
        next_image = db.scalar(
            select(ProductImage)
            .where(ProductImage.product_id == product.id)
            .order_by(ProductImage.sort_order.asc())
            .limit(1)
        )
        if next_image is not None:
            next_image.is_primary = True

    db.commit()
    delete_stored_image(storage_filename)


def get_supplier_owned_image(
    db: Session,
    current_user: User,
    product_id: UUID,
    image_id: UUID,
) -> ProductImage:
    supplier = _get_supplier_profile_or_404(db, current_user)
    product = _get_owned_product_or_error(db, product_id, supplier)
    image = db.scalar(
        select(ProductImage).where(
            ProductImage.id == image_id,
            ProductImage.product_id == product.id,
        )
    )
    if image is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product image not found.")
    return image


def get_admin_product_image(
    db: Session,
    product_id: UUID,
    image_id: UUID,
) -> ProductImage:
    image = db.scalar(
        select(ProductImage).where(
            ProductImage.id == image_id,
            ProductImage.product_id == product_id,
        )
    )
    if image is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product image not found.")
    return image


def get_buyer_visible_image(db: Session, image_id: UUID) -> ProductImage:
    """Return a ProductImage only if its owning product is currently visible to buyers."""
    image = db.scalar(
        select(ProductImage)
        .options(
            joinedload(ProductImage.product).joinedload(Product.supplier).joinedload(SupplierProfile.user),
            joinedload(ProductImage.product).joinedload(Product.inventory),
            joinedload(ProductImage.product).joinedload(Product.category),
            joinedload(ProductImage.product).joinedload(Product.subcategory),
        )
        .where(ProductImage.id == image_id)
    )
    if image is None or image.product is None or not _is_product_buyer_visible(image.product):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image not found.")
    return image


# ---------------------------------------------------------------------------
# Buyer Marketplace Browsing, Search, Bulk Price Calculation & Storefronts
# ---------------------------------------------------------------------------


def browse_marketplace_products(
    db: Session,
    *,
    q: str | None = None,
    category_id: UUID | None = None,
    subcategory_id: UUID | None = None,
    supplier_id: UUID | None = None,
    min_price: Decimal | None = None,
    max_price: Decimal | None = None,
    sort_by: str = "newest",
    page: int = 1,
    page_size: int = 12,
) -> PaginatedProductsResponse:
    if min_price is not None and max_price is not None and min_price > max_price:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="min_price cannot be greater than max_price.",
        )

    base_stmt = _buyer_visible_products_query()

    if q and q.strip():
        pattern = f"%{escape_like_pattern(q.strip())}%"
        base_stmt = base_stmt.where(
            or_(
                Product.name.ilike(pattern, escape="\\"),
                Product.description.ilike(pattern, escape="\\"),
                Product.sku.ilike(pattern, escape="\\"),
                SupplierProfile.company_name.ilike(pattern, escape="\\"),
            )
        )

    if category_id is not None:
        base_stmt = base_stmt.where(
            or_(Product.category_id == category_id, Product.subcategory_id == category_id)
        )
    if subcategory_id is not None:
        base_stmt = base_stmt.where(Product.subcategory_id == subcategory_id)
    if supplier_id is not None:
        base_stmt = base_stmt.where(Product.supplier_id == supplier_id)
    if min_price is not None:
        base_stmt = base_stmt.where(Product.base_price_pkr >= min_price)
    if max_price is not None:
        base_stmt = base_stmt.where(Product.base_price_pkr <= max_price)

    total = db.scalar(select(func.count()).select_from(base_stmt.subquery())) or 0
    total_pages = max(1, math.ceil(total / page_size)) if total > 0 else 1

    if total == 0 or page > total_pages:
        return PaginatedProductsResponse(
            items=[],
            total=int(total),
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        )

    order_clause = {
        "price_asc": Product.base_price_pkr.asc(),
        "price_desc": Product.base_price_pkr.desc(),
        "name_asc": Product.name.asc(),
        "newest": Product.created_at.desc(),
    }.get(sort_by, Product.created_at.desc())

    items_stmt = (
        base_stmt.options(*_product_eager_options())
        .order_by(order_clause, Product.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    products = list(db.scalars(items_stmt).unique().all())

    return PaginatedProductsResponse(
        items=[_serialize_product(p) for p in products],
        total=int(total),
        page=page,
        page_size=page_size,
        total_pages=total_pages,
    )


def get_marketplace_product_detail(db: Session, product_id: UUID) -> ProductDetailResponse:
    product = db.scalar(
        _buyer_visible_products_query()
        .options(*_product_eager_options())
        .where(Product.id == product_id)
    )
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product is not available for purchase.",
        )
    return _serialize_product(product)


def calculate_bulk_price(
    db: Session,
    product_id: UUID,
    quantity: int,
) -> PriceCalculationResponse:
    product = db.scalar(
        select(Product)
        .options(
            joinedload(Product.supplier).joinedload(SupplierProfile.user),
            joinedload(Product.inventory),
            joinedload(Product.category),
            joinedload(Product.subcategory),
            selectinload(Product.pricing_tiers),
        )
        .where(Product.id == product_id)
    )
    if (
        product is None
        or not product.is_active
        or product.is_admin_suspended
        or product.supplier is None
        or product.supplier.user is None
        or not product.supplier.user.is_active
        or product.category is None
        or not product.category.is_active
        or (
            product.subcategory_id is not None
            and (product.subcategory is None or not product.subcategory.is_active)
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product is not available for purchase.",
        )

    available_stock = product.inventory.available_quantity if product.inventory else 0
    if available_stock <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This product is currently out of stock.",
        )
    if available_stock < product.min_order_quantity:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Available stock is below the minimum order quantity for this product.",
        )
    if quantity < product.min_order_quantity:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Minimum order quantity for this product is {product.min_order_quantity}.",
        )
    if quantity > available_stock:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Requested quantity ({quantity}) exceeds available stock ({available_stock}).",
        )

    base_unit_price = _quantize_pkr(Decimal(product.base_price_pkr))
    applied_unit_price = base_unit_price
    applied_tier_id: UUID | None = None
    applied_tier_label = "Standard base price"

    sorted_tiers = sorted(product.pricing_tiers, key=lambda t: t.min_quantity)
    for tier in sorted_tiers:
        if quantity >= tier.min_quantity and (
            tier.max_quantity is None or quantity <= tier.max_quantity
        ):
            applied_unit_price = _quantize_pkr(Decimal(tier.unit_price_pkr))
            applied_tier_id = tier.id
            applied_tier_label = _format_tier_label(tier.min_quantity, tier.max_quantity)
            break

    qty_dec = Decimal(quantity)
    total_amount = _quantize_pkr(applied_unit_price * qty_dec)
    base_total = _quantize_pkr(base_unit_price * qty_dec)
    savings = _quantize_pkr(max(Decimal("0.00"), base_total - total_amount))

    return PriceCalculationResponse(
        product_id=product.id,
        currency="PKR",
        quantity=quantity,
        unit_price_pkr=applied_unit_price,
        total_amount_pkr=total_amount,
        base_unit_price_pkr=base_unit_price,
        savings_pkr=savings,
        applied_tier_id=applied_tier_id,
        applied_tier_label=applied_tier_label,
        available_stock=available_stock,
    )


def list_public_suppliers(db: Session) -> list[PublicSupplierSummary]:
    suppliers = list(
        db.scalars(
            select(SupplierProfile)
            .join(User, User.id == SupplierProfile.user_id)
            .where(User.is_active.is_(True))
            .order_by(SupplierProfile.company_name.asc())
        ).all()
    )
    visible_subq = _buyer_visible_products_query().subquery()
    active_counts_rows = db.execute(
        select(visible_subq.c.supplier_id, func.count(visible_subq.c.id)).group_by(
            visible_subq.c.supplier_id
        )
    ).all()
    counts_map = {row[0]: int(row[1]) for row in active_counts_rows}

    return [
        PublicSupplierSummary(
            id=s.id,
            company_name=s.company_name,
            business_type=s.business_type,
            city=s.city,
            country=s.country,
            verification_status=s.verification_status,
            active_products_count=counts_map.get(s.id, 0),
        )
        for s in suppliers
    ]


def get_public_supplier_storefront(
    db: Session,
    supplier_id: UUID,
) -> PublicSupplierStorefrontResponse:
    supplier = db.scalar(
        select(SupplierProfile)
        .join(User, User.id == SupplierProfile.user_id)
        .where(SupplierProfile.id == supplier_id, User.is_active.is_(True))
    )
    if supplier is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier not found.",
        )

    available_products = list(
        db.scalars(
            _buyer_visible_products_query()
            .options(*_product_eager_options())
            .where(Product.supplier_id == supplier.id)
            .order_by(Product.created_at.desc())
        )
        .unique()
        .all()
    )

    return PublicSupplierStorefrontResponse(
        id=supplier.id,
        company_name=supplier.company_name,
        business_type=supplier.business_type,
        description=supplier.description,
        city=supplier.city,
        country=supplier.country,
        website=supplier.website,
        verification_status=supplier.verification_status,
        active_products_count=len(available_products),
        products=[_serialize_product(p) for p in available_products],
    )


# ---------------------------------------------------------------------------
# Admin Product Moderation & Category Overview
# ---------------------------------------------------------------------------


def get_admin_catalog_overview(
    db: Session,
    *,
    q: str | None = None,
    category_id: UUID | None = None,
    supplier_id: UUID | None = None,
    status_filter: str = "all",
    page: int = 1,
    page_size: int = 20,
) -> AdminCatalogOverviewResponse:
    total_products = db.scalar(select(func.count(Product.id))) or 0
    active_products = (
        db.scalar(
            select(func.count(Product.id)).where(
                Product.is_active.is_(True),
                Product.is_admin_suspended.is_(False),
            )
        )
        or 0
    )
    suspended_products = (
        db.scalar(select(func.count(Product.id)).where(Product.is_admin_suspended.is_(True))) or 0
    )
    inactive_products = (
        db.scalar(
            select(func.count(Product.id)).where(
                Product.is_active.is_(False),
                Product.is_admin_suspended.is_(False),
            )
        )
        or 0
    )
    low_stock_products = (
        db.scalar(
            select(func.count(InventoryRecord.id)).where(
                InventoryRecord.available_quantity > 0,
                InventoryRecord.available_quantity <= InventoryRecord.low_stock_threshold,
            )
        )
        or 0
    )
    out_of_stock_products = (
        db.scalar(
            select(func.count(InventoryRecord.id)).where(InventoryRecord.available_quantity == 0)
        )
        or 0
    )
    total_categories = db.scalar(select(func.count(Category.id))) or 0

    base_stmt = (
        select(Product)
        .join(SupplierProfile, SupplierProfile.id == Product.supplier_id)
        .join(InventoryRecord, InventoryRecord.product_id == Product.id)
    )
    if q and q.strip():
        pattern = f"%{escape_like_pattern(q.strip())}%"
        base_stmt = base_stmt.where(
            or_(
                Product.name.ilike(pattern, escape="\\"),
                Product.sku.ilike(pattern, escape="\\"),
                SupplierProfile.company_name.ilike(pattern, escape="\\"),
            )
        )
    if category_id is not None:
        base_stmt = base_stmt.where(
            or_(Product.category_id == category_id, Product.subcategory_id == category_id)
        )
    if supplier_id is not None:
        base_stmt = base_stmt.where(Product.supplier_id == supplier_id)
    if status_filter == "active":
        base_stmt = base_stmt.where(
            Product.is_active.is_(True),
            Product.is_admin_suspended.is_(False),
        )
    elif status_filter == "inactive":
        base_stmt = base_stmt.where(
            Product.is_active.is_(False),
            Product.is_admin_suspended.is_(False),
        )
    elif status_filter == "suspended":
        base_stmt = base_stmt.where(Product.is_admin_suspended.is_(True))

    filtered_total = db.scalar(select(func.count()).select_from(base_stmt.subquery())) or 0
    total_pages = max(1, math.ceil(filtered_total / page_size)) if filtered_total > 0 else 1

    if filtered_total == 0 or page > total_pages:
        rows = []
    else:
        rows = list(
            db.scalars(
                base_stmt.options(*_product_eager_options())
                .order_by(Product.created_at.desc(), Product.id.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
            .unique()
            .all()
        )

    return AdminCatalogOverviewResponse(
        metrics=AdminCatalogMetrics(
            total_products=int(total_products),
            active_products=int(active_products),
            inactive_products=int(inactive_products),
            suspended_products=int(suspended_products),
            low_stock_products=int(low_stock_products),
            out_of_stock_products=int(out_of_stock_products),
            total_categories=int(total_categories),
        ),
        products=PaginatedProductsResponse(
            items=[_serialize_product(p) for p in rows],
            total=int(filtered_total),
            page=page,
            page_size=page_size,
            total_pages=total_pages,
        ),
    )


def admin_update_product_moderation(
    db: Session,
    product_id: UUID,
    *,
    is_suspended: bool,
    reason: str | None = None,
) -> ProductDetailResponse:
    """Admin-only moderation toggle; never overwritten by supplier self-service routes."""
    product = db.scalar(
        select(Product).where(Product.id == product_id).with_for_update()
    )
    if product is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found.",
        )
    product.is_admin_suspended = is_suspended
    product.admin_suspension_reason = reason if is_suspended else None
    db.commit()
    db.expire_all()
    refreshed = db.scalar(
        select(Product).options(*_product_eager_options()).where(Product.id == product.id)
    )
    assert refreshed is not None
    return _serialize_product(refreshed)
