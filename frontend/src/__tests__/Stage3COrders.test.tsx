import { render, screen, waitFor, within } from "@testing-library/react";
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

const buyerUser = {
  id: "user-buyer-1",
  email: "buyer@example.com",
  full_name: "Bilal Buyer",
  role: "BUYER",
  is_active: true,
};

const supplierUser = {
  id: "user-supplier-1",
  email: "supplier@example.com",
  full_name: "Sara Supplier",
  role: "SUPPLIER",
  is_active: true,
};

const acceptedQuotation = {
  id: "quo-3c-1",
  quotation_number: "QUO-20261122-3C000001",
  rfq_id: "rfq-3c-1",
  rfq_number: "RFQ-20261122-3C000001",
  buyer_id: "buyer-1",
  buyer_company_name: "Crescent Retail Ltd",
  buyer_city: "Lahore",
  supplier_id: "supplier-1",
  supplier_company_name: "Indus Industrial Supply",
  supplier_city: "Karachi",
  product_id: "prod-3c-1",
  product_name_snapshot: "Managed 24-Port PoE Switch",
  product_sku_snapshot: "SW-24P",
  unit_of_measure_snapshot: "unit",
  quoted_quantity: 25,
  unit_price_pkr: "1200.00",
  total_price_pkr: "30000.00",
  currency: "PKR",
  delivery_lead_time_days: 5,
  valid_until: "2026-12-30",
  supplier_notes: "Includes rack mount brackets.",
  status: "ACCEPTED",
  is_expired: false,
  decision_reason: "Approved",
  accepted_at: "2026-11-22T10:00:00Z",
  rejected_at: null,
  order_id: null,
  order_number: null,
  created_at: "2026-11-22T09:00:00Z",
  updated_at: "2026-11-22T10:00:00Z",
};

const confirmedOrder = {
  id: "ord-3c-1",
  order_number: "ORD-20261122-AA11BB22",
  quotation_id: acceptedQuotation.id,
  quotation_number: acceptedQuotation.quotation_number,
  rfq_id: acceptedQuotation.rfq_id,
  rfq_number: acceptedQuotation.rfq_number,
  buyer_id: "buyer-1",
  buyer_company_name: "Crescent Retail Ltd",
  buyer_city: "Lahore",
  supplier_id: "supplier-1",
  supplier_company_name: "Indus Industrial Supply",
  supplier_city: "Karachi",
  product_id: "prod-3c-1",
  inventory_record_id: "inv-3c-1",
  product_name_snapshot: "Managed 24-Port PoE Switch",
  product_sku_snapshot: "SW-24P",
  unit_of_measure_snapshot: "unit",
  ordered_quantity: 25,
  unit_price_pkr: "1200.00",
  total_price_pkr: "30000.00",
  currency: "PKR",
  delivery_lead_time_days: 5,
  delivery_city: "Islamabad",
  delivery_address: "Plot 12, Industrial Sector I-9",
  buyer_notes: "Deliver before 4 PM",
  reserved_quantity: 25,
  reservation_status: "RESERVED",
  reserved_at: "2026-11-22T10:05:00Z",
  reservation_released_at: null,
  status: "CONFIRMED",
  confirmed_at: "2026-11-22T10:05:00Z",
  cancelled_at: null,
  cancelled_by_role: null,
  cancellation_reason: null,
  created_at: "2026-11-22T10:05:00Z",
  updated_at: "2026-11-22T10:05:00Z",
};

