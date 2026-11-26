"""Secure product image upload parsing, strict format allowlist, pixel decode, re-encoding, and path-safe storage."""

from collections.abc import AsyncGenerator
from io import BytesIO
from pathlib import Path
import re
from uuid import uuid4
import warnings

from fastapi import HTTPException, Request, status
from PIL import Image, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect

from app.core.config import get_settings

ALLOWED_IMAGE_FORMATS: dict[str, tuple[str, str]] = {
    "JPEG": ("image/jpeg", ".jpg"),
    "PNG": ("image/png", ".png"),
    "WEBP": ("image/webp", ".webp"),
}

ALLOWED_PILLOW_FORMATS: tuple[str, ...] = tuple(ALLOWED_IMAGE_FORMATS.keys())

ALLOWED_CONTENT_TYPES: set[str] = {
    "image/jpeg",
    "image/png",
    "image/webp",
}

CHUNK_SIZE = 64 * 1024
# Bounded multipart framing overhead for boundary strings and form headers around the image part.
MULTIPART_OVERHEAD_BYTES = 128 * 1024
MAX_MULTIPART_FILES = 1
MAX_MULTIPART_FIELDS = 5
MAX_IMAGE_WIDTH = 4096
MAX_IMAGE_HEIGHT = 4096
MAX_IMAGE_PIXELS = 16_000_000
MAX_IMAGE_FRAMES = 1

# Guard Pillow globally against decompression bombs
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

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


async def _iter_bounded_chunks(data: bytes) -> AsyncGenerator[bytes, None]:
    for offset in range(0, len(data), CHUNK_SIZE):
        yield data[offset : offset + CHUNK_SIZE]


async def parse_bounded_image_upload(request: Request) -> UploadFile:
    """Enforce Content-Length, streamed byte bounds, and bounded multipart parsing BEFORE temp spooling.

    Must be invoked ONLY after authentication, authorization, and rate limiting have succeeded.
    Callers MUST close the returned UploadFile in a `finally:` block to clean up temp storage.
    """
    settings = get_settings()
    max_image_bytes = settings.MAX_IMAGE_UPLOAD_BYTES
    max_multipart_bytes = max_image_bytes + MULTIPART_OVERHEAD_BYTES

    content_type = (request.headers.get("content-type") or "").strip()
    if not content_type.lower().startswith("multipart/form-data"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image uploads must use multipart/form-data.",
        )

    raw_content_length = request.headers.get("content-length")
    if raw_content_length is not None:
        try:
            declared_length = int(raw_content_length.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Content-Length header.",
            ) from exc
        if declared_length < 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid Content-Length header.",
            )
        if declared_length > max_multipart_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Image exceeds the maximum allowed size of {max_image_bytes // (1024 * 1024)} MB.",
            )

    # Stream raw body with hard byte cap (guards missing or spoofed Content-Length headers)
    raw_buffer = bytearray()
    try:
        async for chunk in request.stream():
            if not chunk:
                continue
            raw_buffer.extend(chunk)
            if len(raw_buffer) > max_multipart_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=f"Image exceeds the maximum allowed size of {max_image_bytes // (1024 * 1024)} MB.",
                )
    except ClientDisconnect as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image upload was interrupted before completion.",
        ) from exc

    if not raw_buffer:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded image file is empty.",
        )

    parser = MultiPartParser(
        headers=request.headers,
        stream=_iter_bounded_chunks(bytes(raw_buffer)),
        max_files=MAX_MULTIPART_FILES,
        max_fields=MAX_MULTIPART_FIELDS,
        max_part_size=max_image_bytes + (64 * 1024),
    )
    try:
        form = await parser.parse()
    except MultiPartException as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed or excessive multipart upload payload.",
        ) from exc

    upload_item = form.get("file")
    # Close any extra uploaded files if unexpected keys were sent
    for key, value in form.multi_items():
        if value is not upload_item and isinstance(value, UploadFile):
            await value.close()

    if not isinstance(upload_item, UploadFile):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A multipart 'file' field containing an image is required.",
        )
    return upload_item


