import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";
import { api, ApiError, setStoredToken } from "../lib/api";
import type { PaginatedQuotationResponse, QuotationDetail } from "../types/quotation";
import type { RFQDetail } from "../types/rfq";

const createdAt = "2026-11-22T00:00:00Z";

function rfq(number = 1): RFQDetail {
  return {
    id: `fix1-rfq-${number}`,
    rfq_number: `RFQ-FIX1-${number}`,
    buyer_id: "buyer",
    buyer_company_name: "Synthetic Buyer",
    buyer_city: null,
    supplier_id: "primary-supplier",
    supplier_company_name: "Synthetic Primary Supplier",
    supplier_city: null,
    product_id: `synthetic-product-${number}`,
    product_name_snapshot: `Synthetic comparison item ${number}`,
    product_sku_snapshot: null,
    unit_of_measure_snapshot: "unit",
    requested_quantity: 25,
    target_unit_price_pkr: "100.00",
    currency: "PKR",
    requirements: "Synthetic specifications for quotation review.",
    delivery_city: null,
    delivery_address: null,
    required_delivery_date: null,
    status: "OPEN",
    status_reason: null,
    closed_at: null,
    created_at: createdAt,
    updated_at: createdAt,
  };
}

function offer(request = rfq(), number = 1): QuotationDetail {
  return {
    ...request,
    id: `fix1-offer-${number}`,
    quotation_number: `QUO-FIX1-${number}`,
    rfq_id: request.id,
    quoted_quantity: 25,
    unit_price_pkr: "100.00",
    total_price_pkr: "2500.00",
    delivery_lead_time_days: 5,
    valid_until: null,
    supplier_notes: null,
    status: "PENDING",
    is_expired: false,
    decision_reason: null,
    accepted_at: null,
    rejected_at: null,
  };
}

function page<T>(items: T[]) {
  return { items, total: items.length, page: 1, page_size: 50, total_pages: 1 };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((finish) => { resolve = finish; });
  return { promise, resolve };
}

