import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api, ApiError } from "../lib/api";
import { AdminCatalogPage } from "../pages/AdminCatalogPage";
import { MarketplaceCatalogPage } from "../pages/MarketplaceCatalogPage";
import { SupplierProductsPage } from "../pages/SupplierProductsPage";
import type { AdminCatalogOverview, ProductDetail } from "../types/marketplace";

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
    sku: `SKU-R1-${idx}`,
    name: `R1 Product ${idx}`,
    description: "Step 3 Fix Round 1 regression product.",
    unit_of_measure: "unit",
    currency: "PKR",
    base_price_pkr: "2500.00",
    lowest_unit_price_pkr: "2100.00",
    min_order_quantity: 5,
    is_active: true,
    is_admin_suspended: false,
    admin_suspension_reason: null,
    inventory: {
      available_quantity: 80,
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

describe("Step 3 Fix Round 1 — Pagination Recovery, Retry, Stale-Response & Supplier Catalog", () => {
  it("AdminCatalogPage provides working Retry after failure and ignores outdated delayed responses", async () => {
    const recoveredProduct = makeProduct(1, { name: "Recovered Suspended Valve" });
    const staleProduct = makeProduct(2, { name: "Outdated Stale Product" });

    let resolveDelayedOld!: (val: AdminCatalogOverview) => void;
    const delayedOldPromise = new Promise<AdminCatalogOverview>((resolve) => {
      resolveDelayedOld = resolve;
    });

    let failSuspendedOnce = true;
    const baseMetrics = {
      total_products: 1,
      active_products: 0,
      inactive_products: 0,
      suspended_products: 1,
      low_stock_products: 0,
      out_of_stock_products: 0,
      total_categories: 1,
    };

    vi.spyOn(api, "getAdminCategories").mockResolvedValue([]);
    vi.spyOn(api, "getAdminProducts").mockImplementation(async (params) => {
      if (params?.q === "old" && params?.status_filter === "all") {
        return delayedOldPromise;
      }
      if (params?.status_filter === "suspended") {
        if (failSuspendedOnce) {
          failSuspendedOnce = false;
          throw new ApiError("Temporary admin catalog error", 503);
        }
        return {
          metrics: baseMetrics,
          products: { items: [recoveredProduct], total: 1, page: 1, page_size: 20, total_pages: 1 },
        };
      }
      return {
        metrics: baseMetrics,
        products: { items: [staleProduct], total: 1, page: 1, page_size: 20, total_pages: 1 },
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

    expect(await screen.findByText("Outdated Stale Product")).toBeVisible();

    // Trigger delayed query, then switch to suspended which fails first
    const search = screen.getByRole("searchbox", { name: /Search all products/i });
    await user.type(search, "old");
    await user.selectOptions(screen.getByLabelText(/Admin status filter/i), "suspended");

    expect(await screen.findByText("Temporary admin catalog error")).toBeVisible();
    expect(screen.queryByText("Outdated Stale Product")).not.toBeInTheDocument();

    // Resolving the outdated delayed promise must NOT restore stale results while in error state
    await act(async () => {
      resolveDelayedOld({
        metrics: baseMetrics,
        products: { items: [staleProduct], total: 1, page: 1, page_size: 20, total_pages: 1 },
      });
      await Promise.resolve();
    });
    expect(screen.queryByText("Outdated Stale Product")).not.toBeInTheDocument();
    expect(screen.getByText("Temporary admin catalog error")).toBeVisible();

    // Clicking Retry recovers cleanly with the suspended product
    await user.click(screen.getByRole("button", { name: /^Retry$/i }));
    expect(await screen.findByText("Recovered Suspended Valve")).toBeVisible();
  });

  it("MarketplaceCatalogPage provides Retry after error and does not send redundant stale-page request on form submit", async () => {
    const page1 = Array.from({ length: 9 }, (_, i) => makeProduct(10 + i, { name: `Catalog Item ${i + 1}` }));
    const page2 = [makeProduct(20, { name: "Page Two Motor" })];

    let failOnce = false;
    const browseSpy = vi.spyOn(api, "browseMarketplaceProducts").mockImplementation(async (params) => {
      if (failOnce) {
        failOnce = false;
        throw new ApiError("Catalog temporarily unavailable", 503);
      }
      const p = params?.page ?? 1;
      return {
        items: p === 2 ? page2 : page1,
        total: 10,
        page: p,
        page_size: 9,
        total_pages: 2,
      };
    });
    vi.spyOn(api, "getCategories").mockResolvedValue([]);
    vi.spyOn(api, "getMarketplaceSuppliers").mockResolvedValue([]);

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <MarketplaceCatalogPage />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Catalog Item 1")).toBeVisible();
    await user.click(screen.getByRole("button", { name: /Next/i }));
    expect(await screen.findByText("Page Two Motor")).toBeVisible();

    // Submitting the filter form while on page 2 should reset to page 1 without firing an extra page=2 call
    browseSpy.mockClear();
    const searchInput = screen.getByRole("searchbox", { name: /Search products/i });
    fireEvent.submit(searchInput.closest("form")!);

    await waitFor(() => {
      expect(screen.getByText("Catalog Item 1")).toBeVisible();
    });
    expect(browseSpy).toHaveBeenCalledTimes(1);
    expect(browseSpy).toHaveBeenCalledWith(expect.objectContaining({ page: 1 }));

    // Trigger failure then recover via Retry button
    failOnce = true;
    await user.click(screen.getByRole("button", { name: /Next/i }));
    expect(await screen.findByText("Catalog temporarily unavailable")).toBeVisible();
    expect(screen.queryByText("Catalog Item 1")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^Retry$/i }));
    expect(await screen.findByText("Page Two Motor")).toBeVisible();
  });

  it("SupplierProductsPage paginates beyond 30 products, recovers out-of-range page, and supports Retry", async () => {
    const all35 = Array.from({ length: 35 }, (_, i) =>
      makeProduct(300 + i, {
        name: i === 0 ? "Supplier First SKU" : i === 34 ? "Supplier Thirty-Fifth SKU" : `Supplier SKU ${i + 1}`,
      })
    );

    let failOnce = false;
    vi.spyOn(api, "getSupplierProducts").mockImplementation(async (params) => {
      if (failOnce) {
        failOnce = false;
        throw new ApiError("Supplier catalog error", 500);
      }
      const page = params?.page ?? 1;
      const pageSize = params?.page_size ?? 20;
      const total = all35.length;
      const totalPages = Math.max(1, Math.ceil(total / pageSize));
      const items = page > totalPages ? [] : all35.slice((page - 1) * pageSize, page * pageSize);
      return { items, total, page, page_size: pageSize, total_pages: totalPages };
    });

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <SupplierProductsPage />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Supplier First SKU")).toBeVisible();
    expect(screen.getByText(/Page 1 of 2 \(35 products\)/i)).toBeVisible();

    await user.click(screen.getByRole("button", { name: /Next/i }));
    expect(await screen.findByText("Supplier Thirty-Fifth SKU")).toBeVisible();
    expect(screen.getByText(/Page 2 of 2 \(35 products\)/i)).toBeVisible();

    // Error hides stale page 2 rows and Retry restores them
    failOnce = true;
    await user.click(screen.getByRole("button", { name: /Previous/i }));
    expect(await screen.findByText("Supplier catalog error")).toBeVisible();
    expect(screen.queryByText("Supplier Thirty-Fifth SKU")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /^Retry$/i }));
    expect(await screen.findByText("Supplier First SKU")).toBeVisible();
  });
});
