import { StrictMode } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api, ApiError } from "../lib/api";
import { AdminDashboardPage } from "../pages/AdminDashboardPage";
import { BuyerDashboardPage } from "../pages/BuyerDashboardPage";
import { ProductDetailPage } from "../pages/ProductDetailPage";
import { SupplierStorefrontPage } from "../pages/SupplierStorefrontPage";
import type { AdminDashboardResponse, BuyerDashboardResponse } from "../types/auth";
import type { PriceCalculationResponse, ProductDetail, PublicSupplierStorefront } from "../types/marketplace";

const buyerDashboard = {
  full_name: "Buyer Fixture",
  profile: { company_name: "Buyer Company", full_name: "Buyer Fixture" },
  metrics: { profile_completion_percent: 50, total_placed_orders: 7 },
} as BuyerDashboardResponse;

const adminDashboard = {
  metrics: {
    total_users: 2, total_buyers: 1, total_suppliers: 0, total_admins: 1,
    active_users: 2, pending_supplier_verifications: 0,
  },
  buyers: [{ user_id: "buyer-id", company_name: "Previous Directory Result", is_active: true }],
  suppliers: [],
} as AdminDashboardResponse;

const storefront: PublicSupplierStorefront = {
  id: "supplier-id", company_name: "Original Storefront", business_type: null,
  description: null, city: null, country: null, website: null,
  verification_status: "VERIFIED", active_products_count: 0, products: [],
};

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("removes unverified dashboard metrics after a failed refresh and recovers on Retry", async () => {
  vi.spyOn(api, "getBuyerDashboard")
    .mockResolvedValueOnce(buyerDashboard)
    .mockRejectedValueOnce(new ApiError("Dashboard unavailable", 503))
    .mockResolvedValue({ ...buyerDashboard, metrics: { ...buyerDashboard.metrics, total_placed_orders: 8 } });
  render(<MemoryRouter><AuthProvider><BuyerDashboardPage /></AuthProvider></MemoryRouter>);
  expect(await screen.findByTestId("buyer-kpi-orders")).toHaveTextContent("7");
  fireEvent.click(screen.getByRole("button", { name: "Refresh buyer dashboard" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Dashboard unavailable");
  expect(screen.queryByTestId("buyer-kpi-orders")).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByTestId("buyer-kpi-orders")).toHaveTextContent("8");
});

it("starts one dashboard read during StrictMode replay and aborts it on unmount", async () => {
  const fetchRead = vi.fn((_url: string, _options: RequestInit) => new Promise<Response>(() => {}));
  vi.stubGlobal("fetch", fetchRead);
  const view = render(
    <StrictMode><MemoryRouter><AuthProvider><BuyerDashboardPage /></AuthProvider></MemoryRouter></StrictMode>,
  );
  await act(async () => {});
  expect(fetchRead).toHaveBeenCalledTimes(1);
  const options = fetchRead.mock.calls[0][1] as RequestInit;
  expect(options.signal?.aborted).toBe(false);
  view.unmount();
  expect(options.signal?.aborted).toBe(true);
});

it("exits dashboard loading when a response never settles", async () => {
  vi.useFakeTimers();
  vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));
  render(<MemoryRouter><AuthProvider><BuyerDashboardPage /></AuthProvider></MemoryRouter>);
  await act(async () => {});
  await act(async () => { await vi.advanceTimersByTimeAsync(15_000); });
  expect(screen.getByRole("alert")).toHaveTextContent(/timed out/i);
  expect(screen.getByRole("button", { name: "Retry" })).toBeEnabled();
});

it("offers Retry when the administrator dashboard cannot bootstrap", async () => {
  vi.spyOn(api, "getAdminDashboard")
    .mockRejectedValueOnce(new ApiError("Admin dashboard unavailable", 503))
    .mockResolvedValue(adminDashboard);
  render(<MemoryRouter><AuthProvider><AdminDashboardPage /></AuthProvider></MemoryRouter>);
  expect(await screen.findByRole("alert")).toHaveTextContent("Admin dashboard unavailable");
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByText("Previous Directory Result")).toBeVisible();
});

it("hides old administrator directory results after a failed search and retries the same query", async () => {
  vi.spyOn(api, "getAdminDashboard").mockResolvedValue(adminDashboard);
  const search = vi.spyOn(api, "getAdminBuyersPage")
    .mockRejectedValueOnce(new ApiError("Directory unavailable", 503))
    .mockResolvedValue({ items: [], total: 0 });
  render(<MemoryRouter><AuthProvider><AdminDashboardPage /></AuthProvider></MemoryRouter>);
  expect(await screen.findByText("Previous Directory Result")).toBeVisible();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "missing company" } });
  expect(await screen.findByText("Directory unavailable")).toBeVisible();
  expect(screen.queryByText("Previous Directory Result")).not.toBeInTheDocument();
  expect(screen.queryByText(/No registered buyers match/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(search).toHaveBeenLastCalledWith({ search: "missing company", limit: 20, offset: 0 });
  expect(await screen.findByText(/No registered buyers match/)).toBeVisible();
});

it("never presents a previous supplier storefront under a new supplier URL", async () => {
  vi.spyOn(api, "getSupplierStorefront")
    .mockResolvedValueOnce(storefront)
    .mockRejectedValueOnce(new ApiError("Supplier unavailable", 503))
    .mockResolvedValue({ ...storefront, id: "next", company_name: "Next Storefront" });
  render(
    <MemoryRouter initialEntries={["/marketplace/suppliers/supplier-id"]}>
      <AuthProvider>
        <Link to="/marketplace/suppliers/next">Next supplier</Link>
        <Routes><Route path="/marketplace/suppliers/:supplierId" element={<SupplierStorefrontPage />} /></Routes>
      </AuthProvider>
    </MemoryRouter>,
  );
  expect(await screen.findByRole("heading", { level: 1, name: "Original Storefront" })).toBeVisible();
  fireEvent.click(screen.getByRole("link", { name: "Next supplier" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("Supplier unavailable");
  expect(screen.queryByRole("heading", { level: 1, name: "Original Storefront" })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(await screen.findByRole("heading", { level: 1, name: "Next Storefront" })).toBeVisible();
});

it("rejects a fractional bulk quantity instead of requesting a price for its truncated value", async () => {
  vi.spyOn(api, "getMarketplaceProduct").mockResolvedValue({
    id: "product-id", name: "Warehouse Fixture", images: [], pricing_tiers: [],
    min_order_quantity: 1, inventory: { available_quantity: 50 },
    supplier: { id: "supplier-id", company_name: "Fixture Company" },
  } as ProductDetail);
  const calculate = vi.spyOn(api, "calculateBulkPrice").mockResolvedValue({
    quantity: 1, unit_price_pkr: "100.00", total_price_pkr: "100.00",
  } as PriceCalculationResponse);
  render(
    <MemoryRouter initialEntries={["/marketplace/products/product-id"]}>
      <AuthProvider><Routes><Route path="/marketplace/products/:productId" element={<ProductDetailPage />} /></Routes></AuthProvider>
    </MemoryRouter>,
  );
  const quantity = await screen.findByLabelText(/Select Quantity/);
  expect(calculate).toHaveBeenCalledWith("product-id", 1);
  calculate.mockClear();
  fireEvent.change(quantity, { target: { value: "1.5" } });
  expect(await screen.findByRole("alert")).toHaveTextContent(/whole number/i);
  expect(calculate).not.toHaveBeenCalled();
});
