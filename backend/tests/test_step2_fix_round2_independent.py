"""Independent Step 2 Fix Round 2 re-review — regression tests for confirmed uncovered defects.

Each test reproduces a defect confirmed during the focused independent re-review of
`2f2bd14f2b7bdf3bc77773efd180c7e2623550b9`. Tests use only the isolated TEST_DATABASE_URL
fixtures from conftest and the disposable test UPLOAD_DIR.

- R2I-01: Logout committed during upload persistence is not serialized against the
          `User FOR SHARE` pre-commit revalidation (revocation lookup without a conflicting lock).
- R2I-02: A failure raised AFTER a successful COMMIT deletes the file backing the committed
          ProductImage row (DB row references a missing file).
- R2I-03: The upload read deadline (`asyncio.timeout` inside an async generator) leaks a raw
          `CancelledError` instead of HTTP 408 when it expires while the parser is awaiting work.
"""

from __future__ import annotations

from datetime import timedelta
import asyncio
import threading
from uuid import UUID

from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from app.core import uploads as uploads_module
from app.core.config import get_settings
from app.core.security import create_access_token, decode_access_token
from app.models import ProductImage, User
from tests.conftest import TestingSessionLocal
from tests.test_step2_fix_round2 import (
    _create_product,
    _get_seeded_category_id,
    _make_png_bytes,
    _register_supplier,
)


def test_r2i_01_logout_committed_during_upload_persistence_is_serialized(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If a logout commits while the upload's pre-commit revalidation transaction is open,
    the upload must either be rejected (401, zero rows) or the logout must wait for the
    upload commit. Accepting the upload after logout already committed means the
    `User FOR SHARE` lock does not serialize revocation."""
    from app.services import auth_service, marketplace_service

    sup = _register_supplier(client, "r2i.logout.race@example.com", "Logout Race Co")
    token = sup["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    payload = decode_access_token(token)
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, headers, cat_id, sku="R2I-LOGOUT-01")
    url = f"/api/v1/supplier/products/{prod['id']}/images"

    real_write = marketplace_service.write_validated_image_bytes
    state: dict[str, object] = {}

    def _logout_in_independent_session() -> None:
        sess = TestingSessionLocal()
        try:
            user = sess.get(User, UUID(sup["user"]["id"]))
            assert user is not None
            auth_service.logout_user(sess, payload, user)
        finally:
            sess.close()

    def write_with_concurrent_logout(image_bytes: bytes, safe_ext: str) -> str:
        # Runs inside the upload's open revalidation transaction (after the revocation lookup).
        logout_thread = threading.Thread(target=_logout_in_independent_session, daemon=True)
        logout_thread.start()
        logout_thread.join(timeout=1.5)
        state["logout_committed_before_upload_commit"] = not logout_thread.is_alive()
        state["thread"] = logout_thread
        return real_write(image_bytes, safe_ext)

    monkeypatch.setattr(marketplace_service, "write_validated_image_bytes", write_with_concurrent_logout)
    res = client.post(url, headers=headers, files={"file": ("race.png", _make_png_bytes(), "image/png")})
    logout_thread = state.get("thread")
    if isinstance(logout_thread, threading.Thread):
        logout_thread.join(timeout=10.0)

    db_session.expire_all()
    saved = list(db_session.scalars(select(ProductImage).where(ProductImage.product_id == prod["id"])).all())
    if state.get("logout_committed_before_upload_commit"):
        assert res.status_code == 401 and not saved, (
            "Logout committed (token revoked) while the upload's User FOR SHARE revalidation "
            f"transaction was open, yet the upload still committed: status={res.status_code}, "
            f"saved_images={len(saved)}. Revocation is not serialized with persistence."
        )
    else:
        assert res.status_code == 201, res.text


def test_r2i_02_post_commit_failure_never_deletes_file_backing_committed_image(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An exception raised after COMMIT succeeded (e.g., connection loss during refresh)
    must not delete the stored file of a ProductImage row that is already committed."""
    from sqlalchemy.orm import Session as SASession

    sup = _register_supplier(client, "r2i.postcommit@example.com", "Post Commit Co")
    headers = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, headers, cat_id, sku="R2I-POSTCOMMIT-01")
    url = f"/api/v1/supplier/products/{prod['id']}/images"

    real_refresh = SASession.refresh

    def refresh_fails_after_commit(self, instance, *args, **kwargs):  # type: ignore[no-untyped-def]
        if isinstance(instance, ProductImage):
            raise OperationalError("SELECT product_images", {}, Exception("simulated connection loss after COMMIT"))
        return real_refresh(self, instance, *args, **kwargs)

    monkeypatch.setattr(SASession, "refresh", refresh_fails_after_commit)
    try:
        client.post(url, headers=headers, files={"file": ("pc.png", _make_png_bytes(), "image/png")})
    except OperationalError:
        pass  # TestClient re-raises unhandled server exceptions; the outcome is asserted below.
    finally:
        monkeypatch.setattr(SASession, "refresh", real_refresh)

    db_session.expire_all()
    rows = list(db_session.scalars(select(ProductImage).where(ProductImage.product_id == prod["id"])).all())
    upload_dir = uploads_module.get_upload_dir()
    missing = [r.storage_filename for r in rows if not (upload_dir / r.storage_filename).is_file()]
    assert not missing, (
        f"Committed ProductImage rows reference deleted files after a post-commit failure: {missing}"
    )


