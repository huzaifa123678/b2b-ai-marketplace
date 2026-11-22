import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";
import { api, ApiError, setStoredToken } from "../lib/api";
import type { PublicSupplierSummary } from "../types/marketplace";
import type { PaginatedQuotationResponse, QuotationDetail } from "../types/quotation";
import type { RFQDetail } from "../types/rfq";

const createdAt = "2026-11-22T00:00:00Z";
const rfq: RFQDetail = {
  id: "fix2-synthetic-rfq",
  rfq_number: "RFQ-FIX2",
  buyer_id: "buyer",
  buyer_company_name: "Synthetic Buyer",
  buyer_city: null,
  supplier_id: "primary-supplier",
  supplier_company_name: "Synthetic Primary Supplier",
  supplier_city: null,
  product_id: "synthetic-product",
  product_name_snapshot: "Synthetic Procurement Item",
  product_sku_snapshot: null,
  unit_of_measure_snapshot: "unit",
  requested_quantity: 25,
  target_unit_price_pkr: "100.00",
  currency: "PKR",
  requirements: "Synthetic requirements for Round 2.",
  delivery_city: null,
  delivery_address: null,
  required_delivery_date: null,
  status: "OPEN",
  status_reason: null,
  closed_at: null,
  created_at: createdAt,
  updated_at: createdAt,
};

function page<T>(items: T[]) {
  return { items, total: items.length, page: 1, page_size: 50, total_pages: 1 };
}

function renderAs(role: "BUYER" | "SUPPLIER", path: string) {
  setStoredToken("synthetic-round2-user");
  vi.spyOn(api, "getMe").mockResolvedValue({
    id: "synthetic-user",
    email: "round2-review@example.com",
    full_name: "Round 2 Reviewer",
    role,
    is_active: true,
    last_login_at: null,
    created_at: createdAt,
  });
  render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider><AppRoutes /></AuthProvider>
    </MemoryRouter>
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  setStoredToken(null);
});

it("uses fresh RFQ permissions when an older pending-offer list arrives later", async () => {
  const stale: QuotationDetail = {
    ...rfq,
    id: "fix2-obsolete-quote",
    quotation_number: "QUO-FIX2",
    rfq_id: rfq.id,
    quoted_quantity: 25,
    unit_price_pkr: "100.00",
    total_price_pkr: "2500.00",
    delivery_lead_time_days: 3,
    valid_until: null,
    supplier_notes: null,
    status: "PENDING",
    is_expired: false,
    decision_reason: null,
    accepted_at: null,
    rejected_at: null,
  };
  let release!: (result: PaginatedQuotationResponse) => void;
  const obsoleteResponse = new Promise<PaginatedQuotationResponse>((resolve) => {
    release = resolve;
  });
  vi.spyOn(api, "getSupplierQuotations").mockReturnValue(obsoleteResponse);
  vi.spyOn(api, "getSupplierRfqs").mockResolvedValue(page([
    { ...rfq, status: "QUOTED", has_active_quotation: false, can_decline: false },
  ]));
  renderAs("SUPPLIER", "/supplier/rfqs");

  const submit = { name: "Submit Quotation" };
  expect(await screen.findByRole("button", submit)).toBeEnabled();
  await act(async () => release(page([stale])));
  expect(screen.getByRole("button", submit)).toBeEnabled();
});

it("prevents the buyer RFQ invitation form from sending more than 20 suppliers", async () => {
  const directory: PublicSupplierSummary[] = Array.from({ length: 21 }, (_, index) => ({
    id: `synthetic-supplier-${index}`,
    company_name: `Synthetic Supplier ${index + 1}`,
    business_type: "Manufacturer",
    city: "Lahore",
    country: "Pakistan",
    verification_status: "VERIFIED",
    active_products_count: 1,
  }));
  vi.spyOn(api, "getBuyerRfqs").mockResolvedValue(page([rfq]));
  vi.spyOn(api, "getMarketplaceSuppliers").mockResolvedValue(directory);
  const invite = vi.spyOn(api, "inviteSuppliersToRfq").mockRejectedValue(
    new ApiError("At most 20 suppliers are allowed.", 422)
  );
  renderAs("BUYER", "/buyer/rfqs");

  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Invite Suppliers" }));
  for (const checkbox of await screen.findAllByRole("checkbox")) {
    await user.click(checkbox);
  }
  await user.click(screen.getByRole("button", { name: "Send Invitations" }));

  expect(invite.mock.calls.every(([, supplierIds]) => supplierIds.length <= 20)).toBe(true);
});
