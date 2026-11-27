"""Secure product image upload parsing, concurrency bounds, strict format allowlist, pixel decode, metadata stripping, and staged atomic storage."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar
from io import BytesIO
import os
from pathlib import Path
import re
import threading
import time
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

# Per-request lease-loss signal for active uploads inside `upload_concurrency_slot()`
_current_upload_lease_lost: ContextVar[threading.Event | None] = ContextVar(
    "_current_upload_lease_lost",
    default=None,
)


def get_current_upload_lease_lost_event() -> threading.Event | None:
    """Return the active upload's lease-loss event, if executing inside `upload_concurrency_slot()`."""
    return _current_upload_lease_lost.get()


def assert_upload_lease_active() -> None:
    """Abort protected upload work if the distributed capacity lease was lost."""
    lease_lost = _current_upload_lease_lost.get()
    if lease_lost is not None and lease_lost.is_set():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Image upload capacity reservation was lost before completion. Please retry.",
            headers={"Retry-After": "5"},
        )


def _safe_release_slot(slot_id: str) -> None:
    try:
        upload_concurrency_limiter.release(slot_id)
    except Exception:
        pass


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
    """Bound concurrent upload streaming + decoding both per-worker AND deployment-wide (PostgreSQL).

    Guarantees:
    - Local per-worker semaphore is ALWAYS released, even on cancellation or DB errors during release.
    - Cancellation while `upload_concurrency_limiter.acquire()` is running in a worker thread
      deterministically reconciles and releases any late successful reservation.
    - Background lease renewal extends active reservations and signals `lease_lost` if the lease
      cannot be maintained so stale owners cannot continue protected work.
    """
    sem = _get_upload_semaphore()
    try:
        await asyncio.wait_for(sem.acquire(), timeout=0.05)
    except TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Image upload service is currently busy. Please retry shortly.",
            headers={"Retry-After": "5"},
        ) from exc

    # Local semaphore is held; outer try/finally guarantees unconditional release.
    try:
        cancel_lock = threading.Lock()
        cancelled_before_handoff = False

        def _acquire_with_cancel_reconciliation() -> tuple[bool, str | None]:
            acquired, slot_id = upload_concurrency_limiter.acquire()
            if not acquired or slot_id is None:
                return False, None
            with cancel_lock:
                if cancelled_before_handoff:
                    _safe_release_slot(slot_id)
                    return False, None
                return True, slot_id

        acquire_task = asyncio.ensure_future(run_in_threadpool(_acquire_with_cancel_reconciliation))
        try:
            acquired, global_slot_id = await acquire_task
        except BaseException:
            with cancel_lock:
                cancelled_before_handoff = True

            def _reconcile_late_acquire(fut: asyncio.Future[tuple[bool, str | None]]) -> None:
                if fut.cancelled():
                    return
                try:
                    if fut.exception() is not None:
                        return
                    res_acquired, res_slot_id = fut.result()
                except BaseException:
                    return
                if res_acquired and res_slot_id is not None:
                    threading.Thread(
                        target=_safe_release_slot,
                        args=(res_slot_id,),
                        daemon=True,
                    ).start()

            acquire_task.add_done_callback(_reconcile_late_acquire)
            raise

        if not acquired or global_slot_id is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Image upload service is currently busy. Please retry shortly.",
                headers={"Retry-After": "5"},
            )

        lease_lost_event = threading.Event()
        lease_token = _current_upload_lease_lost.set(lease_lost_event)
        lease_seconds = upload_concurrency_limiter.get_lease_seconds(global_slot_id)
        renew_interval = max(min(lease_seconds / 3.0, 30.0), 0.05)

        async def _renew_loop(slot_id: str) -> None:
            while True:
                await asyncio.sleep(renew_interval)
                try:
                    ok = await run_in_threadpool(upload_concurrency_limiter.renew, slot_id)
                except Exception:
                    ok = False
                if not ok:
                    lease_lost_event.set()
                    return

        renew_task = asyncio.create_task(_renew_loop(global_slot_id))
        try:
            yield
        finally:
            _current_upload_lease_lost.reset(lease_token)
            renew_task.cancel()
            with suppress(asyncio.CancelledError):
                await renew_task

            release_started = threading.Event()

            def _run_release(slot_id: str) -> None:
                release_started.set()
                upload_concurrency_limiter.release(slot_id)

            try:
                await run_in_threadpool(_run_release, global_slot_id)
            except asyncio.CancelledError:
                if not release_started.is_set():
                    threading.Thread(
                        target=_safe_release_slot,
                        args=(global_slot_id,),
                        daemon=True,
                    ).start()
                raise
            except Exception:
                # Never let a distributed release failure mask the upload outcome or skip sem.release().
                pass
    finally:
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
    """Starlette MultiPartParser subclass that:
    1. Records whether python-multipart parsed the RFC 7578 closing boundary (`on_end`).
    2. Immediately tracks every allocated UploadFile and SpooledTemporaryFile so partially parsed
       or unfinished file parts are always closed on error, truncation, timeout, disconnect, or
       cancellation (never relying solely on a completed FormData return value).
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.reached_end = False
        self._tracked_uploads: list[UploadFile] = []

    def on_headers_finished(self) -> None:
        super().on_headers_finished()
        if self._current_part.file is not None:
            self._tracked_uploads.append(self._current_part.file)

    def on_end(self) -> None:
        self.reached_end = True
        super().on_end()

    def close_tracked_files_sync(self, *, except_upload: UploadFile | None = None) -> None:
        """Synchronously close every tracked spool/UploadFile except `except_upload`."""
        except_file = except_upload.file if except_upload is not None else None
        for upload in self._tracked_uploads:
            if upload is except_upload:
                continue
            try:
                if not upload.file.closed:
                    upload.file.close()
            except Exception:
                pass
        for spool in getattr(self, "_files_to_close_on_error", []):
            if spool is except_file:
                continue
            try:
                if not spool.closed:
                    spool.close()
            except Exception:
                pass

    async def close_tracked_files(self, *, except_upload: UploadFile | None = None) -> None:
        """Close every tracked UploadFile and SpooledTemporaryFile except `except_upload`."""
        except_file = except_upload.file if except_upload is not None else None
        try:
            for upload in self._tracked_uploads:
                if upload is except_upload:
                    continue
                try:
                    await upload.close()
                except BaseException:
                    try:
                        if not upload.file.closed:
                            upload.file.close()
                    except Exception:
                        pass
                    raise
        finally:
            for spool in getattr(self, "_files_to_close_on_error", []):
                if spool is except_file:
                    continue
                try:
                    if not spool.closed:
                        spool.close()
                except Exception:
                    pass


async def parse_bounded_image_upload(
    request: Request,
    *,
    deadline: float | None = None,
) -> UploadFile:
    """Single-pass bounded multipart parser with Content-Length check, streamed byte cap,
    unified monotonic read deadline (`UPLOAD_READ_TIMEOUT_SECONDS`), parser `on_end` verification,
    and guaranteed temporary file closure on every exit path.
    """
    settings = get_settings()
    max_image_bytes = settings.MAX_IMAGE_UPLOAD_BYTES
    max_multipart_bytes = max_image_bytes + MULTIPART_OVERHEAD_BYTES
    read_timeout_seconds = settings.UPLOAD_READ_TIMEOUT_SECONDS
    effective_deadline = (
        deadline if deadline is not None else (time.monotonic() + read_timeout_seconds)
    )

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

    remaining = effective_deadline - time.monotonic()
    if remaining <= 0:
        raise HTTPException(
            status_code=status.HTTP_408_REQUEST_TIMEOUT,
            detail="Image upload timed out before completing.",
        )

    form = None
    try:
        # Apply remaining unified deadline around multipart parsing & spooling so expiry converts
        # to TimeoutError -> HTTP 408 while genuine external cancellation propagates cleanly.
        async with asyncio.timeout(remaining):
            form = await parser.parse()
    except TimeoutError as exc:
        parser.close_tracked_files_sync()
        raise HTTPException(
            status_code=status.HTTP_408_REQUEST_TIMEOUT,
            detail="Image upload timed out before completing.",
        ) from exc
    except HTTPException:
        parser.close_tracked_files_sync()
        raise
    except MultiPartException as exc:
        parser.close_tracked_files_sync()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed or excessive multipart upload payload.",
        ) from exc
    except BaseException:
        parser.close_tracked_files_sync()
        raise

    async def _close_all_uploads(except_item: UploadFile | None = None) -> None:
        try:
            if form is not None:
                for _key, value in form.multi_items():
                    if value is not except_item and isinstance(value, UploadFile):
                        await value.close()
            await parser.close_tracked_files(except_upload=except_item)
        except BaseException:
            parser.close_tracked_files_sync(except_upload=except_item)
            raise

    if total_received == 0:
        await _close_all_uploads()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded image file is empty.",
        )

    if not parser.reached_end:
        await _close_all_uploads()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Malformed or incomplete multipart upload payload (missing final boundary).",
        )

    upload_item = form.get("file")
    keep_item = upload_item if isinstance(upload_item, UploadFile) else None
    await _close_all_uploads(except_item=keep_item)

    if keep_item is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A multipart 'file' field containing an image is required.",
        )

    # Carry the unified monotonic read deadline onto the UploadFile so spool reading shares it.
    setattr(keep_item, "_upload_read_deadline", effective_deadline)
    return keep_item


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
    *,
    deadline: float | None = None,
) -> tuple[bytes, str, str, str]:
    """Validate MIME, byte size, pixel dimensions, frame count, and fully decode + re-encode.

    Shares the unified absolute monotonic deadline established during multipart parsing when
    provided via `deadline` or carried on `upload._upload_read_deadline`.
    """
    assert_upload_lease_active()
    settings = get_settings()
    max_bytes = settings.MAX_IMAGE_UPLOAD_BYTES

    raw_content_type = (upload.content_type or "").split(";")[0].strip().lower()
    if raw_content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported image type. Allowed formats: JPEG, PNG, WEBP.",
        )

    effective_deadline = (
        deadline
        if deadline is not None
        else getattr(upload, "_upload_read_deadline", None)
    )
    if effective_deadline is None:
        effective_deadline = time.monotonic() + settings.UPLOAD_READ_TIMEOUT_SECONDS

    remaining = effective_deadline - time.monotonic()
    if remaining <= 0:
        raise HTTPException(
            status_code=status.HTTP_408_REQUEST_TIMEOUT,
            detail="Image upload timed out before completing.",
        )

    buffer = bytearray()
    try:
        async with asyncio.timeout(remaining):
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

    assert_upload_lease_active()
    raw_bytes = bytes(buffer)
    reencoded_bytes, canonical_mime, safe_ext = await run_in_threadpool(
        _decode_and_reencode_image_bytes,
        raw_bytes,
        raw_content_type,
        max_bytes,
    )
    assert_upload_lease_active()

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
