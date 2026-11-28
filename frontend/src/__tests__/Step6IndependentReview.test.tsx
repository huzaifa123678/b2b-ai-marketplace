import { act, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ProtectedRoute } from "../components/ProtectedRoute";
import { AuthProvider } from "../context/AuthContext";
import { api, TOKEN_STORAGE_KEY } from "../lib/api";
import { BuyerDashboardPage } from "../pages/BuyerDashboardPage";
import { SupplierDashboardPage } from "../pages/SupplierDashboardPage";
import type {
  BuyerDashboardResponse,
  SupplierDashboardResponse,
  UserSummary,
} from "../types/auth";

const buyerAUser: UserSummary = {
  id: "buyer-a-id",
  email: "alice@alpha.example.com",
  full_name: "Alice Buyer",
  role: "BUYER",
  is_active: true,
};

const buyerBUser: UserSummary = {
  id: "buyer-b-id",
  email: "bob@beta.example.com",
  full_name: "Bob Buyer",
  role: "BUYER",
  is_active: true,
};

const supplierAUser: UserSummary = {
  id: "supplier-a-id",
  email: "sara@alpha.example.com",
  full_name: "Sara Supplier",
  role: "SUPPLIER",
  is_active: true,
};

const supplierBUser: UserSummary = {
  id: "supplier-b-id",
  email: "sam@beta.example.com",
  full_name: "Sam Supplier",
  role: "SUPPLIER",
  is_active: true,
};

const buyerADashboard = {
  user_id: buyerAUser.id,
  full_name: buyerAUser.full_name,
  email: buyerAUser.email,
  role: "BUYER",
  profile: {
    company_name: "Alpha Confidential Corp",
    full_name: buyerAUser.full_name,
    tax_id: "NTN-ALPHA-001",
  },
  metrics: {
    profile_completion_percent: 80,
    available_suppliers_count: 5,
    total_placed_orders: 12,
    pending_orders: 3,
    completed_orders: 9,
    received_quotations: 4,
    total_rfqs: 6,
    active_rfqs: 2,
    orders_in_progress: 3,
    delivered_orders: 9,
    cancelled_orders: 0,
    total_order_value_pkr: "950000.00",
  },
  recent_rfqs: [],
  recent_quotations: [],
  recent_orders: [],
  order_status_distribution: [],
  monthly_order_trends: [],
} as unknown as BuyerDashboardResponse;

const buyerBDashboard = {
  user_id: buyerBUser.id,
  full_name: buyerBUser.full_name,
  email: buyerBUser.email,
  role: "BUYER",
  profile: {
    company_name: "Beta Procurement Ltd",
    full_name: buyerBUser.full_name,
    tax_id: "NTN-BETA-002",
  },
  metrics: {
    profile_completion_percent: 40,
    available_suppliers_count: 5,
    total_placed_orders: 1,
    pending_orders: 1,
    completed_orders: 0,
    received_quotations: 0,
    total_rfqs: 1,
    active_rfqs: 1,
    orders_in_progress: 1,
    delivered_orders: 0,
    cancelled_orders: 0,
    total_order_value_pkr: "15000.00",
  },
  recent_rfqs: [],
  recent_quotations: [],
  recent_orders: [],
  order_status_distribution: [],
  monthly_order_trends: [],
} as unknown as BuyerDashboardResponse;

const supplierADashboard = {
  user_id: supplierAUser.id,
  full_name: supplierAUser.full_name,
  email: supplierAUser.email,
  role: "SUPPLIER",
  profile: {
    company_name: "Alpha Industrial Works",
    full_name: supplierAUser.full_name,
  },
  metrics: {
    profile_completion_percent: 90,
    verification_status: "VERIFIED",
    registered_buyers_count: 3,
    total_listed_products: 14,
    pending_quotations: 2,
    total_received_orders: 9,
    confirmed_order_value_pkr: "500000.00",
  },
  recent_products: [],
  low_stock_alerts: [],
  rfq_opportunities: [],
  recent_quotations: [],
  recent_orders: [],
  order_status_distribution: [],
  monthly_order_trends: [],
} as unknown as SupplierDashboardResponse;

const supplierBDashboard = {
  user_id: supplierBUser.id,
  full_name: supplierBUser.full_name,
  email: supplierBUser.email,
  role: "SUPPLIER",
  profile: {
    company_name: "Beta Machinery House",
    full_name: supplierBUser.full_name,
  },
  metrics: {
    profile_completion_percent: 50,
    verification_status: "PENDING",
    registered_buyers_count: 3,
    total_listed_products: 0,
    pending_quotations: 0,
    total_received_orders: 0,
    confirmed_order_value_pkr: "0.00",
  },
  recent_products: [],
  low_stock_alerts: [],
  rfq_opportunities: [],
  recent_quotations: [],
  recent_orders: [],
  order_status_distribution: [],
  monthly_order_trends: [],
} as unknown as SupplierDashboardResponse;

