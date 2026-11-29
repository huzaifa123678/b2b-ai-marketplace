import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api, ApiError } from "../lib/api";
import { BuyerOrdersPage } from "../pages/BuyerOrdersPage";
import { SupplierOrdersPage } from "../pages/SupplierOrdersPage";
import type { OrderDetail, PaginatedOrderResponse } from "../types/order";

function makeOrder(overrides: Partial<OrderDetail> = {}): OrderDetail {
  return {
    id: "ord-1",
    order_number: "ORD-20261128-AA11BB22",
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

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

const pages = [
  {
    label: "buyer",
    Page: BuyerOrdersPage,
    method: "getBuyerOrders" as const,
    empty: "No orders found",
  },
  {
    label: "supplier",
    Page: SupplierOrdersPage,
    method: "getSupplierOrders" as const,
    empty: "No orders received yet",
  },
];

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe("Step 4 Fix Round 1 — Order polling lifecycle and error recovery", () => {
  it.each(pages)(
    "avoids overlapping polls during a slow $label read and renders populated results",
    async ({ Page, method }) => {
      vi.useFakeTimers();
      const order = makeOrder({ order_number: "ORD-SLOW-001" });
      const read = vi.spyOn(api, method).mockImplementation(
        () =>
          new Promise((resolve) => {
            setTimeout(() => resolve(pageOf([order])), 20_000);
          })
      );

      render(
        <MemoryRouter>
          <AuthProvider>
            <Page />
          </AuthProvider>
        </MemoryRouter>
      );

      // Advance past the 15s poll interval while the initial 20s request is still active
      await act(async () => {
        await vi.advanceTimersByTimeAsync(19_000);
      });
      expect(read).toHaveBeenCalledTimes(1);

      // Let the slow request complete at 20s
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1_000);
      });
      expect(read).toHaveBeenCalledTimes(1);
      expect(screen.getByText("ORD-SLOW-001")).toBeVisible();

      // Next poll should only fire 15s after settlement (at t = 35s)
      await act(async () => {
        await vi.advanceTimersByTimeAsync(14_999);
      });
      expect(read).toHaveBeenCalledTimes(1);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(1);
      });
      expect(read).toHaveBeenCalledTimes(2);
    }
  );

  it.each(pages)(
    "recovers populated $label results after HTTP 503 when background polling succeeds",
    async ({ Page, method }) => {
      vi.useFakeTimers();
      const order = makeOrder({ order_number: "ORD-RECOVER-503" });
      const read = vi
        .spyOn(api, method)
        .mockRejectedValueOnce(new ApiError("Service temporarily unavailable", 503))
        .mockResolvedValue(pageOf([order]));

      render(
        <MemoryRouter>
          <AuthProvider>
            <Page />
          </AuthProvider>
        </MemoryRouter>
      );

      await act(async () => {});
      expect(screen.getByText("Service temporarily unavailable")).toBeVisible();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(15_000);
      });
      expect(read).toHaveBeenCalledTimes(2);
      expect(
        screen.queryByText("Service temporarily unavailable")
      ).not.toBeInTheDocument();
      expect(screen.getByText("ORD-RECOVER-503")).toBeVisible();
    }
  );

  it.each(pages)(
    "supports manual Retry during $label polling without firing duplicate requests",
    async ({ Page, method }) => {
      vi.useFakeTimers();
      const order = makeOrder({ order_number: "ORD-MANUAL-RETRY" });
      const read = vi
        .spyOn(api, method)
        .mockRejectedValueOnce(new ApiError("Gateway timeout", 503))
        .mockResolvedValue(pageOf([order]));

      render(
        <MemoryRouter>
          <AuthProvider>
            <Page />
          </AuthProvider>
        </MemoryRouter>
      );

      await act(async () => {});
      expect(screen.getByText("Gateway timeout")).toBeVisible();

      // Advance 10s (before the 15s poll), then click Retry
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10_000);
      });
      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: /^Retry$/i }));
      });
      expect(read).toHaveBeenCalledTimes(2);
      expect(screen.queryByText("Gateway timeout")).not.toBeInTheDocument();
      expect(screen.getByText("ORD-MANUAL-RETRY")).toBeVisible();

      // The old t=15s timer was cancelled; advancing 5s must NOT fire a duplicate poll
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5_000);
      });
      expect(read).toHaveBeenCalledTimes(2);

      // Advancing the remaining 10s (15s after Retry settled) fires the next poll
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10_000);
      });
      expect(read).toHaveBeenCalledTimes(3);
    }
  );

  it.each(pages)(
    "ignores outdated $label responses when filters change during an active request and never clears newer errors",
    async ({ Page, method }) => {
      const firstReq = deferred<PaginatedOrderResponse>();
      const secondReq = deferred<PaginatedOrderResponse>();

      vi.spyOn(api, method)
        .mockReturnValueOnce(firstReq.promise)
        .mockReturnValueOnce(secondReq.promise);

      render(
        <MemoryRouter>
          <AuthProvider>
            <Page />
          </AuthProvider>
        </MemoryRouter>
      );

      // Change filter while initial ALL request is still pending
      fireEvent.click(screen.getByRole("button", { name: /^Shipped$/i }));

      // Newer SHIPPED request fails first
      await act(async () => {
        secondReq.reject(new ApiError("Shipped filter failed", 503));
      });
      expect(screen.getByText("Shipped filter failed")).toBeVisible();

      // Outdated ALL request resolves later — must NOT overwrite state or clear newer error
      await act(async () => {
        firstReq.resolve(
          pageOf([makeOrder({ order_number: "ORD-STALE-ALL" })])
        );
      });
      expect(screen.getByText("Shipped filter failed")).toBeVisible();
      expect(screen.queryByText("ORD-STALE-ALL")).not.toBeInTheDocument();
    }
  );

  it("completes supplier mutation during active poll and preserves separate mutation error on 409", async () => {
    vi.useFakeTimers();
    const confirmed = makeOrder({
      id: "ord-mut",
      order_number: "ORD-MUT-001",
      status: "CONFIRMED",
    });
    const processing = makeOrder({
      id: "ord-mut",
      order_number: "ORD-MUT-001",
      status: "PROCESSING",
      processing_at: "2026-11-28T09:00:00Z",
    });

    const slowPoll = deferred<PaginatedOrderResponse>();
    const read = vi
      .spyOn(api, "getSupplierOrders")
      .mockResolvedValueOnce(pageOf([confirmed]))
      .mockReturnValueOnce(slowPoll.promise)
      .mockResolvedValueOnce(pageOf([processing]))
      .mockResolvedValue(pageOf([processing]));

    vi.spyOn(api, "processSupplierOrder").mockResolvedValueOnce(processing);

    render(
      <MemoryRouter>
        <AuthProvider>
          <SupplierOrdersPage />
        </AuthProvider>
      </MemoryRouter>
    );

    await act(async () => {});
    expect(screen.getByText("ORD-MUT-001")).toBeVisible();

    // Trigger background poll at 15s (stays in flight)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000);
    });
    expect(read).toHaveBeenCalledTimes(2);

    // Supplier starts processing while poll #2 is still in flight
    await act(async () => {
      fireEvent.click(
        screen.getByRole("button", { name: /Start Processing/i })
      );
    });
    expect(read).toHaveBeenCalledTimes(3);
    expect(
      screen.getByRole("button", { name: /Record Shipment & Mark Shipped/i })
    ).toBeVisible();

    // Stale poll #2 resolves with old CONFIRMED state — must NOT revert PROCESSING state
    await act(async () => {
      slowPoll.resolve(pageOf([confirmed]));
    });
    expect(
      screen.getByRole("button", { name: /Record Shipment & Mark Shipped/i })
    ).toBeVisible();
    expect(
      screen.queryByRole("button", { name: /Start Processing/i })
    ).not.toBeInTheDocument();
  });

  it("preserves buyer 409 mutation error separately when subsequent polling succeeds", async () => {
    vi.useFakeTimers();
    const confirmed = makeOrder({
      id: "ord-conflict",
      order_number: "ORD-CONFLICT-1",
      status: "CONFIRMED",
    });
    const processing = makeOrder({
      id: "ord-conflict",
      order_number: "ORD-CONFLICT-1",
      status: "PROCESSING",
    });

    const read = vi
      .spyOn(api, "getBuyerOrders")
      .mockResolvedValueOnce(pageOf([confirmed]))
      .mockResolvedValue(pageOf([processing]));

    vi.spyOn(api, "cancelBuyerOrder").mockRejectedValueOnce(
      new ApiError("Order is already processing and cannot be cancelled.", 409)
    );

    render(
      <MemoryRouter>
        <AuthProvider>
          <BuyerOrdersPage />
        </AuthProvider>
      </MemoryRouter>
    );

    await act(async () => {});
    fireEvent.click(screen.getByRole("button", { name: /^Cancel Order$/i }));
    await act(async () => {
      fireEvent.click(
        screen.getByRole("button", { name: /Confirm Order Cancellation/i })
      );
    });

    expect(
      screen.getByText("Order is already processing and cannot be cancelled.")
    ).toBeVisible();
    expect(
      screen.queryByRole("button", { name: /^Cancel Order$/i })
    ).not.toBeInTheDocument();

    // Subsequent background poll succeeds — mutation error must remain preserved
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000);
    });
    expect(read).toHaveBeenCalledTimes(3);
    expect(
      screen.getByText("Order is already processing and cannot be cancelled.")
    ).toBeVisible();
  });

  it.each(pages)(
    "cleans up timers and pending requests when $label page unmounts",
    async ({ Page, method }) => {
      vi.useFakeTimers();
      const read = vi
        .spyOn(api, method)
        .mockResolvedValue(pageOf([]));

      const { unmount } = render(
        <MemoryRouter>
          <AuthProvider>
            <Page />
          </AuthProvider>
        </MemoryRouter>
      );

      await act(async () => {});
      expect(read).toHaveBeenCalledTimes(1);

      unmount();

      // Advance well past poll and timeout intervals — zero additional calls
      await act(async () => {
        await vi.advanceTimersByTimeAsync(120_000);
      });
      expect(read).toHaveBeenCalledTimes(1);
    }
  );

  it.each(pages)(
    "times out a stalled $label request after bounded timeout and recovers on next poll",
    async ({ Page, method }) => {
      vi.useFakeTimers();
      const recovered = makeOrder({ order_number: "ORD-AFTER-TIMEOUT" });
      const read = vi
        .spyOn(api, method)
        .mockImplementationOnce(() => new Promise(() => {}))
        .mockResolvedValue(pageOf([recovered]));

      render(
        <MemoryRouter>
          <AuthProvider>
            <Page />
          </AuthProvider>
        </MemoryRouter>
      );

      // Still loading before the 30s timeout; no overlapping poll fires at 15s
      await act(async () => {
        await vi.advanceTimersByTimeAsync(29_000);
      });
      expect(read).toHaveBeenCalledTimes(1);
      expect(screen.queryByRole("button", { name: /^Retry$/i })).not.toBeInTheDocument();

      // At 30s, bounded timeout settles loading state and surfaces retryable error
      await act(async () => {
        await vi.advanceTimersByTimeAsync(1_000);
      });
      expect(screen.getByText(/Request timed out/i)).toBeVisible();
      expect(screen.getByRole("button", { name: /^Retry$/i })).toBeVisible();

      // 15s after timeout settlement, automatic polling recovers and clears the timeout error
      await act(async () => {
        await vi.advanceTimersByTimeAsync(15_000);
      });
      expect(read).toHaveBeenCalledTimes(2);
      expect(screen.queryByText(/Request timed out/i)).not.toBeInTheDocument();
      expect(screen.getByText("ORD-AFTER-TIMEOUT")).toBeVisible();
    }
  );
});
