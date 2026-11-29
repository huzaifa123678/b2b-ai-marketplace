import { act, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { BuyerOrdersPage } from "../pages/BuyerOrdersPage";
import { SupplierOrdersPage } from "../pages/SupplierOrdersPage";

const pages = [
  { label: "buyer", Page: BuyerOrdersPage },
  { label: "supplier", Page: SupplierOrdersPage },
] as const;

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it.each(pages)(
  "aborts timed-out $label order network requests so repeated timeouts cannot accumulate pending fetches",
  async ({ Page }) => {
    vi.useFakeTimers();
    let activePendingFetches = 0;
    let maxConcurrentPendingFetches = 0;
    let abortedCount = 0;

    vi.spyOn(globalThis, "fetch").mockImplementation((_input, init) => {
      activePendingFetches += 1;
      maxConcurrentPendingFetches = Math.max(
        maxConcurrentPendingFetches,
        activePendingFetches
      );
      return new Promise((_resolve, reject) => {
        const signal = init?.signal;
        if (signal) {
          signal.addEventListener(
            "abort",
            () => {
              abortedCount += 1;
              activePendingFetches -= 1;
              reject(new DOMException("Aborted", "AbortError"));
            },
            { once: true }
          );
        }
      });
    });

    const { unmount } = render(
      <MemoryRouter>
        <AuthProvider>
          <Page />
        </AuthProvider>
      </MemoryRouter>
    );

    // Advance across 3 full timeout+poll cycles: 0->30s (timeout 1), 45s->75s (timeout 2), 90s->120s (timeout 3)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(121_000);
    });

    expect(screen.getByText(/Request timed out/i)).toBeVisible();
    unmount();

    // Each timed-out request must be cancelled via AbortSignal; no unbounded pending fetches may accumulate
    expect(abortedCount).toBeGreaterThanOrEqual(3);
    expect(maxConcurrentPendingFetches).toBe(1);
    expect(activePendingFetches).toBe(0);
  }
);