describe("Step 6 Independent Review — session isolation and lazy-route error recovery", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });

  it("clears previous buyer's dashboard data and reloads when cross-tab storage switches to another buyer", async () => {
    localStorage.setItem(TOKEN_STORAGE_KEY, "token-buyer-a");
    vi.spyOn(api, "getMe").mockImplementation(async () =>
      localStorage.getItem(TOKEN_STORAGE_KEY) === "token-buyer-b"
        ? buyerBUser
        : buyerAUser,
    );
    vi.spyOn(api, "getBuyerDashboard").mockImplementation(async () =>
      localStorage.getItem(TOKEN_STORAGE_KEY) === "token-buyer-b"
        ? buyerBDashboard
        : buyerADashboard,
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

    expect(await screen.findByText("Alpha Confidential Corp")).toBeVisible();
    expect(screen.getByTestId("buyer-kpi-orders")).toHaveTextContent("12");

    // Simulate another browser tab signing in as Buyer B (same role, different user)
    await act(async () => {
      localStorage.setItem(TOKEN_STORAGE_KEY, "token-buyer-b");
      window.dispatchEvent(
        new StorageEvent("storage", {
          key: TOKEN_STORAGE_KEY,
          oldValue: "token-buyer-a",
          newValue: "token-buyer-b",
        }),
      );
    });

    await waitFor(() => {
      expect(screen.getByText("Beta Procurement Ltd")).toBeVisible();
    });
    expect(screen.queryByText("Alpha Confidential Corp")).not.toBeInTheDocument();
    expect(screen.queryByText("NTN-ALPHA-001")).not.toBeInTheDocument();
    expect(screen.getByTestId("buyer-kpi-orders")).toHaveTextContent("1");
  });

  it("aborts in-flight supplier dashboard read and reloads when cross-tab storage switches to another supplier", async () => {
    localStorage.setItem(TOKEN_STORAGE_KEY, "token-supplier-a");
    vi.spyOn(api, "getMe").mockImplementation(async () =>
      localStorage.getItem(TOKEN_STORAGE_KEY) === "token-supplier-b"
        ? supplierBUser
        : supplierAUser,
    );

    let resolveSupplierA!: (value: SupplierDashboardResponse) => void;
    const getSupplierDashboard = vi
      .spyOn(api, "getSupplierDashboard")
      .mockImplementationOnce(
        () =>
          new Promise<SupplierDashboardResponse>((resolve) => {
            resolveSupplierA = resolve;
          }),
      )
      .mockResolvedValue(supplierBDashboard);

    render(
      <MemoryRouter initialEntries={["/supplier/dashboard"]}>
        <AuthProvider>
          <Routes>
            <Route
              path="/supplier/dashboard"
              element={
                <ProtectedRoute allowedRoles={["SUPPLIER"]}>
                  <SupplierDashboardPage />
                </ProtectedRoute>
              }
            />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(getSupplierDashboard).toHaveBeenCalledTimes(1);
    });

    // Cross-tab switch to Supplier B while Supplier A's dashboard response is still in flight
    await act(async () => {
      localStorage.setItem(TOKEN_STORAGE_KEY, "token-supplier-b");
      window.dispatchEvent(
        new StorageEvent("storage", {
          key: TOKEN_STORAGE_KEY,
          oldValue: "token-supplier-a",
          newValue: "token-supplier-b",
        }),
      );
    });

    // Now Supplier A's stale response arrives late
    await act(async () => {
      resolveSupplierA(supplierADashboard);
    });

    await waitFor(() => {
      expect(screen.getByRole("heading", { level: 1, name: "Beta Machinery House" })).toBeVisible();
    });
    expect(
      screen.queryByRole("heading", { level: 1, name: "Alpha Industrial Works" }),
    ).not.toBeInTheDocument();
  });

  it("renders a recoverable error fallback instead of crashing when a lazy route chunk fails to load", async () => {
    vi.resetModules();
    vi.doMock("../pages/BuyerOrdersPage", () =>
      Promise.reject(
        new Error("ChunkLoadError: Failed to fetch dynamically imported module"),
      ),
    );

    const consoleError = vi.spyOn(console, "error").mockImplementation(() => {});
    const onWindowError = (event: ErrorEvent) => {
      event.preventDefault();
    };
    window.addEventListener("error", onWindowError);
    try {
      const { AppRoutes } = await import("../App");
      const { AuthProvider: FreshAuthProvider } = await import(
        "../context/AuthContext"
      );
      const { api: freshApi, TOKEN_STORAGE_KEY: freshTokenKey } = await import(
        "../lib/api"
      );
      localStorage.setItem(freshTokenKey, "token-buyer-a");
      vi.spyOn(freshApi, "getMe").mockResolvedValue(buyerAUser);

      render(
        <MemoryRouter initialEntries={["/buyer/orders"]}>
          <FreshAuthProvider>
            <AppRoutes />
          </FreshAuthProvider>
        </MemoryRouter>,
      );

      expect(await screen.findByRole("alert")).toBeVisible();
      expect(
        screen.getByRole("button", { name: /retry|reload/i }),
      ).toBeEnabled();
    } finally {
      window.removeEventListener("error", onWindowError);
      consoleError.mockRestore();
      vi.doUnmock("../pages/BuyerOrdersPage");
      vi.resetModules();
    }
  });
});
