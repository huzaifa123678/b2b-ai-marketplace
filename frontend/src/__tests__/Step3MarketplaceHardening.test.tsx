import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api } from "../lib/api";
import { AdminCatalogPage } from "../pages/AdminCatalogPage";
import { MarketplaceCatalogPage } from "../pages/MarketplaceCatalogPage";
import type { AdminCatalogOverview, PaginatedProductsResponse, ProductDetail } from "../types/marketplace";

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
    sku: `SKU-${idx}`,
    name: `Product Item ${idx}`,
    description: "Industrial catalog item for Step 3 frontend hardening tests.",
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

describe("Step 3 — Marketplace Frontend Hardening (AdminCatalogPage & MarketplaceCatalogPage)", () => {
  it("paginates AdminCatalogPage beyond page 1, displays suspension reasons, and discards stale search responses", async () => {
    const page1Products = Array.from({ length: 20 }, (_, i) =>
      makeProduct(i + 1, {
        is_admin_suspended: i === 0,
        admin_suspension_reason: i === 0 ? "Counterfeit labeling review" : null,
      })
    );
    const page2Products = [makeProduct(21, { name: "Page Two Hydraulic Valve" })];
    const zetaProduct = makeProduct(99, { name: "Zeta Precision Pump" });

    let resolveSlowQuery!: (val: AdminCatalogOverview) => void;
    const slowQueryPromise = new Promise<AdminCatalogOverview>((resolve) => {
      resolveSlowQuery = resolve;
    });

    const baseMetrics = {
      total_products: 21,
      active_products: 20,
      inactive_products: 0,
      suspended_products: 1,
      low_stock_products: 0,
      out_of_stock_products: 0,
      total_categories: 2,
    };

    vi.spyOn(api, "getAdminCategories").mockResolvedValue([]);
    vi.spyOn(api, "getAdminProducts").mockImplementation(async (params) => {
      if (params?.q === "A") {
        return slowQueryPromise;
      }
      if (params?.q === "Z") {
        return {
          metrics: baseMetrics,
          products: {
            items: [zetaProduct],
            total: 1,
            page: 1,
            page_size: 20,
            total_pages: 1,
          },
        };
      }
      const page = params?.page ?? 1;
      return {
        metrics: baseMetrics,
        products: {
          items: page === 2 ? page2Products : page1Products,
          total: 21,
          page,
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

    // 1. Suspension reason is visible on suspended listings and pagination controls reach page 2
    expect(await screen.findByText("Counterfeit labeling review")).toBeVisible();
    await user.click(screen.getByRole("button", { name: /Next/i }));
    expect(await screen.findByText("Page Two Hydraulic Valve")).toBeVisible();

    // 2. Stale delayed search response "A" must NOT overwrite newer search "Z"
    const search = screen.getByRole("searchbox", { name: /Search all products/i });
    await user.type(search, "A");
    await user.clear(search);
    await user.type(search, "Z");

    await waitFor(() => {
      expect(screen.getByText("Zeta Precision Pump")).toBeVisible();
    });

    await act(async () => {
      resolveSlowQuery({
        metrics: baseMetrics,
        products: {
          items: [makeProduct(50, { name: "Stale Alpha Result" })],
          total: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
        },
      });
      await Promise.resolve();
    });

    expect(screen.getByText("Zeta Precision Pump")).toBeVisible();
    expect(screen.queryByText("Stale Alpha Result")).not.toBeInTheDocument();
  });

  it("prevents delayed older catalog search responses from overwriting newer results in MarketplaceCatalogPage", async () => {
    const freshProduct = makeProduct(202, { name: "Fresh Steel Coil" });
    const staleProduct = makeProduct(201, { name: "Stale Copper Wire" });

    let resolveOlder!: (val: PaginatedProductsResponse) => void;
    const olderPromise = new Promise<PaginatedProductsResponse>((resolve) => {
      resolveOlder = resolve;
    });

    vi.spyOn(api, "getCategories").mockResolvedValue([]);
    vi.spyOn(api, "getMarketplaceSuppliers").mockResolvedValue([]);
    vi.spyOn(api, "browseMarketplaceProducts").mockImplementation(async (params) => {
      if (params?.q === "C") {
        return olderPromise;
      }
      if (params?.q === "S") {
        return { items: [freshProduct], total: 1, page: 1, page_size: 9, total_pages: 1 };
      }
      return { items: [staleProduct, freshProduct], total: 2, page: 1, page_size: 9, total_pages: 1 };
    });

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <MarketplaceCatalogPage />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Fresh Steel Coil")).toBeVisible();
    const search = screen.getByRole("searchbox", { name: /Search products/i });

    await user.type(search, "C");
    await user.clear(search);
    await user.type(search, "S");

    await waitFor(() => {
      expect(screen.getByText("Fresh Steel Coil")).toBeVisible();
      expect(screen.queryByText("Stale Copper Wire")).not.toBeInTheDocument();
    });

    await act(async () => {
      resolveOlder({ items: [staleProduct], total: 1, page: 1, page_size: 9, total_pages: 1 });
      await Promise.resolve();
    });

    expect(screen.getByText("Fresh Steel Coil")).toBeVisible();
    expect(screen.queryByText("Stale Copper Wire")).not.toBeInTheDocument();
  });
});
