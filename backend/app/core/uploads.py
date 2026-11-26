"""Secure product image upload parsing, concurrency bounds, strict format allowlist, pixel decode, metadata stripping, and staged atomic storage."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from io import BytesIO
import os
from pathlib import Path
import re
from uuid import uuid4
import warnings

from fastapi import HTTPException, Request, status
from PIL import Image, UnidentifiedImageError
from PIL.MpoImagePlugin import MpoImageFile
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect

from app.core.config import get_settings
from app.core.rate_limit import upload_concurrency_limiter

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
_BOUNDARY_RE = re.compile(r'(?:^|;)\s*boundary=(?:"([^"]+)"|([^\s;]+))', re.IGNORECASE)

# Per-event-loop bounded upload concurrency semaphore keyed by (loop_id, max_concurrent)
_concurrency_semaphores: dict[tuple[int, int], asyncio.Semaphore] = {}


def _get_upload_semaphore() -> asyncio.Semaphore:
    limit = get_settings().UPLOAD_MAX_CONCURRENT_REQUESTS
    loop = asyncio.get_running_loop()
    key = (id(loop), limit)
    sem = _concurrency_semaphores.get(key)
    if sem is None:
        if len(_concurrency_semaphores) > 32:
            _concurrency_semaphores.clear()
        sem = asyncio.Semaphore(limit)
        _concurrency_semaphores[key] = sem
    return sem


@asynccontextmanager
async def upload_concurrency_slot() -> AsyncGenerator[None, None]:
    """Bound concurrent upload streaming + decoding both per-worker AND deployment-wide (PostgreSQL)."""
    sem = _get_upload_semaphore()
    try:
        await asyncio.wait_for(sem.acquire(), timeout=0.05)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Image upload service is currently busy. Please retry shortly.",
            headers={"Retry-After": "5"},
        ) from exc

    global_slot_id: str | None = None
    try:
        acquired, global_slot_id = await run_in_threadpool(upload_concurrency_limiter.acquire)
        if not acquired:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Image upload service is currently busy. Please retry shortly.",
                headers={"Retry-After": "5"},
            )
        yield
    finally:
        if global_slot_id is not None:
            await run_in_threadpool(upload_concurrency_limiter.release, global_slot_id)
        sem.release()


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


def _extract_multipart_boundary(content_type: str) -> bytes | None:
    match = _BOUNDARY_RE.search(content_type)
    if not match:
        return None
    boundary_str = (match.group(1) or match.group(2) or "").strip()
    if not boundary_str or len(boundary_str) > 200:
        return None
    try:
        return boundary_str.encode("latin-1")
    except UnicodeEncodeError:
        return None


class _StrictCompletionMultiPartParser(MultiPartParser):
    """Starlette MultiPartParser subclass that records whether python-multipart parsed the RFC 7578 closing boundary."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.reached_end = False

    def on_end(self) -> None:
        self.reached_end = True
        super().on_end()


