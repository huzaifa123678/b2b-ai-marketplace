import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { MonthlyOrderTrendsCard } from "../components/DashboardAnalytics";
import { api, ApiError } from "../lib/api";
import { AdminCatalogPage } from "../pages/AdminCatalogPage";
import { SupplierProductFormPage } from "../pages/SupplierProductFormPage";
import type { Category, ProductDetail } from "../types/marketplace";

const category: Category = {
  id: "category", name: "Equipment", slug: "equipment", description: null,
  parent_id: null, is_active: true, subcategories: [],
};

function renderAdminCatalog() {
  vi.spyOn(api, "getAdminCategories").mockResolvedValue([category]);
  vi.spyOn(api, "getAdminProducts").mockResolvedValue({
    metrics: {
      total_products: 0, active_products: 0, inactive_products: 0, suspended_products: 0,
      low_stock_products: 0, out_of_stock_products: 0, total_categories: 1,
    },
    products: { items: [], total: 0, page: 1, total_pages: 1, page_size: 20 },
  });
  render(<MemoryRouter><AuthProvider><AdminCatalogPage /></AuthProvider></MemoryRouter>);
}

afterEach(() => vi.restoreAllMocks());

it("blocks duplicate category submissions and preserves the draft on a recoverable error", async () => {
  let rejectWrite!: (error: Error) => void;
  const create = vi.spyOn(api, "createAdminCategory").mockImplementation(
    () => new Promise<Category>((_, reject) => { rejectWrite = reject; }),
  );
  renderAdminCatalog();
  fireEvent.click(await screen.findByRole("tab", { name: /^Categories/ }));
  const input = screen.getByRole("textbox", { name: "New category name" });
  fireEvent.change(input, { target: { value: "Research equipment" } });
  const button = screen.getByRole("button", { name: "Add Category" });
  const form = input.closest("form")!;
  fireEvent.submit(form);
  fireEvent.submit(form);
  expect(create).toHaveBeenCalledTimes(1);
  expect(button).toBeDisabled();

  await act(async () => rejectWrite(new ApiError("Category service unavailable", 503)));
  expect(screen.getByRole("alert")).toHaveTextContent("Category service unavailable");
  expect(input).toHaveValue("Research equipment");
  expect(button).toBeEnabled();
});

it("supports keyboard switching and focus movement in the administrator catalog tabs", async () => {
  renderAdminCatalog();
  const products = await screen.findByRole("tab", { name: /^Products/ });
  products.focus();
  fireEvent.keyDown(products, { key: "ArrowRight" });
  const categories = screen.getByRole("tab", { name: /^Categories/ });
  expect(categories).toHaveFocus();
  expect(categories).toHaveAttribute("aria-selected", "true");
  expect(screen.getByRole("tabpanel")).toHaveAccessibleName(/^Categories/);
});

it("requires confirmation before deleting a product image", async () => {
  const confirm = vi.spyOn(window, "confirm").mockReturnValueOnce(false).mockReturnValueOnce(true);
  const remove = vi.spyOn(api, "deleteProductImage").mockResolvedValue(undefined);
  vi.spyOn(api, "getCategories").mockResolvedValue([category]);
  vi.spyOn(api, "getSupplierProduct").mockResolvedValue({
    id: "product", category_id: category.id, name: "Research Equipment", description: "Fixture",
    base_price_pkr: "10.00", min_order_quantity: 1, is_active: true, pricing_tiers: [],
    inventory: { available_quantity: 1, low_stock_threshold: 0 },
    images: [{ id: "image", original_filename: "fixture.png", is_primary: true }],
  } as ProductDetail);
  render(
    <MemoryRouter initialEntries={["/supplier/products/product/edit"]}>
      <AuthProvider><Routes><Route path="/supplier/products/:productId/edit" element={<SupplierProductFormPage />} /></Routes></AuthProvider>
    </MemoryRouter>,
  );
  fireEvent.click(await screen.findByRole("button", { name: /Delete/ }));
  expect(confirm).toHaveBeenCalledTimes(1);
  expect(remove).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole("button", { name: /Delete/ }));
  expect(remove).toHaveBeenCalledWith("product", "image");
});

it("describes monthly trends as including placed orders before delivery", () => {
  render(<MonthlyOrderTrendsCard trends={[]} />);
  expect(screen.getByText(/monthly totals appear once orders are placed/i)).toBeVisible();
});
