import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";
import { api, setStoredToken } from "../lib/api";
import type { QuotationDetail } from "../types/quotation";

const date = "2026-11-22T10:00:00Z";
const quote: QuotationDetail = {
  id: "review-quote",
  rfq_id: "review-rfq",
  rfq_number: "RFQ-REVIEW",
  quotation_number: "QUO-REVIEW",
  buyer_id: "review-buyer",
  buyer_company_name: "Synthetic Buyer",
  buyer_city: null,
  supplier_id: "review-supplier",
  supplier_company_name: "Synthetic Supplier",
  supplier_city: null,
  product_id: "review-product",
  product_name_snapshot: "Synthetic Product",
  product_sku_snapshot: null,
  unit_of_measure_snapshot: "unit",
  quoted_quantity: 25,
  unit_price_pkr: "10.00",
  total_price_pkr: "250.00",
  currency: "PKR",
  delivery_lead_time_days: 3,
  valid_until: null,
  supplier_notes: null,
  status: "ACCEPTED",
  is_expired: false,
  decision_reason: null,
  accepted_at: date,
  rejected_at: null,
  order_id: null,
  order_number: null,
  created_at: date,
  updated_at: date,
};

function renderQuote(item: QuotationDetail) {
  setStoredToken("synthetic-order-review");
  vi.spyOn(api, "getMe").mockResolvedValue({
    id: "review-user", email: "3c-review@example.com", full_name: "Synthetic Buyer",
    role: "BUYER", is_active: true, created_at: date, last_login_at: null,
  });
  vi.spyOn(api, "getBuyerQuotations").mockResolvedValue({
    items: [item], page: 1, page_size: 50, total: 1, total_pages: 1,
  });
  render(
    <MemoryRouter initialEntries={["/buyer/quotations"]}>
      <AuthProvider><AppRoutes /></AuthProvider>
    </MemoryRouter>
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  setStoredToken(null);
});

it("qualifies the stock reservation before confirming orders that may be externally fulfilled", async () => {
  renderQuote(quote);
  await userEvent.click(await screen.findByRole("button", { name: "Place Bulk Order" }));

  expect(screen.queryByText(/available catalog stock will be atomically reserved/i)).not.toBeInTheDocument();
  expect(screen.getByText(/catalog-backed|external fulfillment|external supplier/i)).toBeInTheDocument();
});

it("links the placed quotation to its specific order", async () => {
  const orderId = "review-older-order";
  renderQuote({ ...quote, order_id: orderId, order_number: "ORD-REVIEW" });

  expect((await screen.findByRole("link", { name: "View Order" })).getAttribute("href")).toContain(orderId);
});
