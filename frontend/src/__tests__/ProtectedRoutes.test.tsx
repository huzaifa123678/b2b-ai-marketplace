import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";

function mockJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderApp(initialEntries: string[]) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>
  );
}

describe("Protected routes, RBAC enforcement, and logout", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("redirects unauthenticated visitors from protected routes to login", async () => {
    renderApp(["/buyer/dashboard"]);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: /^Sign In$/i })
      ).toBeInTheDocument();
    });
  });

  it("blocks a BUYER from visiting the ADMIN dashboard", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "valid-buyer-token");
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      mockJsonResponse({
        id: "11111111-1111-1111-1111-111111111111",
        email: "buyer@acme.com",
        full_name: "Ayesha Khan",
        role: "BUYER",
        is_active: true,
        created_at: "2026-11-21T00:00:00Z",
        last_login_at: null,
      })
    );

    renderApp(["/admin/dashboard"]);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: /Access Restricted/i })
      ).toBeInTheDocument();
    });
  });

  it("renders ADMIN dashboard data and clears token on logout", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "valid-admin-token");
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (input, init) => {
        const url = String(input);
        if (url.endsWith("/auth/me")) {
          return mockJsonResponse({
            id: "99999999-9999-9999-9999-999999999999",
            email: "admin@nexusb2b.com",
            full_name: "Platform Admin",
            role: "ADMIN",
            is_active: true,
            created_at: "2026-11-21T00:00:00Z",
            last_login_at: "2026-11-21T00:10:00Z",
          });
        }
        if (url.endsWith("/admin/dashboard")) {
          return mockJsonResponse({
            metrics: {
              total_users: 3,
              total_buyers: 1,
              total_suppliers: 1,
              total_admins: 1,
              active_users: 3,
              pending_supplier_verifications: 1,
            },
            buyers: [
              {
                user_id: "11111111-1111-1111-1111-111111111111",
                email: "buyer@acme.com",
                full_name: "Ayesha Khan",
                is_active: true,
                company_name: "Acme Retail Group",
                industry: "Electronics",
                phone: null,
                city: "Lahore",
                country: "Pakistan",
                created_at: "2026-11-21T00:00:00Z",
                last_login_at: null,
              },
            ],
            suppliers: [
              {
                user_id: "33333333-3333-3333-3333-333333333333",
                email: "sales@titan.com",
                full_name: "Bilal Ahmed",
                is_active: true,
                company_name: "Titan Manufacturing",
                business_type: "Manufacturer",
                registration_number: "REG-01",
                verification_status: "PENDING",
                phone: null,
                city: "Karachi",
                country: "Pakistan",
                created_at: "2026-11-21T00:00:00Z",
                last_login_at: null,
              },
            ],
          });
        }
        if (url.endsWith("/auth/logout") && init?.method === "POST") {
          return mockJsonResponse({ message: "Logged out successfully." });
        }
        return mockJsonResponse({ detail: "Not found" }, 404);
      });

    const user = userEvent.setup();
    renderApp(["/admin/dashboard"]);

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: /Administrator Dashboard/i })
      ).toBeInTheDocument();
    });

    expect(await screen.findByText("Acme Retail Group")).toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: /Suppliers/i }));
    expect(screen.getByText("Titan Manufacturing")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Logout/i }));

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: /^Sign In$/i })
      ).toBeInTheDocument();
    });
    expect(window.localStorage.getItem("nexusb2b_access_token")).toBeNull();
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).endsWith("/auth/logout"))
    ).toBe(true);
  });
});
