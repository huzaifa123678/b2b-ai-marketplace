import { render, screen } from "@testing-library/react";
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
    sku: `SKU-R1I-${idx}`,
    name: `Independent R1 Product ${idx}`,
    description: "Step 3 Fix Round 1 independent review test product.",
    unit_of_measure: "unit",
    currency: "PKR",
    base_price_pkr: "3200.00",
    lowest_unit_price_pkr: "2800.00",
    min_order_quantity: 5,
    is_active: true,
    is_admin_suspended: false,
    admin_suspension_reason: null,
    inventory: {
      available_quantity: 50,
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

describe("Step 3 Fix Round 1 Independent Re-review — Mutation Errors vs Read-State Integrity", () => {
  it("R1-IND-02a: AdminCatalogPage preserves valid loaded product rows when a moderation or category write fails", async () => {
    const prod = makeProduct(1, { name: "Active Hydraulic Press" });

    vi.spyOn(api, "getAdminCategories").mockResolvedValue([]);
    vi.spyOn(api, "getAdminProducts").mockResolvedValue({
      metrics: {
        total_products: 1,
        active_products: 1,
        inactive_products: 0,
        suspended_products: 0,
        low_stock_products: 0,
        out_of_stock_products: 0,
        total_categories: 1,
      },
      products: {
        items: [prod],
        total: 1,
        page: 1,
        page_size: 20,
        total_pages: 1,
      },
    });
    vi.spyOn(api, "adminToggleProductStatus").mockRejectedValue(
      new ApiError("Moderation service timeout", 503)
    );
    vi.spyOn(api, "createAdminCategory").mockRejectedValue(
      new ApiError("A category with this name already exists at this level.", 409)
    );

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <AdminCatalogPage />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Active Hydraulic Press")).toBeVisible();

    // 1. Failed moderation write displays error banner WITHOUT wiping out the valid loaded table
    await user.click(screen.getByRole("button", { name: /^Suspend$/i }));
    expect(await screen.findByText("Moderation service timeout")).toBeVisible();
    expect(screen.getByText("Active Hydraulic Press")).toBeVisible();
    expect(
      screen.queryByText(/Unable to load products for the selected filters/i)
    ).not.toBeInTheDocument();

    // 2. Failed category creation (409) on Categories tab does not wipe Products tab when switching back
    await user.click(screen.getByRole("tab", { name: /Categories/i }));
    await user.type(screen.getByLabelText(/New category name/i), "Machinery");
    await user.click(screen.getByRole("button", { name: /Add Category/i }));
    expect(
      await screen.findByText("A category with this name already exists at this level.")
    ).toBeVisible();

    await user.click(screen.getByRole("tab", { name: /Products/i }));
    expect(screen.getByText("Active Hydraulic Press")).toBeVisible();
  });

  it("R1-IND-02b: SupplierProductsPage preserves valid loaded catalog table when product status toggle fails", async () => {
    const prod = makeProduct(2, { name: "Supplier Precision Lathe" });

    vi.spyOn(api, "getSupplierProducts").mockResolvedValue({
      items: [prod],
      total: 1,
      page: 1,
      page_size: 20,
      total_pages: 1,
    });
    vi.spyOn(api, "deactivateSupplierProduct").mockRejectedValue(
      new ApiError("Unable to deactivate product right now.", 503)
    );

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <SupplierProductsPage />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Supplier Precision Lathe")).toBeVisible();

    await user.click(screen.getByRole("button", { name: /^Deactivate$/i }));
    expect(await screen.findByText("Unable to deactivate product right now.")).toBeVisible();
    expect(screen.getByText("Supplier Precision Lathe")).toBeVisible();
  });

  it("R1-IND-02c: AdminCatalogPage does not display stale Products (N) tab count from previous filter when new filter request fails", async () => {
    const items = Array.from({ length: 20 }, (_, i) => makeProduct(10 + i));

    vi.spyOn(api, "getAdminCategories").mockResolvedValue([]);
    vi.spyOn(api, "getAdminProducts").mockImplementation(async (params) => {
      if (params?.status_filter === "suspended") {
        throw new ApiError("Admin catalog unavailable", 503);
      }
      return {
        metrics: {
          total_products: 25,
          active_products: 25,
          inactive_products: 0,
          suspended_products: 0,
          low_stock_products: 0,
          out_of_stock_products: 0,
          total_categories: 1,
        },
        products: {
          items,
          total: 25,
          page: 1,
          page_size: 20,
          total_pages: 2,
        },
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

    expect(await screen.findByRole("tab", { name: /Products \(25\)/i })).toBeVisible();

    await user.selectOptions(screen.getByLabelText(/Admin status filter/i), "suspended");
    expect(await screen.findByText("Admin catalog unavailable")).toBeVisible();
    expect(screen.queryByRole("tab", { name: /Products \(25\)/i })).not.toBeInTheDocument();
  });
});
