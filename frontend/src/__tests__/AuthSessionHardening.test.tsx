import { act, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthenticatedImage } from "../components/AuthenticatedImage";
import { ProtectedRoute } from "../components/ProtectedRoute";
import { AuthProvider } from "../context/AuthContext";
import { api, TOKEN_STORAGE_KEY } from "../lib/api";
import { LoginPage } from "../pages/LoginPage";

function mockJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("Mid-session 401 token invalidation hardening", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("clears stored token and redirects to /login when an authenticated API call returns 401", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "expired-mid-session-token");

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
      if (url.endsWith("/buyer/dashboard")) {
        return mockJsonResponse(
          { detail: "Access token has expired." },
          401
        );
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <MemoryRouter initialEntries={["/buyer/dashboard"]}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: /^Sign In$/i })
      ).toBeInTheDocument();
    });
    expect(window.localStorage.getItem("nexusb2b_access_token")).toBeNull();
  });

  it("ignores delayed HTTP 401 from an old session token after a newer valid token is stored", async () => {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, "old-expired-token");

    let resolveOldRequest!: (resp: Response) => void;
    const oldRequestPromise = new Promise<Response>((resolve) => {
      resolveOldRequest = resolve;
    });

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/buyer/orders")) {
        return oldRequestPromise;
      }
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
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <MemoryRouter initialEntries={["/buyer/dashboard"]}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route
              path="/buyer/dashboard"
              element={
                <ProtectedRoute allowedRoles={["BUYER"]}>
                  <div>Active Buyer Session</div>
                </ProtectedRoute>
              }
            />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Active Buyer Session")).toBeInTheDocument();
    });

    // Fire an in-flight request using old-expired-token
    const inFlight = api.getBuyerOrders().catch(() => null);

    // User re-authenticates with a fresh token before the delayed 401 arrives
    window.localStorage.setItem(TOKEN_STORAGE_KEY, "fresh-valid-token");

    await act(async () => {
      resolveOldRequest(mockJsonResponse({ detail: "Expired" }, 401));
      await inFlight;
    });

    // Newer valid token & authenticated view MUST remain intact
    expect(window.localStorage.getItem(TOKEN_STORAGE_KEY)).toBe(
      "fresh-valid-token"
    );
    expect(screen.getByText("Active Buyer Session")).toBeInTheDocument();
  });

  it("synchronizes logout across browser tabs via storage event without logging out on 403 or network error", async () => {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, "valid-session-token");

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "22222222-2222-2222-2222-222222222222",
          email: "supplier@acme.com",
          full_name: "Bilal Supplier",
          role: "SUPPLIER",
          is_active: true,
          created_at: "2026-11-21T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.includes("/supplier/products/p1/images/i1/content")) {
        return mockJsonResponse({ detail: "Forbidden" }, 403);
      }
      if (url.endsWith("/admin/dashboard")) {
        throw new TypeError("Failed to fetch");
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    render(
      <MemoryRouter initialEntries={["/supplier/workspace"]}>
        <AuthProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route
              path="/supplier/workspace"
              element={
                <ProtectedRoute allowedRoles={["SUPPLIER"]}>
                  <div>
                    <span>Supplier Workspace Active</span>
                    <AuthenticatedImage
                      apiPath="/supplier/products/p1/images/i1/content"
                      alt="Forbidden Preview"
                    />
                  </div>
                </ProtectedRoute>
              }
            />
          </Routes>
        </AuthProvider>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText("Supplier Workspace Active")).toBeInTheDocument();
    });

    // Network failure on unrelated call & 403 on AuthenticatedImage must NOT log user out
    await expect(api.getAdminDashboard()).rejects.toThrow();
    expect(window.localStorage.getItem(TOKEN_STORAGE_KEY)).toBe(
      "valid-session-token"
    );
    expect(screen.getByText("Supplier Workspace Active")).toBeInTheDocument();

    // Cross-tab logout (another tab clears TOKEN_STORAGE_KEY) redirects to /login
    act(() => {
      window.localStorage.removeItem(TOKEN_STORAGE_KEY);
      window.dispatchEvent(
        new StorageEvent("storage", {
          key: TOKEN_STORAGE_KEY,
          oldValue: "valid-session-token",
          newValue: null,
        })
      );
    });

    await waitFor(() => {
      expect(
        screen.getByRole("heading", { name: /^Sign In$/i })
      ).toBeInTheDocument();
    });
  });
});
