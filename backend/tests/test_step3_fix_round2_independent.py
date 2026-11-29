"""Independent checks for category normalization parity."""

from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.conftest import TestingSessionLocal
from tests.test_step3_marketplace_hardening import _admin_headers


def test_category_api_duplicate_check_agrees_with_the_database_index(client, db_session):
    headers = _admin_headers(client, db_session)
    existing_name = "Dotted I audit i\u0307"
    candidate_name = "Dotted I audit \u0130"
    endpoint = "/api/v1/admin/categories"
    created = client.post(endpoint, headers=headers, json={"name": existing_name})
    assert created.status_code == 201, created.text

    # Use the actual index as the oracle so the test works across database locales.
    with TestingSessionLocal() as probe:
        try:
            probe.execute(
                text(
                    "INSERT INTO categories (id, name, slug, parent_id, is_active) "
                    "VALUES (:id, :name, :slug, NULL, true)"
                ),
                {"id": uuid4(), "name": candidate_name, "slug": f"round2-review-{uuid4().hex}"},
            )
            expected_status = 201
        except IntegrityError as exc:
            assert exc.orig.diag.constraint_name == "uq_categories_root_normalized_name"
            expected_status = 409
        finally:
            probe.rollback()

    result = client.post(endpoint, headers=headers, json={"name": candidate_name})
    assert result.status_code == expected_status, result.text