def test_r2i_03_upload_deadline_expiring_during_parser_work_returns_408(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When UPLOAD_READ_TIMEOUT_SECONDS expires while the multipart parser is awaiting
    (e.g., a slow temp-file write), the upload must fail with HTTP 408, not a leaked
    asyncio.CancelledError (which surfaces as an aborted connection / HTTP 500)."""
    monkeypatch.setenv("UPLOAD_READ_TIMEOUT_SECONDS", "0.3")
    get_settings.cache_clear()
    real_write = UploadFile.write

    async def slow_write(self, data):  # type: ignore[no-untyped-def]
        await asyncio.sleep(1.0)
        return await real_write(self, data)

    monkeypatch.setattr(UploadFile, "write", slow_write)
    calls = {"n": 0}

    async def receive():  # type: ignore[no-untyped-def]
        calls["n"] += 1
        if calls["n"] == 1:
            body = (
                b"------b\r\n"
                b'Content-Disposition: form-data; name="file"; filename="slow.png"\r\n'
                b"Content-Type: image/png\r\n\r\n" + b"A" * 2048
            )
            return {"type": "http.request", "body": body, "more_body": True}
        await asyncio.sleep(5)
        return {"type": "http.request", "body": b"", "more_body": False}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/supplier/products/00000000-0000-0000-0000-000000000001/images",
        "headers": [(b"content-type", b"multipart/form-data; boundary=----b")],
    }

    async def _run() -> str:
        try:
            await uploads_module.parse_bounded_image_upload(Request(scope, receive))
            return "no-exception"
        except HTTPException as exc:
            return f"http-{exc.status_code}"
        except BaseException as exc:  # noqa: BLE001 - capturing leaked CancelledError is the point
            return f"leaked-{type(exc).__name__}"

    try:
        outcome = asyncio.run(_run())
    finally:
        get_settings.cache_clear()

    assert outcome == "http-408", f"Expected HTTP 408 when the upload deadline expires, got {outcome}"


def test_r2i_04_upload_rejects_token_that_expired_during_streaming_or_decode(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If an access token was valid at request entry but expires while upload streaming/decoding
    is in progress, pre-commit revalidation must reject persistence with HTTP 401 and save 0 images."""
    from app.services import marketplace_service

    sup = _register_supplier(client, "r2i.exp.midupload@example.com", "Expiry MidUpload Co")
    cat_id = _get_seeded_category_id(db_session)
    sup_headers = {"Authorization": f"Bearer {sup['access_token']}"}
    prod = _create_product(client, sup_headers, cat_id, sku="R2I-EXP-01")
    url = f"/api/v1/supplier/products/{prod['id']}/images"

    # Mint a valid short-lived JWT (expires in 2 seconds) via production create_access_token
    short_lived_token, _, _ = create_access_token(
        subject=sup["user"]["id"],
        role="SUPPLIER",
        expires_delta=timedelta(seconds=2),
    )

    entered_decode = False
    real_validate = marketplace_service.validate_and_reencode_product_image

    async def expire_during_decode(upload):  # type: ignore[no-untyped-def]
        nonlocal entered_decode
        entered_decode = True
        result = await real_validate(upload)
        # Wait comfortably past token exp before pre-commit revalidation executes
        await asyncio.sleep(2.5)
        return result

    monkeypatch.setattr(marketplace_service, "validate_and_reencode_product_image", expire_during_decode)
    res = client.post(
        url,
        headers={"Authorization": f"Bearer {short_lived_token}"},
        files={"file": ("expired_mid_upload.png", _make_png_bytes(), "image/png")},
    )
    assert entered_decode is True, "Token failed entry auth before reaching upload decode phase"
    db_session.expire_all()
    saved = list(db_session.scalars(select(ProductImage).where(ProductImage.product_id == prod["id"])).all())
    assert res.status_code == 401 and not saved, (
        f"Expected 401 and 0 saved images when JWT expired prior to upload commit, "
        f"got status={res.status_code}, saved={len(saved)}"
    )


def test_r2i_05_truncated_multipart_with_boundary_marker_in_second_field_is_rejected(
    client: TestClient,
    db_session: Session,
) -> None:
    """A truncated multipart body missing the real RFC 7578 `\r\n--boundary--` delimiter must be
    rejected (400) even when an unclosed trailing field happens to contain the substring `--boundary--`."""
    sup = _register_supplier(client, "r2i.tail@example.com", "Tail Bypass Co")
    sup_headers = {"Authorization": f"Bearer {sup['access_token']}"}
    cat_id = _get_seeded_category_id(db_session)
    prod = _create_product(client, sup_headers, cat_id, sku="R2I-TAIL-01")

    boundary = "----TailBypassBoundary999"
    # Part 1 (`file`) is followed by `\r\n--boundary\r\n` opening Part 2 (`caption`), which is
    # truncated mid-stream WITHOUT `\r\n--boundary--` while containing `--boundary--` inline.
    truncated_body = (
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="trunc_bypass.png"\r\n'
            f"Content-Type: image/png\r\n\r\n"
        ).encode("ascii")
        + _make_png_bytes()
        + (
            f"\r\n--{boundary}\r\n"
            f'Content-Disposition: form-data; name="caption"\r\n\r\n'
            f"unterminated_field_value--{boundary}--"
        ).encode("ascii")
    )

    res = client.post(
        f"/api/v1/supplier/products/{prod['id']}/images",
        headers={
            **sup_headers,
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        content=truncated_body,
    )
    db_session.expire_all()
    saved = list(db_session.scalars(select(ProductImage).where(ProductImage.product_id == prod["id"])).all())
    assert res.status_code == 400 and not saved, (
        f"Truncated multipart upload bypassed `closing_marker in tail` substring check and persisted image: "
        f"status={res.status_code}, saved={len(saved)}"
    )

