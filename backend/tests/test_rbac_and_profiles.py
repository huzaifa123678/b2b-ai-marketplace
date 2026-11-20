"""Role-based access control, profile management, cross-user isolation, and CORS tests."""

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from scripts.bootstrap_admin import bootstrap_admin_account


def _register_buyer(client: TestClient, email: str, company: str) -> dict:
    res = client.post(
        "/api/v1/auth/register/buyer",
        json={
            "email": email,
            "password": "BuyerPassword123",
            "full_name": f"Owner of {company}",
            "company_name": company,
            "city": "Lahore",
            "country": "Pakistan",
        },
    )
    assert res.status_code == 201
    return res.json()


def _register_supplier(
    client: TestClient,
    email: str,
    company: str,
    reg_no: str | None = None,
) -> dict:
    payload = {
        "email": email,
        "password": "SupplierPassword123",
        "full_name": f"Manager of {company}",
        "company_name": company,
        "business_type": "Wholesaler",
        "city": "Karachi",
        "country": "Pakistan",
    }
    if reg_no:
        payload["registration_number"] = reg_no
    res = client.post("/api/v1/auth/register/supplier", json=payload)
    assert res.status_code == 201
    return res.json()


def _create_admin_headers(client: TestClient, db_session: Session) -> dict[str, str]:
    bootstrap_admin_account(
        db_session,
        email="admin.rbac@nexusb2b.com",
        password="AdminStrongPassword123",
        full_name="RBAC Admin",
        app_env="test",
    )
    login_res = client.post(
        "/api/v1/auth/login",
        json={"email": "admin.rbac@nexusb2b.com", "password": "AdminStrongPassword123"},
    )
    assert login_res.status_code == 200
    return {"Authorization": f"Bearer {login_res.json()['access_token']}"}


def test_role_based_dashboard_and_endpoint_enforcement(
    client: TestClient,
    db_session: Session,
) -> None:
    buyer = _register_buyer(client, "buyer.rbac@example.com", "Buyer Co")
    supplier = _register_supplier(client, "supplier.rbac@example.com", "Supplier Co")
    buyer_headers = {"Authorization": f"Bearer {buyer['access_token']}"}
    supplier_headers = {"Authorization": f"Bearer {supplier['access_token']}"}
    admin_headers = _create_admin_headers(client, db_session)

    # Buyer allowed on buyer routes, denied on supplier & admin routes
    assert client.get("/api/v1/buyer/dashboard", headers=buyer_headers).status_code == 200
    assert client.get("/api/v1/buyer/profile", headers=buyer_headers).status_code == 200
    assert client.get("/api/v1/supplier/dashboard", headers=buyer_headers).status_code == 403
    assert client.get("/api/v1/supplier/profile", headers=buyer_headers).status_code == 403
    assert client.get("/api/v1/admin/dashboard", headers=buyer_headers).status_code == 403
    assert client.get("/api/v1/admin/buyers", headers=buyer_headers).status_code == 403
    assert client.get("/api/v1/admin/suppliers", headers=buyer_headers).status_code == 403

    # Supplier allowed on supplier routes, denied on buyer & admin routes
    assert client.get("/api/v1/supplier/dashboard", headers=supplier_headers).status_code == 200
    assert client.get("/api/v1/supplier/profile", headers=supplier_headers).status_code == 200
    assert client.get("/api/v1/buyer/dashboard", headers=supplier_headers).status_code == 403
    assert client.get("/api/v1/buyer/profile", headers=supplier_headers).status_code == 403
    assert client.get("/api/v1/admin/dashboard", headers=supplier_headers).status_code == 403
    assert client.get("/api/v1/admin/buyers", headers=supplier_headers).status_code == 403
    assert client.get("/api/v1/admin/suppliers", headers=supplier_headers).status_code == 403

    # Admin allowed on admin routes and sees real DB data
    admin_dash = client.get("/api/v1/admin/dashboard", headers=admin_headers)
    assert admin_dash.status_code == 200
    dash_data = admin_dash.json()
    assert dash_data["metrics"]["total_buyers"] == 1
    assert dash_data["metrics"]["total_suppliers"] == 1
    assert dash_data["metrics"]["total_admins"] == 1
    assert dash_data["metrics"]["total_users"] == 3
    assert dash_data["buyers"][0]["email"] == "buyer.rbac@example.com"
    assert dash_data["suppliers"][0]["email"] == "supplier.rbac@example.com"

    # Admin denied on buyer/supplier self-service dashboards
    assert client.get("/api/v1/buyer/dashboard", headers=admin_headers).status_code == 403
    assert client.get("/api/v1/supplier/dashboard", headers=admin_headers).status_code == 403


