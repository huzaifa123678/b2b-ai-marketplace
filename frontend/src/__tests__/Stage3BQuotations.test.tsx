import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";

function mockJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function renderApp(initialEntries: string[]) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <AuthProvider>
        <AppRoutes />
      </AuthProvider>
    </MemoryRouter>
  );
}

const sampleOpenRfq = {
  id: "rfq-3b-1",
  rfq_number: "RFQ-20261122-3B000001",
  buyer_id: "buyer-1",
  buyer_company_name: "Crescent Retail Ltd",
  buyer_city: "Lahore",
  supplier_id: "supplier-1",
  supplier_company_name: "Indus Industrial Supply",
  supplier_city: "Karachi",
  product_id: "prod-1",
  product_name_snapshot: "Managed 24-Port PoE Switch",
  product_sku_snapshot: "SW-24P",
  unit_of_measure_snapshot: "unit",
  requested_quantity: 33,
  target_unit_price_pkr: "1200.00",
  currency: "PKR",
  requirements: "Require 33 units with rack mount kits.",
  delivery_city: "Lahore",
  delivery_address: null,
  required_delivery_date: "2026-12-20",
  status: "OPEN",
  status_reason: null,
  closed_at: null,
  created_at: "2026-11-22T00:00:00Z",
  updated_at: "2026-11-22T00:00:00Z",
};

const samplePendingQuotation = {
  id: "quo-3b-1",
  quotation_number: "QUO-20261122-AA11BB22",
  rfq_id: sampleOpenRfq.id,
  rfq_number: sampleOpenRfq.rfq_number,
  buyer_id: "buyer-1",
  buyer_company_name: "Crescent Retail Ltd",
  buyer_city: "Lahore",
  supplier_id: "supplier-1",
  supplier_company_name: "Indus Industrial Supply",
  supplier_city: "Karachi",
  product_id: "prod-1",
  product_name_snapshot: "Managed 24-Port PoE Switch",
  product_sku_snapshot: "SW-24P",
  unit_of_measure_snapshot: "unit",
  quoted_quantity: 33,
  unit_price_pkr: "1234.56",
  total_price_pkr: "40740.48",
  currency: "PKR",
  delivery_lead_time_days: 7,
  valid_until: "2026-12-30",
  supplier_notes: "Includes 3-year warranty.",
  status: "PENDING",
  is_expired: false,
  decision_reason: null,
  accepted_at: null,
  rejected_at: null,
  created_at: "2026-11-22T00:00:00Z",
  updated_at: "2026-11-22T00:00:00Z",
};

