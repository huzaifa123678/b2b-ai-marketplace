"""Secure product image upload validation, storage, and path-safe retrieval."""

from io import BytesIO
from pathlib import Path
import re
from uuid import uuid4

from fastapi import HTTPException, UploadFile, status
from PIL import Image, UnidentifiedImageError

from app.core.config import get_settings

ALLOWED_IMAGE_FORMATS: dict[str, tuple[str, str]] = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "WEBP": ("image/webp", ".webp"),
}

ALLOWED_CONTENT_TYPES: set[str] = {
    "image/jpeg",
    "image/png",
    "image/webp",
}

CHUNK_SIZE = 64 * 1024
_FILENAME_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")


def get_upload_dir() -> Path:
    upload_dir = Path(get_settings().UPLOAD_DIR).resolve()
    upload_dir.mkdir(parents=True, exist_ok=True)
    return upload_dir


def sanitize_display_filename(filename: str | None) -> str:
    if not filename:
        return "product-image"
    base = Path(filename).name
    cleaned = _FILENAME_SAFE_RE.sub("_", base).strip("._")
    return cleaned[:200] or "product-image"


async def save_validated_product_image(upload: UploadFile) -> tuple[str, str, str, int]:
    """Validate an uploaded image strictly by MIME, size, and Pillow image decoding.

    Returns (storage_filename, sanitized_original_name, canonical_content_type, size_bytes).
    Never trusts client-provided filenames or extensions for filesystem paths.
    """
    settings = get_settings()
    max_bytes = settings.MAX_IMAGE_UPLOAD_BYTES

    raw_content_type = (upload.content_type or "").split(";")[0].strip().lower()
    if raw_content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported image type. Allowed formats: JPEG, PNG, WEBP.",
        )

    buffer = bytearray()
    while True:
        chunk = await upload.read(CHUNK_SIZE)
        if not chunk:
            break
        buffer.extend(chunk)
        if len(buffer) > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Image exceeds the maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
            )

    if len(buffer) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded image file is empty.",
        )

    raw_bytes = bytes(buffer)

    # Verify actual image binary structure using Pillow (blocks SVG/HTML/JS/renamed executables)
    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            detected_format = (img.format or "").upper()
            img.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is not a valid image.",
        )

    if detected_format not in ALLOWED_IMAGE_FORMATS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported image format. Only JPEG, PNG, and WEBP images are permitted.",
        )

    canonical_mime, safe_ext = ALLOWED_IMAGE_FORMATS[detected_format]
    if raw_content_type != canonical_mime:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image Content-Type does not match actual image binary format.",
        )

    storage_filename = f"{uuid4().hex}{safe_ext}"
    upload_dir = get_upload_dir()
    target_path = (upload_dir / storage_filename).resolve()

    if target_path.parent != upload_dir:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Invalid storage target path.",
        )

    target_path.write_bytes(raw_bytes)
    return (
        storage_filename,
        sanitize_display_filename(upload.filename),
        canonical_mime,
        len(raw_bytes),
    )


def resolve_stored_image_path(storage_filename: str) -> Path:
    """Resolve a stored image filename safely inside UPLOAD_DIR without traversal."""
    if "/" in storage_filename or "\\" in storage_filename or ".." in storage_filename:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid image reference.")

    upload_dir = get_upload_dir()
    candidate = (upload_dir / storage_filename).resolve()
    if candidate.parent != upload_dir or not candidate.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Image file not found.")
    return candidate


def delete_stored_image(storage_filename: str) -> None:
    """Delete a stored image file safely if it exists inside UPLOAD_DIR."""
    if "/" in storage_filename or "\\" in storage_filename or ".." in storage_filename:
        return
    upload_dir = get_upload_dir()
    candidate = (upload_dir / storage_filename).resolve()
    if candidate.parent == upload_dir and candidate.is_file():
        candidate.unlink(missing_ok=True)
