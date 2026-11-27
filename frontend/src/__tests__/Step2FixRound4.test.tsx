import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api } from "../lib/api";
import { AdminDashboardPage } from "../pages/AdminDashboardPage";
import type { AdminBuyerRecord, AdminSupplierRecord } from "../types/auth";

afterEach(() => vi.restoreAllMocks());

function makeBuyer(id: string, company: string): AdminBuyerRecord {
  return {
    user_id: id,
    email: `${id}@example.com`,
    full_name: `Buyer ${company}`,
    is_active: true,
    company_name: company,
    industry: "Manufacturing",
    phone: null,
    city: "Lahore",
    country: "Pakistan",
    created_at: "2026-11-27T00:00:00Z",
    last_login_at: null,
  };
}

function makeSupplier(id: string, company: string): AdminSupplierRecord {
  return {
    user_id: id,
    email: `${id}@example.com`,
    full_name: `Supplier ${company}`,
    is_active: true,
    company_name: company,
    business_type: "Manufacturer",
    registration_number: `REG-${id}`,
    phone: null,
    city: "Karachi",
    country: "Pakistan",
    verification_status: "VERIFIED",
    created_at: "2026-11-27T00:00:00Z",
    last_login_at: null,
  };
}

describe("Step 2 Fix Round 4 — Admin directory search, tab-switch, and retry invariants", () => {
  it("invalidates stale inactive-tab supplier requests and refreshes on tab switch when query differs", async () => {
    const buyer = makeBuyer("buyer-1", "Alpha Buyer Co");
    const supplier = makeSupplier("sup-1", "Omega Supplier Co");
    const filteredSupplier = makeSupplier("sup-2", "Filtered Supplier Co");

    vi.spyOn(api, "getAdminDashboard").mockResolvedValue({
      metrics: {
        total_users: 4,
        total_buyers: 1,
        total_suppliers: 2,
        total_admins: 1,
        active_users: 4,
        pending_supplier_verifications: 0,
      },
      buyers: [buyer],
      suppliers: [supplier, filteredSupplier],
    });

    let resolveStaleSuppliers!: (val: { items: AdminSupplierRecord[]; total: number }) => void;
    const staleSuppliersPromise = new Promise<{
      items: AdminSupplierRecord[];
      total: number;
    }>((resolve) => {
      resolveStaleSuppliers = resolve;
    });

    vi.spyOn(api, "getAdminBuyersPage").mockResolvedValue({ items: [buyer], total: 1 });
    const suppliersSpy = vi
      .spyOn(api, "getAdminSuppliersPage")
      .mockImplementation(async (params) => {
        if (params?.search === "old") {
          return staleSuppliersPromise;
        }
        if (params?.search === "new") {
          return { items: [filteredSupplier], total: 1 };
        }
        return { items: [supplier, filteredSupplier], total: 2 };
      });

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <AdminDashboardPage />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Alpha Buyer Co")).toBeVisible();
    await user.click(screen.getByRole("tab", { name: /^Suppliers/ }));
    expect(screen.getByText("Omega Supplier Co")).toBeVisible();

    const search = screen.getByRole("searchbox", {
      name: "Filter registered accounts",
    });
    // Start slow filter "old" on Suppliers tab, then switch to Buyers and change query to "new"
    await user.type(search, "old");
    await user.click(screen.getByRole("tab", { name: /^Buyers/ }));
    await user.clear(search);
    await user.type(search, "new");

    // Switch back to Suppliers: loadedSearch ("") !== "new", so it MUST refresh with "new"
    await user.click(screen.getByRole("tab", { name: /^Suppliers/ }));
    await waitFor(() => {
      expect(screen.getByText("Filtered Supplier Co")).toBeVisible();
    });
    expect(suppliersSpy).toHaveBeenLastCalledWith({
      search: "new",
      offset: 0,
      limit: 20,
    });

    // Delayed "old" response resolves -> MUST NOT overwrite "new" results
    await act(async () => {
      resolveStaleSuppliers({ items: [], total: 0 });
      await Promise.resolve();
    });

    expect(screen.getByText("Filtered Supplier Co")).toBeVisible();
    expect(screen.getByRole("tab", { name: /^Suppliers/ })).toHaveTextContent(
      "Suppliers (1)"
    );
  });

  it("preserves error retry behavior for the current search query", async () => {
    const buyer = makeBuyer("buyer-1", "Retry Buyer Co");

    vi.spyOn(api, "getAdminDashboard").mockResolvedValue({
      metrics: {
        total_users: 2,
        total_buyers: 1,
        total_suppliers: 0,
        total_admins: 1,
        active_users: 2,
        pending_supplier_verifications: 0,
      },
      buyers: [buyer],
      suppliers: [],
    });

    let attempt = 0;
    vi.spyOn(api, "getAdminBuyersPage").mockImplementation(async () => {
      attempt += 1;
      if (attempt === 1) {
        throw new Error("Network error");
      }
      return { items: [buyer], total: 1 };
    });

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <AdminDashboardPage />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Retry Buyer Co")).toBeVisible();
    const search = screen.getByRole("searchbox", {
      name: "Filter registered accounts",
    });
    await user.type(search, "R");

    expect(await screen.findByText("Failed to load registered buyers.")).toBeVisible();
    await user.click(screen.getByRole("button", { name: /Retry/i }));

    await waitFor(() => {
      expect(screen.getByText("Retry Buyer Co")).toBeVisible();
    });
  });
});
