import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api } from "../lib/api";
import { AdminDashboardPage } from "../pages/AdminDashboardPage";
import type { AdminBuyerRecord } from "../types/auth";

afterEach(() => vi.restoreAllMocks());

it("preserves the unfiltered buyer directory when an old filter resolves after switching back", async () => {
  const companyName = "Buyer directory company";
  const buyer: AdminBuyerRecord = {
    user_id: "buyer-1",
    email: "buyer@example.com",
    full_name: "Buyer contact",
    is_active: true,
    company_name: companyName,
    industry: null,
    phone: null,
    city: null,
    country: null,
    created_at: "2026-11-27T00:00:00Z",
    last_login_at: null,
  };
  vi.spyOn(api, "getAdminDashboard").mockResolvedValue({
    metrics: {
      total_users: 2,
      total_buyers: 1,
      total_suppliers: 0,
      total_admins: 1,
      active_users: 2,
      pending_supplier_verifications: 0,
    },
    buyers: [buyer],
    suppliers: [],
  });

  let finishFilter!: (result: { items: AdminBuyerRecord[]; total: number }) => void;
  const pendingFilter = new Promise<{ items: AdminBuyerRecord[]; total: number }>((resolve) => {
    finishFilter = resolve;
  });
  const buyers = vi.spyOn(api, "getAdminBuyersPage").mockImplementation(async (params) =>
    params?.search ? pendingFilter : { items: [buyer], total: 1 }
  );
  vi.spyOn(api, "getAdminSuppliersPage").mockResolvedValue({ items: [], total: 0 });

  const user = userEvent.setup();
  render(
    <MemoryRouter>
      <AuthProvider>
        <AdminDashboardPage />
      </AuthProvider>
    </MemoryRouter>
  );

  expect(await screen.findByText(companyName)).toBeVisible();
  const search = screen.getByRole("searchbox", { name: "Filter registered accounts" });
  await user.type(search, "z");
  expect(buyers).toHaveBeenCalledWith({ search: "z", offset: 0, limit: 20 });
  await user.click(screen.getByRole("tab", { name: /^Suppliers/ }));
  await user.clear(search);
  await user.click(screen.getByRole("tab", { name: /^Buyers/ }));

  await act(async () => finishFilter({ items: [], total: 0 }));
  expect(search).toHaveValue("");
  expect(screen.getByRole("tab", { name: /^Buyers/ })).toHaveTextContent("Buyers (1)");
  expect(screen.getByText(companyName)).toBeVisible();
});