def _decode_and_reencode_image_bytes(
    raw_bytes: bytes,
    raw_content_type: str,
    max_bytes: int,
) -> tuple[bytes, str, str]:
    """CPU-bound Pillow decode & metadata-stripping re-encode executed safely off the event loop."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            # Restrict Pillow strictly to JPEG/PNG/WEBP so ~40 unused image decoders are never probed.
            with Image.open(BytesIO(raw_bytes), formats=ALLOWED_PILLOW_FORMATS) as img:
                detected_format = (img.format or "").upper()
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

                width, height = img.size
                if (
                    width <= 0
                    or height <= 0
                    or width > MAX_IMAGE_WIDTH
                    or height > MAX_IMAGE_HEIGHT
                    or (width * height) > MAX_IMAGE_PIXELS
                ):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=(
                            f"Image dimensions exceed maximum allowed limits "
                            f"({MAX_IMAGE_WIDTH}x{MAX_IMAGE_HEIGHT}px / {MAX_IMAGE_PIXELS:,} pixels)."
                        ),
                    )

                if getattr(img, "n_frames", 1) > MAX_IMAGE_FRAMES:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Animated or multi-frame images are not permitted.",
                    )

                # Fully decode pixels (catches truncated/corrupt payloads)
                img.load()

                # Copy raw pixel data into a fresh Image instance to guarantee all EXIF/XMP/ICC/text metadata is stripped
                if detected_format == "JPEG":
                    converted = img.convert("RGB")
                    clean_img = Image.frombytes(converted.mode, converted.size, converted.tobytes())
                    out = BytesIO()
                    clean_img.save(out, format="JPEG", quality=90, optimize=True)
                elif detected_format == "PNG":
                    target_mode = "RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB"
                    converted = img.convert(target_mode)
                    clean_img = Image.frombytes(converted.mode, converted.size, converted.tobytes())
                    out = BytesIO()
                    clean_img.save(out, format="PNG", optimize=True)
                else:
                    target_mode = "RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB"
                    converted = img.convert(target_mode)
                    clean_img = Image.frombytes(converted.mode, converted.size, converted.tobytes())
                    out = BytesIO()
                    clean_img.save(out, format="WEBP", quality=90)

                reencoded_bytes = out.getvalue()
    except HTTPException:
        raise
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        UnidentifiedImageError,
        OSError,
        SyntaxError,
        ValueError,
        EOFError,
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is unsupported, corrupted, truncated, or exceeds safe image decoding limits.",
        )

    if len(reencoded_bytes) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Processed image exceeds the maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
        )

    return reencoded_bytes, canonical_mime, safe_ext


async def validate_and_reencode_product_image(
    upload: UploadFile,
) -> tuple[bytes, str, str, str]:
    """Validate MIME, byte size, pixel dimensions, frame count, and fully decode + re-encode.

    Returns (reencoded_bytes, sanitized_original_name, canonical_content_type, safe_ext).
    Converts truncated images, unsupported formats, and decompression bombs into HTTP 400 (never 500).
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
    reencoded_bytes, canonical_mime, safe_ext = await run_in_threadpool(
        _decode_and_reencode_image_bytes,
        raw_bytes,
        raw_content_type,
        max_bytes,
    )

    return (
        reencoded_bytes,
        sanitize_display_filename(upload.filename),
        canonical_mime,
        safe_ext,
    )


def write_validated_image_bytes(image_bytes: bytes, safe_ext: str) -> str:
    """Persist already-validated image bytes under a random UUID filename inside UPLOAD_DIR."""
    storage_filename = f"{uuid4().hex}{safe_ext}"
    upload_dir = get_upload_dir()
    target_path = (upload_dir / storage_filename).resolve()

    if target_path.parent != upload_dir:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Invalid storage target path.",
        )

    target_path.write_bytes(image_bytes)
    return storage_filename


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