describe("Stage 3C Bulk Orders & Inventory Reservation UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("lets Buyer place a bulk order from an ACCEPTED quotation with Idempotency-Key and updates card to View Order", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    let orderPlaced = false;
    let capturedKey: string | null = null;
    let capturedBody: Record<string, unknown> | null = null;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse(buyerUser);
      }
      if (url.includes("/buyer/quotations") && (!init?.method || init.method === "GET")) {
        return mockJsonResponse({
          items: [
            {
              ...acceptedQuotation,
              order_id: orderPlaced ? confirmedOrder.id : null,
              order_number: orderPlaced ? confirmedOrder.order_number : null,
            },
          ],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        });
      }
      if (
        url.endsWith(`/buyer/quotations/${acceptedQuotation.id}/orders`) &&
        init?.method === "POST"
      ) {
        const headers = init.headers as Record<string, string>;
        capturedKey = headers["Idempotency-Key"] || null;
        capturedBody = JSON.parse(String(init.body));
        orderPlaced = true;
        return mockJsonResponse(confirmedOrder, 201);
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/buyer/quotations"]);

    const card = await screen.findByTestId(
      `buyer-quotation-card-${acceptedQuotation.quotation_number}`
    );
    await user.click(within(card).getByRole("button", { name: /Place Bulk Order/i }));

    await user.type(
      within(card).getByLabelText(/Delivery City/i),
      "Islamabad"
    );
    await user.type(
      within(card).getByLabelText(/Delivery Address/i),
      "Plot 12, Industrial Sector I-9"
    );
    await user.type(
      within(card).getByLabelText(/Buyer Order Notes/i),
      "Deliver before 4 PM"
    );

    await user.click(
      within(card).getByRole("button", { name: /Confirm & Place Order/i })
    );

    expect(
      await screen.findByText(/Order ORD-20261122-AA11BB22 confirmed/i)
    ).toBeInTheDocument();
    expect(capturedKey).toMatch(/^ord-/);
    expect(capturedBody).toEqual({
      delivery_city: "Islamabad",
      delivery_address: "Plot 12, Industrial Sector I-9",
      buyer_notes: "Deliver before 4 PM",
    });

    await waitFor(() => {
      expect(within(card).getByText(/Order Placed:/i)).toBeInTheDocument();
      expect(within(card).getByRole("link", { name: /View Order/i })).toHaveAttribute(
        "href",
        `/buyer/orders/${confirmedOrder.id}`
      );
    });
  });

  it("shows backend insufficient-stock 409 error without false success and preserves Idempotency-Key on unchanged retry", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    const sentKeys: string[] = [];
    let attempt = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse(buyerUser);
      }
      if (url.includes("/buyer/quotations") && (!init?.method || init.method === "GET")) {
        return mockJsonResponse({
          items: [acceptedQuotation],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        });
      }
      if (
        url.endsWith(`/buyer/quotations/${acceptedQuotation.id}/orders`) &&
        init?.method === "POST"
      ) {
        const headers = init.headers as Record<string, string>;
        sentKeys.push(headers["Idempotency-Key"] || "");
        attempt += 1;
        if (attempt === 1) {
          return mockJsonResponse(
            {
              detail:
                "Insufficient available inventory to reserve 25 unit(s) (currently available: 10).",
            },
            409
          );
        }
        return mockJsonResponse(confirmedOrder, 201);
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/buyer/quotations"]);

    const card = await screen.findByTestId(
      `buyer-quotation-card-${acceptedQuotation.quotation_number}`
    );
    await user.click(within(card).getByRole("button", { name: /Place Bulk Order/i }));
    await user.click(
      within(card).getByRole("button", { name: /Confirm & Place Order/i })
    );

    expect(
      await screen.findByText(/Insufficient available inventory/i)
    ).toBeInTheDocument();
    expect(screen.queryByText(/confirmed for/i)).not.toBeInTheDocument();

    // Retry unchanged -> reuses exact same Idempotency-Key and succeeds after restock
    await waitFor(() => {
      expect(
        within(card).getByRole("button", { name: /Confirm & Place Order/i })
      ).toBeEnabled();
    });
    await user.click(
      within(card).getByRole("button", { name: /Confirm & Place Order/i })
    );

    expect(
      await screen.findByText(/Order ORD-20261122-AA11BB22 confirmed/i)
    ).toBeInTheDocument();
    expect(sentKeys).toHaveLength(2);
    expect(sentKeys[0]).toBe(sentKeys[1]);
  });

  it("allows Buyer to view, filter, and cancel confirmed orders on BuyerOrdersPage and clears stale rows on load error", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    let cancelled = false;

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse(buyerUser);
      }
      if (url.includes("/buyer/orders") && (!init?.method || init.method === "GET")) {
        if (url.includes("status=CANCELLED") && !cancelled) {
          return mockJsonResponse({ detail: "Temporary order service failure" }, 500);
        }
        const currentOrder = cancelled
          ? {
              ...confirmedOrder,
              status: "CANCELLED",
              reservation_status: "RELEASED",
              cancelled_by_role: "BUYER",
              cancellation_reason: "Schedule shifted",
            }
          : confirmedOrder;
        return mockJsonResponse({
          items: [currentOrder],
          total: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
        });
      }
      if (
        url.endsWith(`/buyer/orders/${confirmedOrder.id}/cancel`) &&
        init?.method === "POST"
      ) {
        cancelled = true;
        return mockJsonResponse({
          ...confirmedOrder,
          status: "CANCELLED",
          reservation_status: "RELEASED",
          cancelled_by_role: "BUYER",
          cancellation_reason: "Schedule shifted",
        });
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/buyer/orders"]);

    const card = await screen.findByTestId(
      `buyer-order-card-${confirmedOrder.order_number}`
    );
    expect(within(card).getByText(/Stock Reserved: 25 unit\(s\)/i)).toBeInTheDocument();

    // Switching to Cancelled triggers error -> stale confirmed card must NOT remain rendered
    await user.click(screen.getByRole("button", { name: /^Cancelled$/i }));
    expect(
      await screen.findByText(/Temporary order service failure/i)
    ).toBeInTheDocument();
    expect(
      screen.queryByTestId(`buyer-order-card-${confirmedOrder.order_number}`)
    ).not.toBeInTheDocument();

    // Return to All Orders and cancel the confirmed order
    await user.click(screen.getByRole("button", { name: /^All Orders$/i }));
    const reloadedCard = await screen.findByTestId(
      `buyer-order-card-${confirmedOrder.order_number}`
    );
    await user.click(within(reloadedCard).getByRole("button", { name: /Cancel Order/i }));
    await user.type(
      within(reloadedCard).getByLabelText(/Cancellation Reason/i),
      "Schedule shifted"
    );
    await user.click(
      within(reloadedCard).getByRole("button", { name: /Confirm Order Cancellation/i })
    );

    expect(
      await screen.findByText(/returned to available inventory/i)
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText(/Stock Reservation Released/i)).toBeInTheDocument();
    });
  });

  it("allows Supplier to view received orders and reserved stock on SupplierOrdersPage & SupplierInventoryPage", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "supplier-token");

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse(supplierUser);
      }
      if (url.includes("/supplier/orders")) {
        return mockJsonResponse({
          items: [confirmedOrder],
          total: 1,
          page: 1,
          page_size: 20,
          total_pages: 1,
        });
      }
      if (url.includes("/supplier/inventory")) {
        return mockJsonResponse({
          metrics: {
            total_products: 1,
            active_products: 1,
            total_available_units: 75,
            low_stock_products: 0,
            out_of_stock_products: 0,
          },
          items: [
            {
              product_id: "prod-3c-1",
              name: "Managed 24-Port PoE Switch",
              sku: "SW-24P",
              category_name: "Networking",
              base_price_pkr: "1200.00",
              is_active: true,
              available_quantity: 75,
              reserved_quantity: 25,
              low_stock_threshold: 10,
              stock_status: "IN_STOCK",
            },
          ],
        });
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/supplier/orders"]);

    const card = await screen.findByTestId(
      `supplier-order-card-${confirmedOrder.order_number}`
    );
    expect(within(card).getByText(/Crescent Retail Ltd/i)).toBeInTheDocument();
    expect(within(card).getByText(/Reserved: 25 unit\(s\)/i)).toBeInTheDocument();

    // Navigate to inventory dashboard and verify reserved stock badge is shown
    await user.click(
      screen.getByRole("link", { name: /View Inventory & Reserved Stock/i })
    );
    expect(await screen.findByTestId("reserved-qty-prod-3c-1")).toHaveTextContent(
      "25 reserved"
    );
  });

  it("blocks cross-role access to /buyer/orders and /supplier/orders", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "supplier-token");
    vi.spyOn(globalThis, "fetch").mockResolvedValue(mockJsonResponse(supplierUser));

    const { unmount } = renderApp(["/buyer/orders"]);
    expect(await screen.findByText(/Access Restricted/i)).toBeInTheDocument();
    unmount();

    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    vi.spyOn(globalThis, "fetch").mockResolvedValue(mockJsonResponse(buyerUser));

    renderApp(["/supplier/orders"]);
    expect(await screen.findByText(/Access Restricted/i)).toBeInTheDocument();
  });

  it("shows truthful external-supplier NOT_APPLICABLE reservation copy before and after confirming external orders", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    const externalQuote = {
      ...acceptedQuotation,
      id: "quo-ext-1",
      quotation_number: "QUO-20261122-EXT00001",
      supplier_company_name: "Khyber External Trading",
      is_catalog_backed: false,
    };
    const externalOrder = {
      ...confirmedOrder,
      id: "ord-ext-1",
      order_number: "ORD-20261122-EXT00001",
      quotation_id: externalQuote.id,
      supplier_company_name: "Khyber External Trading",
      inventory_record_id: null,
      reserved_quantity: 0,
      reservation_status: "NOT_APPLICABLE",
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/auth/me")) return mockJsonResponse(buyerUser);
      if (url.includes("/buyer/quotations") && (!init?.method || init.method === "GET")) {
        return mockJsonResponse({
          items: [externalQuote],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        });
      }
      if (url.endsWith(`/buyer/quotations/${externalQuote.id}/orders`) && init?.method === "POST") {
        return mockJsonResponse(externalOrder, 201);
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/buyer/quotations"]);

    await user.click(await screen.findByRole("button", { name: /Place Bulk Order/i }));
    expect(screen.getByText(/NOT_APPLICABLE \(0 catalog units reserved\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Khyber External Trading is responsible for fulfillment/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Confirm & Place Order/i }));
    expect(
      await screen.findByText(/Inventory reservation is NOT_APPLICABLE \(0 catalog units reserved\)/i)
    ).toBeInTheDocument();
  });

  it("loads a deep-linked order directly by order_id even outside page 1 and displays backend 403 on unauthorized deep links", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    const olderOrder = {
      ...confirmedOrder,
      id: "ord-older-page-9",
      order_number: "ORD-20261101-OLDER999",
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/auth/me")) return mockJsonResponse(buyerUser);
      if (url.endsWith(`/buyer/orders/${olderOrder.id}`)) {
        return mockJsonResponse(olderOrder);
      }
      if (url.endsWith("/buyer/orders/ord-other-tenant")) {
        return mockJsonResponse(
          { detail: "You are not authorized to access another buyer's order." },
          403
        );
      }
      if (url.includes("/buyer/orders")) {
        return mockJsonResponse({
          items: [confirmedOrder],
          total: 25,
          page: 1,
          page_size: 20,
          total_pages: 2,
        });
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    const { unmount } = renderApp([`/buyer/orders/${olderOrder.id}`]);

    // Deep-linked older order renders directly via GET /buyer/orders/{id}
    expect(
      await screen.findByTestId(`buyer-order-card-${olderOrder.order_number}`)
    ).toBeInTheDocument();

    // Clicking Show All Orders loads full paginated list
    await user.click(screen.getByRole("link", { name: /Show All Orders/i }));
    expect(
      await screen.findByTestId(`buyer-order-card-${confirmedOrder.order_number}`)
    ).toBeInTheDocument();
    unmount();

    // Unauthorized deep link displays backend 403 error and renders no order cards
    renderApp(["/buyer/orders/ord-other-tenant"]);
    expect(
      await screen.findByText(/not authorized to access another buyer's order/i)
    ).toBeInTheDocument();
    expect(screen.queryByTestId(/buyer-order-card-/i)).not.toBeInTheDocument();
  });

  it("displays accurate status and reservation messaging for replayed CANCELLED catalog and external orders", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    const cancelledCatalogOrder = {
      ...confirmedOrder,
      id: "ord-replayed-cancelled",
      order_number: "ORD-20261122-REPLAY01",
      status: "CANCELLED",
      reservation_status: "RELEASED",
      cancelled_by_role: "BUYER",
      cancellation_reason: "Changed plan",
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.endsWith("/auth/me")) return mockJsonResponse(buyerUser);
      if (url.includes("/buyer/quotations") && (!init?.method || init.method === "GET")) {
        return mockJsonResponse({
          items: [{ ...acceptedQuotation, is_catalog_backed: true }],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        });
      }
      if (url.endsWith(`/buyer/quotations/${acceptedQuotation.id}/orders`) && init?.method === "POST") {
        return mockJsonResponse(cancelledCatalogOrder, 200);
      }
      return mockJsonResponse({ detail: "Not found" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/buyer/quotations"]);

    await user.click(await screen.findByRole("button", { name: /Place Bulk Order/i }));
    await user.click(screen.getByRole("button", { name: /Confirm & Place Order/i }));

    const banner = await screen.findByText(/ORD-20261122-REPLAY01/i);
    expect(banner).toHaveTextContent(/was cancelled by buyer/i);
    expect(banner).toHaveTextContent(/released back to catalog inventory/i);
    expect(banner).not.toHaveTextContent(/confirmed/i);
    expect(banner).not.toHaveTextContent(/external supplier/i);
  });
});
