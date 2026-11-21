import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api, setStoredToken } from "../lib/api";
import { BuyerRfqsPage } from "../pages/BuyerRfqsPage";
import { ProductDetailPage } from "../pages/ProductDetailPage";
import { SupplierRfqsPage } from "../pages/SupplierRfqsPage";
import type { PaginatedRFQResponse, RFQDetail } from "../types/rfq";

const createdAt = "2026-11-22T00:00:00Z";
const productId = "fixture-product";

function rfq(number: number, status: RFQDetail["status"] = "OPEN"): RFQDetail {
  return {
    id: `request-${number}`,
    rfq_number: `RFQ-review-${number}`,
    buyer_id: "buyer",
    buyer_company_name: "Synthetic Retail",
    buyer_city: null,
    supplier_id: "supplier",
    supplier_company_name: "Synthetic Supply",
    supplier_city: null,
    product_id: productId,
    product_name_snapshot: "Audit Laptop",
    product_sku_snapshot: null,
    unit_of_measure_snapshot: "unit",
    requested_quantity: 10,
    target_unit_price_pkr: null,
    currency: "PKR",
    requirements: "Synthetic procurement requirements",
    delivery_city: null,
    delivery_address: null,
    required_delivery_date: null,
    status,
    status_reason: null,
    closed_at: null,
    created_at: createdAt,
    updated_at: createdAt,
  };
}

function result(
  items: RFQDetail[],
  page = 1,
  total = items.length
): PaginatedRFQResponse {
  return { items, page, page_size: 50, total, total_pages: Math.ceil(total / 50) };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((finish) => { resolve = finish; });
  return { promise, resolve };
}

function renderAs(role: "BUYER" | "SUPPLIER", ui: React.ReactElement, path = "/") {
  setStoredToken("synthetic-test-token");
  vi.spyOn(api, "getMe").mockResolvedValue({
    id: role.toLowerCase(),
    email: "rfq-review@example.com",
    full_name: "RFQ Reviewer",
    role,
    is_active: true,
    last_login_at: null,
    created_at: createdAt,
  });
  render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>{ui}</AuthProvider>
    </MemoryRouter>
  );
}

afterEach(() => vi.restoreAllMocks());

describe.each([
  ["BUYER", BuyerRfqsPage, "getBuyerRfqs"],
  ["SUPPLIER", SupplierRfqsPage, "getSupplierRfqs"],
] as const)("%s RFQ list", (role, Page, method) => {
  it("can reach RFQs beyond the first page", async () => {
    const firstPage = Array.from({ length: 50 }, (_, i) => rfq(i + 1));
    const loader = vi.spyOn(api, method).mockImplementation(async (options) =>
      options?.page === 2 ? result([rfq(51)], 2, 51) : result(firstPage, 1, 51)
    );
    renderAs(role, <Page />);
    expect(await screen.findByText("RFQ-review-50", { exact: true })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: /next/i }));

    expect(await screen.findByText("RFQ-review-51", { exact: true })).toBeInTheDocument();
    expect(loader).toHaveBeenCalledWith(expect.objectContaining({ page: 2 }));
  });

  it("keeps the newest status results when an older request finishes later", async () => {
    const older = deferred<PaginatedRFQResponse>();
    const loader = vi.spyOn(api, method).mockImplementation((options) =>
      options?.status === "CANCELLED"
        ? Promise.resolve(result([rfq(2, "CANCELLED")]))
        : older.promise
    );
    renderAs(role, <Page />);
    await waitFor(() => expect(loader).toHaveBeenCalledTimes(1));

    await userEvent.click(screen.getByRole("button", { name: "Cancelled" }));
    expect(await screen.findByText("RFQ-review-2", { exact: true })).toBeInTheDocument();
    await act(async () => older.resolve(result([rfq(1)])));

    expect(screen.getByText("RFQ-review-2", { exact: true })).toBeInTheDocument();
    expect(screen.queryByText("RFQ-review-1", { exact: true })).not.toBeInTheDocument();
  });
});

it("submits the numeric value of an RFQ quantity accepted by the number input", async () => {
  const product: Awaited<ReturnType<typeof api.getMarketplaceProduct>> = {
    id: productId,
    supplier_id: "supplier",
    supplier: {
      id: "supplier",
      company_name: "Synthetic Supply",
      business_type: null,
      city: null,
      country: null,
      verification_status: "PENDING",
    },
    name: "Audit Laptop",
    description: "Synthetic product for testing",
    category_id: "category",
    category_name: "Electronics",
    subcategory_id: null,
    subcategory_name: null,
    sku: null,
    unit_of_measure: "unit",
    currency: "PKR",
    base_price_pkr: "100.00",
    lowest_unit_price_pkr: "100.00",
    min_order_quantity: 1,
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
    created_at: createdAt,
    updated_at: createdAt,
  };
  vi.spyOn(api, "getMarketplaceProduct").mockResolvedValue(product);
  vi.spyOn(api, "calculateBulkPrice").mockRejectedValue(new Error("Quote is outside this test"));
  const create = vi.spyOn(api, "createBuyerRfq").mockResolvedValue(rfq(1));
  renderAs(
    "BUYER",
    <Routes>
      <Route path="/marketplace/products/:productId" element={<ProductDetailPage />} />
    </Routes>,
    `/marketplace/products/${productId}`
  );

  const quantity = await screen.findByLabelText<HTMLInputElement>(/RFQ Quantity/i);
  fireEvent.change(quantity, { target: { value: "1e2" } });
  expect(quantity.checkValidity()).toBe(true);
  expect(quantity.valueAsNumber).toBe(100);
  fireEvent.change(screen.getByLabelText(/Specifications & Delivery Requirements/i), {
    target: { value: "Synthetic procurement requirements" },
  });
  await userEvent.click(screen.getByRole("button", { name: "Submit RFQ" }));

  expect(create).toHaveBeenCalledWith(expect.objectContaining({ requested_quantity: 100 }));
});