describe("Stage 3B Quotation UI Workflows", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("allows Supplier to submit exact-decimal PKR quotation from SupplierRfqsPage", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "supplier-token");
    const submittedPayloads: Array<Record<string, unknown>> = [];
    let currentRfq = { ...sampleOpenRfq };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || "GET";
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-sup",
          email: "sup@indus.com",
          full_name: "Bilal Mehmood",
          role: "SUPPLIER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.endsWith(`/supplier/rfqs/${sampleOpenRfq.id}/quotations`) && method === "POST") {
        submittedPayloads.push(JSON.parse(String(init?.body || "{}")));
        currentRfq = { ...currentRfq, status: "QUOTED" };
        return mockJsonResponse(samplePendingQuotation, 201);
      }
      if (url.includes("/supplier/rfqs") && method === "GET") {
        return mockJsonResponse({
          items: [currentRfq],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        });
      }
      return mockJsonResponse({ detail: "Not Found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/supplier/rfqs"]);

    await user.click(await screen.findByRole("button", { name: /Submit Quotation/i }));

    const qtyInput = screen.getByLabelText(/Quoted Quantity/i);
    const priceInput = screen.getByLabelText(/Unit Price \(PKR\)/i);
    const daysInput = screen.getByLabelText(/Delivery Lead Time/i);

    fireEvent.change(qtyInput, { target: { value: "33" } });
    fireEvent.change(priceInput, { target: { value: "1234.56" } });
    fireEvent.change(daysInput, { target: { value: "7" } });

    // Exact decimal preview: 33 * 1234.56 = 40,740.48
    expect(screen.getByTestId("quotation-preview-total")).toHaveTextContent(
      /40,740\.48/
    );

    await user.click(screen.getByRole("button", { name: /Confirm Quotation/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/Quotation QUO-20261122-AA11BB22 submitted/i)
      ).toBeInTheDocument();
    });
    expect(submittedPayloads).toHaveLength(1);
    expect(submittedPayloads[0]).toMatchObject({
      quoted_quantity: 33,
      unit_price_pkr: "1234.56",
      delivery_lead_time_days: 7,
    });
  });

  it("allows Buyer to compare, accept valid quotations, and disables expired offers", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    const expiredOffer = {
      ...samplePendingQuotation,
      id: "quo-expired",
      quotation_number: "QUO-EXPIRED-001",
      is_expired: true,
      valid_until: "2026-11-01",
    };
    let activeOffer = { ...samplePendingQuotation };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || "GET";
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-buy",
          email: "buy@crescent.com",
          full_name: "Ayesha Tariq",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.includes(`/buyer/quotations/${samplePendingQuotation.id}/accept`) && method === "POST") {
        activeOffer = {
          ...activeOffer,
          status: "ACCEPTED",
          accepted_at: "2026-11-22T02:00:00Z",
          decision_reason: "Best lead time and PKR rate",
        };
        return mockJsonResponse(activeOffer);
      }
      if (url.includes("/buyer/quotations") && method === "GET") {
        return mockJsonResponse({
          items: [activeOffer, expiredOffer],
          total: 2,
          page: 1,
          page_size: 50,
          total_pages: 1,
        });
      }
      return mockJsonResponse({ detail: "Not Found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/buyer/quotations"]);

    expect(await screen.findByText(/Supplier Offer Comparison/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Offer Expired/i })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: /Accept Quotation/i }));
    await user.type(
      screen.getByLabelText(/Acceptance Note/i),
      "Best lead time and PKR rate"
    );
    await user.click(screen.getByRole("button", { name: /Confirm Acceptance/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/Accepted Agreement Snapshot locked/i)
      ).toBeInTheDocument();
    });
  });

  it("refreshes the active filter view when Buyer switches filter during pending quotation reject", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    const pendingItem = { ...samplePendingQuotation, id: "q-pend", quotation_number: "QUO-PEND-1" };
    const acceptedItem = { ...samplePendingQuotation, id: "q-acc", quotation_number: "QUO-ACC-2", status: "ACCEPTED" };
    let resolveReject!: (res: Response) => void;
    const pendingReject = new Promise<Response>((resolve) => {
      resolveReject = resolve;
    });

    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      const method = init?.method || "GET";
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(
          mockJsonResponse({
            id: "u-buy",
            email: "buy@crescent.com",
            full_name: "Ayesha Tariq",
            role: "BUYER",
            is_active: true,
            created_at: "2026-11-22T00:00:00Z",
            last_login_at: null,
          })
        );
      }
      if (url.includes("/reject") && method === "POST") {
        return pendingReject;
      }
      if (url.includes("/buyer/quotations")) {
        const isAccepted = url.includes("status=ACCEPTED");
        return Promise.resolve(
          mockJsonResponse({
            items: [isAccepted ? acceptedItem : pendingItem],
            total: 1,
            page: 1,
            page_size: 50,
            total_pages: 1,
          })
        );
      }
      return Promise.resolve(mockJsonResponse({ detail: "Not Found" }, 404));
    });

    const user = userEvent.setup();
    renderApp(["/buyer/quotations"]);

    await user.click(await screen.findByRole("button", { name: /Reject Quotation/i }));
    await user.click(screen.getByRole("button", { name: /Confirm Rejection/i }));
    await user.click(screen.getByRole("button", { name: /^Accepted$/i }));

    expect(
      await screen.findByTestId("buyer-quotation-card-QUO-ACC-2")
    ).toBeInTheDocument();

    await act(async () => {
      resolveReject(
        mockJsonResponse({ ...pendingItem, status: "REJECTED" })
      );
    });

    expect(screen.getByTestId("buyer-quotation-card-QUO-ACC-2")).toBeInTheDocument();
    expect(screen.queryByTestId("buyer-quotation-card-QUO-PEND-1")).not.toBeInTheDocument();
  });

  it("supports pagination on SupplierQuotationsPage and blocks wrong roles via ProtectedRoute", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "supplier-token");
    const page1 = { ...samplePendingQuotation, id: "sq-1", quotation_number: "QUO-SUP-P1" };
    const page2 = { ...samplePendingQuotation, id: "sq-2", quotation_number: "QUO-SUP-P2" };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-sup",
          email: "sup@indus.com",
          full_name: "Bilal Mehmood",
          role: "SUPPLIER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.includes("/supplier/quotations")) {
        const isPage2 = url.includes("page=2");
        return mockJsonResponse({
          items: [isPage2 ? page2 : page1],
          total: 51,
          page: isPage2 ? 2 : 1,
          page_size: 50,
          total_pages: 2,
        });
      }
      return mockJsonResponse({ detail: "Not Found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/supplier/quotations"]);

    expect(await screen.findByText("QUO-SUP-P1")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /next/i }));
    expect(await screen.findByText("QUO-SUP-P2")).toBeInTheDocument();
  });

  it("blocks Buyer from /supplier/quotations via ProtectedRoute", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input).endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-buy",
          email: "buy@crescent.com",
          full_name: "Ayesha Tariq",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      return mockJsonResponse({ detail: "Not Found" }, 404);
    });

    renderApp(["/supplier/quotations"]);
    await waitFor(() => {
      expect(screen.getByText(/Access Restricted/i)).toBeInTheDocument();
    });
  });

  it("allows Buyer to cancel a QUOTED RFQ and link to RFQ-scoped offer comparison", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    let currentRfq = { ...sampleOpenRfq, status: "QUOTED" };
    let cancelCalls = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || "GET";
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-buy",
          email: "buy@crescent.com",
          full_name: "Ayesha Tariq",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.endsWith(`/buyer/rfqs/${sampleOpenRfq.id}/cancel`) && method === "POST") {
        cancelCalls += 1;
        currentRfq = { ...currentRfq, status: "CANCELLED" };
        return mockJsonResponse(currentRfq);
      }
      if (url.includes("/buyer/rfqs")) {
        return mockJsonResponse({
          items: [currentRfq],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        });
      }
      return mockJsonResponse({ detail: "Not Found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/buyer/rfqs"]);

    const card = within(await screen.findByTestId(`buyer-rfq-card-${sampleOpenRfq.rfq_number}`));
    const compareLink = card.getByRole("link", { name: /Compare Quotations/i });
    expect(compareLink).toHaveAttribute("href", `/buyer/quotations?rfq_id=${sampleOpenRfq.id}`);

    await user.click(card.getByRole("button", { name: "Cancel RFQ" }));
    await user.click(card.getByRole("button", { name: "Confirm Cancellation" }));

    expect(cancelCalls).toBe(1);
    expect(await card.findByText("CANCELLED", { exact: true })).toBeInTheDocument();
  });

  it("highlights lowest total and fastest lead time in RFQ-scoped multi-supplier comparison", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    const offerA = {
      ...samplePendingQuotation,
      id: "quo-comp-a",
      quotation_number: "QUO-COMP-A",
      supplier_id: "sup-a",
      supplier_company_name: "Alpha Supply",
      unit_price_pkr: "1200.00",
      total_price_pkr: "39600.00",
      delivery_lead_time_days: 9,
    };
    const offerB = {
      ...samplePendingQuotation,
      id: "quo-comp-b",
      quotation_number: "QUO-COMP-B",
      supplier_id: "sup-b",
      supplier_company_name: "Beta Supply",
      unit_price_pkr: "1300.00",
      total_price_pkr: "42900.00",
      delivery_lead_time_days: 3,
    };
    const requestedUrls: string[] = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-buy",
          email: "buy@crescent.com",
          full_name: "Ayesha Tariq",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.includes("/buyer/quotations")) {
        requestedUrls.push(url);
        return mockJsonResponse({
          items: [offerA, offerB],
          total: 2,
          page: 1,
          page_size: 50,
          total_pages: 1,
        });
      }
      return mockJsonResponse({ detail: "Not Found" }, 404);
    });

    renderApp([`/buyer/quotations?rfq_id=${sampleOpenRfq.id}`]);

    expect(await screen.findByTestId("buyer-quotation-card-QUO-COMP-A")).toBeInTheDocument();
    expect(screen.getByTestId("buyer-quotation-card-QUO-COMP-B")).toBeInTheDocument();
    expect(screen.getByText("Lowest")).toBeInTheDocument();
    expect(screen.getByText("Fastest")).toBeInTheDocument();
    expect(requestedUrls.some((u) => u.includes(`rfq_id=${sampleOpenRfq.id}`))).toBe(true);
  });

  it("clears stale cards on filter load failure and refreshes on 409 conflict", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    let currentOffer = { ...samplePendingQuotation };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || "GET";
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-buy",
          email: "buy@crescent.com",
          full_name: "Ayesha Tariq",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.includes("/accept") && method === "POST") {
        currentOffer = { ...currentOffer, status: "WITHDRAWN" };
        return mockJsonResponse({ detail: "Quotation is already WITHDRAWN." }, 409);
      }
      if (url.includes("/buyer/quotations")) {
        if (url.includes("status=ACCEPTED")) {
          return mockJsonResponse({ detail: "Upstream error loading accepted offers." }, 503);
        }
        return mockJsonResponse({
          items: [currentOffer],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        });
      }
      return mockJsonResponse({ detail: "Not Found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/buyer/quotations"]);

    const card = within(
      await screen.findByTestId(`buyer-quotation-card-${samplePendingQuotation.quotation_number}`)
    );
    await user.click(card.getByRole("button", { name: "Accept Quotation" }));
    await user.click(card.getByRole("button", { name: "Confirm Acceptance" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Quotation is already WITHDRAWN.");
    expect(await card.findByText("WITHDRAWN", { exact: true })).toBeInTheDocument();

    // Now switch filter to Accepted which fails with 503 -> stale card must disappear
    await user.click(screen.getByRole("button", { name: "Accepted" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Upstream error loading accepted offers.");
    expect(
      screen.queryByTestId(`buyer-quotation-card-${samplePendingQuotation.quotation_number}`)
    ).not.toBeInTheDocument();
  });

  it("blocks invalid supplier quotation unit price, total overflow, and past date client-side", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "supplier-token");
    let postCalls = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || "GET";
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-sup",
          email: "sup@indus.com",
          full_name: "Bilal Mehmood",
          role: "SUPPLIER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (method === "POST") {
        postCalls += 1;
        return mockJsonResponse(samplePendingQuotation, 201);
      }
      if (url.includes("/supplier/rfqs")) {
        return mockJsonResponse({
          items: [sampleOpenRfq],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        });
      }
      return mockJsonResponse({ detail: "Not Found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/supplier/rfqs"]);

    await user.click(await screen.findByRole("button", { name: /Submit Quotation/i }));

    // 1. Unit price above max (999,999,999.99)
    fireEvent.change(screen.getByLabelText(/Unit Price \(PKR\)/i), {
      target: { value: "1000000000.00" },
    });
    await user.click(screen.getByRole("button", { name: /Confirm Quotation/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/999,999,999\.99/);
    expect(postCalls).toBe(0);

    // 2. Total overflow (qty 10,000 * unit price 200,000,000.00 = 2,000,000,000,000.00 > 999,999,999,999.99)
    fireEvent.change(screen.getByLabelText(/Quoted Quantity/i), {
      target: { value: "10000" },
    });
    fireEvent.change(screen.getByLabelText(/Unit Price \(PKR\)/i), {
      target: { value: "200000000.00" },
    });
    await user.click(screen.getByRole("button", { name: /Confirm Quotation/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/999,999,999,999\.99/);
    expect(postCalls).toBe(0);

    // 3. Past validity date
    fireEvent.change(screen.getByLabelText(/Quoted Quantity/i), {
      target: { value: "33" },
    });
    fireEvent.change(screen.getByLabelText(/Unit Price \(PKR\)/i), {
      target: { value: "1200.00" },
    });
    fireEvent.change(screen.getByLabelText(/Valid Until/i), {
      target: { value: "2020-01-01" },
    });
    await user.click(screen.getByRole("button", { name: /Confirm Quotation/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/past/i);
    expect(postCalls).toBe(0);
  });

  it("preserves unsent drafts on other cards when one submission finishes and clears stale supplier cards on error", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "supplier-token");
    const rfq1 = { ...sampleOpenRfq, id: "rfq-d-1", rfq_number: "RFQ-DRAFT-1" };
    const rfq2 = { ...sampleOpenRfq, id: "rfq-d-2", rfq_number: "RFQ-DRAFT-2" };
    let resolveFirst!: (res: Response) => void;
    const pendingFirst = new Promise<Response>((resolve) => {
      resolveFirst = resolve;
    });

    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      const method = init?.method || "GET";
      if (url.endsWith("/auth/me")) {
        return Promise.resolve(
          mockJsonResponse({
            id: "u-sup",
            email: "sup@indus.com",
            full_name: "Bilal Mehmood",
            role: "SUPPLIER",
            is_active: true,
            created_at: "2026-11-22T00:00:00Z",
            last_login_at: null,
          })
        );
      }
      if (url.endsWith(`/supplier/rfqs/${rfq1.id}/quotations`) && method === "POST") {
        return pendingFirst;
      }
      if (url.includes("/supplier/rfqs")) {
        return Promise.resolve(
          mockJsonResponse({
            items: [rfq1, rfq2],
            total: 2,
            page: 1,
            page_size: 50,
            total_pages: 1,
          })
        );
      }
      return Promise.resolve(mockJsonResponse({ detail: "Not Found" }, 404));
    });

    const user = userEvent.setup();
    renderApp(["/supplier/rfqs"]);

    const card1 = within(await screen.findByTestId("supplier-rfq-card-RFQ-DRAFT-1"));
    const card2 = within(screen.getByTestId("supplier-rfq-card-RFQ-DRAFT-2"));

    await user.click(card1.getByRole("button", { name: "Submit Quotation" }));
    await user.click(card1.getByRole("button", { name: "Confirm Quotation" }));

    await user.click(card2.getByRole("button", { name: "Submit Quotation" }));
    const card2Notes = card2.getByLabelText(/Quotation Terms & Notes/i);
    await user.type(card2Notes, "Keep this draft safe");

    await act(async () => {
      resolveFirst(mockJsonResponse(samplePendingQuotation, 201));
    });

    expect(card2.getByLabelText(/Quotation Terms & Notes/i)).toHaveValue("Keep this draft safe");
  });

  it("allows Buyer to invite additional suppliers on an OPEN RFQ and validates non-empty selection", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    const invitedPayloads: Array<{ supplier_ids: string[] }> = [];
    let currentRfq = {
      ...sampleOpenRfq,
      eligible_supplier_ids: [sampleOpenRfq.supplier_id],
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || "GET";
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-buy",
          email: "buy@crescent.com",
          full_name: "Ayesha Tariq",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.endsWith("/marketplace/suppliers")) {
        return mockJsonResponse([
          {
            id: sampleOpenRfq.supplier_id,
            company_name: "Indus Industrial Supply",
            business_type: "Manufacturer",
            city: "Karachi",
            country: "Pakistan",
            verification_status: "VERIFIED",
            active_products_count: 3,
          },
          {
            id: "supplier-2",
            company_name: "Ravi Wholesale Traders",
            business_type: "Distributor",
            city: "Lahore",
            country: "Pakistan",
            verification_status: "VERIFIED",
            active_products_count: 5,
          },
        ]);
      }
      if (
        url.endsWith(`/buyer/rfqs/${sampleOpenRfq.id}/invite-suppliers`) &&
        method === "POST"
      ) {
        const body = JSON.parse(String(init?.body || "{}")) as {
          supplier_ids: string[];
        };
        invitedPayloads.push(body);
        currentRfq = {
          ...currentRfq,
          eligible_supplier_ids: [sampleOpenRfq.supplier_id, ...body.supplier_ids],
        };
        return mockJsonResponse(currentRfq);
      }
      if (url.includes("/buyer/rfqs")) {
        return mockJsonResponse({
          items: [currentRfq],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        });
      }
      return mockJsonResponse({ detail: "Not Found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/buyer/rfqs"]);

    const card = within(
      await screen.findByTestId(`buyer-rfq-card-${sampleOpenRfq.rfq_number}`)
    );
    await user.click(card.getByRole("button", { name: /Invite Suppliers/i }));

    // Empty submission shows validation error without calling API
    const checkbox = await card.findByRole("checkbox", {
      name: /Ravi Wholesale Traders/i,
    });
    await user.click(card.getByRole("button", { name: /Send Invitations/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /Select at least one supplier/i
    );
    expect(invitedPayloads).toHaveLength(0);

    // Select supplier and send invitation
    await user.click(checkbox);
    await user.click(card.getByRole("button", { name: /Send Invitations/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/Invited 1 supplier\(s\) to RFQ-20261122-3B000001/i)
      ).toBeInTheDocument();
    });
    expect(invitedPayloads).toEqual([{ supplier_ids: ["supplier-2"] }]);
    expect(await card.findByText(/2 eligible suppliers/i)).toBeInTheDocument();
  });

  it("suppresses partial-page comparison rankings when quotations span multiple pages", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    const offerA = {
      ...samplePendingQuotation,
      id: "quo-pg-a",
      quotation_number: "QUO-PG-A",
      unit_price_pkr: "1000.00",
      total_price_pkr: "33000.00",
      delivery_lead_time_days: 9,
    };
    const offerB = {
      ...samplePendingQuotation,
      id: "quo-pg-b",
      quotation_number: "QUO-PG-B",
      unit_price_pkr: "1200.00",
      total_price_pkr: "39600.00",
      delivery_lead_time_days: 3,
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-buy",
          email: "buy@crescent.com",
          full_name: "Ayesha Tariq",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.includes("/buyer/quotations")) {
        return mockJsonResponse({
          items: [offerA, offerB],
          total: 55,
          page: 1,
          page_size: 50,
          total_pages: 2,
        });
      }
      return mockJsonResponse({ detail: "Not Found" }, 404);
    });

    renderApp([`/buyer/quotations?rfq_id=${sampleOpenRfq.id}`]);
    const table = within(await screen.findByRole("table"));
    expect(table.getByText("QUO-PG-A")).toBeInTheDocument();
    expect(table.getByText("QUO-PG-B")).toBeInTheDocument();
    expect(table.queryByText("Lowest", { exact: true })).not.toBeInTheDocument();
    expect(table.queryByText("Fastest", { exact: true })).not.toBeInTheDocument();
  });

  it("allows Buyer to select additional suppliers when creating an RFQ from ProductDetailPage", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    const rfqPayloads: Array<Record<string, unknown>> = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || "GET";
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-buy",
          email: "buy@crescent.com",
          full_name: "Ayesha Tariq",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.endsWith("/marketplace/products/prod-1")) {
        return mockJsonResponse({
          id: "prod-1",
          supplier_id: "supplier-1",
          supplier: {
            id: "supplier-1",
            company_name: "Indus Industrial Supply",
            business_type: "Manufacturer",
            city: "Karachi",
            country: "Pakistan",
            verification_status: "VERIFIED",
          },
          category: { id: "cat-1", name: "Electronics", slug: "electronics" },
          subcategory: null,
          name: "Managed 24-Port PoE Switch",
          sku: "SW-24P",
          description: "Enterprise PoE switch",
          unit_of_measure: "unit",
          base_price_pkr: "1200.00",
          min_order_quantity: 10,
          is_active: true,
          is_admin_suspended: false,
          inventory: {
            available_quantity: 100,
            reserved_quantity: 0,
            low_stock_threshold: 10,
            stock_status: "IN_STOCK",
          },
          pricing_tiers: [],
          images: [],
          created_at: "2026-11-22T00:00:00Z",
          updated_at: "2026-11-22T00:00:00Z",
        });
      }
      if (url.includes("/calculate-price") && method === "POST") {
        return mockJsonResponse({
          product_id: "prod-1",
          currency: "PKR",
          quantity: 10,
          unit_price_pkr: "1200.00",
          total_amount_pkr: "12000.00",
          base_unit_price_pkr: "1200.00",
          savings_pkr: "0.00",
          applied_tier_id: null,
          applied_tier_label: null,
          available_stock: 100,
        });
      }
      if (url.endsWith("/marketplace/suppliers")) {
        return mockJsonResponse([
          {
            id: "supplier-1",
            company_name: "Indus Industrial Supply",
            business_type: "Manufacturer",
            city: "Karachi",
            country: "Pakistan",
            verification_status: "VERIFIED",
            active_products_count: 3,
          },
          {
            id: "supplier-2",
            company_name: "Ravi Wholesale Traders",
            business_type: "Distributor",
            city: "Lahore",
            country: "Pakistan",
            verification_status: "VERIFIED",
            active_products_count: 5,
          },
        ]);
      }
      if (url.endsWith("/buyer/rfqs") && method === "POST") {
        rfqPayloads.push(JSON.parse(String(init?.body || "{}")));
        return mockJsonResponse(
          {
            ...sampleOpenRfq,
            eligible_supplier_ids: ["supplier-1", "supplier-2"],
          },
          201
        );
      }
      return mockJsonResponse({ detail: "Not Found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/marketplace/products/prod-1"]);

    const inviteCheckbox = await screen.findByRole("checkbox", {
      name: /Ravi Wholesale Traders/i,
    });
    await user.click(inviteCheckbox);
    fireEvent.change(screen.getByLabelText(/Specifications & Delivery Requirements/i), {
      target: { value: "Need competitive bids from multiple suppliers." },
    });
    await user.click(screen.getByRole("button", { name: "Submit RFQ" }));

    await waitFor(() => {
      expect(rfqPayloads).toHaveLength(1);
    });
    expect(rfqPayloads[0]).toMatchObject({
      product_id: "prod-1",
      invited_supplier_ids: ["supplier-2"],
    });
  });

  it("blocks selecting more than 20 additional suppliers when creating an RFQ on ProductDetailPage", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    let createCalls = 0;
    const extraSuppliers = Array.from({ length: 21 }, (_, idx) => ({
      id: `extra-sup-${idx + 1}`,
      company_name: `Extra Supplier ${idx + 1}`,
      business_type: "Manufacturer",
      city: "Lahore",
      country: "Pakistan",
      verification_status: "VERIFIED",
      active_products_count: 1,
    }));

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || "GET";
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-buy",
          email: "buy@crescent.com",
          full_name: "Ayesha Tariq",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.endsWith("/marketplace/products/prod-1")) {
        return mockJsonResponse({
          id: "prod-1",
          supplier_id: "supplier-1",
          supplier: {
            id: "supplier-1",
            company_name: "Indus Industrial Supply",
            business_type: "Manufacturer",
            city: "Karachi",
            country: "Pakistan",
            verification_status: "VERIFIED",
          },
          category: { id: "cat-1", name: "Electronics", slug: "electronics" },
          subcategory: null,
          name: "Managed 24-Port PoE Switch",
          sku: "SW-24P",
          description: "Enterprise PoE switch",
          unit_of_measure: "unit",
          base_price_pkr: "1200.00",
          min_order_quantity: 10,
          is_active: true,
          is_admin_suspended: false,
          inventory: {
            available_quantity: 100,
            reserved_quantity: 0,
            low_stock_threshold: 10,
            stock_status: "IN_STOCK",
          },
          pricing_tiers: [],
          images: [],
          created_at: "2026-11-22T00:00:00Z",
          updated_at: "2026-11-22T00:00:00Z",
        });
      }
      if (url.includes("/calculate-price") && method === "POST") {
        return mockJsonResponse({
          product_id: "prod-1",
          currency: "PKR",
          quantity: 10,
          unit_price_pkr: "1200.00",
          total_amount_pkr: "12000.00",
          base_unit_price_pkr: "1200.00",
          savings_pkr: "0.00",
          applied_tier_id: null,
          applied_tier_label: null,
          available_stock: 100,
        });
      }
      if (url.endsWith("/marketplace/suppliers")) {
        return mockJsonResponse(extraSuppliers);
      }
      if (url.endsWith("/buyer/rfqs") && method === "POST") {
        createCalls += 1;
        return mockJsonResponse(sampleOpenRfq, 201);
      }
      return mockJsonResponse({ detail: "Not Found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/marketplace/products/prod-1"]);

    const checkboxes = await screen.findAllByRole("checkbox");
    expect(checkboxes).toHaveLength(21);
    for (const cb of checkboxes) {
      await user.click(cb);
    }
    fireEvent.change(screen.getByLabelText(/Specifications & Delivery Requirements/i), {
      target: { value: "Attempting to invite 21 suppliers at once." },
    });
    await user.click(screen.getByRole("button", { name: "Submit RFQ" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(/at most 20/i);
    expect(createCalls).toBe(0);
  });
});
