import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api, ApiError } from "../lib/api";
import { AdminCatalogPage } from "../pages/AdminCatalogPage";
import { SupplierProductsPage } from "../pages/SupplierProductsPage";
import type { Category, ProductDetail } from "../types/marketplace";

afterEach(() => vi.restoreAllMocks());

const product: ProductDetail = {
  id: "00000000-0000-4000-8000-000000000001",
  supplier_id: "11111111-1111-4111-8111-111111111111",
  supplier: {
    id: "11111111-1111-4111-8111-111111111111",
    company_name: "Review supplier",
    business_type: "Manufacturer",
    city: "Lahore",
    country: "Pakistan",
    verification_status: "VERIFIED",
  },
  category_id: "22222222-2222-4222-8222-222222222222",
  category_name: "Machinery",
  subcategory_id: null,
  subcategory_name: null,
  sku: "REVIEW-1",
  name: "Review Pump",
  description: "Industrial pump",
  unit_of_measure: "unit",
  currency: "PKR",
  base_price_pkr: "100.00",
  lowest_unit_price_pkr: "100.00",
  min_order_quantity: 1,
  is_active: true,
  is_admin_suspended: false,
  admin_suspension_reason: null,
  inventory: {
    available_quantity: 10,
    reserved_quantity: 0,
    low_stock_threshold: 2,
    stock_status: "IN_STOCK",
  },
  pricing_tiers: [],
  images: [],
  created_at: "2026-11-28T00:00:00Z",
  updated_at: "2026-11-28T00:00:00Z",
};

function page(items: ProductDetail[]) {
  return { items, total: items.length, page: 1, page_size: 20, total_pages: 1 };
}

const adminMetrics = {
  total_products: 2,
  active_products: 1,
  inactive_products: 0,
  suspended_products: 1,
  low_stock_products: 0,
  out_of_stock_products: 0,
  total_categories: 1,
};

const category: Category = {
  id: "33333333-3333-4333-8333-333333333333",
  name: "Review Pumps",
  slug: "review-pumps",
  description: null,
  parent_id: null,
  is_active: true,
  subcategories: [],
};

it("preserves the current Admin product filter when a category write completes", async () => {
  const suspended = { ...product, name: "Suspended Review Pump", is_admin_suspended: true };
  const products = vi.spyOn(api, "getAdminProducts").mockImplementation(async (params) => ({
    metrics: adminMetrics,
    products: page([params?.status_filter === "suspended" ? suspended : product]),
  }));
  vi.spyOn(api, "getAdminCategories").mockResolvedValue([]);
  let finishCategory!: (category: Category) => void;
  const create = vi.spyOn(api, "createAdminCategory").mockImplementation(
    () => new Promise<Category>((resolve) => { finishCategory = resolve; })
  );

  const user = userEvent.setup();
  render(<MemoryRouter><AuthProvider><AdminCatalogPage /></AuthProvider></MemoryRouter>);
  expect(await screen.findByText(product.name)).toBeVisible();
  await user.click(screen.getByRole("tab", { name: /Categories/i }));
  await user.type(screen.getByRole("textbox", { name: "New category name" }), "Review Pumps");
  await user.click(screen.getByRole("button", { name: "Add Category" }));
  expect(create).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole("tab", { name: /^Products/ }));
  await user.selectOptions(screen.getByLabelText("Admin status filter"), "suspended");
  expect(await screen.findByText(suspended.name)).toBeVisible();

  await act(async () => finishCategory(category));

  expect(products.mock.lastCall?.[0]?.status_filter).toBe("suspended");
  expect(screen.getByText(suspended.name)).toBeVisible();
});

it("marks prior category data as unavailable when its refresh fails after a write", async () => {
  vi.spyOn(api, "getAdminProducts").mockResolvedValue({
    metrics: adminMetrics,
    products: page([product]),
  });
  vi.spyOn(api, "getAdminCategories")
    .mockResolvedValueOnce([category])
    .mockRejectedValueOnce(new ApiError("Category refresh unavailable", 503))
    .mockResolvedValue([{ ...category, is_active: false }]);
  vi.spyOn(api, "updateAdminCategory").mockResolvedValue({ ...category, is_active: false });

  const user = userEvent.setup();
  render(<MemoryRouter><AuthProvider><AdminCatalogPage /></AuthProvider></MemoryRouter>);
  await user.click(await screen.findByRole("tab", { name: /Categories/i }));
  await user.click(screen.getByRole("button", { name: "Active", exact: true }));

  expect(await screen.findByText("Category refresh unavailable")).toBeVisible();
  expect(screen.queryByRole("button", { name: "Active", exact: true })).not.toBeInTheDocument();
  expect(screen.getByRole("tab", { name: /Categories/i })).not.toHaveTextContent("Categories (1)");

  await user.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("button", { name: "Inactive", exact: true })).toBeVisible();
});

it("refreshes the supplier's current filter after an earlier write commits", async () => {
  let saved = product;
  let finishWrite!: (product: ProductDetail) => void;
  const deactivate = vi.spyOn(api, "deactivateSupplierProduct").mockImplementation(
    () => new Promise<ProductDetail>((resolve) => { finishWrite = resolve; })
  );
  const products = vi.spyOn(api, "getSupplierProducts").mockImplementation(async (params) =>
    page(params?.status_filter === "inactive" && saved.is_active ? [] : [saved])
  );

  const user = userEvent.setup();
  render(<MemoryRouter><AuthProvider><SupplierProductsPage /></AuthProvider></MemoryRouter>);
  expect(await screen.findByText(product.name)).toBeVisible();
  await user.click(screen.getByRole("button", { name: /^Deactivate$/i }));
  expect(deactivate).toHaveBeenCalledWith(product.id);
  await user.selectOptions(screen.getByLabelText("Filter by listing status"), "inactive");
  expect(await screen.findByText(/No products/i)).toBeVisible();
  const readsBeforeCommit = products.mock.calls.length;

  await act(async () => {
    saved = { ...product, is_active: false };
    finishWrite(saved);
  });

  expect(products.mock.calls.length).toBeGreaterThan(readsBeforeCommit);
  expect(products.mock.lastCall?.[0]?.status_filter).toBe("inactive");
  expect(await screen.findByText(product.name)).toBeVisible();
});
