import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api, ApiError } from "../lib/api";
import { AdminCatalogPage } from "../pages/AdminCatalogPage";
import { MarketplaceCatalogPage } from "../pages/MarketplaceCatalogPage";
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
    sku: `SKU-IND-${idx}`,
    name: `Industrial Item ${idx}`,
    description: "Independent review test fixture product.",
    unit_of_measure: "unit",
    currency: "PKR",
    base_price_pkr: "1500.00",
    lowest_unit_price_pkr: "1200.00",
    min_order_quantity: 5,
    is_active: true,
    is_admin_suspended: false,
    admin_suspension_reason: null,
    inventory: {
      available_quantity: 100,
      reserved_quantity: 0,
      low_stock_threshold: 10,
      stock_status: "IN_STOCK",
    },
    pricing_tiers: [],
    images: [],
    created_at: "2026-11-27T00:00:00Z",
    updated_at: "2026-11-27T00:00:00Z",
    ...overrides,
  };
}

describe("Step 3 Independent Review — Confirmed Catalog Frontend Defects (MKT-05)", () => {
  it("STEP3-IND-02a: AdminCatalogPage adjusts page back to total_pages after moderating the last item on page 2", async () => {
    let allProducts = Array.from({ length: 21 }, (_, i) =>
      makeProduct(i + 1, {
        name: i === 0 ? "First Active Pump" : i === 20 ? "Twenty-First Active Pump" : `Active Pump ${i + 1}`,
      })
    );

    vi.spyOn(api, "getAdminCategories").mockResolvedValue([]);
    vi.spyOn(api, "adminToggleProductStatus").mockImplementation(async (productId, isSuspended, reason) => {
      allProducts = allProducts.map((p) =>
        p.id === productId
          ? { ...p, is_admin_suspended: isSuspended, admin_suspension_reason: reason ?? null }
          : p
      );
      return allProducts.find((p) => p.id === productId)!;
    });

    vi.spyOn(api, "getAdminProducts").mockImplementation(async (params) => {
      const page = params?.page ?? 1;
      const pageSize = params?.page_size ?? 20;
      const statusFilter = params?.status_filter ?? "all";

      const activeList = allProducts.filter((p) => p.is_active && !p.is_admin_suspended);
      const suspendedList = allProducts.filter((p) => p.is_admin_suspended);
      const filtered =
        statusFilter === "active"
          ? activeList
          : statusFilter === "suspended"
            ? suspendedList
            : allProducts;

      const total = filtered.length;
      const totalPages = total > 0 ? Math.max(1, Math.ceil(total / pageSize)) : 1;
      const items =
        total === 0 || page > totalPages
          ? []
          : filtered.slice((page - 1) * pageSize, page * pageSize);

      return {
        metrics: {
          total_products: allProducts.length,
          active_products: activeList.length,
          inactive_products: 0,
          suspended_products: suspendedList.length,
          low_stock_products: 0,
          out_of_stock_products: 0,
          total_categories: 1,
        },
        products: {
          items,
          total,
          page,
          page_size: pageSize,
          total_pages: totalPages,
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

    expect(await screen.findByText("First Active Pump")).toBeVisible();

    await user.selectOptions(screen.getByLabelText(/Admin status filter/i), "active");
    await user.click(await screen.findByRole("button", { name: /Next/i }));
    expect(await screen.findByText("Twenty-First Active Pump")).toBeVisible();

    // Moderating the sole product on page 2 shrinks active total from 21 -> 20 (total_pages: 2 -> 1)
    await user.click(screen.getByRole("button", { name: /Suspend/i }));

    await waitFor(() => {
      expect(screen.getByText("First Active Pump")).toBeVisible();
    });
    expect(screen.queryByText("No products found.")).not.toBeInTheDocument();
    expect(screen.getByText(/Page 1 of 1 \(20 products\)/i)).toBeVisible();
  });

  it("STEP3-IND-02b: MarketplaceCatalogPage clamps out-of-range page when result count shrinks instead of stranding user with hidden pagination", async () => {
    let availableProducts = Array.from({ length: 10 }, (_, i) =>
      makeProduct(100 + i, {
        name: i === 0 ? "Lead Steel Beam" : `Catalog Beam ${i + 1}`,
      })
    );

    vi.spyOn(api, "getCategories").mockResolvedValue([]);
    vi.spyOn(api, "getMarketplaceSuppliers").mockResolvedValue([]);
    vi.spyOn(api, "browseMarketplaceProducts").mockImplementation(async (params) => {
      const page = params?.page ?? 1;
      const pageSize = params?.page_size ?? 9;
      const total = availableProducts.length;
      const totalPages = total > 0 ? Math.max(1, Math.ceil(total / pageSize)) : 1;
      const items =
        total === 0 || page > totalPages
          ? []
          : availableProducts.slice((page - 1) * pageSize, page * pageSize);

      return {
        items,
        total,
        page,
        page_size: pageSize,
        total_pages: totalPages,
      };
    });

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <MarketplaceCatalogPage />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Lead Steel Beam")).toBeVisible();

    // Before clicking Next, the 10th item goes out of stock so total shrinks from 10 -> 9 (total_pages = 1)
    availableProducts = availableProducts.slice(0, 9);
    await user.click(screen.getByRole("button", { name: /Next/i }));

    await waitFor(() => {
      expect(screen.getByText("Lead Steel Beam")).toBeVisible();
    });
    expect(screen.queryByText("No matching available products")).not.toBeInTheDocument();
    expect(screen.queryByText(/Page 2 of 1/i)).not.toBeInTheDocument();
  });

  it("STEP3-IND-03: MarketplaceCatalogPage and AdminCatalogPage do not display stale results when a filter request fails", async () => {
    const initialProduct = makeProduct(301, { name: "Unfiltered Brass Fitting" });

    vi.spyOn(api, "getCategories").mockResolvedValue([]);
    vi.spyOn(api, "getMarketplaceSuppliers").mockResolvedValue([]);
    vi.spyOn(api, "browseMarketplaceProducts").mockImplementation(async (params) => {
      if (params?.min_price === "5000") {
        throw new ApiError("min_price cannot be greater than max_price.", 422);
      }
      return {
        items: [initialProduct],
        total: 1,
        page: 1,
        page_size: 9,
        total_pages: 1,
      };
    });

    const user = userEvent.setup();
    const { unmount } = render(
      <MemoryRouter>
        <AuthProvider>
          <MarketplaceCatalogPage />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Unfiltered Brass Fitting")).toBeVisible();

    await user.type(screen.getByLabelText(/Minimum price PKR/i), "5000");

    expect(await screen.findByText("min_price cannot be greater than max_price.")).toBeVisible();
    expect(screen.queryByText("Unfiltered Brass Fitting")).not.toBeInTheDocument();

    unmount();

    // Verify AdminCatalogPage likewise hides/clears stale products when a filter/page load fails
    vi.spyOn(api, "getAdminCategories").mockResolvedValue([]);
    vi.spyOn(api, "getAdminProducts").mockImplementation(async (params) => {
      if (params?.status_filter === "suspended") {
        throw new ApiError("Admin catalog service temporarily unavailable.", 503);
      }
      return {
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
          items: [initialProduct],
          total: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
        },
      };
    });

    render(
      <MemoryRouter>
        <AuthProvider>
          <AdminCatalogPage />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Unfiltered Brass Fitting")).toBeVisible();
    await user.selectOptions(screen.getByLabelText(/Admin status filter/i), "suspended");

    expect(await screen.findByText("Admin catalog service temporarily unavailable.")).toBeVisible();
    expect(screen.queryByText("Unfiltered Brass Fitting")).not.toBeInTheDocument();
  });
});
