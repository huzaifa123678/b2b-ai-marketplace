"""Hardening Step 3 — Independent Functional Review Regression Tests.

Reproduces confirmed backend defects uncovered during the independent review of
`a498a7a65b5722901a2e08b3ee3cf5d60c167260` on `hardening-step3-marketplace`:

- STEP3-IND-01a (MKT-01 — Parent-Level Isolation & Concurrent Creation):
  Concurrent creation of subcategories with the same name under *different* parent
  categories fails with HTTP 409 ("A category with this name already exists at this level.")
  because `_assert_unique_category_name_at_level()` locks per-parent (`category:level:{parent_id}`)
  while global `Category.slug` generation (`while db.scalar(select(Category.id).where(Category.slug == slug))`)
  is unserialized across parents, hitting `categories_slug_key` `IntegrityError`.

- STEP3-IND-01b (MKT-01 — Concurrent Renaming & Consistent Database Integrity):
  No database-level unique index enforces case-insensitive category name uniqueness
  for root categories (`parent_id IS NULL`) or within a parent (`(parent_id, lower(name))`).
  Under `REPEATABLE READ` isolation (or direct DB writes), two concurrent `update_category()`
  transactions renaming distinct root categories to case-colliding names both pass the
  pre-lock snapshot `SELECT` and both commit duplicate root category names into PostgreSQL.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import threading
from uuid import UUID

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Category
from app.schemas.marketplace import CategoryCreateRequest, CategoryUpdateRequest
from app.services import marketplace_service
from tests.conftest import TestingSessionLocal


def _admin_headers(db_session: Session) -> dict[str, str]:
    from app.core.security import create_access_token, hash_password
    from app.models import Role, RoleName, User

    admin_role = db_session.scalar(select(Role).where(Role.name == RoleName.ADMIN.value))
    assert admin_role is not None
    admin = db_session.scalar(select(User).where(User.email == "step3.ind.admin@nexusb2b.com"))
    if admin is None:
        admin = User(
            email="step3.ind.admin@nexusb2b.com",
            password_hash=hash_password("AdminPass123!"),
            full_name="Step3 Independent Admin",
            role_id=admin_role.id,
            is_active=True,
        )
        db_session.add(admin)
        db_session.commit()
        db_session.refresh(admin)
    token, _, _ = create_access_token(subject=str(admin.id), role=RoleName.ADMIN.value)
    return {"Authorization": f"Bearer {token}"}


def test_step3_ind_01a_concurrent_same_name_subcategories_under_different_parents_both_succeed(
    client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MKT-01: Subcategories with the same name under *different* parent categories must both
    succeed (201) with distinct slugs even when created concurrently."""
    adm_h = _admin_headers(db_session)

    p1 = client.post(
        "/api/v1/admin/categories",
        headers=adm_h,
        json={"name": "Ind Hydraulic Systems", "parent_id": None},
    )
    p2 = client.post(
        "/api/v1/admin/categories",
        headers=adm_h,
        json={"name": "Ind Pneumatic Systems", "parent_id": None},
    )
    assert p1.status_code == 201 and p2.status_code == 201
    parent_a_id = UUID(p1.json()["id"])
    parent_b_id = UUID(p2.json()["id"])

    # Synchronize the two worker sessions right before commit (with a short timeout so a
    # serialized fix never deadlocks on the barrier).
    commit_barrier = threading.Barrier(2, timeout=0.35)
    real_commit = Session.commit
    worker_thread_ids: set[int] = set()
    lock = threading.Lock()

    def synced_commit(self: Session) -> None:
        if threading.get_ident() in worker_thread_ids:
            try:
                commit_barrier.wait()
            except threading.BrokenBarrierError:
                pass
        return real_commit(self)

    monkeypatch.setattr(Session, "commit", synced_commit)

    def _create_sub(parent_id: UUID):
        with lock:
            worker_thread_ids.add(threading.get_ident())
        sess = TestingSessionLocal()
        try:
            return marketplace_service.create_category(
                sess,
                CategoryCreateRequest(
                    name="Control Valves",
                    parent_id=parent_id,
                    description="Valid child under its own parent",
                ),
            )
        finally:
            sess.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_a = pool.submit(_create_sub, parent_a_id)
        f_b = pool.submit(_create_sub, parent_b_id)
        res_a = f_a.result()
        res_b = f_b.result()

    assert res_a.parent_id == parent_a_id
    assert res_b.parent_id == parent_b_id
    assert res_a.slug != res_b.slug


def test_step3_ind_01b_concurrent_category_rename_enforces_database_level_root_uniqueness(
    client: TestClient,
    db_session: Session,
) -> None:
    """MKT-01: Concurrent root category renames to case-colliding names under REPEATABLE READ
    must not commit duplicate root categories into PostgreSQL."""
    adm_h = _admin_headers(db_session)

    c1 = client.post(
        "/api/v1/admin/categories",
        headers=adm_h,
        json={"name": "Ind Root Alpha", "parent_id": None},
    )
    c2 = client.post(
        "/api/v1/admin/categories",
        headers=adm_h,
        json={"name": "Ind Root Beta", "parent_id": None},
    )
    assert c1.status_code == 201 and c2.status_code == 201
    cat1_id = UUID(c1.json()["id"])
    cat2_id = UUID(c2.json()["id"])

    sess1 = TestingSessionLocal()
    sess2 = TestingSessionLocal()
    try:
        sess1.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        sess2.connection(execution_options={"isolation_level": "REPEATABLE READ"})

        # Prime both transaction snapshots before either rename commits
        sess1.execute(select(Category.id).limit(1))
        sess2.execute(select(Category.id).limit(1))

        marketplace_service.update_category(
            sess1,
            cat1_id,
            CategoryUpdateRequest(name="Precision Robotics"),
        )

        with pytest.raises(HTTPException) as exc_info:
            marketplace_service.update_category(
                sess2,
                cat2_id,
                CategoryUpdateRequest(name="  precision robotics  "),
            )
        assert exc_info.value.status_code == 409
    finally:
        sess1.close()
        sess2.close()

    db_session.expire_all()
    matching_roots = db_session.scalar(
        select(func.count(Category.id)).where(
            Category.parent_id.is_(None),
            func.lower(Category.name) == "precision robotics",
        )
    )
    assert matching_roots == 1, (
        f"Database integrity violated: expected 1 root category named 'precision robotics', found {matching_roots}"
    )