async def parse_bounded_image_upload(request: Request) -> UploadFile:
    """Single-pass bounded multipart parser with Content-Length check, streamed byte cap,
    coroutine-scoped read deadline (`UPLOAD_READ_TIMEOUT_SECONDS`), and parser `on_end` verification.

    Avoids buffering a duplicate full-body copy in memory, converts application read timeouts
    into HTTP 408 without leaking CancelledError, preserves genuine external cancellation,
    and guarantees temp-file cleanup on every failure path.
    """
    settings = get_settings()
    max_image_bytes = settings.MAX_IMAGE_UPLOAD_BYTES
    max_multipart_bytes = max_image_bytes + MULTIPART_OVERHEAD_BYTES
    read_timeout_seconds = settings.UPLOAD_READ_TIMEOUT_SECONDS

    content_type = (request.headers.get("content-type") or "").strip()
    if not content_type.lower().startswith("multipart/form-data"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Image uploads must use multipart/form-data.",
        )

    boundary_bytes = _extract_multipart_boundary(content_type)
    if boundary_bytes is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed multipart Content-Type boundary.",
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

    total_received = 0

    async def _bounded_stream() -> AsyncGenerator[bytes, None]:
        nonlocal total_received
        try:
            async for chunk in request.stream():
                if not chunk:
                    continue
                total_received += len(chunk)
                if total_received > max_multipart_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"Image exceeds the maximum allowed size of {max_image_bytes // (1024 * 1024)} MB.",
                    )
                yield chunk
        except ClientDisconnect as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Image upload was interrupted before completion.",
            ) from exc

    parser = _StrictCompletionMultiPartParser(
        headers=request.headers,
        stream=_bounded_stream(),
        max_files=MAX_MULTIPART_FILES,
        max_fields=MAX_MULTIPART_FIELDS,
        max_part_size=max_image_bytes + (64 * 1024),
    )

    form = None
    try:
        # Apply timeout at the coroutine level around the complete multipart parsing & spooling
        # operation (never inside an async generator) so expiry always converts to TimeoutError -> 408
        # while genuine external task cancellation propagates cleanly as CancelledError.
        async with asyncio.timeout(read_timeout_seconds):
            form = await parser.parse()
    except TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_408_REQUEST_TIMEOUT,
            detail="Image upload timed out before completing.",
        ) from exc
    except HTTPException:
        raise
    except MultiPartException as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed or excessive multipart upload payload.",
        ) from exc

    async def _close_all_form_uploads(except_item: UploadFile | None = None) -> None:
        if form is None:
            return
        for _key, value in form.multi_items():
            if value is not except_item and isinstance(value, UploadFile):
                await value.close()

    if total_received == 0:
        await _close_all_form_uploads()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded image file is empty.",
        )

    if not parser.reached_end:
        await _close_all_form_uploads()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed or incomplete multipart upload payload (missing final boundary).",
        )

    upload_item = form.get("file")
    await _close_all_form_uploads(except_item=upload_item if isinstance(upload_item, UploadFile) else None)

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
    """CPU-bound Pillow decode & metadata-stripping re-encode executed safely off the event loop.

    Note on Pillow JPEG/MPO factory behavior: Pillow registers `jpeg_factory` for `"JPEG"`, which
    inspects APP2 MPF headers and may return an `MpoImageFile` (`format="MPO"`, `n_frames >= 2`).
    We explicitly reject `MpoImageFile`, non-allowlisted `img.format`, and multi-frame/animated
    images BEFORE invoking `img.load()`.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(raw_bytes), formats=ALLOWED_PILLOW_FORMATS) as img:
                detected_format = (img.format or "").upper()
                if isinstance(img, MpoImageFile) or detected_format not in ALLOWED_IMAGE_FORMATS:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Unsupported image format. Only single-frame JPEG, PNG, and WEBP images are permitted.",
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

                if getattr(img, "is_animated", False) or getattr(img, "n_frames", 1) > MAX_IMAGE_FRAMES:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Animated or multi-frame images are not permitted.",
                    )

                # Fully decode pixels (catches truncated/corrupt payloads)
                img.load()

                # Copy raw pixel bytes into a fresh Image instance so all EXIF/XMP/ICC/tEXt metadata is stripped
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
    """Validate MIME, byte size, pixel dimensions, frame count, and fully decode + re-encode."""
    settings = get_settings()
    max_bytes = settings.MAX_IMAGE_UPLOAD_BYTES

    raw_content_type = (upload.content_type or "").split(";")[0].strip().lower()
    if raw_content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported image type. Allowed formats: JPEG, PNG, WEBP.",
        )

    read_timeout_seconds = settings.UPLOAD_READ_TIMEOUT_SECONDS
    buffer = bytearray()
    try:
        async with asyncio.timeout(read_timeout_seconds):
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
    except TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_408_REQUEST_TIMEOUT,
            detail="Image upload timed out before completing.",
        ) from exc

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
    """Persist validated image bytes atomically via staged temp file + fsync + os.replace.

    Cleans up any partial temp file on write/fsync/rename failure so UPLOAD_DIR never retains
    truncated or orphaned files.
    """
    storage_filename = f"{uuid4().hex}{safe_ext}"
    upload_dir = get_upload_dir()
    target_path = (upload_dir / storage_filename).resolve()
    tmp_path = (upload_dir / f".{storage_filename}.tmp").resolve()

    if target_path.parent != upload_dir or tmp_path.parent != upload_dir:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Invalid storage target path.",
        )

    try:
        with open(tmp_path, "wb") as handle:
            handle.write(image_bytes)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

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
