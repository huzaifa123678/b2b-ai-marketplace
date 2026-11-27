import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api, ApiError } from "../lib/api";
import { AdminCatalogPage } from "../pages/AdminCatalogPage";
import { SupplierProductsPage } from "../pages/SupplierProductsPage";
import type { ProductDetail } from "../types/marketplace";

afterEach(() => vi.restoreAllMocks());

function makeProduct(
  idx: number,
  overrides: Partial<ProductDetail> = {}
): ProductDetail {
  return {
    id: `00000000-0000-4000-8000-${String(idx).padStart(12, "0")}`,
    supplier_id: "11111111-1111-4111-8111-111111111111",
    supplier: {
      id: "11111111-1111-4111-8111-111111111111",
      company_name: "Indus Industrial Co",
      business_type: "Manufacturer",
      city: "Lahore",
      country: "Pakistan",
      verification_status: "VERIFIED",
    },
    category_id: "22222222-2222-4222-8222-222222222222",
    category_name: "Machinery",
    subcategory_id: null,
    subcategory_name: null,
    sku: `SKU-R2-${idx}`,
    name: `R2 Product ${idx}`,
    description: "Step 3 Fix Round 2 test product.",
    unit_of_measure: "unit",
    currency: "PKR",
    base_price_pkr: "1800.00",
    lowest_unit_price_pkr: "1500.00",
    min_order_quantity: 5,
    is_active: true,
    is_admin_suspended: false,
    admin_suspension_reason: null,
    inventory: {
      available_quantity: 40,
      reserved_quantity: 0,
      low_stock_threshold: 10,
      stock_status: "IN_STOCK",
    },
    pricing_tiers: [],
    images: [],
    created_at: "2026-11-28T00:00:00Z",
    updated_at: "2026-11-28T00:00:00Z",
    ...overrides,
  };
}

describe("Step 3 Fix Round 2 — Outdated Mutation Guard on AdminCatalogPage & SupplierProductsPage", () => {
  it("ignores delayed AdminCatalogPage moderation failure after the admin switches filters", async () => {
    const allProd = makeProduct(1, { name: "All Tab Generator" });
    const suspProd = makeProduct(2, {
      name: "Suspended Tab Compressor",
      is_admin_suspended: true,
    });

    let rejectOldMutation!: (err: Error) => void;
    vi.spyOn(api, "adminToggleProductStatus").mockImplementation(
      () =>
        new Promise<ProductDetail>((_resolve, reject) => {
          rejectOldMutation = reject;
        })
    );
    vi.spyOn(api, "getAdminCategories").mockResolvedValue([]);
    vi.spyOn(api, "getAdminProducts").mockImplementation(async (params) => {
      const items = params?.status_filter === "suspended" ? [suspProd] : [allProd];
      return {
        metrics: {
          total_products: 2,
          active_products: 1,
          inactive_products: 0,
          suspended_products: 1,
          low_stock_products: 0,
          out_of_stock_products: 0,
          total_categories: 1,
        },
        products: { items, total: 1, page: 1, page_size: 20, total_pages: 1 },
      };
    });

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <AdminCatalogPage />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("All Tab Generator")).toBeVisible();

    // Start moderation on "all" filter, then switch to "suspended" before it rejects
    await user.click(screen.getByRole("button", { name: /^Suspend$/i }));
    await user.selectOptions(screen.getByLabelText(/Admin status filter/i), "suspended");
    expect(await screen.findByText("Suspended Tab Compressor")).toBeVisible();

    await act(async () => {
      rejectOldMutation(new ApiError("Stale moderation failure", 503));
      await Promise.resolve();
    });

    expect(screen.getByText("Suspended Tab Compressor")).toBeVisible();
    expect(screen.queryByText("Stale moderation failure")).not.toBeInTheDocument();
  });

  it("ignores delayed SupplierProductsPage toggle failure after the supplier switches filters", async () => {
    const activeProd = makeProduct(10, { name: "Supplier Active Valve" });
    const inactiveProd = makeProduct(11, {
      name: "Supplier Inactive Valve",
      is_active: false,
    });

    let rejectOldToggle!: (err: Error) => void;
    vi.spyOn(api, "deactivateSupplierProduct").mockImplementation(
      () =>
        new Promise<ProductDetail>((_resolve, reject) => {
          rejectOldToggle = reject;
        })
    );
    vi.spyOn(api, "getSupplierProducts").mockImplementation(async (params) => {
      const items = params?.status_filter === "inactive" ? [inactiveProd] : [activeProd];
      return { items, total: 1, page: 1, page_size: 20, total_pages: 1 };
    });

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <SupplierProductsPage />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Supplier Active Valve")).toBeVisible();

    await user.click(screen.getByRole("button", { name: /^Deactivate$/i }));
    await user.selectOptions(screen.getByLabelText(/Filter by listing status/i), "inactive");
    expect(await screen.findByText("Supplier Inactive Valve")).toBeVisible();

    await act(async () => {
      rejectOldToggle(new ApiError("Stale deactivate failure", 503));
      await Promise.resolve();
    });

    expect(screen.getByText("Supplier Inactive Valve")).toBeVisible();
    expect(screen.queryByText("Stale deactivate failure")).not.toBeInTheDocument();
  });
});
