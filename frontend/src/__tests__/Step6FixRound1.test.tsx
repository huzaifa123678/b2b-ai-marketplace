import { StrictMode, Suspense } from "react";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProtectedRoute } from "../components/ProtectedRoute";
import { createLazyRoute, RouteErrorBoundary } from "../components/RouteErrorBoundary";
import { AuthProvider, useAuth } from "../context/AuthContext";
import { api, TOKEN_STORAGE_KEY } from "../lib/api";
import { AdminDashboardPage } from "../pages/AdminDashboardPage";
import { BuyerDashboardPage } from "../pages/BuyerDashboardPage";
import { LoginPage } from "../pages/LoginPage";
import type {
  AdminDashboardResponse,
  BuyerDashboardResponse,
  UserSummary,
} from "../types/auth";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const buyerA: UserSummary = {
  id: "buyer-a",
  email: "buyer.a@example.com",
  full_name: "Ayesha Buyer",
  role: "BUYER",
  is_active: true,
};

const buyerB: UserSummary = {
  id: "buyer-b",
  email: "buyer.b@example.com",
  full_name: "Bilal Buyer",
  role: "BUYER",
  is_active: true,
};

const buyerC: UserSummary = {
  id: "buyer-c",
  email: "buyer.c@example.com",
  full_name: "Cyrus Buyer",
  role: "BUYER",
  is_active: true,
};

const adminA: UserSummary = {
  id: "admin-a",
  email: "admin.a@example.com",
  full_name: "Admin Alpha",
  role: "ADMIN",
  is_active: true,
};

const adminB: UserSummary = {
  id: "admin-b",
  email: "admin.b@example.com",
  full_name: "Admin Beta",
  role: "ADMIN",
  is_active: true,
};

function makeBuyerDashboard(user: UserSummary, company: string, orders: number): BuyerDashboardResponse {
  return {
    user_id: user.id,
    full_name: user.full_name,
    email: user.email,
    role: "BUYER",
    profile: {
      company_name: company,
      full_name: user.full_name,
      tax_id: `NTN-${user.id}`,
    },
    metrics: {
      profile_completion_percent: 75,
      available_suppliers_count: 4,
      total_placed_orders: orders,
      pending_orders: orders,
      completed_orders: 0,
      received_quotations: 1,
      total_rfqs: 1,
      active_rfqs: 1,
      orders_in_progress: orders,
      delivered_orders: 0,
      cancelled_orders: 0,
      total_order_value_pkr: "10000.00",
    },
    recent_rfqs: [],
    recent_quotations: [],
    recent_orders: [],
    order_status_distribution: [],
    monthly_order_trends: [],
  } as unknown as BuyerDashboardResponse;
}

function makeAdminDashboard(buyerCompany: string, totalUsers: number): AdminDashboardResponse {
  return {
    metrics: {
      total_users: totalUsers,
      total_buyers: 1,
      total_suppliers: 0,
      total_admins: 1,
      active_users: totalUsers,
      pending_supplier_verifications: 0,
    },
    buyers: [{ user_id: `dir-${buyerCompany}`, company_name: buyerCompany, full_name: "Dir User", email: "d@example.com", is_active: true }],
    suppliers: [],
  } as unknown as AdminDashboardResponse;
}

function dispatchTokenStorageChange(oldValue: string | null, newValue: string | null) {
  if (newValue === null) {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  } else {
    localStorage.setItem(TOKEN_STORAGE_KEY, newValue);
  }
  window.dispatchEvent(
    new StorageEvent("storage", {
      key: TOKEN_STORAGE_KEY,
      oldValue,
      newValue,
    }),
  );
}

