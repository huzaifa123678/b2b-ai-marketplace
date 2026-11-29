import { act, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api, ApiError } from "../lib/api";
import { BuyerOrdersPage } from "../pages/BuyerOrdersPage";
import { SupplierOrdersPage } from "../pages/SupplierOrdersPage";

const emptyPage = { items: [], total: 0, page: 1, page_size: 20, total_pages: 1 };
const pages = [
  { label: "buyer", Page: BuyerOrdersPage, method: "getBuyerOrders", empty: "No orders found" },
  { label: "supplier", Page: SupplierOrdersPage, method: "getSupplierOrders", empty: "No orders received yet" },
] as const;

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

it.each(pages)("shows the recovered $label order view after polling succeeds", async ({ Page, method, empty }) => {
  vi.useFakeTimers();
  const read = vi.spyOn(api, method)
    .mockRejectedValueOnce(new ApiError("Orders temporarily unavailable", 503))
    .mockResolvedValue(emptyPage);

  render(<MemoryRouter><AuthProvider><Page /></AuthProvider></MemoryRouter>);
  await act(async () => {});
  expect(screen.getByText("Orders temporarily unavailable")).toBeVisible();

  await act(async () => { await vi.advanceTimersByTimeAsync(15_000); });
  expect(read).toHaveBeenCalledTimes(2);
  expect(screen.queryByText("Orders temporarily unavailable")).not.toBeInTheDocument();
  expect(screen.getByText(empty)).toBeVisible();
});

it.each(pages)("lets a slow $label order read complete while polling", async ({ Page, method, empty }) => {
  vi.useFakeTimers();
  const completed = vi.fn();
  vi.spyOn(api, method).mockImplementation(() => new Promise(resolve => {
    setTimeout(() => {
      completed();
      resolve(emptyPage);
    }, 16_000);
  }));

  render(<MemoryRouter><AuthProvider><Page /></AuthProvider></MemoryRouter>);
  await act(async () => { await vi.advanceTimersByTimeAsync(46_000); });
  expect(completed).toHaveBeenCalled();
  expect(screen.getByText(empty)).toBeVisible();
});
