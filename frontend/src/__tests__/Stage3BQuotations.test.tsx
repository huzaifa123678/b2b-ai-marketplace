import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
});