function renderAs(role: "BUYER" | "SUPPLIER", path: string) {
  setStoredToken("synthetic-fix1-review");
  vi.spyOn(api, "getMe").mockResolvedValue({
    id: "synthetic-user",
    email: "quotation-review@example.com",
    full_name: "Quotation Reviewer",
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

it("provides a buyer action to invite suppliers to an open RFQ", async () => {
  const request = rfq();
  vi.spyOn(api, "getBuyerRfqs").mockResolvedValue(page([request]));
  renderAs("BUYER", "/buyer/rfqs");

  const card = within(await screen.findByTestId(`buyer-rfq-card-${request.rfq_number}`));
  expect(card.getByRole("button", { name: /invite supplier/i })).toBeEnabled();
});

it("does not rank offers for unrelated RFQs against each other", async () => {
  const first = offer(rfq(1), 1);
  const second = {
    ...offer(rfq(2), 2), unit_price_pkr: "80.00", total_price_pkr: "2000.00",
    delivery_lead_time_days: 8,
  };
  vi.spyOn(api, "getBuyerQuotations").mockResolvedValue(page([first, second]));
  renderAs("BUYER", "/buyer/quotations");

  const table = within(await screen.findByRole("table"));
  expect(table.getByText(first.quotation_number)).toBeInTheDocument();
  expect(table.getByText(second.quotation_number)).toBeInTheDocument();
  expect(table.queryByText("Lowest", { exact: true })).not.toBeInTheDocument();
  expect(table.queryByText("Fastest", { exact: true })).not.toBeInTheDocument();
});

it("resets RFQ comparison scope when navigating to Quotations without an RFQ in the URL", async () => {
  const first = offer(rfq(1), 1);
  const second = offer(rfq(2), 2);
  const load = vi.spyOn(api, "getBuyerQuotations").mockImplementation(async (params) =>
    page(params?.rfq_id === first.rfq_id ? [first] : [first, second])
  );
  renderAs("BUYER", `/buyer/quotations?rfq_id=${first.rfq_id}`);
  expect(await screen.findByTestId(`buyer-quotation-card-${first.quotation_number}`)).toBeInTheDocument();

  await userEvent.click(screen.getByRole("link", { name: "Quotations", exact: true }));

  const filter = screen.getByRole("combobox", { name: "Compare by RFQ" });
  await waitFor(() => expect(filter).toHaveValue(""));
  expect(load).toHaveBeenLastCalledWith(expect.objectContaining({ rfq_id: undefined }));
  expect(await screen.findByTestId(`buyer-quotation-card-${second.quotation_number}`)).toBeInTheDocument();
});

it("blocks stale decision controls immediately after a conflict while refresh is pending", async () => {
  const pending = offer();
  const refresh = deferred<PaginatedQuotationResponse>();
  const load = vi.spyOn(api, "getBuyerQuotations").mockResolvedValue(page([pending]));
  vi.spyOn(api, "acceptBuyerQuotation").mockImplementation(async () => {
    load.mockReturnValue(refresh.promise);
    throw new ApiError("This quotation was withdrawn.", 409);
  });
  renderAs("BUYER", "/buyer/quotations");
  const card = within(await screen.findByTestId(`buyer-quotation-card-${pending.quotation_number}`));

  await userEvent.click(card.getByRole("button", { name: "Accept Quotation" }));
  await userEvent.click(card.getByRole("button", { name: "Confirm Acceptance" }));

  try {
    expect(await screen.findByRole("alert")).toHaveTextContent("This quotation was withdrawn.");
    for (const name of ["Accept Quotation", "Reject Quotation"]) {
      const button = screen.queryByRole("button", { name });
      if (button) expect(button).toBeDisabled();
    }
  } finally {
    await act(async () => refresh.resolve(page([{ ...pending, status: "WITHDRAWN" }])));
  }
});

it("does not display the primary-only Decline RFQ action to an invited supplier", async () => {
  const request = { ...rfq(), eligible_supplier_ids: ["invited-supplier"] };
  vi.spyOn(api, "getSupplierRfqs").mockResolvedValue(page([request]));
  renderAs("SUPPLIER", "/supplier/rfqs");

  const card = within(await screen.findByTestId(`supplier-rfq-card-${request.rfq_number}`));
  expect(card.getByRole("button", { name: "Submit Quotation" })).toBeEnabled();
  expect(card.queryByRole("button", { name: "Decline RFQ" })).not.toBeInTheDocument();
});

it("does not offer a duplicate submission after the supplier's quote is created", async () => {
  const request = rfq();
  const submitted = offer(request);
  const loadRfqs = vi.spyOn(api, "getSupplierRfqs").mockResolvedValue(page([request]));
  const loadOffers = vi.spyOn(api, "getSupplierQuotations").mockResolvedValue(page([]));
  vi.spyOn(api, "submitSupplierQuotation").mockImplementation(async () => {
    loadRfqs.mockResolvedValue(page([{ ...request, status: "QUOTED" }]));
    loadOffers.mockResolvedValue(page([submitted]));
    return submitted;
  });
  renderAs("SUPPLIER", "/supplier/rfqs");

  const card = within(await screen.findByTestId(`supplier-rfq-card-${request.rfq_number}`));
  await userEvent.click(card.getByRole("button", { name: "Submit Quotation" }));
  await userEvent.click(card.getByRole("button", { name: "Confirm Quotation" }));

  expect(await card.findByText("QUOTED", { exact: true })).toBeInTheDocument();
  const duplicate = card.queryByRole("button", { name: "Submit Quotation" });
  if (duplicate) expect(duplicate).toBeDisabled();
});

it("accepts a valid sub-rupee price written without a leading zero", async () => {
  const request = rfq();
  vi.spyOn(api, "getSupplierRfqs").mockResolvedValue(page([request]));
  const submit = vi.spyOn(api, "submitSupplierQuotation").mockResolvedValue(offer(request));
  renderAs("SUPPLIER", "/supplier/rfqs");

  await userEvent.click(await screen.findByRole("button", { name: "Submit Quotation" }));
  fireEvent.change(screen.getByLabelText("Unit Price (PKR)"), { target: { value: ".50" } });
  await userEvent.click(screen.getByRole("button", { name: "Confirm Quotation" }));

  expect(submit).toHaveBeenCalledWith(
    request.id, expect.objectContaining({ unit_price_pkr: expect.stringMatching(/^0?\.50$/) })
  );
});