describe("Step 6 Fix Round 1 — Cross-account session isolation & lazy-route recovery", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it("immediately clears previous buyer data and aborts in-flight dashboard fetch before new /auth/me settles", async () => {
    localStorage.setItem(TOKEN_STORAGE_KEY, "token-a");

    let resolveGetMeB!: (res: Response) => void;
    let firstDashboardSignal: AbortSignal | undefined;
    let dashboardCalls = 0;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: string | URL | Request, init?: RequestInit) => {
        const url = String(input);
        const authHeader = (init?.headers as Record<string, string> | undefined)?.Authorization;

        if (url.endsWith("/auth/me")) {
          if (authHeader === "Bearer token-a") {
            return Promise.resolve(jsonResponse(buyerA));
          }
          return new Promise<Response>((resolve) => {
            resolveGetMeB = resolve;
          });
        }

        if (url.endsWith("/buyer/dashboard")) {
          dashboardCalls += 1;
          if (dashboardCalls === 1) {
            return Promise.resolve(jsonResponse(makeBuyerDashboard(buyerA, "Alpha Secret Co", 9)));
          }
          if (dashboardCalls === 2) {
            // In-flight manual refresh for Buyer A that never resolves before session switch
            firstDashboardSignal = init?.signal ?? undefined;
            return new Promise<Response>(() => {});
          }
          return Promise.resolve(jsonResponse(makeBuyerDashboard(buyerB, "Beta Public Co", 2)));
        }

        return Promise.resolve(jsonResponse({ detail: "Not found" }, 404));
      }),
    );

    render(
      <MemoryRouter initialEntries={["/buyer/dashboard"]}>
        <AuthProvider>
          <Routes>
            <Route
              path="/buyer/dashboard"
              element={
                <ProtectedRoute allowedRoles={["BUYER"]}>
                  <BuyerDashboardPage />
                </ProtectedRoute>
              }
            />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );

    expect(await screen.findByText("Alpha Secret Co")).toBeVisible();

    // Start an in-flight refresh for Buyer A
    fireEvent.click(screen.getByRole("button", { name: "Refresh buyer dashboard" }));
    await waitFor(() => {
      expect(firstDashboardSignal).toBeDefined();
    });
    expect(firstDashboardSignal?.aborted).toBe(false);

    // Cross-tab switch to token-b while /auth/me for Buyer B is STILL pending
    act(() => {
      dispatchTokenStorageChange("token-a", "token-b");
    });

    // Previous buyer's data MUST vanish immediately and previous fetch MUST be aborted
    expect(screen.queryByText("Alpha Secret Co")).not.toBeInTheDocument();
    expect(screen.queryByText("NTN-buyer-a")).not.toBeInTheDocument();
    expect(screen.getByText(/Verifying session/i)).toBeVisible();
    expect(firstDashboardSignal?.aborted).toBe(true);

    // Now /auth/me for Buyer B resolves -> Buyer B's fresh dashboard loads
    await act(async () => {
      resolveGetMeB(jsonResponse(buyerB));
    });

    expect(await screen.findByText("Beta Public Co")).toBeVisible();
    expect(screen.getByTestId("buyer-kpi-orders")).toHaveTextContent("2");
    expect(screen.queryByText("Alpha Secret Co")).not.toBeInTheDocument();
  });

  it("handles rapid consecutive cross-tab session changes without outdated /auth/me responses restoring prior users", async () => {
    localStorage.setItem(TOKEN_STORAGE_KEY, "token-a");

    let resolveGetMeB!: (user: UserSummary) => void;
    let resolveGetMeC!: (user: UserSummary) => void;

    vi.spyOn(api, "getMe").mockImplementation(() => {
      const token = localStorage.getItem(TOKEN_STORAGE_KEY);
      if (token === "token-a") return Promise.resolve(buyerA);
      if (token === "token-b") {
        return new Promise<UserSummary>((resolve) => {
          resolveGetMeB = resolve;
        });
      }
      return new Promise<UserSummary>((resolve) => {
        resolveGetMeC = resolve;
      });
    });

    vi.spyOn(api, "getBuyerDashboard").mockImplementation(async () => {
      const token = localStorage.getItem(TOKEN_STORAGE_KEY);
      if (token === "token-c") return makeBuyerDashboard(buyerC, "Cyrus Logistics", 4);
      if (token === "token-b") return makeBuyerDashboard(buyerB, "Bilal Trading", 2);
      return makeBuyerDashboard(buyerA, "Ayesha Imports", 8);
    });

    render(
      <MemoryRouter initialEntries={["/buyer/dashboard"]}>
        <AuthProvider>
          <Routes>
            <Route
              path="/buyer/dashboard"
              element={
                <ProtectedRoute allowedRoles={["BUYER"]}>
                  <BuyerDashboardPage />
                </ProtectedRoute>
              }
            />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );

    expect(await screen.findByText("Ayesha Imports")).toBeVisible();

    // Rapid switches: token-a -> token-b -> token-c
    act(() => {
      dispatchTokenStorageChange("token-a", "token-b");
    });
    act(() => {
      dispatchTokenStorageChange("token-b", "token-c");
    });

    // Outdated token-b /auth/me resolves first -> MUST be ignored
    await act(async () => {
      resolveGetMeB(buyerB);
    });
    expect(screen.queryByText("Bilal Trading")).not.toBeInTheDocument();
    expect(screen.getByText(/Verifying session/i)).toBeVisible();

    // Latest token-c /auth/me resolves -> Buyer C's dashboard renders
    await act(async () => {
      resolveGetMeC(buyerC);
    });
    expect(await screen.findByText("Cyrus Logistics")).toBeVisible();
    expect(screen.queryByText("Ayesha Imports")).not.toBeInTheDocument();
    expect(screen.queryByText("Bilal Trading")).not.toBeInTheDocument();
  });

  it("isolates AdminDashboardPage search state and reloads cleanly on admin account switch", async () => {
    localStorage.setItem(TOKEN_STORAGE_KEY, "token-admin-a");
    vi.spyOn(api, "getMe").mockImplementation(async () =>
      localStorage.getItem(TOKEN_STORAGE_KEY) === "token-admin-b" ? adminB : adminA,
    );
    vi.spyOn(api, "getAdminDashboard").mockImplementation(async () =>
      localStorage.getItem(TOKEN_STORAGE_KEY) === "token-admin-b"
        ? makeAdminDashboard("Beta Corp", 10)
        : makeAdminDashboard("Alpha Corp", 5),
    );
    vi.spyOn(api, "getAdminBuyersPage").mockResolvedValue({
      items: [{ user_id: "filtered-1", company_name: "Alpha Filtered", full_name: "F", email: "f@ex.com", is_active: true }] as AdminDashboardResponse["buyers"],
      total: 1,
    });

    render(
      <MemoryRouter initialEntries={["/admin/dashboard"]}>
        <AuthProvider>
          <Routes>
            <Route
              path="/admin/dashboard"
              element={
                <ProtectedRoute allowedRoles={["ADMIN"]}>
                  <AdminDashboardPage />
                </ProtectedRoute>
              }
            />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );

    expect(await screen.findByText("Alpha Corp")).toBeVisible();
    const searchBox = screen.getByRole("searchbox");
    fireEvent.change(searchBox, { target: { value: "Alpha" } });
    expect(await screen.findByText("Alpha Filtered")).toBeVisible();

    // Switch to Admin B across tabs -> search input resets and Admin B data loads
    await act(async () => {
      dispatchTokenStorageChange("token-admin-a", "token-admin-b");
    });

    expect(await screen.findByText("Beta Corp")).toBeVisible();
    expect(screen.getByRole("searchbox")).toHaveValue("");
    expect(screen.queryByText("Alpha Filtered")).not.toBeInTheDocument();
  });

  it("clears buyer dashboard state on logout and loads fresh data after subsequent login in StrictMode", async () => {
    localStorage.setItem(TOKEN_STORAGE_KEY, "token-a");
    vi.spyOn(api, "getMe").mockResolvedValue(buyerA);
    vi.spyOn(api, "logout").mockResolvedValue({ message: "ok" });
    vi.spyOn(api, "login").mockResolvedValue({
      access_token: "token-b",
      token_type: "bearer",
      expires_at: "2026-12-01T00:00:00Z",
      user: buyerB,
    });
    const getBuyerDashboard = vi.spyOn(api, "getBuyerDashboard").mockImplementation(async () =>
      localStorage.getItem(TOKEN_STORAGE_KEY) === "token-b"
        ? makeBuyerDashboard(buyerB, "Post-Login Buyer Co", 3)
        : makeBuyerDashboard(buyerA, "Pre-Logout Buyer Co", 6),
    );

    function SessionControls() {
      const { logout, login } = useAuth();
      const navigate = useNavigate();
      return (
        <div>
          <button type="button" onClick={() => void logout()}>
            Sign Out Test
          </button>
          <button
            type="button"
            onClick={async () => {
              await login({ email: buyerB.email, password: "SyntheticPassword123" });
              navigate("/buyer/dashboard");
            }}
          >
            Sign In Buyer B
          </button>
        </div>
      );
    }

    render(
      <StrictMode>
        <MemoryRouter initialEntries={["/buyer/dashboard"]}>
          <AuthProvider>
            <SessionControls />
            <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route
                path="/buyer/dashboard"
                element={
                  <ProtectedRoute allowedRoles={["BUYER"]}>
                    <BuyerDashboardPage />
                  </ProtectedRoute>
                }
              />
            </Routes>
          </AuthProvider>
        </MemoryRouter>
      </StrictMode>,
    );

    expect(await screen.findByText("Pre-Logout Buyer Co")).toBeVisible();
    // StrictMode must only fire one dashboard read for Buyer A
    expect(getBuyerDashboard).toHaveBeenCalledTimes(1);

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Sign Out Test" }));
    });
    expect(await screen.findByRole("heading", { name: /^Sign In$/i })).toBeVisible();
    expect(screen.queryByText("Pre-Logout Buyer Co")).not.toBeInTheDocument();

    // Sign in as Buyer B and return to dashboard via protected route
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Sign In Buyer B" }));
    });
    expect(localStorage.getItem(TOKEN_STORAGE_KEY)).toBe("token-b");
    expect(await screen.findByText("Post-Login Buyer Co")).toBeVisible();
    expect(screen.queryByText("Pre-Logout Buyer Co")).not.toBeInTheDocument();
    expect(getBuyerDashboard).toHaveBeenCalledTimes(2);
  });

  it("retries lazy route with a fresh import instead of reusing a rejected promise, supports navigation recovery, and never auto-reloads", async () => {
    localStorage.setItem(TOKEN_STORAGE_KEY, "token-a");
    vi.spyOn(api, "getMe").mockResolvedValue(buyerA);

    let importAttempts = 0;
    const FlakyLazyRoute = createLazyRoute(async () => {
      importAttempts += 1;
      if (importAttempts === 1) {
        throw new Error("SensitiveInternalStackDetail: chunk abc123 404");
      }
      return {
        default: function RecoveredOrdersView() {
          return <h1>Recovered Buyer Orders View</h1>;
        },
      };
    });

    const onRefreshPage = vi.fn();
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});

    try {
      render(
        <MemoryRouter initialEntries={["/buyer/orders"]}>
          <AuthProvider>
            <RouteErrorBoundary onRefreshPage={onRefreshPage}>
              <Suspense fallback={<div>Loading route...</div>}>
                <Routes>
                  <Route
                    path="/buyer/orders"
                    element={
                      <ProtectedRoute allowedRoles={["BUYER"]}>
                        <FlakyLazyRoute />
                      </ProtectedRoute>
                    }
                  />
                  <Route
                    path="/buyer/dashboard"
                    element={
                      <ProtectedRoute allowedRoles={["BUYER"]}>
                        <h1>Buyer Dashboard Home</h1>
                      </ProtectedRoute>
                    }
                  />
                </Routes>
              </Suspense>
            </RouteErrorBoundary>
          </AuthProvider>
        </MemoryRouter>,
      );

      // First load fails -> accessible alert shown, no stack/internal error leaked, no auto-reload
      const alert = await screen.findByRole("alert");
      expect(alert).toBeVisible();
      expect(alert).not.toHaveTextContent(/SensitiveInternalStackDetail|abc123/i);
      expect(onRefreshPage).not.toHaveBeenCalled();
      expect(importAttempts).toBe(1);

      // Clicking Refresh Page calls reload handler explicitly once
      fireEvent.click(screen.getByRole("button", { name: "Refresh Page" }));
      expect(onRefreshPage).toHaveBeenCalledTimes(1);

      // Clicking Retry invokes loader() fresh (NOT React.lazy's cached rejected promise) and recovers!
      fireEvent.click(screen.getByRole("button", { name: "Retry" }));
      expect(
        await screen.findByRole("heading", { level: 1, name: "Recovered Buyer Orders View" }),
      ).toBeVisible();
      expect(importAttempts).toBe(2);
    } finally {
      consoleError.mockRestore();
    }
  });

  it("preserves Navbar navigation after a lazy route failure and recovers cleanly when navigating to another route", async () => {
    localStorage.setItem(TOKEN_STORAGE_KEY, "token-a");
    vi.spyOn(api, "getMe").mockResolvedValue(buyerA);

    let attempts = 0;
    const BrokenOnceRoute = createLazyRoute(async () => {
      attempts += 1;
      if (attempts === 1) {
        throw new Error("ChunkLoadError");
      }
      return {
        default: function OrdersLoadedAfterNav() {
          return <h1>Orders Loaded After Navigation</h1>;
        },
      };
    });

    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    try {
      render(
        <MemoryRouter initialEntries={["/buyer/orders"]}>
          <AuthProvider>
            <RouteErrorBoundary>
              <Suspense fallback={<div>Loading route...</div>}>
                <Routes>
                  <Route
                    path="/buyer/orders"
                    element={
                      <ProtectedRoute allowedRoles={["BUYER"]}>
                        <BrokenOnceRoute />
                      </ProtectedRoute>
                    }
                  />
                  <Route
                    path="/buyer/dashboard"
                    element={
                      <ProtectedRoute allowedRoles={["BUYER"]}>
                        <div>
                          <h1>Buyer Dashboard Safe Route</h1>
                          <Link to="/buyer/orders">Return to Orders</Link>
                        </div>
                      </ProtectedRoute>
                    }
                  />
                </Routes>
              </Suspense>
            </RouteErrorBoundary>
          </AuthProvider>
        </MemoryRouter>,
      );

      expect(await screen.findByRole("alert")).toBeVisible();
      // Navigation bar remains operable and user can navigate to Dashboard
      fireEvent.click(screen.getByRole("link", { name: "Back to Dashboard" }));
      expect(
        await screen.findByRole("heading", { level: 1, name: "Buyer Dashboard Safe Route" }),
      ).toBeVisible();
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();

      // Returning to /buyer/orders performs a fresh import instead of reusing the failed promise
      fireEvent.click(screen.getByRole("link", { name: "Return to Orders" }));
      expect(
        await screen.findByRole("heading", { level: 1, name: "Orders Loaded After Navigation" }),
      ).toBeVisible();
      expect(attempts).toBe(2);
    } finally {
      consoleError.mockRestore();
    }
  });
});
