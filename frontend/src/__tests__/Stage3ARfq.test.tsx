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

const sampleProduct = {
  id: "aaaa1111-1111-4111-8111-111111111111",
  supplier_id: "bbbb2222-2222-4222-8222-222222222222",
  supplier: {
    id: "bbbb2222-2222-4222-8222-222222222222",
    company_name: "Indus Hardware Supply",
    business_type: "Manufacturer",
    city: "Karachi",
    country: "Pakistan",
    verification_status: "VERIFIED",
  },
  category_id: "10000000-0000-4000-8000-000000000001",
  category_name: "Electronics & IT",
  subcategory_id: "10000000-0000-4000-8000-000000000101",
  subcategory_name: "Business Laptops",
  sku: "IND-LAP-01",
  name: "Indus Enterprise Laptop 16GB",
  description: "Bulk business laptops for corporate deployments.",
  unit_of_measure: "unit",
  currency: "PKR",
  base_price_pkr: "25000.00",
  lowest_unit_price_pkr: "22000.00",
  min_order_quantity: 10,
  is_active: true,
  is_admin_suspended: false,
  admin_suspension_reason: null,
  inventory: {
    available_quantity: 200,
    reserved_quantity: 0,
    low_stock_threshold: 20,
    stock_status: "IN_STOCK",
  },
  pricing_tiers: [],
  images: [],
  created_at: "2026-11-22T00:00:00Z",
  updated_at: "2026-11-22T00:00:00Z",
};

const sampleOpenRfq = {
  id: "cccc3333-3333-4333-8333-333333333333",
  rfq_number: "RFQ-20261122-AB12CD34",
  buyer_id: "dddd4444-4444-4444-8444-444444444444",
  buyer_company_name: "Lahore Retail Group",
  buyer_city: "Lahore",
  supplier_id: "bbbb2222-2222-4222-8222-222222222222",
  supplier_company_name: "Indus Hardware Supply",
  supplier_city: "Karachi",
  product_id: sampleProduct.id,
  product_name_snapshot: sampleProduct.name,
  product_sku_snapshot: sampleProduct.sku,
  unit_of_measure_snapshot: "unit",
  requested_quantity: 50,
  target_unit_price_pkr: "23000.00",
  currency: "PKR",
  requirements: "Need 50 laptops with custom corporate imaging and pallet delivery.",
  delivery_city: "Lahore",
  delivery_address: null,
  required_delivery_date: "2026-12-15",
  status: "OPEN",
  status_reason: null,
  closed_at: null,
  created_at: "2026-11-22T00:00:00Z",
  updated_at: "2026-11-22T00:00:00Z",
};

