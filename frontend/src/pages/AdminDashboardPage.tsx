import { useEffect, useState } from "react";
import {
  Building2,
  Clock,
  Search,
  ShieldCheck,
  Store,
  Users,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { api, ApiError } from "../lib/api";
import type { AdminDashboardResponse } from "../types/auth";

export function AdminDashboardPage() {
  const [data, setData] = useState<AdminDashboardResponse | null>(null);
  const [activeTab, setActiveTab] = useState<"buyers" | "suppliers">("buyers");
  const [searchQuery, setSearchQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api
      .getAdminDashboard()
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err) => {
        if (active) {
          setError(
            err instanceof ApiError
              ? err.message
              : "Failed to load administrator dashboard."
          );
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const normalizedSearch = searchQuery.trim().toLowerCase();

  const filteredBuyers = (data?.buyers ?? []).filter((b) => {
    if (!normalizedSearch) return true;
    return [b.full_name, b.email, b.company_name, b.city, b.country]
      .filter(Boolean)
      .some((val) => String(val).toLowerCase().includes(normalizedSearch));
  });

  const filteredSuppliers = (data?.suppliers ?? []).filter((s) => {
    if (!normalizedSearch) return true;
    return [
      s.full_name,
      s.email,
      s.company_name,
      s.registration_number,
      s.city,
      s.country,
    ]
      .filter(Boolean)
      .some((val) => String(val).toLowerCase().includes(normalizedSearch));
  });

  return (
    <DashboardLayout
      title="Administrator Dashboard"
      subtitle="Platform governance overview and real-time directory of registered buyers and suppliers."
    >
      {loading && <LoadingSpinner label="Loading platform telemetry..." />}
      {error && <AlertBanner variant="error" message={error} />}

      {data && (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase text-slate-500">
                Total Users
                <Users className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.total_users}
              </p>
              <p className="mt-1 text-xs text-emerald-700">
                {data.metrics.active_users} active accounts
              </p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase text-slate-500">
                Registered Buyers
                <Building2 className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.total_buyers}
              </p>
              <p className="mt-1 text-xs text-slate-500">Wholesale accounts</p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase text-slate-500">
                Registered Suppliers
                <Store className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.total_suppliers}
              </p>
              <p className="mt-1 text-xs text-slate-500">Vendor organizations</p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase text-slate-500">
                Pending Verifications
                <Clock className="h-4 w-4 text-amber-500" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.pending_supplier_verifications}
              </p>
              <p className="mt-1 text-xs text-slate-500">Supplier reviews</p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase text-slate-500">
                Administrators
                <ShieldCheck className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.total_admins}
              </p>
              <p className="mt-1 text-xs text-slate-500">Bootstrapped admins</p>
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-200 px-6 py-4">
              <div className="flex gap-2" role="tablist">
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "buyers"}
                  onClick={() => setActiveTab("buyers")}
                  className={`rounded-lg px-4 py-2 text-sm font-semibold transition ${
                    activeTab === "buyers"
                      ? "bg-brand-700 text-white"
                      : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                  }`}
                >
                  Buyers ({data.buyers.length})
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeTab === "suppliers"}
                  onClick={() => setActiveTab("suppliers")}
                  className={`rounded-lg px-4 py-2 text-sm font-semibold transition ${
                    activeTab === "suppliers"
                      ? "bg-brand-700 text-white"
                      : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                  }`}
                >
                  Suppliers ({data.suppliers.length})
                </button>
              </div>

              <div className="relative w-full sm:w-72">
                <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                <input
                  type="search"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="Filter by company, name, email..."
                  aria-label="Filter registered accounts"
                  className="w-full rounded-lg border border-slate-300 py-2 pl-9 pr-3 text-sm"
                />
              </div>
            </div>

            <div className="overflow-x-auto">
              {activeTab === "buyers" ? (
                <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                  <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                    <tr>
                      <th className="px-6 py-3">Company</th>
                      <th className="px-6 py-3">Buyer Contact</th>
                      <th className="px-6 py-3">Industry</th>
                      <th className="px-6 py-3">Location</th>
                      <th className="px-6 py-3">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {filteredBuyers.length === 0 ? (
                      <tr>
                        <td
                          colSpan={5}
                          className="px-6 py-8 text-center text-slate-500"
                        >
                          No registered buyers match your filter.
                        </td>
                      </tr>
                    ) : (
                      filteredBuyers.map((buyer) => (
                        <tr key={buyer.user_id} className="hover:bg-slate-50/70">
                          <td className="px-6 py-4 font-semibold text-slate-900">
                            {buyer.company_name || "—"}
                          </td>
                          <td className="px-6 py-4">
                            <p className="font-medium text-slate-800">
                              {buyer.full_name}
                            </p>
                            <p className="text-xs text-slate-500">
                              {buyer.email}
                            </p>
                          </td>
                          <td className="px-6 py-4 text-slate-600">
                            {buyer.industry || "—"}
                          </td>
                          <td className="px-6 py-4 text-slate-600">
                            {[buyer.city, buyer.country]
                              .filter(Boolean)
                              .join(", ") || "—"}
                          </td>
                          <td className="px-6 py-4">
                            <span
                              className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                                buyer.is_active
                                  ? "bg-emerald-100 text-emerald-800"
                                  : "bg-slate-200 text-slate-700"
                              }`}
                            >
                              {buyer.is_active ? "Active" : "Inactive"}
                            </span>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              ) : (
                <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                  <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                    <tr>
                      <th className="px-6 py-3">Company</th>
                      <th className="px-6 py-3">Primary Contact</th>
                      <th className="px-6 py-3">Type / Reg #</th>
                      <th className="px-6 py-3">Location</th>
                      <th className="px-6 py-3">Verification</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {filteredSuppliers.length === 0 ? (
                      <tr>
                        <td
                          colSpan={5}
                          className="px-6 py-8 text-center text-slate-500"
                        >
                          No registered suppliers match your filter.
                        </td>
                      </tr>
                    ) : (
                      filteredSuppliers.map((supplier) => (
                        <tr
                          key={supplier.user_id}
                          className="hover:bg-slate-50/70"
                        >
                          <td className="px-6 py-4 font-semibold text-slate-900">
                            {supplier.company_name || "—"}
                          </td>
                          <td className="px-6 py-4">
                            <p className="font-medium text-slate-800">
                              {supplier.full_name}
                            </p>
                            <p className="text-xs text-slate-500">
                              {supplier.email}
                            </p>
                          </td>
                          <td className="px-6 py-4">
                            <p className="text-slate-800">
                              {supplier.business_type || "—"}
                            </p>
                            <p className="text-xs text-slate-500">
                              {supplier.registration_number || "Unregistered"}
                            </p>
                          </td>
                          <td className="px-6 py-4 text-slate-600">
                            {[supplier.city, supplier.country]
                              .filter(Boolean)
                              .join(", ") || "—"}
                          </td>
                          <td className="px-6 py-4">
                            <span
                              className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                                supplier.verification_status === "VERIFIED"
                                  ? "bg-emerald-100 text-emerald-800"
                                  : "bg-amber-100 text-amber-800"
                              }`}
                            >
                              {supplier.verification_status || "PENDING"}
                            </span>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              )}
            </div>
          </div>
        </div>
      )}
    </DashboardLayout>
  );
}
