import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api } from "../lib/api";
import { AdminDashboardPage } from "../pages/AdminDashboardPage";
import type { AdminBuyerRecord } from "../types/auth";

afterEach(() => vi.restoreAllMocks());

function makeBuyer(id: string, company: string): AdminBuyerRecord {
  return {
    user_id: id,
    email: `${id}@example.com`,
    full_name: `Contact ${company}`,
    is_active: true,
    company_name: company,
    industry: "Manufacturing",
    phone: null,
    city: "Lahore",
    country: "Pakistan",
    created_at: "2026-11-27T00:00:00Z",
    last_login_at: null,
  };
}

describe("Step 2 Fix Round 3 — Admin directory stale search response protection", () => {
  it("prevents a delayed older search response from overwriting newer search results", async () => {
    const initialBuyer = makeBuyer("buyer-1", "Alpha Industries");
    const newerBuyer = makeBuyer("buyer-2", "Zeta Logistics");

    vi.spyOn(api, "getAdminDashboard").mockResolvedValue({
      metrics: {
        total_users: 3,
        total_buyers: 2,
        total_suppliers: 0,
        total_admins: 1,
        active_users: 3,
        pending_supplier_verifications: 0,
      },
      buyers: [initialBuyer, newerBuyer],
      suppliers: [],
    });

    let resolveOlder!: (val: { items: AdminBuyerRecord[]; total: number }) => void;
    const olderPromise = new Promise<{ items: AdminBuyerRecord[]; total: number }>(
      (resolve) => {
        resolveOlder = resolve;
      }
    );

    vi.spyOn(api, "getAdminBuyersPage").mockImplementation(async (params) => {
      if (params?.search === "A") {
        return olderPromise;
      }
      return { items: [newerBuyer], total: 1 };
    });

    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <AuthProvider>
          <AdminDashboardPage />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Alpha Industries")).toBeVisible();
    const search = screen.getByRole("searchbox", {
      name: "Filter registered accounts",
    });

    // Issue slow search "A", then immediately replace with fast search "Z"
    await user.type(search, "A");
    await user.clear(search);
    await user.type(search, "Z");

    await waitFor(() => {
      expect(screen.getByText("Zeta Logistics")).toBeVisible();
    });
    expect(screen.queryByText("Alpha Industries")).not.toBeInTheDocument();

    // Now the older slow response for "A" resolves -> MUST NOT overwrite "Z" results
    await act(async () => {
      resolveOlder({ items: [initialBuyer], total: 1 });
      await Promise.resolve();
    });

    expect(screen.getByText("Zeta Logistics")).toBeVisible();
    expect(screen.queryByText("Alpha Industries")).not.toBeInTheDocument();
  });
});