def test_cross_user_profile_isolation(client: TestClient, db_session: Session) -> None:
    buyer_a = _register_buyer(client, "buyer.a@example.com", "Alpha Buying Co")
    buyer_b = _register_buyer(client, "buyer.b@example.com", "Beta Buying Co")
    supplier_a = _register_supplier(client, "supplier.a@example.com", "Alpha Supply Co")
    supplier_b = _register_supplier(client, "supplier.b@example.com", "Beta Supply Co")
    admin_headers = _create_admin_headers(client, db_session)

    buyer_a_headers = {"Authorization": f"Bearer {buyer_a['access_token']}"}
    supplier_a_headers = {"Authorization": f"Bearer {supplier_a['access_token']}"}

    # Buyer A can access own profile by ID, cannot access Buyer B or any Supplier private profile
    assert client.get(f"/api/v1/buyer/profiles/{buyer_a['user']['id']}", headers=buyer_a_headers).status_code == 200
    assert client.get(f"/api/v1/buyer/profiles/{buyer_b['user']['id']}", headers=buyer_a_headers).status_code == 403
    assert client.get(f"/api/v1/supplier/profiles/{supplier_a['user']['id']}", headers=buyer_a_headers).status_code == 403

    # Supplier A can access own profile by ID, cannot access Supplier B or Buyer A
    assert client.get(f"/api/v1/supplier/profiles/{supplier_a['user']['id']}", headers=supplier_a_headers).status_code == 200
    assert client.get(f"/api/v1/supplier/profiles/{supplier_b['user']['id']}", headers=supplier_a_headers).status_code == 403
    assert client.get(f"/api/v1/buyer/profiles/{buyer_a['user']['id']}", headers=supplier_a_headers).status_code == 403

    # Admin can inspect buyer and supplier profiles
    assert client.get(f"/api/v1/buyer/profiles/{buyer_b['user']['id']}", headers=admin_headers).status_code == 200
    assert client.get(f"/api/v1/supplier/profiles/{supplier_b['user']['id']}", headers=admin_headers).status_code == 200


def test_profile_updates_persist_and_enforce_uniqueness(client: TestClient) -> None:
    buyer = _register_buyer(client, "update.buyer@example.com", "Old Buyer Name")
    buyer_headers = {"Authorization": f"Bearer {buyer['access_token']}"}

    update_buyer = client.put(
        "/api/v1/buyer/profile",
        headers=buyer_headers,
        json={
            "full_name": "Updated Buyer Person",
            "company_name": "Updated Buyer LLC",
            "industry": "Construction",
            "tax_id": "NTN-998877",
            "city": "Islamabad",
            "procurement_notes": "Bulk cement & steel orders quarterly.",
        },
    )
    assert update_buyer.status_code == 200
    b_data = update_buyer.json()
    assert b_data["full_name"] == "Updated Buyer Person"
    assert b_data["company_name"] == "Updated Buyer LLC"
    assert b_data["industry"] == "Construction"
    assert b_data["city"] == "Islamabad"

    # Re-fetch confirms persistence
    refetch_buyer = client.get("/api/v1/buyer/profile", headers=buyer_headers)
    assert refetch_buyer.status_code == 200
    assert refetch_buyer.json()["company_name"] == "Updated Buyer LLC"

    # Supplier update + unique registration number enforcement
    supplier1 = _register_supplier(client, "sup1@example.com", "Sup One", reg_no="REG-001")
    supplier2 = _register_supplier(client, "sup2@example.com", "Sup Two", reg_no="REG-002")
    sup1_headers = {"Authorization": f"Bearer {supplier1['access_token']}"}

    update_sup = client.put(
        "/api/v1/supplier/profile",
        headers=sup1_headers,
        json={
            "company_name": "Sup One Industrial",
            "description": "ISO 9001 certified wholesale distributor.",
            "website": "https://supone.example.com",
        },
    )
    assert update_sup.status_code == 200
    assert update_sup.json()["company_name"] == "Sup One Industrial"

    # Trying to hijack supplier2's registration number returns 409
    conflict = client.put(
        "/api/v1/supplier/profile",
        headers=sup1_headers,
        json={"registration_number": "REG-002"},
    )
    assert conflict.status_code == 409


def test_cors_restricts_to_configured_origins(client: TestClient) -> None:
    allowed = client.options(
        "/api/v1/health",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:5173"

    blocked = client.options(
        "/api/v1/health",
        headers={
            "Origin": "https://evil-untrusted-origin.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert blocked.headers.get("access-control-allow-origin") is None
