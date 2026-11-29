import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { AuthProvider } from "../context/AuthContext";
import { api } from "../lib/api";
import { AdminDashboardPage } from "../pages/AdminDashboardPage";
import type { AdminBuyerRecord } from "../types/auth";

afterEach(() => vi.restoreAllMocks());

it("restores the unfiltered buyer directory when search was cleared on the suppliers tab", async () => {
  const buyer: AdminBuyerRecord = {
    user_id: "buyer-1",
    email: "buyer@example.com",
    full_name: "Directory Buyer",
    is_active: true,
    company_name: "Directory Buyer Company",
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
  vi.spyOn(api, "getAdminBuyersPage").mockImplementation(async (params) =>
    params?.search ? { items: [], total: 0 } : { items: [buyer], total: 1 }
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

  expect(await screen.findByText("Directory Buyer Company")).toBeVisible();
  const search = screen.getByRole("searchbox", { name: "Filter registered accounts" });
  await user.type(search, "no match");
  expect(await screen.findByText(/No registered buyers match your filter/i)).toBeVisible();

  await user.click(screen.getByRole("tab", { name: /^Suppliers/ }));
  await user.clear(search);
  await user.click(screen.getByRole("tab", { name: /^Buyers/ }));

  expect(search).toHaveValue("");
  expect(await screen.findByText("Directory Buyer Company")).toBeVisible();
  expect(screen.getByRole("tab", { name: "Buyers (1)" })).toBeVisible();
});
