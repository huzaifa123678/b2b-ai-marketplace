import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api } from "../lib/api";
import { BuyerRfqsPage } from "../pages/BuyerRfqsPage";
import { SupplierRfqsPage } from "../pages/SupplierRfqsPage";
import type { RFQDetail } from "../types/rfq";

afterEach(() => vi.restoreAllMocks());

describe.each([
  ["buyer", BuyerRfqsPage, "getBuyerRfqs", "cancelBuyerRfq", "Cancel RFQ", "Confirm Cancellation"],
  ["supplier", SupplierRfqsPage, "getSupplierRfqs", "declineSupplierRfq", "Decline RFQ", "Confirm Decline"],
] as const)("%s RFQ mutation timing", (_role, Page, load, mutate, start, confirm) => {
  // Remove the expected-failure marker when action completion refreshes the current view.
  it.fails("keeps the current status results when an action from the previous view finishes", async () => {
    const first = {
      id: "synthetic-open",
      rfq_number: "Synthetic open RFQ",
      product_name_snapshot: "Audit fixture",
      status: "OPEN",
      requested_quantity: 10,
      unit_of_measure_snapshot: "unit",
    } as RFQDetail;
    const selected = { ...first, id: "synthetic-declined", rfq_number: "Synthetic declined RFQ", status: "DECLINED" } satisfies RFQDetail;
    const completed = {
      ...first,
      status: mutate === "cancelBuyerRfq" ? "CANCELLED" : "DECLINED",
    } satisfies RFQDetail;
    const unrelated = { ...first, id: "synthetic-other", rfq_number: "Synthetic other open RFQ" };
    let actionFinished = false;
    let finish!: (value: RFQDetail) => void;
    const inProgress = new Promise<RFQDetail>((resolve) => { finish = resolve; });
    vi.spyOn(api, mutate).mockReturnValue(inProgress);
    vi.spyOn(api, load).mockImplementation(async (query) => ({
      items: query?.status === "DECLINED"
        ? [selected, ...(actionFinished && completed.status === "DECLINED" ? [completed] : [])]
        : actionFinished ? [selected, completed, unrelated] : [first],
      page: 1, page_size: 50, total: 1, total_pages: 1,
    }));

    render(<MemoryRouter><AuthProvider><Page /></AuthProvider></MemoryRouter>);
    await userEvent.click(await screen.findByRole("button", { name: start }));
    await userEvent.click(screen.getByRole("button", { name: confirm }));
    await userEvent.click(screen.getByRole("button", { name: "Declined" }));
    expect(await screen.findByText(selected.rfq_number)).toBeInTheDocument();
    await act(async () => {
      actionFinished = true;
      finish(completed);
    });

    expect(screen.queryByText(unrelated.rfq_number)).not.toBeInTheDocument();
    expect(screen.getByText(selected.rfq_number)).toBeInTheDocument();
  });
});
