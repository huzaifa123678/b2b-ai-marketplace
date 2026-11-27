import { StrictMode } from "react";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api } from "../lib/api";
import { BuyerOrdersPage } from "../pages/BuyerOrdersPage";
import { SupplierOrdersPage } from "../pages/SupplierOrdersPage";
import type { OrderDetail, PaginatedOrderResponse } from "../types/order";

function makeOrder(overrides: Partial<OrderDetail> = {}): OrderDetail {
  return {
    id: "ord-1",
    order_number: "ORD-20261128-CANCEL01",
    quotation_id: "q-1",
    quotation_number: "QT-20261128-0001",
    rfq_id: "r-1",
    rfq_number: "RFQ-20261128-0001",
    buyer_id: "b-1",
    buyer_company_name: "Atlas Procurement Ltd",
    buyer_city: "Lahore",
    buyer_phone: "+92-300-1112233",
    supplier_id: "s-1",
    supplier_company_name: "Indus Tech Supply",
    supplier_city: "Karachi",
    supplier_phone: "+92-321-4445566",
    supplier_contact_email: "sales@industech.pk",
    product_id: "p-1",
    inventory_record_id: "inv-1",
    product_name_snapshot: "Enterprise Rack Switch 24P",
    product_sku_snapshot: "SW-24P-01",
    unit_of_measure_snapshot: "units",
    ordered_quantity: 10,
    unit_price_pkr: "24000.00",
    total_price_pkr: "240000.00",
    currency: "PKR",
    delivery_lead_time_days: 5,
    delivery_city: "Lahore",
    delivery_address: "Plot 14, Industrial Estate",
    buyer_notes: "Deliver to Dock B",
    reserved_quantity: 10,
    reservation_status: "RESERVED",
    reserved_at: "2026-11-28T08:00:00Z",
    reservation_released_at: null,
    status: "CONFIRMED",
    confirmed_at: "2026-11-28T08:00:00Z",
    processing_at: null,
    shipped_at: null,
    delivered_at: null,
    carrier_name: null,
    tracking_number: null,
    shipment_notes: null,
    cancelled_at: null,
    cancelled_by_role: null,
    cancellation_reason: null,
    status_history: [
      {
        id: "ev-1",
        from_status: null,
        to_status: "CONFIRMED",
        actor_role: "BUYER",
        note: "Bulk order placed and confirmed.",
        carrier_name: null,
        tracking_number: null,
        created_at: "2026-11-28T08:00:00Z",
      },
    ],
    created_at: "2026-11-28T08:00:00Z",
    updated_at: "2026-11-28T08:00:00Z",
    ...overrides,
  };
}