describe("Stage 3A RFQ UI Workflows", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("allows Buyer to submit an RFQ from ProductDetailPage", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (input, init) => {
        const url = String(input);
        const method = init?.method || "GET";
        if (url.endsWith("/auth/me")) {
          return mockJsonResponse({
            id: "u-buyer",
            email: "buyer@lahore.com",
            full_name: "Bilal Ahmed",
            role: "BUYER",
            is_active: true,
            created_at: "2026-11-22T00:00:00Z",
            last_login_at: null,
          });
        }
        if (url.includes(`/marketplace/products/${sampleProduct.id}/calculate-price`)) {
          return mockJsonResponse({
            product_id: sampleProduct.id,
            quantity: 10,
            unit_price_pkr: "25000.00",
            total_amount_pkr: "250000.00",
            currency: "PKR",
            applied_tier_id: null,
            applied_tier_label: "Base Wholesale Price",
            base_price_pkr: "25000.00",
            savings_pkr: "0.00",
            available_stock: 200,
          });
        }
        if (url.endsWith(`/marketplace/products/${sampleProduct.id}`)) {
          return mockJsonResponse(sampleProduct);
        }
        if (url.endsWith("/buyer/rfqs") && method === "POST") {
          return mockJsonResponse(sampleOpenRfq, 201);
        }
        return mockJsonResponse({ detail: "Unhandled mock" }, 404);
      });

    const user = userEvent.setup();
    renderApp([`/marketplace/products/${sampleProduct.id}`]);

    await waitFor(() => {
      expect(
        screen.getByText(/Request Bulk Quotation \(RFQ\)/i)
      ).toBeInTheDocument();
    });

    await user.clear(screen.getByLabelText(/RFQ Quantity/i));
    await user.type(screen.getByLabelText(/RFQ Quantity/i), "50");
    await user.type(
      screen.getByLabelText(/Target Unit Price/i),
      "23000.00"
    );
    await user.type(screen.getByLabelText(/Delivery City/i), "Lahore");
    await user.type(
      screen.getByLabelText(/Specifications & Delivery Requirements/i),
      "Need 50 laptops with custom corporate imaging and pallet delivery."
    );
    await user.click(screen.getByRole("button", { name: /^Submit RFQ$/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/RFQ-20261122-AB12CD34 submitted with status OPEN/i)
      ).toBeInTheDocument();
    });

    expect(
      fetchSpy.mock.calls.some(
        ([url, init]) =>
          String(url).endsWith("/buyer/rfqs") && init?.method === "POST"
      )
    ).toBe(true);
  });

  it("allows Buyer to view and cancel an OPEN RFQ on BuyerRfqsPage", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    let currentRfq = { ...sampleOpenRfq };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || "GET";
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-buyer",
          email: "buyer@lahore.com",
          full_name: "Bilal Ahmed",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.includes(`/buyer/rfqs/${sampleOpenRfq.id}/cancel`) && method === "POST") {
        currentRfq = {
          ...currentRfq,
          status: "CANCELLED",
          status_reason: "Budget revised",
          closed_at: "2026-11-22T01:00:00Z",
        };
        return mockJsonResponse(currentRfq);
      }
      if (url.includes("/buyer/rfqs") && method === "GET") {
        return mockJsonResponse({
          items: [currentRfq],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        });
      }
      return mockJsonResponse({ detail: "Unhandled mock" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/buyer/rfqs"]);

    await waitFor(() => {
      expect(screen.getByText("RFQ-20261122-AB12CD34")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Cancel RFQ/i }));
    await user.type(
      screen.getByLabelText(/Cancellation Reason/i),
      "Budget revised"
    );
    await user.click(
      screen.getByRole("button", { name: /Confirm Cancellation/i })
    );

    await waitFor(() => {
      expect(
        screen.getByText(/RFQ RFQ-20261122-AB12CD34 has been cancelled/i)
      ).toBeInTheDocument();
    });
    expect(screen.getByText("CANCELLED")).toBeInTheDocument();
    expect(screen.getByText(/Budget revised/i)).toBeInTheDocument();
  });

  it("allows Supplier to view and decline an incoming OPEN RFQ on SupplierRfqsPage", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "supplier-token");
    let currentRfq = { ...sampleOpenRfq };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || "GET";
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-supplier",
          email: "rep@indus.com",
          full_name: "Sara Tariq",
          role: "SUPPLIER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (
        url.includes(`/supplier/rfqs/${sampleOpenRfq.id}/decline`) &&
        method === "POST"
      ) {
        currentRfq = {
          ...currentRfq,
          status: "DECLINED",
          status_reason: "Lead time too short",
          closed_at: "2026-11-22T01:05:00Z",
        };
        return mockJsonResponse(currentRfq);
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
      return mockJsonResponse({ detail: "Unhandled mock" }, 404);
    });

    const user = userEvent.setup();
    renderApp(["/supplier/rfqs"]);

    await waitFor(() => {
      expect(screen.getByText("RFQ-20261122-AB12CD34")).toBeInTheDocument();
      expect(screen.getByText(/Lahore Retail Group/i)).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Decline RFQ/i }));
    await user.type(
      screen.getByLabelText(/Decline Reason/i),
      "Lead time too short"
    );
    await user.click(screen.getByRole("button", { name: /Confirm Decline/i }));

    await waitFor(() => {
      expect(
        screen.getByText(/RFQ RFQ-20261122-AB12CD34 has been declined/i)
      ).toBeInTheDocument();
    });
    expect(screen.getByText("DECLINED")).toBeInTheDocument();
    expect(screen.getByText(/Lead time too short/i)).toBeInTheDocument();
  });

  it("blocks Buyer from accessing Supplier RFQ page via ProtectedRoute", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      if (String(input).endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-buyer",
          email: "buyer@lahore.com",
          full_name: "Bilal Ahmed",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      return mockJsonResponse({ detail: "Not Found" }, 404);
    });

    renderApp(["/supplier/rfqs"]);
    await waitFor(() => {
      expect(screen.getByText(/Access Restricted/i)).toBeInTheDocument();
    });
  });

  it("parses scientific notation RFQ quantity 1e2 as 100 and rejects decimals/overflow", async () => {
    window.localStorage.setItem("nexusb2b_access_token", "buyer-token");
    const submittedBodies: Array<Record<string, unknown>> = [];

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      const method = init?.method || "GET";
      if (url.endsWith("/auth/me")) {
        return mockJsonResponse({
          id: "u-buyer",
          email: "buyer@lahore.com",
          full_name: "Bilal Ahmed",
          role: "BUYER",
          is_active: true,
          created_at: "2026-11-22T00:00:00Z",
          last_login_at: null,
        });
      }
      if (url.includes(`/marketplace/products/${sampleProduct.id}/calculate-price`)) {
        return mockJsonResponse({
          product_id: sampleProduct.id,
          quantity: 10,
          unit_price_pkr: "25000.00",
          total_amount_pkr: "250000.00",
          currency: "PKR",
          applied_tier_id: null,
          applied_tier_label: "Base Wholesale Price",
          base_price_pkr: "25000.00",
          savings_pkr: "0.00",
          available_stock: 200,
        });
      }
      if (url.endsWith(`/marketplace/products/${sampleProduct.id}`)) {
        return mockJsonResponse(sampleProduct);
      }
      if (url.endsWith("/buyer/rfqs") && method === "POST") {
        submittedBodies.push(JSON.parse(String(init?.body || "{}")));
        return mockJsonResponse({ ...sampleOpenRfq, requested_quantity: 100 }, 201);
      }
      return mockJsonResponse({ detail: "Unhandled mock" }, 404);
    });

    const user = userEvent.setup();
    renderApp([`/marketplace/products/${sampleProduct.id}`]);

    const qtyInput = await screen.findByLabelText<HTMLInputElement>(/RFQ Quantity/i);
    const reqInput = screen.getByLabelText(/Specifications & Delivery Requirements/i);
    fireEvent.change(reqInput, {
      target: { value: "Need 100 enterprise laptops for corporate rollout." },
    });

    // Decimal should be rejected cleanly without API submission
    fireEvent.change(qtyInput, { target: { value: "10.5" } });
    fireEvent.submit(qtyInput.closest("form")!);
    expect(
      await screen.findByText(/whole number/i)
    ).toBeInTheDocument();
    expect(submittedBodies).toHaveLength(0);

    // Above API upper bound (10,000,000) should be rejected cleanly
    fireEvent.change(qtyInput, { target: { value: "10000001" } });
    fireEvent.submit(qtyInput.closest("form")!);
    expect(
      await screen.findByText(/cannot exceed 10,000,000/i)
    ).toBeInTheDocument();
    expect(submittedBodies).toHaveLength(0);

    // Scientific notation 1e2 must parse accurately to 100 (never silently truncated to 1)
    fireEvent.change(qtyInput, { target: { value: "1e2" } });
    await user.click(screen.getByRole("button", { name: /^Submit RFQ$/i }));

    await waitFor(() => {
      expect(submittedBodies).toHaveLength(1);
    });
    expect(submittedBodies[0].requested_quantity).toBe(100);
  });

  it.each([
    ["BUYER", "/buyer/rfqs", "/buyer/rfqs"] as const,
    ["SUPPLIER", "/supplier/rfqs", "/supplier/rfqs"] as const,
  ])(
    "supports Next/Previous pagination on %s RFQs page",
    async (role, routePath, apiPath) => {
      window.localStorage.setItem("nexusb2b_access_token", "role-token");
      const page1Item = { ...sampleOpenRfq, id: "p1", rfq_number: "RFQ-PAGE-1" };
      const page2Item = { ...sampleOpenRfq, id: "p2", rfq_number: "RFQ-PAGE-2" };

      vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
        const url = String(input);
        if (url.endsWith("/auth/me")) {
          return mockJsonResponse({
            id: `u-${role.toLowerCase()}`,
            email: `${role.toLowerCase()}@example.com`,
            full_name: "Test User",
            role,
            is_active: true,
            created_at: "2026-11-22T00:00:00Z",
            last_login_at: null,
          });
        }
        if (url.includes(apiPath)) {
          const isPage2 = url.includes("page=2");
          return mockJsonResponse({
            items: [isPage2 ? page2Item : page1Item],
            total: 51,
            page: isPage2 ? 2 : 1,
            page_size: 50,
            total_pages: 2,
          });
        }
        return mockJsonResponse({ detail: "Not Found" }, 404);
      });

      const user = userEvent.setup();
      renderApp([routePath]);

      expect(await screen.findByText("RFQ-PAGE-1")).toBeInTheDocument();
      const prevBtn = screen.getByRole("button", { name: /previous/i });
      const nextBtn = screen.getByRole("button", { name: /next/i });
      expect(prevBtn).toBeDisabled();
      expect(nextBtn).toBeEnabled();

      await user.click(nextBtn);
      expect(await screen.findByText("RFQ-PAGE-2")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /next/i })).toBeDisabled();

      await user.click(screen.getByRole("button", { name: /previous/i }));
      expect(await screen.findByText("RFQ-PAGE-1")).toBeInTheDocument();
    }
  );

  it.each([
    ["BUYER", "/buyer/rfqs", "/buyer/rfqs"] as const,
    ["SUPPLIER", "/supplier/rfqs", "/supplier/rfqs"] as const,
  ])(
    "ignores stale out-of-order filter responses on %s RFQs page",
    async (role, routePath, apiPath) => {
      window.localStorage.setItem("nexusb2b_access_token", "role-token");
      let resolveStale!: (res: Response) => void;
      const stalePromise = new Promise<Response>((resolve) => {
        resolveStale = resolve;
      });

      const staleItem = { ...sampleOpenRfq, id: "stale-1", rfq_number: "RFQ-STALE-OLD", status: "OPEN" };
      const freshItem = { ...sampleOpenRfq, id: "fresh-2", rfq_number: "RFQ-FRESH-CANCELLED", status: "CANCELLED" };

      vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
        const url = String(input);
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(
            mockJsonResponse({
              id: `u-${role.toLowerCase()}`,
              email: `${role.toLowerCase()}@example.com`,
              full_name: "Test User",
              role,
              is_active: true,
              created_at: "2026-11-22T00:00:00Z",
              last_login_at: null,
            })
          );
        }
        if (url.includes(apiPath) && url.includes("status=CANCELLED")) {
          return Promise.resolve(
            mockJsonResponse({
              items: [freshItem],
              total: 1,
              page: 1,
              page_size: 50,
              total_pages: 1,
            })
          );
        }
        if (url.includes(apiPath)) {
          return stalePromise;
        }
        return Promise.resolve(mockJsonResponse({ detail: "Not Found" }, 404));
      });

      const user = userEvent.setup();
      renderApp([routePath]);

      const cancelledBtn = await screen.findByRole("button", { name: /^Cancelled$/i });
      await user.click(cancelledBtn);

      expect(await screen.findByText("RFQ-FRESH-CANCELLED")).toBeInTheDocument();

      // Now resolve the slower initial request AFTER the newer filter already rendered
      await act(async () => {
        resolveStale(
          mockJsonResponse({
            items: [staleItem],
            total: 1,
            page: 1,
            page_size: 50,
            total_pages: 1,
          })
        );
      });

      expect(screen.getByText("RFQ-FRESH-CANCELLED")).toBeInTheDocument();
      expect(screen.queryByText("RFQ-STALE-OLD")).not.toBeInTheDocument();
    }
  );

  it.each([
    ["BUYER", "/buyer/rfqs", "/buyer/rfqs", "Cancel RFQ", "Confirm Cancellation", "cancel"] as const,
    ["SUPPLIER", "/supplier/rfqs", "/supplier/rfqs", "Decline RFQ", "Confirm Decline", "decline"] as const,
  ])(
    "displays action error without corrupting the active filter view on %s RFQs page",
    async (role, routePath, apiPath, startLabel, confirmLabel, actionPath) => {
      window.localStorage.setItem("nexusb2b_access_token", "role-token");
      const openItem = { ...sampleOpenRfq, id: "rfq-open-1", rfq_number: "RFQ-OPEN-1", status: "OPEN" };
      const declinedItem = { ...sampleOpenRfq, id: "rfq-dec-2", rfq_number: "RFQ-DEC-2", status: "DECLINED" };
      let rejectAction!: (err: Error) => void;
      const pendingAction = new Promise<Response>((_resolve, reject) => {
        rejectAction = reject;
      });

      vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
        const url = String(input);
        const method = init?.method || "GET";
        if (url.endsWith("/auth/me")) {
          return Promise.resolve(
            mockJsonResponse({
              id: `u-${role.toLowerCase()}`,
              email: `${role.toLowerCase()}@example.com`,
              full_name: "Test User",
              role,
              is_active: true,
              created_at: "2026-11-22T00:00:00Z",
              last_login_at: null,
            })
          );
        }
        if (url.includes(`/${actionPath}`) && method === "POST") {
          return pendingAction;
        }
        if (url.includes(apiPath)) {
          const isDeclined = url.includes("status=DECLINED");
          return Promise.resolve(
            mockJsonResponse({
              items: [isDeclined ? declinedItem : openItem],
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
      renderApp([routePath]);

      await user.click(await screen.findByRole("button", { name: startLabel }));
      await user.click(screen.getByRole("button", { name: confirmLabel }));
      await user.click(screen.getByRole("button", { name: /^Declined$/i }));
      expect(await screen.findByText("RFQ-DEC-2")).toBeInTheDocument();

      await act(async () => {
        rejectAction(new Error("Network error during action"));
      });

      expect(await screen.findByRole("alert")).toBeInTheDocument();
      expect(screen.getByText("RFQ-DEC-2")).toBeInTheDocument();
      expect(screen.queryByText("RFQ-OPEN-1")).not.toBeInTheDocument();
    }
  );
});
