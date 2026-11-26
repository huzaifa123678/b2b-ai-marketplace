import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ProtectedRoute } from "../components/ProtectedRoute";
import { AuthProvider, useAuth } from "../context/AuthContext";
import { api, TOKEN_STORAGE_KEY } from "../lib/api";
import { AdminDashboardPage } from "../pages/AdminDashboardPage";
import { LoginPage } from "../pages/LoginPage";

function mockJsonResponse(
  body: unknown,
  status = 200,
  extraHeaders: Record<string, string> = {}
): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...extraHeaders },
  });
}

describe("Step 2 Fix Round 2 — Session race conditions & Admin pagination", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("does not allow a delayed explicit logout response to clear a newer authenticated session", async () => {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, "token-session-1");

    let resolveLogout!: (resp: Response) => void;
    const logoutPromise = new Promise<Response>((resolve) => {
      resolveLogout = resolve;
    });
    const logoutAuthHeaders: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const headers = (init?.headers || {}) as Record<string, string>;
      if (url.endsWith("/auth/me")) {
        const isSecond = headers.Authorization === "Bearer token-session-2";
        return mockJsonResponse({
          id: isSecond
            ? "22222222-2222-2222-2222-222222222222"
            : "11111111-1111-1111-1111-111111111111",
          email: isSecond ? "new@acme.com" : "old@acme.com",
          full_name: isSecond ? "New User" : "Old User",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-21T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.endsWith("/auth/logout")) {
        logoutAuthHeaders.push(headers.Authorization || "");
        return logoutPromise;
      }
      if (url.endsWith("/auth/login")) {
        return mockJsonResponse({
          access_token: "token-session-2",
          token_type: "bearer",
          expires_at: "2026-11-27T00:00:00Z",
          user: {
            id: "22222222-2222-2222-2222-222222222222",
            email: "new@acme.com",
            full_name: "New User",
            role: "BUYER",
            is_active: true,
            created_at: "2026-11-21T00:00:00Z",
            last_login_at: null,
          },
        });
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    function SessionHarness() {
      const { user, logout, login } = useAuth();
      return (
        <div>
          <span data-testid="active-user">{user ? user.email : "none"}</span>
          <button type="button" onClick={() => void logout()}>
            Trigger Logout
          </button>
          <button
            type="button"
            onClick={() =>
              void login({ email: "new@acme.com", password: "ValidPassword123" })
            }
          >
            Login New
          </button>
        </div>
      );
    }

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <SessionHarness />
        </AuthProvider>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByTestId("active-user")).toHaveTextContent("old@acme.com");
    });

    // Start slow logout for token-session-1, then immediately log in as token-session-2
    await user.click(screen.getByRole("button", { name: "Trigger Logout" }));
    await user.click(screen.getByRole("button", { name: "Login New" }));

    await waitFor(() => {
      expect(screen.getByTestId("active-user")).toHaveTextContent("new@acme.com");
    });
    expect(window.localStorage.getItem(TOKEN_STORAGE_KEY)).toBe("token-session-2");

    // Now the delayed logout response from session 1 finishes -> MUST NOT wipe session 2
    await act(async () => {
      resolveLogout(mockJsonResponse({ message: "Logged out successfully." }, 200));
      await Promise.resolve();
    });

    expect(logoutAuthHeaders).toEqual(["Bearer token-session-1"]);
    expect(window.localStorage.getItem(TOKEN_STORAGE_KEY)).toBe("token-session-2");
    expect(screen.getByTestId("active-user")).toHaveTextContent("new@acme.com");
  });

  it("reconciles queued cross-tab storage removal event against current live stored token", async () => {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, "live-newer-token");

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input).endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "11111111-1111-1111-1111-111111111111",
          email: "buyer@acme.com",
          full_name: "Ayesha Khan",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-21T00:00:00Z",
          last_login_at: null,
        });
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <MemoryRouter initialEntries={["/buyer/workspace"]}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route
              path="/buyer/workspace"
              element={
                <ProtectedRoute allowedRoles={["BUYER"]}>
                  <div>Buyer Session Intact</div>
                </ProtectedRoute>
              }
            />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Buyer Session Intact")).toBeInTheDocument();
    });

    // Simulate a stale queued cross-tab storage removal event while live localStorage already holds live-newer-token
    act(() => {
      window.dispatchEvent(
        new StorageEvent("storage", {
          key: TOKEN_STORAGE_KEY,
          oldValue: "older-token",
          newValue: null,
        })
      );
    });

    expect(window.localStorage.getItem(TOKEN_STORAGE_KEY)).toBe("live-newer-token");
    expect(screen.getByText("Buyer Session Intact")).toBeInTheDocument();
  });

  it("invalidates HTTP 401 session immediately from status without waiting for error body parsing", async () => {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, "revoked-hang-body-token");

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "11111111-1111-1111-1111-111111111111",
          email: "buyer@acme.com",
          full_name: "Ayesha Khan",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-21T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.endsWith("/buyer/orders")) {
        // Fake a 401 response whose JSON body hangs forever
        return {
          ok: false,
          status: 401,
          headers: new Headers({ "content-type": "application/json" }),
          json: () => new Promise(() => {}),
        } as unknown as Response;
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <MemoryRouter initialEntries={["/buyer/workspace"]}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route
              path="/buyer/workspace"
              element={
                <ProtectedRoute allowedRoles={["BUYER"]}>
                  <div>Protected Buyer Page</div>
                </ProtectedRoute>
              }
            />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Protected Buyer Page")).toBeInTheDocument();
    });

    // Trigger authenticated call returning 401 with hanging body (do not await!)
    void api.getBuyerOrders().catch(() => null);

    // Session MUST clear and redirect immediately from status 401 without waiting for response.json()
    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: /^Sign In$/i })
      ).toBeInTheDocument();
    });
    expect(window.localStorage.getItem(TOKEN_STORAGE_KEY)).toBeNull();
  });

  it("paginates AdminDashboardPage buyers and suppliers via backend limit/offset with total counts and error retry", async () => {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, "admin-valid-token");

    let failNextBuyersPage = false;

    const makeBuyer = (n: number) => ({
      user_id: `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
      email: `buyer${n}@acme.com`,
      full_name: `Buyer User ${n}`,
      is_active: true,
      company_name: `Buyer Company ${n}`,
      industry: "Manufacturing",
      phone: null,
      city: "Lahore",
      country: "Pakistan",
      created_at: "2026-11-21T00:00:00Z",
      last_login_at: null,
    });

    const makeSupplier = (n: number) => ({
      user_id: `10000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
      email: `supplier${n}@titan.com`,
      full_name: `Supplier User ${n}`,
      is_active: true,
      company_name: `Supplier Company ${n}`,
      business_type: "Manufacturer",
      registration_number: `REG-${n}`,
      verification_status: "VERIFIED",
      phone: null,
      city: "Karachi",
      country: "Pakistan",
      created_at: "2026-11-21T00:00:00Z",
      last_login_at: null,
    });

    const allBuyers = Array.from({ length: 25 }, (_, i) => makeBuyer(i + 1));
    const allSuppliers = Array.from({ length: 22 }, (_, i) => makeSupplier(i + 1));

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "99999999-9999-9999-9999-999999999999",
          email: "admin@nexusb2b.com",
          full_name: "Platform Admin",
          role: "ADMIN",
          is_active: true,
          created_at: "2026-11-21T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.endsWith("/admin/dashboard")) {
        return mockJsonResponse({
          metrics: {
            total_users: 48,
            total_buyers: 25,
            total_suppliers: 22,
            total_admins: 1,
            active_users: 48,
            pending_supplier_verifications: 0,
          },
          buyers: allBuyers.slice(0, 20),
          suppliers: allSuppliers.slice(0, 20),
        });
      }
      if (url.includes("/admin/buyers")) {
        if (failNextBuyersPage) {
          failNextBuyersPage = false;
          return mockJsonResponse({ detail: "Temporary database error" }, 500);
        }
        const parsed = new URL(url);
        const limit = Number(parsed.searchParams.get("limit") || 20);
        const offset = Number(parsed.searchParams.get("offset") || 0);
        const search = (parsed.searchParams.get("search") || "").toLowerCase();
        const filtered = search
          ? allBuyers.filter((b) =>
              b.company_name.toLowerCase().includes(search)
            )
          : allBuyers;
        return mockJsonResponse(
          filtered.slice(offset, offset + limit),
          200,
          { "X-Total-Count": String(filtered.length) }
        );
      }
      if (url.includes("/admin/suppliers")) {
        const parsed = new URL(url);
        const limit = Number(parsed.searchParams.get("limit") || 20);
        const offset = Number(parsed.searchParams.get("offset") || 0);
        return mockJsonResponse(
          allSuppliers.slice(offset, offset + limit),
          200,
          { "X-Total-Count": String(allSuppliers.length) }
        );
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={["/admin/dashboard"]}>
        <AuthProvider>
          <AdminDashboardPage />
        </AuthProvider>
      </MemoryRouter>
    );

    // Accurate full total (25) shown on Buyers tab and Page 1 of 2
    await waitFor(() => {
      expect(screen.getByRole("tab", { name: /Buyers \(25\)/i })).toBeInTheDocument();
    });
    expect(screen.getByText("Buyer Company 1")).toBeInTheDocument();
    expect(screen.queryByText("Buyer Company 25")).not.toBeInTheDocument();

    // Trigger error on Next Page, verify error banner + Retry recovers page 2
    failNextBuyersPage = true;
    await user.click(screen.getByRole("button", { name: /Next/i }));
    await waitFor(() => {
      expect(screen.getByText(/Temporary database error/i)).toBeInTheDocument();
    });
    await user.click(screen.getByRole("button", { name: /Retry/i }));
    await waitFor(() => {
      expect(screen.getByText("Buyer Company 25")).toBeInTheDocument();
    });

    // Switch to Suppliers tab and navigate to page 2 (Supplier Company 22)
    await user.click(screen.getByRole("tab", { name: /Suppliers \(22\)/i }));
    await waitFor(() => {
      expect(screen.getByText("Supplier Company 1")).toBeInTheDocument();
    });
    await user.click(screen.getByRole("button", { name: /Next/i }));
    await waitFor(() => {
      expect(screen.getByText("Supplier Company 22")).toBeInTheDocument();
    });
  });
});