function pageOf(items: OrderDetail[]): PaginatedOrderResponse {
  return {
    items,
    total: items.length,
    page: 1,
    page_size: 20,
    total_pages: 1,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function pendingAbortableFetch(onAbort?: () => void) {
  return (_input: RequestInfo | URL, init?: RequestInit) =>
    new Promise<Response>((_resolve, reject) => {
      const signal = init?.signal;
      if (signal) {
        if (signal.aborted) {
          onAbort?.();
          reject(new DOMException("Aborted", "AbortError"));
          return;
        }
        signal.addEventListener(
          "abort",
          () => {
            onAbort?.();
            reject(new DOMException("Aborted", "AbortError"));
          },
          { once: true }
        );
      }
    });
}

const pages = [
  {
    label: "buyer",
    Page: BuyerOrdersPage,
    listPath: "/buyer/orders",
    detailPattern: "/buyer/orders/:orderId",
    detailPath: "/buyer/orders/ord-1",
    empty: "No orders found",
  },
  {
    label: "supplier",
    Page: SupplierOrdersPage,
    listPath: "/supplier/orders",
    detailPattern: "/supplier/orders/:orderId",
    detailPath: "/supplier/orders/ord-1",
    empty: "No orders received yet",
  },
] as const;

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("Step 4 Fix Round 2 — AbortController / AbortSignal cancellation invariants", () => {
  it.each(pages)(
    "cancels stalled response-body reading on timeout and recovers on next $label poll",
    async ({ Page }) => {
      vi.useFakeTimers();
      const bodyCancelSpy = vi.fn().mockResolvedValue(undefined);
      const recovered = makeOrder({ order_number: "ORD-BODY-RECOVERED" });
      let callCount = 0;

      vi.spyOn(globalThis, "fetch").mockImplementation(() => {
        callCount += 1;
        if (callCount === 1) {
          // Headers resolve immediately, but response.json() hangs forever
          const hangingResponse = {
            ok: true,
            status: 200,
            headers: new Headers({ "content-type": "application/json" }),
            body: { cancel: bodyCancelSpy },
            json: () => new Promise(() => {}),
          } as unknown as Response;
          return Promise.resolve(hangingResponse);
        }
        return Promise.resolve(jsonResponse(pageOf([recovered])));
      });

      render(
        <MemoryRouter>
          <AuthProvider>
            <Page />
          </AuthProvider>
        </MemoryRouter>
      );

      // Timeout fires at 30s, aborting body read and showing retryable timeout error
      await act(async () => {
        await vi.advanceTimersByTimeAsync(30_000);
      });
      expect(bodyCancelSpy).toHaveBeenCalledTimes(1);
      expect(screen.getByText(/Request timed out/i)).toBeVisible();

      // 15s later, automatic poll succeeds and clears timeout error
      await act(async () => {
        await vi.advanceTimersByTimeAsync(15_000);
      });
      expect(screen.queryByText(/Request timed out/i)).not.toBeInTheDocument();
      expect(screen.getByText("ORD-BODY-RECOVERED")).toBeVisible();
    }
  );

  it.each(pages)(
    "aborts superseded $label read when filters change without showing misleading abort errors",
    async ({ Page }) => {
      let firstAborted = false;
      const shipped = makeOrder({
        order_number: "ORD-SHIPPED-ONLY",
        status: "SHIPPED",
      });
      let callIndex = 0;

      vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
        callIndex += 1;
        if (callIndex === 1) {
          return pendingAbortableFetch(() => {
            firstAborted = true;
          })(input, init);
        }
        return Promise.resolve(jsonResponse(pageOf([shipped])));
      });

      render(
        <MemoryRouter>
          <AuthProvider>
            <Page />
          </AuthProvider>
        </MemoryRouter>
      );

      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: /^Shipped$/i }));
      });

      expect(firstAborted).toBe(true);
      expect(screen.getByText("ORD-SHIPPED-ONLY")).toBeVisible();
      expect(
        screen.queryByText(/Unable to reach the server/i)
      ).not.toBeInTheDocument();
      expect(screen.queryByText(/Aborted/i)).not.toBeInTheDocument();
    }
  );

  it.each(pages)(
    "aborts active single-order $label read on component unmount",
    async ({ Page, detailPattern, detailPath }) => {
      let aborted = false;
      vi.spyOn(globalThis, "fetch").mockImplementation(
        pendingAbortableFetch(() => {
          aborted = true;
        })
      );

      const { unmount } = render(
        <MemoryRouter initialEntries={[detailPath]}>
          <AuthProvider>
            <Routes>
              <Route path={detailPattern} element={<Page />} />
            </Routes>
          </AuthProvider>
        </MemoryRouter>
      );

      expect(aborted).toBe(false);
      unmount();
      expect(aborted).toBe(true);
    }
  );

  it.each(pages)(
    "aborts first mount fetch under React StrictMode and keeps single-flight polling on $label orders",
    async ({ Page, empty }) => {
      vi.useFakeTimers();
      let abortedCount = 0;
      let fetchCalls = 0;

      vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
        fetchCalls += 1;
        if (fetchCalls === 1) {
          return pendingAbortableFetch(() => {
            abortedCount += 1;
          })(input, init);
        }
        return Promise.resolve(jsonResponse(pageOf([])));
      });

      render(
        <StrictMode>
          <MemoryRouter>
            <AuthProvider>
              <Page />
            </AuthProvider>
          </MemoryRouter>
        </StrictMode>
      );

      await act(async () => {});
      expect(abortedCount).toBe(1);
      expect(screen.getByText(empty)).toBeVisible();

      const callsAfterMount = fetchCalls;
      await act(async () => {
        await vi.advanceTimersByTimeAsync(15_000);
      });
      expect(fetchCalls).toBe(callsAfterMount + 1);
    }
  );

  it("aborts in-flight poll on manual Retry and recovers without cancelling write operations", async () => {
    vi.useFakeTimers();
    const confirmed = makeOrder({
      id: "ord-write",
      order_number: "ORD-WRITE-SAFE",
      status: "CONFIRMED",
    });
    const processing = makeOrder({
      id: "ord-write",
      order_number: "ORD-WRITE-SAFE",
      status: "PROCESSING",
    });

    let pollAborted = false;
    let writeSignal: AbortSignal | null | undefined = null;
    let getCount = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = String(input);
      const method = (init?.method || "GET").toUpperCase();
      if (method === "POST" && url.includes("/process")) {
        writeSignal = init?.signal;
        return Promise.resolve(jsonResponse(processing));
      }
      getCount += 1;
      if (getCount === 1) {
        return Promise.resolve(jsonResponse(pageOf([confirmed])));
      }
      if (getCount === 2) {
        return pendingAbortableFetch(() => {
          pollAborted = true;
        })(input, init);
      }
      return Promise.resolve(jsonResponse(pageOf([processing])));
    });

    render(
      <MemoryRouter>
        <AuthProvider>
          <SupplierOrdersPage />
        </AuthProvider>
      </MemoryRouter>
    );

    await act(async () => {});
    expect(screen.getByText("ORD-WRITE-SAFE")).toBeVisible();

    // Advance 15s to start background poll #2 (remains pending)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000);
    });
    expect(getCount).toBe(2);
    expect(pollAborted).toBe(false);

    // Execute mutation while poll #2 is in flight
    await act(async () => {
      fireEvent.click(
        screen.getByRole("button", { name: /Start Processing/i })
      );
    });

    // Write POST must NOT be attached to the read AbortSignal; post-mutation refresh aborts poll #2
    expect(writeSignal).toBeUndefined();
    expect(pollAborted).toBe(true);
    expect(
      screen.getByRole("button", { name: /Record Shipment & Mark Shipped/i })
    ).toBeVisible();
  });

  it("supports direct optional signal parameter on order read API methods", async () => {
    const controller = new AbortController();
    let seenSignal: AbortSignal | null | undefined;
    vi.spyOn(globalThis, "fetch").mockImplementation((_input, init) => {
      seenSignal = init?.signal;
      return Promise.resolve(jsonResponse(pageOf([])));
    });

    await api.getBuyerOrders({ page: 1 }, { signal: controller.signal });
    expect(seenSignal).toBe(controller.signal);

    await api.getSupplierOrders({ page: 1 }, { signal: controller.signal });
    expect(seenSignal).toBe(controller.signal);
  });
});
