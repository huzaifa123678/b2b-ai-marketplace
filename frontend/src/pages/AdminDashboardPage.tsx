import { useCallback, useRef, useState } from "react";
import {
  Building2,
  ChevronLeft,
  ChevronRight,
  Clock,
  RefreshCw,
  Search,
  ShieldCheck,
  Store,
  Users,
} from "lucide-react";
import { ReadError } from "../components/ReadError";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { handleTabKey } from "../components/tabKeyboard";
import { usePageRead } from "../hooks/usePageRead";
import { api, ApiError } from "../lib/api";
import type {
  AdminBuyerRecord,
  AdminDashboardResponse,
  AdminSupplierRecord,
} from "../types/auth";

const DIRECTORY_PAGE_SIZE = 20;

interface DirectoryState<T> {
  items: T[];
  total: number;
  page: number;
  loadedSearch: string;
  loading: boolean;
  error: string | null;
}

export function AdminDashboardPage() {
  const [activeTab, setActiveTab] = useState<"buyers" | "suppliers">("buyers");
  const [searchQuery, setSearchQuery] = useState("");

  const [buyersState, setBuyersState] = useState<DirectoryState<AdminBuyerRecord>>({
    items: [],
    total: 0,
    page: 1,
    loadedSearch: "",
    loading: false,
    error: null,
  });
  const [suppliersState, setSuppliersState] = useState<
    DirectoryState<AdminSupplierRecord>
  >({
    items: [],
    total: 0,
    page: 1,
    loadedSearch: "",
    loading: false,
    error: null,
  });

  const searchQueryRef = useRef("");
  const buyersRequestRef = useRef<{ id: number; query: string | null; page: number }>({
    id: 0,
    query: null,
    page: 1,
  });
  const suppliersRequestRef = useRef<{ id: number; query: string | null; page: number }>({
    id: 0,
    query: null,
    page: 1,
  });

  const fetchBuyersPage = useCallback(async (page: number, search: string) => {
    const normalized = search.trim();
    const requestId = ++buyersRequestRef.current.id;
    buyersRequestRef.current.query = normalized;
    buyersRequestRef.current.page = page;
    const offset = (page - 1) * DIRECTORY_PAGE_SIZE;
    setBuyersState((prev) => ({
      ...prev,
      page,
      loading: true,
      error: null,
    }));
    try {
      const res = await api.getAdminBuyersPage({
        search: normalized || undefined,
        limit: DIRECTORY_PAGE_SIZE,
        offset,
      });
      if (
        buyersRequestRef.current.id !== requestId ||
        searchQueryRef.current !== normalized
      ) {
        return;
      }
      buyersRequestRef.current.query = null;
      setBuyersState({
        items: res.items,
        total: res.total,
        page,
        loadedSearch: normalized,
        loading: false,
        error: null,
      });
    } catch (err) {
      if (
        buyersRequestRef.current.id !== requestId ||
        searchQueryRef.current !== normalized
      ) {
        return;
      }
      buyersRequestRef.current.query = null;
      setBuyersState((prev) => ({
        ...prev,
        items: [],
        total: 0,
        page,
        loading: false,
        error:
          err instanceof ApiError
            ? err.message
            : "Failed to load registered buyers.",
      }));
    }
  }, []);

  const fetchSuppliersPage = useCallback(async (page: number, search: string) => {
    const normalized = search.trim();
    const requestId = ++suppliersRequestRef.current.id;
    suppliersRequestRef.current.query = normalized;
    suppliersRequestRef.current.page = page;
    const offset = (page - 1) * DIRECTORY_PAGE_SIZE;
    setSuppliersState((prev) => ({
      ...prev,
      page,
      loading: true,
      error: null,
    }));
    try {
      const res = await api.getAdminSuppliersPage({
        search: normalized || undefined,
        limit: DIRECTORY_PAGE_SIZE,
        offset,
      });
      if (
        suppliersRequestRef.current.id !== requestId ||
        searchQueryRef.current !== normalized
      ) {
        return;
      }
      suppliersRequestRef.current.query = null;
      setSuppliersState({
        items: res.items,
        total: res.total,
        page,
        loadedSearch: normalized,
        loading: false,
        error: null,
      });
    } catch (err) {
      if (
        suppliersRequestRef.current.id !== requestId ||
        searchQueryRef.current !== normalized
      ) {
        return;
      }
      suppliersRequestRef.current.query = null;
      setSuppliersState((prev) => ({
        ...prev,
        items: [],
        total: 0,
        page,
        loading: false,
        error:
          err instanceof ApiError
            ? err.message
            : "Failed to load registered suppliers.",
      }));
    }
  }, []);

  const seedDirectories = useCallback((res: AdminDashboardResponse) => {
    setBuyersState({
      items: res.buyers.slice(0, DIRECTORY_PAGE_SIZE),
      total: res.metrics.total_buyers,
      page: 1,
      loadedSearch: "",
      loading: false,
      error: null,
    });
    setSuppliersState({
      items: res.suppliers.slice(0, DIRECTORY_PAGE_SIZE),
      total: res.metrics.total_suppliers,
      page: 1,
      loadedSearch: "",
      loading: false,
      error: null,
    });
  }, []);
  const { data, loading, error, load } = usePageRead(
    api.getAdminDashboard, "Failed to load administrator dashboard.", undefined, seedDirectories,
  );

  const handleSearchChange = (nextQuery: string) => {
    const normalized = nextQuery.trim();
    searchQueryRef.current = normalized;
    setSearchQuery(nextQuery);
    // Invalidate pending requests across ALL tabs (including inactive tabs) so delayed
    // responses from prior queries can never overwrite the current search state.
    buyersRequestRef.current.id += 1;
    buyersRequestRef.current.query = null;
    suppliersRequestRef.current.id += 1;
    suppliersRequestRef.current.query = null;

    if (!data) return;
    if (activeTab === "buyers") {
      setSuppliersState((prev) => (prev.loading ? { ...prev, loading: false } : prev));
      void fetchBuyersPage(1, nextQuery);
    } else {
      setBuyersState((prev) => (prev.loading ? { ...prev, loading: false } : prev));
      void fetchSuppliersPage(1, nextQuery);
    }
  };

  const handleTabChange = (nextTab: "buyers" | "suppliers") => {
    setActiveTab(nextTab);
    if (!data) return;
    const trimmed = searchQueryRef.current;
    if (nextTab === "buyers") {
      const pendingQuery = buyersRequestRef.current.query;
      const needsRefresh =
        buyersState.loadedSearch !== trimmed ||
        (pendingQuery !== null && pendingQuery !== trimmed) ||
        buyersState.error !== null;
      if (needsRefresh) {
        void fetchBuyersPage(1, trimmed);
      }
    } else {
      const pendingQuery = suppliersRequestRef.current.query;
      const needsRefresh =
        suppliersState.loadedSearch !== trimmed ||
        (pendingQuery !== null && pendingQuery !== trimmed) ||
        suppliersState.error !== null;
      if (needsRefresh) {
        void fetchSuppliersPage(1, trimmed);
      }
    }
  };

  const activeState = activeTab === "buyers" ? buyersState : suppliersState;
  const totalPages = Math.max(1, Math.ceil(activeState.total / DIRECTORY_PAGE_SIZE));
  const currentPage = Math.min(activeState.page, totalPages);
  const rangeStart =
    activeState.total === 0 ? 0 : (currentPage - 1) * DIRECTORY_PAGE_SIZE + 1;
  const rangeEnd = Math.min(
    activeState.total,
    (currentPage - 1) * DIRECTORY_PAGE_SIZE + activeState.items.length
  );

  const handlePageChange = (targetPage: number) => {
    if (targetPage < 1 || targetPage > totalPages) return;
    if (activeTab === "buyers") {
      void fetchBuyersPage(targetPage, searchQuery);
    } else {
      void fetchSuppliersPage(targetPage, searchQuery);
    }
  };

  const handleRetryActiveDirectory = () => {
    if (activeTab === "buyers") {
      void fetchBuyersPage(buyersState.page, searchQuery);
    } else {
      void fetchSuppliersPage(suppliersState.page, searchQuery);
    }
  };

  return (
    <DashboardLayout
      title="Administrator Dashboard"
      subtitle="Platform governance overview and real-time directory of registered buyers and suppliers."
    >
      {loading && <LoadingSpinner label="Loading platform telemetry..." />}
      {error && <ReadError message={error} retry={() => void load()} />}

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
              <div className="flex flex-wrap gap-2" role="tablist" aria-label="Registered accounts" onKeyDown={handleTabKey}>
                <button
                  type="button"
                  role="tab"
                  id="directory-tab-buyers"
                  aria-controls="directory-panel"
                  tabIndex={activeTab === "buyers" ? 0 : -1}
                  aria-selected={activeTab === "buyers"}
                  onClick={() => handleTabChange("buyers")}
                  className={`rounded-lg px-4 py-2 text-sm font-semibold transition ${
                    activeTab === "buyers"
                      ? "bg-brand-700 text-white"
                      : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                  }`}
                >
                  Buyers{!buyersState.error && ` (${buyersState.total})`}
                </button>
                <button
                  type="button"
                  role="tab"
                  id="directory-tab-suppliers"
                  aria-controls="directory-panel"
                  tabIndex={activeTab === "suppliers" ? 0 : -1}
                  aria-selected={activeTab === "suppliers"}
                  onClick={() => handleTabChange("suppliers")}
                  className={`rounded-lg px-4 py-2 text-sm font-semibold transition ${
                    activeTab === "suppliers"
                      ? "bg-brand-700 text-white"
                      : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                  }`}
                >
                  Suppliers{!suppliersState.error && ` (${suppliersState.total})`}
                </button>
              </div>

              <div className="relative w-full sm:w-72">
                <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                <input
                  type="search"
                  value={searchQuery}
                  onChange={(e) => handleSearchChange(e.target.value)}
                  placeholder="Filter by company, name, email..."
                  aria-label="Filter registered accounts"
                  className="w-full rounded-lg border border-slate-300 py-2 pl-9 pr-3 text-sm"
                />
              </div>
            </div>

            <div id="directory-panel" role="tabpanel" aria-labelledby={`directory-tab-${activeTab}`}>
            {activeState.error && (
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-rose-200 bg-rose-50 px-6 py-3 text-sm text-rose-800">
                <span role="alert">{activeState.error}</span>
                <button
                  type="button"
                  onClick={handleRetryActiveDirectory}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                  Retry
                </button>
              </div>
            )}

            {!activeState.error && <div className="overflow-x-auto">
              {activeState.loading ? (
                <div className="px-6 py-10">
                  <LoadingSpinner
                    label={`Loading ${activeTab === "buyers" ? "buyers" : "suppliers"} directory...`}
                  />
                </div>
              ) : activeTab === "buyers" ? (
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
                    {buyersState.items.length === 0 ? (
                      <tr>
                        <td
                          colSpan={5}
                          className="px-6 py-8 text-center text-slate-500"
                        >
                          No registered buyers match your filter.
                        </td>
                      </tr>
                    ) : (
                      buyersState.items.map((buyer) => (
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
                    {suppliersState.items.length === 0 ? (
                      <tr>
                        <td
                          colSpan={5}
                          className="px-6 py-8 text-center text-slate-500"
                        >
                          No registered suppliers match your filter.
                        </td>
                      </tr>
                    ) : (
                      suppliersState.items.map((supplier) => (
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
            </div>}

            {!activeState.error && <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-6 py-3 text-sm text-slate-600">
              <span>
                Showing {rangeStart}–{rangeEnd} of {activeState.total}{" "}
                {activeTab === "buyers" ? "buyers" : "suppliers"}
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => handlePageChange(currentPage - 1)}
                  disabled={activeState.loading || currentPage <= 1}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <ChevronLeft className="h-4 w-4" />
                  Previous
                </button>
                <span className="px-2 text-xs font-medium text-slate-700">
                  Page {currentPage} of {totalPages}
                </span>
                <button
                  type="button"
                  onClick={() => handlePageChange(currentPage + 1)}
                  disabled={activeState.loading || currentPage >= totalPages}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Next
                  <ChevronRight className="h-4 w-4" />
                </button>
              </div>
            </div>}
            </div>
          </div>
        </div>
      )}
    </DashboardLayout>
  );
}
