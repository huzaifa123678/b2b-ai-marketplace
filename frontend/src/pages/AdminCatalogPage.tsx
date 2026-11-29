import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  FolderTree,
  Package,
  Plus,
  Power,
  Search,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { handleTabKey } from "../components/tabKeyboard";
import { api, ApiError } from "../lib/api";
import { formatPkr } from "../lib/format";
import type { AdminCatalogOverview, Category } from "../types/marketplace";

const ADMIN_PRODUCTS_PAGE_SIZE = 20;

export function AdminCatalogPage() {
  const [activeTab, setActiveTab] = useState<"products" | "categories">(
    "products"
  );
  const [overview, setOverview] = useState<AdminCatalogOverview | null>(null);
  const [loadedQueryKey, setLoadedQueryKey] = useState<string | null>(null);
  const [categories, setCategories] = useState<Category[]>([]);
  const [q, setQ] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [page, setPage] = useState(1);

  const [newCatName, setNewCatName] = useState("");
  const [newCatParent, setNewCatParent] = useState("");
  const [newCatDesc, setNewCatDesc] = useState("");
  const [creatingCategory, setCreatingCategory] = useState(false);
  const categoryWriteRef = useRef(false);

  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const requestIdRef = useRef(0);
  const mutationIdRef = useRef(0);

  const activeQueryKey = `${q.trim()}::${statusFilter}::${page}`;
  const activeQueryKeyRef = useRef(activeQueryKey);
  activeQueryKeyRef.current = activeQueryKey;

  const isCurrentQueryLoaded =
    !loading && !loadError && overview !== null && loadedQueryKey === activeQueryKey;

  const loadAll = useCallback(async () => {
    const requestId = ++requestIdRef.current;
    const requestedKey = `${q.trim()}::${statusFilter}::${page}`;
    setLoading(true);
    setLoadError(null);
    try {
      const [prodRes, catRes] = await Promise.all([
        api.getAdminProducts({
          q: q.trim() || undefined,
          status_filter: statusFilter,
          page,
          page_size: ADMIN_PRODUCTS_PAGE_SIZE,
        }),
        api.getAdminCategories(),
      ]);
      if (requestIdRef.current !== requestId || activeQueryKeyRef.current !== requestedKey) {
        return;
      }
      const clampedPage = Math.max(1, prodRes.products.total_pages);
      if (clampedPage < page) {
        // Strictly decreasing clamp prevents infinite refetch loops while recovering out-of-range pages
        setPage(clampedPage);
        return;
      }
      setOverview(prodRes);
      setLoadedQueryKey(requestedKey);
      setCategories(catRes);
    } catch (err) {
      if (requestIdRef.current !== requestId || activeQueryKeyRef.current !== requestedKey) {
        return;
      }
      setLoadedQueryKey(null);
      setLoadError(
        err instanceof ApiError
          ? err.message
          : "Failed to load admin catalog overview."
      );
    } finally {
      if (requestIdRef.current === requestId) {
        setLoading(false);
      }
    }
  }, [q, statusFilter, page]);
  const reloadCurrentQuery = useRef(loadAll);
  reloadCurrentQuery.current = loadAll;

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleToggleProduct = async (productId: string, isSuspended: boolean) => {
    const mutationId = ++mutationIdRef.current;
    const startedQueryKey = activeQueryKeyRef.current;
    setActionError(null);
    setSuccess(null);
    try {
      await api.adminToggleProductStatus(
        productId,
        !isSuspended,
        !isSuspended ? "Suspended by administrator" : null
      );
      if (
        mutationIdRef.current === mutationId &&
        activeQueryKeyRef.current === startedQueryKey
      ) {
        setSuccess(
          !isSuspended
            ? "Product suspended by administrator."
            : "Admin suspension lifted."
        );
      }
      await reloadCurrentQuery.current();
    } catch (err) {
      if (
        mutationIdRef.current !== mutationId ||
        activeQueryKeyRef.current !== startedQueryKey
      ) {
        return;
      }
      setActionError(
        err instanceof ApiError
          ? err.message
          : "Failed to update product moderation status."
      );
    }
  };

  const handleCreateCategory = async (e: React.FormEvent) => {
    e.preventDefault();
    if (categoryWriteRef.current) return;
    categoryWriteRef.current = true;
    setCreatingCategory(true);
    const mutationId = ++mutationIdRef.current;
    setActionError(null);
    setSuccess(null);
    try {
      await api.createAdminCategory({
        name: newCatName,
        parent_id: newCatParent || null,
        description: newCatDesc || null,
      });
      if (mutationIdRef.current === mutationId) {
        setNewCatName("");
        setNewCatParent("");
        setNewCatDesc("");
        setSuccess("Category created successfully.");
      }
      await reloadCurrentQuery.current();
    } catch (err) {
      if (mutationIdRef.current !== mutationId) {
        return;
      }
      setActionError(
        err instanceof ApiError ? err.message : "Failed to create category."
      );
    } finally {
      categoryWriteRef.current = false;
      setCreatingCategory(false);
    }
  };

  const handleToggleCategory = async (catId: string, isActive: boolean) => {
    const mutationId = ++mutationIdRef.current;
    setActionError(null);
    try {
      await api.updateAdminCategory(catId, { is_active: !isActive });
      await reloadCurrentQuery.current();
    } catch (err) {
      if (mutationIdRef.current !== mutationId) {
        return;
      }
      setActionError(
        err instanceof ApiError ? err.message : "Failed to update category."
      );
    }
  };

  return (
    <DashboardLayout
      title="Products & Category Governance"
      subtitle="Administrative oversight over multi-vendor product listings and marketplace taxonomy."
    >
      {loadError && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div className="flex-1">
            <AlertBanner variant="error" message={loadError} />
          </div>
          <button
            type="button"
            onClick={() => void loadAll()}
            className="rounded-lg border border-red-300 bg-white px-3.5 py-2 text-xs font-semibold text-red-700 hover:bg-red-50"
          >
            Retry
          </button>
        </div>
      )}
      {actionError && (
        <div className="mb-4">
          <AlertBanner variant="error" message={actionError} />
        </div>
      )}
      {success && (
        <div className="mb-4">
          <AlertBanner variant="success" message={success} />
        </div>
      )}
      {loading && <LoadingSpinner label="Loading catalog administration..." />}

      {overview && (
        <div className="space-y-6">
          {isCurrentQueryLoaded && <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-6">
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-medium uppercase text-slate-500">
                Total Products
              </p>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {overview.metrics.total_products}
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-medium uppercase text-slate-500">
                Active
              </p>
              <p className="mt-2 text-2xl font-bold text-emerald-700">
                {overview.metrics.active_products}
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-medium uppercase text-slate-500">
                Supplier Inactive
              </p>
              <p className="mt-2 text-2xl font-bold text-slate-600">
                {overview.metrics.inactive_products}
              </p>
            </div>
            <div className="rounded-xl border border-red-200 bg-red-50/40 p-4 shadow-sm">
              <p className="text-xs font-medium uppercase text-red-700">
                Admin Suspended
              </p>
              <p className="mt-2 text-2xl font-bold text-red-700">
                {overview.metrics.suspended_products}
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-medium uppercase text-slate-500">
                Out of Stock
              </p>
              <p className="mt-2 text-2xl font-bold text-amber-700">
                {overview.metrics.out_of_stock_products}
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <p className="text-xs font-medium uppercase text-slate-500">
                Categories
              </p>
              <p className="mt-2 text-2xl font-bold text-brand-700">
                {overview.metrics.total_categories}
              </p>
            </div>
          </div>}

          <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
              <div className="flex flex-wrap gap-2" role="tablist" aria-label="Catalog view" onKeyDown={handleTabKey}>
                <button
                  type="button"
                  role="tab"
                  id="catalog-tab-products"
                  aria-controls="catalog-panel"
                  tabIndex={activeTab === "products" ? 0 : -1}
                  aria-selected={activeTab === "products"}
                  onClick={() => setActiveTab("products")}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold ${
                    activeTab === "products"
                      ? "bg-brand-700 text-white"
                      : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                  }`}
                >
                  <Package className="h-4 w-4" />
                  Products{isCurrentQueryLoaded ? ` (${overview.products.total})` : ""}
                </button>
                <button
                  type="button"
                  role="tab"
                  id="catalog-tab-categories"
                  aria-controls="catalog-panel"
                  tabIndex={activeTab === "categories" ? 0 : -1}
                  aria-selected={activeTab === "categories"}
                  onClick={() => setActiveTab("categories")}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-semibold ${
                    activeTab === "categories"
                      ? "bg-brand-700 text-white"
                      : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                  }`}
                >
                  <FolderTree className="h-4 w-4" />
                  Categories{isCurrentQueryLoaded ? ` (${categories.length})` : ""}
                </button>
              </div>

              {activeTab === "products" && (
                <div className="flex flex-wrap gap-2">
                  <div className="relative">
                    <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
                    <input
                      type="search"
                      aria-label="Search all products"
                      value={q}
                      onChange={(e) => {
                        setQ(e.target.value);
                        setPage(1);
                      }}
                      placeholder="Search product, SKU, supplier..."
                      className="rounded-lg border border-slate-300 py-1.5 pl-9 pr-3 text-sm"
                    />
                  </div>
                  <select
                    aria-label="Admin status filter"
                    value={statusFilter}
                    onChange={(e) => {
                      setStatusFilter(e.target.value);
                      setPage(1);
                    }}
                    className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
                  >
                    <option value="all">All</option>
                    <option value="active">Active</option>
                    <option value="inactive">Supplier Inactive</option>
                    <option value="suspended">Admin Suspended</option>
                  </select>
                </div>
              )}
            </div>

            <div id="catalog-panel" role="tabpanel" aria-labelledby={`catalog-tab-${activeTab}`}>
            {activeTab === "products" ? (
              isCurrentQueryLoaded ? (
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                  <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                    <tr>
                      <th className="px-5 py-3">Product</th>
                      <th className="px-5 py-3">Supplier</th>
                      <th className="px-5 py-3">Category</th>
                      <th className="px-5 py-3">Base Price</th>
                      <th className="px-5 py-3">Stock</th>
                      <th className="px-5 py-3 text-right">Moderation</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {overview.products.items.length === 0 ? (
                      <tr>
                        <td
                          colSpan={6}
                          className="px-5 py-8 text-center text-slate-500"
                        >
                          No products found.
                        </td>
                      </tr>
                    ) : (
                      overview.products.items.map((product) => (
                        <tr key={product.id}>
                          <td className="px-5 py-3.5">
                            <p className="font-semibold text-slate-900">
                              {product.name}
                            </p>
                            <p className="text-xs text-slate-500">
                              {product.sku || "No SKU"}
                            </p>
                            {product.is_admin_suspended &&
                              product.admin_suspension_reason && (
                                <p className="mt-0.5 text-xs font-medium text-red-700">
                                  {product.admin_suspension_reason}
                                </p>
                              )}
                          </td>
                          <td className="px-5 py-3.5 text-slate-700">
                            {product.supplier.company_name}
                          </td>
                          <td className="px-5 py-3.5 text-slate-600">
                            {product.category_name}
                          </td>
                          <td className="px-5 py-3.5 font-medium text-slate-900">
                            {formatPkr(product.base_price_pkr)}
                          </td>
                          <td className="px-5 py-3.5 text-slate-700">
                            {product.inventory.available_quantity}
                          </td>
                          <td className="px-5 py-3.5 text-right">
                            <div className="inline-flex items-center gap-2">
                              <span
                                className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                                  product.is_admin_suspended
                                    ? "bg-red-100 text-red-800"
                                    : product.is_active
                                      ? "bg-emerald-100 text-emerald-800"
                                      : "bg-slate-200 text-slate-700"
                                }`}
                              >
                                {product.is_admin_suspended
                                  ? "Suspended"
                                  : product.is_active
                                    ? "Live"
                                    : "Supplier Off"}
                              </span>
                              <button
                                type="button"
                                onClick={() =>
                                  handleToggleProduct(
                                    product.id,
                                    product.is_admin_suspended
                                  )
                                }
                                className={`inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold ${
                                  product.is_admin_suspended
                                    ? "border border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100"
                                    : "border border-red-200 bg-red-50 text-red-700 hover:bg-red-100"
                                }`}
                              >
                                <Power className="h-3.5 w-3.5" />
                                {product.is_admin_suspended
                                  ? "Lift Suspension"
                                  : "Suspend"}
                              </button>
                            </div>
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
                <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-5 py-3 text-sm text-slate-600">
                  <span>
                    Page {overview.products.page} of{" "}
                    {overview.products.total_pages} ({overview.products.total}{" "}
                    products)
                  </span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={loading || overview.products.page <= 1}
                      onClick={() => setPage((p) => Math.max(1, p - 1))}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      <ChevronLeft className="h-4 w-4" />
                      Previous
                    </button>
                    <button
                      type="button"
                      disabled={
                        loading ||
                        overview.products.page >= overview.products.total_pages
                      }
                      onClick={() =>
                        setPage((p) =>
                          Math.min(overview.products.total_pages, p + 1)
                        )
                      }
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                    >
                      Next
                      <ChevronRight className="h-4 w-4" />
                    </button>
                  </div>
                </div>
              </div>
              ) : !loading && loadError ? (
                <div className="px-5 py-10 text-center text-sm text-slate-500">
                  Unable to load products for the selected filters. Use Retry above or adjust your search.
                </div>
              ) : null
            ) : isCurrentQueryLoaded ? (
              <div className="space-y-6 p-5">
                <form
                  onSubmit={handleCreateCategory}
                  className="grid grid-cols-1 gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 sm:grid-cols-4"
                >
                  <input
                    type="text"
                    required
                    disabled={creatingCategory}
                    aria-label="New category name"
                    value={newCatName}
                    onChange={(e) => setNewCatName(e.target.value)}
                    placeholder="Category or subcategory name"
                    className="w-full min-w-0 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                  />
                  <select
                    disabled={creatingCategory}
                    aria-label="Parent category"
                    value={newCatParent}
                    onChange={(e) => setNewCatParent(e.target.value)}
                    className="w-full min-w-0 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                  >
                    <option value="">Top-Level Category</option>
                    {categories.map((cat) => (
                      <option key={cat.id} value={cat.id}>
                        Subcategory of: {cat.name}
                      </option>
                    ))}
                  </select>
                  <input
                    type="text"
                    disabled={creatingCategory}
                    aria-label="Category description"
                    value={newCatDesc}
                    onChange={(e) => setNewCatDesc(e.target.value)}
                    placeholder="Optional description"
                    className="w-full min-w-0 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
                  />
                  <button
                    type="submit"
                    disabled={creatingCategory}
                    className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-brand-700 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-800 disabled:opacity-50"
                  >
                    <Plus className="h-4 w-4" />
                    Add Category
                  </button>
                </form>

                <div className="space-y-3">
                  {categories.map((cat) => (
                    <div
                      key={cat.id}
                      className="rounded-lg border border-slate-200 p-4"
                    >
                      <div className="flex items-center justify-between">
                        <div>
                          <p className="font-bold text-slate-900">{cat.name}</p>
                          <p className="text-xs text-slate-500">
                            {cat.description || cat.slug}
                          </p>
                        </div>
                        <button
                          type="button"
                          onClick={() =>
                            handleToggleCategory(cat.id, cat.is_active)
                          }
                          className={`rounded-lg px-3 py-1 text-xs font-semibold ${
                            cat.is_active
                              ? "bg-emerald-100 text-emerald-800"
                              : "bg-slate-200 text-slate-700"
                          }`}
                        >
                          {cat.is_active ? "Active" : "Inactive"}
                        </button>
                      </div>
                      {cat.subcategories.length > 0 && (
                        <div className="mt-3 flex flex-wrap gap-2 border-t border-slate-100 pt-3">
                          {cat.subcategories.map((sub) => (
                            <span
                              key={sub.id}
                              className="inline-flex items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs font-medium text-slate-700"
                            >
                              {sub.name}
                              <button
                                type="button"
                                onClick={() =>
                                  handleToggleCategory(sub.id, sub.is_active)
                                }
                                className="text-[11px] font-semibold text-brand-700 hover:underline"
                              >
                                ({sub.is_active ? "Active" : "Inactive"})
                              </button>
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            ) : !loading && loadError ? (
              <div className="px-5 py-10 text-center text-sm text-slate-500">
                Unable to load categories. Use Retry above.
              </div>
            ) : null}
            </div>
          </div>
        </div>
      )}
    </DashboardLayout>
  );
}
