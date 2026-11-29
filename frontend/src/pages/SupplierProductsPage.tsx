import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  ChevronLeft,
  ChevronRight,
  Edit3,
  Layers,
  Package,
  Plus,
  Power,
  Search,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { AuthenticatedImage } from "../components/AuthenticatedImage";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { api, ApiError } from "../lib/api";
import { formatPkr } from "../lib/format";
import type { PaginatedProductsResponse } from "../types/marketplace";

const SUPPLIER_PRODUCTS_PAGE_SIZE = 20;

export function SupplierProductsPage() {
  const [data, setData] = useState<PaginatedProductsResponse | null>(null);
  const [loadedQueryKey, setLoadedQueryKey] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
  const [stockFilter, setStockFilter] = useState("all");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionBusyId, setActionBusyId] = useState<string | null>(null);
  const requestIdRef = useRef(0);
  const mutationIdRef = useRef(0);

  const activeQueryKey = `${q.trim()}::${statusFilter}::${stockFilter}::${page}`;
  const activeQueryKeyRef = useRef(activeQueryKey);
  activeQueryKeyRef.current = activeQueryKey;

  const loadProducts = useCallback(async () => {
    const requestId = ++requestIdRef.current;
    const requestedKey = `${q.trim()}::${statusFilter}::${stockFilter}::${page}`;
    setLoading(true);
    setLoadError(null);
    try {
      const res = await api.getSupplierProducts({
        q: q.trim() || undefined,
        status_filter: statusFilter,
        stock_status: stockFilter,
        page,
        page_size: SUPPLIER_PRODUCTS_PAGE_SIZE,
      });
      if (requestIdRef.current !== requestId || activeQueryKeyRef.current !== requestedKey) {
        return;
      }
      const clampedPage = Math.max(1, res.total_pages);
      if (clampedPage < page) {
        setPage(clampedPage);
        return;
      }
      setData(res);
      setLoadedQueryKey(requestedKey);
    } catch (err) {
      if (requestIdRef.current !== requestId || activeQueryKeyRef.current !== requestedKey) {
        return;
      }
      setData(null);
      setLoadedQueryKey(null);
      setLoadError(
        err instanceof ApiError
          ? err.message
          : "Failed to load your products."
      );
    } finally {
      if (requestIdRef.current === requestId) {
        setLoading(false);
      }
    }
  }, [q, statusFilter, stockFilter, page]);
  const reloadCurrentQuery = useRef(loadProducts);
  reloadCurrentQuery.current = loadProducts;

  useEffect(() => {
    void loadProducts();
  }, [loadProducts]);

  const toggleProductActive = async (productId: string, currentlyActive: boolean) => {
    const mutationId = ++mutationIdRef.current;
    const startedQueryKey = activeQueryKeyRef.current;
    setActionBusyId(productId);
    setActionError(null);
    try {
      if (currentlyActive) {
        await api.deactivateSupplierProduct(productId);
      } else {
        await api.updateSupplierProduct(productId, { is_active: true });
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
          : "Unable to update product status."
      );
    } finally {
      if (mutationIdRef.current === mutationId) {
        setActionBusyId(null);
      }
    }
  };

  return (
    <DashboardLayout
      title="My Product Catalog"
      subtitle="Create, edit, price, and manage wholesale products owned by your company."
    >
      <div className="space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
          <div className="flex flex-wrap items-center gap-3">
            <div className="relative w-64">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
              <input
                type="search"
                aria-label="Search my products"
                value={q}
                onChange={(e) => {
                  setQ(e.target.value);
                  setPage(1);
                }}
                placeholder="Search name or SKU..."
                className="w-full rounded-lg border border-slate-300 py-2 pl-9 pr-3 text-sm"
              />
            </div>

            <select
              aria-label="Filter by listing status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setPage(1);
              }}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option value="all">All Statuses</option>
              <option value="active">Active</option>
              <option value="inactive">Inactive</option>
            </select>

            <select
              aria-label="Filter by stock level"
              value={stockFilter}
              onChange={(e) => {
                setStockFilter(e.target.value);
                setPage(1);
              }}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option value="all">All Stock Levels</option>
              <option value="in_stock">In Stock</option>
              <option value="low_stock">Low Stock</option>
              <option value="out_of_stock">Out of Stock</option>
            </select>
          </div>

          <Link
            to="/supplier/products/new"
            className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-4 py-2 text-sm font-semibold text-white shadow-sm hover:bg-brand-800"
          >
            <Plus className="h-4 w-4" />
            Add New Product
          </Link>
        </div>

        {loadError && (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex-1">
              <AlertBanner variant="error" message={loadError} />
            </div>
            <button
              type="button"
              onClick={() => void loadProducts()}
              className="rounded-lg border border-red-300 bg-white px-3.5 py-2 text-xs font-semibold text-red-700 hover:bg-red-50"
            >
              Retry
            </button>
          </div>
        )}
        {actionError && <AlertBanner variant="error" message={actionError} />}
        {loading && <LoadingSpinner label="Loading your catalog..." />}

        {!loading && !loadError && data && loadedQueryKey === activeQueryKey && (
          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                  <tr>
                    <th className="px-5 py-3">Product</th>
                    <th className="px-5 py-3">Category</th>
                    <th className="px-5 py-3">PKR Pricing</th>
                    <th className="px-5 py-3">Stock</th>
                    <th className="px-5 py-3">Status</th>
                    <th className="px-5 py-3 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.items.length === 0 ? (
                    <tr>
                      <td
                        colSpan={6}
                        className="px-5 py-10 text-center text-slate-500"
                      >
                        No products listed yet. Click &ldquo;Add New Product&rdquo;
                        to publish your first B2B item.
                      </td>
                    </tr>
                  ) : (
                    data.items.map((product) => (
                      <tr key={product.id} className="hover:bg-slate-50/70">
                        <td className="px-5 py-4">
                          <div className="flex items-center gap-3">
                            <div className="h-11 w-14 shrink-0 overflow-hidden rounded-lg bg-slate-100">
                              {product.images[0] ? (
                                <AuthenticatedImage
                                  apiPath={`/supplier/products/${product.id}/images/${product.images[0].id}/content`}
                                  alt={product.name}
                                />
                              ) : (
                                <div className="flex h-full w-full items-center justify-center text-slate-400">
                                  <Package className="h-5 w-5" />
                                </div>
                              )}
                            </div>
                            <div>
                              <p className="font-semibold text-slate-900">
                                {product.name}
                              </p>
                              <p className="text-xs text-slate-500">
                                {product.sku ? `SKU: ${product.sku}` : "No SKU"} ·{" "}
                                {product.images.length} photo(s)
                              </p>
                            </div>
                          </div>
                        </td>
                        <td className="px-5 py-4 text-slate-600">
                          <p className="font-medium text-slate-800">
                            {product.category_name}
                          </p>
                          {product.subcategory_name && (
                            <p className="text-xs text-slate-500">
                              {product.subcategory_name}
                            </p>
                          )}
                        </td>
                        <td className="px-5 py-4">
                          <p className="font-semibold text-slate-900">
                            {formatPkr(product.base_price_pkr)}
                          </p>
                          <p className="inline-flex items-center gap-1 text-xs text-brand-700">
                            <Layers className="h-3 w-3" />
                            {product.pricing_tiers.length} bulk tier(s)
                          </p>
                        </td>
                        <td className="px-5 py-4">
                          <p className="font-semibold text-slate-900">
                            {product.inventory.available_quantity}{" "}
                            {product.unit_of_measure}
                          </p>
                          <span
                            className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                              product.inventory.stock_status === "OUT_OF_STOCK"
                                ? "bg-red-100 text-red-800"
                                : product.inventory.stock_status === "LOW_STOCK"
                                  ? "bg-amber-100 text-amber-800"
                                  : "bg-emerald-100 text-emerald-800"
                            }`}
                          >
                            {product.inventory.stock_status.replace(/_/g, " ")}
                          </span>
                        </td>
                        <td className="px-5 py-4">
                          {product.is_admin_suspended ? (
                            <div>
                              <span className="inline-flex rounded-full bg-red-100 px-2.5 py-0.5 text-xs font-semibold text-red-800">
                                Suspended by Admin
                              </span>
                              {product.admin_suspension_reason && (
                                <p className="mt-1 max-w-[180px] truncate text-[11px] text-red-700">
                                  {product.admin_suspension_reason}
                                </p>
                              )}
                            </div>
                          ) : (
                            <span
                              className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                                product.is_active
                                  ? "bg-emerald-100 text-emerald-800"
                                  : "bg-slate-200 text-slate-700"
                              }`}
                            >
                              {product.is_active ? "Active" : "Inactive"}
                            </span>
                          )}
                        </td>
                        <td className="px-5 py-4 text-right">
                          <div className="inline-flex items-center gap-2">
                            <Link
                              to={`/supplier/products/${product.id}/edit`}
                              className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                            >
                              <Edit3 className="h-3.5 w-3.5" />
                              Edit
                            </Link>
                            {product.is_admin_suspended ? (
                              <span className="inline-flex items-center rounded-lg border border-red-200 bg-red-50 px-3 py-1.5 text-xs font-semibold text-red-700">
                                Locked by Admin
                              </span>
                            ) : (
                              <button
                                type="button"
                                disabled={actionBusyId === product.id}
                                onClick={() =>
                                  toggleProductActive(product.id, product.is_active)
                                }
                                className={`inline-flex items-center gap-1 rounded-lg px-3 py-1.5 text-xs font-semibold disabled:opacity-50 ${
                                  product.is_active
                                    ? "border border-red-200 bg-red-50 text-red-700 hover:bg-red-100"
                                    : "border border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100"
                                }`}
                              >
                                <Power className="h-3.5 w-3.5" />
                                {product.is_active ? "Deactivate" : "Reactivate"}
                              </button>
                            )}
                          </div>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 px-5 py-3 text-sm text-slate-600">
              <span>
                Page {data.page} of {data.total_pages} ({data.total} products)
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  disabled={loading || data.page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <ChevronLeft className="h-4 w-4" />
                  Previous
                </button>
                <button
                  type="button"
                  disabled={loading || data.page >= data.total_pages}
                  onClick={() =>
                    setPage((p) => Math.min(data.total_pages, p + 1))
                  }
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Next
                  <ChevronRight className="h-4 w-4" />
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    </DashboardLayout>
  );
}
