import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";
import { api, ApiError, setStoredToken } from "../lib/api";
import type { OrderDetail } from "../types/order";
import type { QuotationDetail } from "../types/quotation";

const now = "2026-11-22T00:00:00Z";
const quote: QuotationDetail = {
  id: "review-quote", rfq_id: "review-rfq", rfq_number: "RFQ-REVIEW",
  quotation_number: "QUO-REVIEW", buyer_id: "review-buyer",
  buyer_company_name: "Synthetic Buyer", buyer_city: null, supplier_id: "review-supplier",
  supplier_company_name: "Synthetic Supplier", supplier_city: null,
  product_id: "review-product", product_name_snapshot: "Synthetic Product",
  product_sku_snapshot: null, unit_of_measure_snapshot: "unit", quoted_quantity: 25,
  unit_price_pkr: "10.00", total_price_pkr: "250.00", currency: "PKR",
  delivery_lead_time_days: 3, valid_until: null, supplier_notes: null, status: "ACCEPTED",
  is_expired: false, decision_reason: null, accepted_at: now, rejected_at: null,
  is_catalog_backed: true, order_id: null, order_number: null, created_at: now, updated_at: now,
};

afterEach(() => {
  vi.restoreAllMocks();
  setStoredToken(null);
});

it("reports a cancelled catalog order accurately when an idempotent retry finds it", async () => {
  const cancelled: OrderDetail = {
    ...quote,
    id: "review-cancelled-order", order_number: "ORD-REVIEW-CANCELLED",
    quotation_id: quote.id, inventory_record_id: "review-inventory", ordered_quantity: 25,
    delivery_city: null, delivery_address: null, buyer_notes: null,
    reserved_quantity: 25, reservation_status: "RELEASED",
    reserved_at: now, reservation_released_at: now, status: "CANCELLED", confirmed_at: now,
    cancelled_at: now, cancelled_by_role: "SUPPLIER", cancellation_reason: "Synthetic cancellation",
  };
  setStoredToken("synthetic-stage3c-review");
  vi.spyOn(api, "getMe").mockResolvedValue({
    id: "review-user", email: "review@example.com", full_name: "Synthetic Buyer", role: "BUYER",
    is_active: true, created_at: now, last_login_at: null,
  });
  vi.spyOn(api, "getBuyerQuotations").mockResolvedValue({
    items: [quote], total: 1, page: 1, page_size: 50, total_pages: 1,
  });
  const submit = vi.spyOn(api, "placeBuyerOrder")
    .mockRejectedValueOnce(new ApiError("Response lost", 0))
    .mockResolvedValueOnce(cancelled);
  render(
    <MemoryRouter initialEntries={["/buyer/quotations"]}>
      <AuthProvider><AppRoutes /></AuthProvider>
    </MemoryRouter>
  );

  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Place Bulk Order" }));
  const confirm = screen.getByRole("button", { name: "Confirm & Place Order" });
  await user.click(confirm);
  expect(await screen.findByText("Response lost")).toBeInTheDocument();
  await user.click(confirm);
  const feedback = await screen.findByText(/Order ORD-REVIEW-CANCELLED/i);
  expect(submit.mock.calls[0][2]).toBe(submit.mock.calls[1][2]);
  expect(feedback).toHaveTextContent(/\bis cancelled\b|\bwas cancelled\b/i);
  expect(feedback).not.toHaveTextContent(/external supplier/i);
});
