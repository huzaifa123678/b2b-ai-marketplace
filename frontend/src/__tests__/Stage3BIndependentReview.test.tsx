import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";
import { api, ApiError, setStoredToken } from "../lib/api";
import type { QuotationDetail } from "../types/quotation";
import type { RFQDetail } from "../types/rfq";

const createdAt = "2026-11-22T00:00:00Z";

function rfq(number: number, status: RFQDetail["status"] = "OPEN"): RFQDetail {
  return {
    id: `audit-rfq-${number}`,
    rfq_number: `RFQ-AUDIT-${number}`,
    buyer_id: "buyer",
    buyer_company_name: "Synthetic Buyer",
    buyer_city: null,
    supplier_id: "supplier",
    supplier_company_name: "Synthetic Supplier",
    supplier_city: null,
    product_id: "test-product",
    product_name_snapshot: "Procurement Test Product",
    product_sku_snapshot: null,
    unit_of_measure_snapshot: "unit",
    requested_quantity: 25,
    target_unit_price_pkr: "250.00",
    currency: "PKR",
    requirements: "Synthetic quotation requirements for independent review.",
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

function quotation(number: number, status: QuotationDetail["status"] = "PENDING"): QuotationDetail {
  const request = rfq(number);
  return {
    ...request,
    id: `audit-quotation-${number}`,
    quotation_number: `QUO-AUDIT-${number}`,
    rfq_id: request.id,
    quoted_quantity: 25,
    unit_price_pkr: "250.00",
    total_price_pkr: "6250.00",
    delivery_lead_time_days: 7,
    valid_until: null,
    supplier_notes: null,
    status,
    is_expired: false,
    decision_reason: null,
    accepted_at: null,
    rejected_at: null,
  };
}

function page<T>(items: T[]) {
  return { items, total: items.length, total_pages: 1, page: 1, page_size: 50 };
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((finish) => { resolve = finish; });
  return { promise, resolve };
}

function renderAs(role: "BUYER" | "SUPPLIER", path: string) {
  setStoredToken("synthetic-quotation-review-token");
  vi.spyOn(api, "getMe").mockResolvedValue({
    id: role.toLowerCase(),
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

it("lets a buyer cancel a quoted RFQ from the RFQ page", async () => {
  const quoted = rfq(1, "QUOTED");
  const cancelled: RFQDetail = { ...quoted, status: "CANCELLED", closed_at: createdAt };
  const load = vi.spyOn(api, "getBuyerRfqs").mockResolvedValue(page([quoted]));
  const cancel = vi.spyOn(api, "cancelBuyerRfq").mockImplementation(async () => {
    load.mockResolvedValue(page([cancelled]));
    return cancelled;
  });
  renderAs("BUYER", "/buyer/rfqs");

  const card = within(await screen.findByTestId(`buyer-rfq-card-${quoted.rfq_number}`));
  await userEvent.click(card.getByRole("button", { name: "Cancel RFQ" }));
  await userEvent.click(card.getByRole("button", { name: "Confirm Cancellation" }));

  expect(cancel).toHaveBeenCalledWith(quoted.id, { reason: null });
  expect(await card.findByText("CANCELLED", { exact: true })).toBeInTheDocument();
});

it.each([
  ["BUYER", "/buyer/quotations", "getBuyerQuotations", "buyer"],
  ["SUPPLIER", "/supplier/quotations", "getSupplierQuotations", "supplier"],
] as const)("hides results from a previous status if the %s filter request fails", async (
  role, path, loader, cardPrefix,
) => {
  const pending = quotation(1);
  vi.spyOn(api, loader).mockImplementation(async (params) => {
    if (params?.status === "ACCEPTED") {
      throw new ApiError("Unable to load accepted quotations.", 503);
    }
    return page([pending]);
  });
  renderAs(role, path);
  const cardId = `${cardPrefix}-quotation-card-${pending.quotation_number}`;
  expect(await screen.findByTestId(cardId)).toBeInTheDocument();

  await userEvent.click(screen.getByRole("button", { name: "Accepted" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Unable to load accepted quotations.");
  expect(screen.queryByTestId(cardId)).not.toBeInTheDocument();
});

it("refreshes a stale buyer decision after the server reports a conflict", async () => {
  const pending = quotation(1);
  const withdrawn = quotation(1, "WITHDRAWN");
  const load = vi.spyOn(api, "getBuyerQuotations").mockResolvedValue(page([pending]));
  vi.spyOn(api, "acceptBuyerQuotation").mockImplementation(async () => {
    load.mockResolvedValue(page([withdrawn]));
    throw new ApiError("Cannot accept quotation because its current status is WITHDRAWN.", 409);
  });
  renderAs("BUYER", "/buyer/quotations");

  const card = within(await screen.findByTestId(`buyer-quotation-card-${pending.quotation_number}`));
  await userEvent.click(card.getByRole("button", { name: "Accept Quotation" }));
  await userEvent.click(card.getByRole("button", { name: "Confirm Acceptance" }));

  expect(await card.findByText("WITHDRAWN", { exact: true })).toBeInTheDocument();
  expect(card.queryByRole("button", { name: "Confirm Acceptance" })).not.toBeInTheDocument();
});

it("preserves a second buyer decision draft when the first decision finishes", async () => {
  const first = quotation(1);
  const second = quotation(2);
  const load = vi.spyOn(api, "getBuyerQuotations").mockResolvedValue(page([first, second]));
  const pending = deferred<QuotationDetail>();
  vi.spyOn(api, "acceptBuyerQuotation").mockReturnValue(pending.promise);
  renderAs("BUYER", "/buyer/quotations");

  const firstCard = within(await screen.findByTestId(`buyer-quotation-card-${first.quotation_number}`));
  const secondCard = within(screen.getByTestId(`buyer-quotation-card-${second.quotation_number}`));
  await userEvent.click(firstCard.getByRole("button", { name: "Accept Quotation" }));
  await userEvent.click(firstCard.getByRole("button", { name: "Confirm Acceptance" }));
  const startDraft = secondCard.getByRole("button", { name: "Reject Quotation" });
  const canStartDraft = !(startDraft as HTMLButtonElement).disabled;
  if (canStartDraft) {
    await userEvent.click(startDraft);
    await userEvent.type(secondCard.getByLabelText("Rejection Reason (Optional)"), "Synthetic draft");
  }

  const accepted: QuotationDetail = { ...first, status: "ACCEPTED" };
  load.mockResolvedValue(page([accepted, second]));
  await act(async () => pending.resolve(accepted));

  const refreshed = within(await screen.findByTestId(`buyer-quotation-card-${second.quotation_number}`));
  if (canStartDraft) {
    expect(refreshed.getByLabelText("Rejection Reason (Optional)")).toHaveValue("Synthetic draft");
  } else {
    expect(refreshed.getByRole("button", { name: "Reject Quotation" })).toBeEnabled();
  }
});

it("preserves a second supplier quotation draft when the first submission finishes", async () => {
  const first = rfq(1);
  const second = rfq(2);
  const load = vi.spyOn(api, "getSupplierRfqs").mockResolvedValue(page([first, second]));
  const pending = deferred<QuotationDetail>();
  vi.spyOn(api, "submitSupplierQuotation").mockReturnValue(pending.promise);
  renderAs("SUPPLIER", "/supplier/rfqs");

  const firstCard = within(await screen.findByTestId(`supplier-rfq-card-${first.rfq_number}`));
  const secondCard = within(screen.getByTestId(`supplier-rfq-card-${second.rfq_number}`));
  await userEvent.click(firstCard.getByRole("button", { name: "Submit Quotation" }));
  await userEvent.click(firstCard.getByRole("button", { name: "Confirm Quotation" }));
  const startDraft = secondCard.getByRole("button", { name: "Submit Quotation" });
  const canStartDraft = !(startDraft as HTMLButtonElement).disabled;
  if (canStartDraft) {
    await userEvent.click(startDraft);
    await userEvent.type(secondCard.getByLabelText("Quotation Terms & Notes (Optional)"), "Synthetic terms");
  }

  load.mockResolvedValue(page([{ ...first, status: "QUOTED" }, second]));
  await act(async () => pending.resolve(quotation(1)));

  const refreshed = within(await screen.findByTestId(`supplier-rfq-card-${second.rfq_number}`));
  if (canStartDraft) {
    expect(refreshed.getByLabelText("Quotation Terms & Notes (Optional)")).toHaveValue("Synthetic terms");
  } else {
    expect(refreshed.getByRole("button", { name: "Submit Quotation" })).toBeEnabled();
  }
});

it.each([
  ["unit price above the limit", "Unit Price (PKR)", "1000000000.00"],
  ["total price above the limit", "Quoted Quantity", "10000000"],
  ["past validity date", "Valid Until (Optional)", "2000-01-01"],
])("validates a supplier quotation with %s before making a request", async (_, field, value) => {
  const request = rfq(1);
  request.target_unit_price_pkr = "999999999.99";
  vi.spyOn(api, "getSupplierRfqs").mockResolvedValue(page([request]));
  const submit = vi.spyOn(api, "submitSupplierQuotation").mockResolvedValue(quotation(1));
  renderAs("SUPPLIER", "/supplier/rfqs");

  await userEvent.click(await screen.findByRole("button", { name: "Submit Quotation" }));
  fireEvent.change(screen.getByLabelText(field), { target: { value } });
  await userEvent.click(screen.getByRole("button", { name: "Confirm Quotation" }));

  expect(submit).not.toHaveBeenCalled();
  expect(screen.getByRole("alert")).toBeInTheDocument();
});
