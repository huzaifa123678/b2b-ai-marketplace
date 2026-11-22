import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, Boxes, CheckCircle2, Package, Save, XCircle } from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { api, ApiError } from "../lib/api";
import { formatPkr } from "../lib/format";
import type { SupplierInventoryDashboard } from "../types/marketplace";

export function SupplierInventoryPage() {
  const [data, setData] = useState<SupplierInventoryDashboard | null>(null);
  const [stockFilter, setStockFilter] = useState("all");
  const [edits, setEdits] = useState<
    Record<string, { available_quantity: string; low_stock_threshold: string }>
  >({});
  const [loading, setLoading] = useState(true);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const loadInventory = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.getSupplierInventory(stockFilter);
      setData(res);
      const nextEdits: Record<
        string,
        { available_quantity: string; low_stock_threshold: string }
      > = {};
      res.items.forEach((item) => {
        nextEdits[item.product_id] = {
          available_quantity: String(item.available_quantity),
          low_stock_threshold: String(item.low_stock_threshold),
        };
      });
      setEdits(nextEdits);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Failed to load supplier inventory."
      );
    } finally {
      setLoading(false);
    }
  }, [stockFilter]);

  useEffect(() => {
    void loadInventory();
  }, [loadInventory]);

  const saveStock = async (productId: string) => {
    const row = edits[productId];
    if (!row) return;
    setSavingId(productId);
    setError(null);
    setSuccess(null);
    try {
      await api.updateProductInventory(productId, {
        available_quantity: Number.parseInt(row.available_quantity, 10),
        low_stock_threshold: Number.parseInt(row.low_stock_threshold, 10),
      });
      setSuccess("Inventory updated in PostgreSQL.");
      await loadInventory();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Unable to update stock level."
      );
    } finally {
      setSavingId(null);
    }
  };

  return (
    <DashboardLayout
      title="Supplier Inventory Dashboard"
      subtitle="Monitor real-time stock quantities, low-stock alerts, and out-of-stock status."
    >
      {loading && <LoadingSpinner label="Loading inventory records..." />}
      {error && (
        <div className="mb-4">
          <AlertBanner variant="error" message={error} />
        </div>
      )}
      {success && (
        <div className="mb-4">
          <AlertBanner variant="success" message={success} />
        </div>
      )}

      {data && (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase text-slate-500">
                Total Products
                <Package className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.total_products}
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase text-slate-500">
                Active Listings
                <CheckCircle2 className="h-4 w-4 text-emerald-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.active_products}
              </p>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase text-slate-500">
                Available Units
                <Boxes className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.total_available_units}
              </p>
            </div>
            <div className="rounded-xl border border-amber-200 bg-amber-50/40 p-4 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase text-amber-800">
                Low Stock
                <AlertTriangle className="h-4 w-4 text-amber-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-amber-900">
                {data.metrics.low_stock_products}
              </p>
            </div>
            <div className="rounded-xl border border-red-200 bg-red-50/40 p-4 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase text-red-800">
                Out of Stock
                <XCircle className="h-4 w-4 text-red-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-red-900">
                {data.metrics.out_of_stock_products}
              </p>
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
              <h2 className="text-base font-bold text-slate-900">
                Stock Levels by Product
              </h2>
              <div className="flex flex-wrap gap-2">
                {(
                  [
                    ["all", "All"],
                    ["in_stock", "In Stock"],
                    ["low_stock", "Low Stock"],
                    ["out_of_stock", "Out of Stock"],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setStockFilter(key)}
                    className={`rounded-lg px-3 py-1.5 text-xs font-semibold ${
                      stockFilter === key
                        ? "bg-brand-700 text-white"
                        : "bg-slate-100 text-slate-700 hover:bg-slate-200"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-left text-sm">
                <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wider text-slate-500">
                  <tr>
                    <th className="px-5 py-3">Product</th>
                    <th className="px-5 py-3">Base Price</th>
                    <th className="px-5 py-3">Status</th>
                    <th className="px-5 py-3">Available Qty</th>
                    <th className="px-5 py-3">Reserved Qty</th>
                    <th className="px-5 py-3">Low-Stock Threshold</th>
                    <th className="px-5 py-3 text-right">Update</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {data.items.length === 0 ? (
                    <tr>
                      <td
                        colSpan={7}
                        className="px-5 py-8 text-center text-slate-500"
                      >
                        No inventory items match this filter.
                      </td>
                    </tr>
                  ) : (
                    data.items.map((item) => {
                      const edit = edits[item.product_id] || {
                        available_quantity: String(item.available_quantity),
                        low_stock_threshold: String(item.low_stock_threshold),
                      };
                      return (
                        <tr key={item.product_id}>
                          <td className="px-5 py-4">
                            <p className="font-semibold text-slate-900">
                              {item.name}
                            </p>
                            <p className="text-xs text-slate-500">
                              {item.category_name}
                              {item.sku ? ` · ${item.sku}` : ""}
                            </p>
                          </td>
                          <td className="px-5 py-4 text-slate-700">
                            {formatPkr(item.base_price_pkr)}
                          </td>
                          <td className="px-5 py-4">
                            <span
                              className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                                item.stock_status === "OUT_OF_STOCK"
                                  ? "bg-red-100 text-red-800"
                                  : item.stock_status === "LOW_STOCK"
                                    ? "bg-amber-100 text-amber-800"
                                    : "bg-emerald-100 text-emerald-800"
                              }`}
                            >
                              {item.stock_status.replace(/_/g, " ")}
                            </span>
                          </td>
                          <td className="px-5 py-4">
                            <input
                              type="number"
                              min="0"
                              aria-label={`Available stock for ${item.name}`}
                              value={edit.available_quantity}
                              onChange={(e) =>
                                setEdits((prev) => ({
                                  ...prev,
                                  [item.product_id]: {
                                    ...edit,
                                    available_quantity: e.target.value,
                                  },
                                }))
                              }
                              className="w-28 rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm"
                            />
                          </td>
                          <td className="px-5 py-4">
                            <span
                              data-testid={`reserved-qty-${item.product_id}`}
                              className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                                item.reserved_quantity > 0
                                  ? "bg-sky-100 text-sky-800"
                                  : "bg-slate-100 text-slate-600"
                              }`}
                            >
                              {item.reserved_quantity} reserved
                            </span>
                          </td>
                          <td className="px-5 py-4">
                            <input
                              type="number"
                              min="0"
                              aria-label={`Low stock threshold for ${item.name}`}
                              value={edit.low_stock_threshold}
                              onChange={(e) =>
                                setEdits((prev) => ({
                                  ...prev,
                                  [item.product_id]: {
                                    ...edit,
                                    low_stock_threshold: e.target.value,
                                  },
                                }))
                              }
                              className="w-24 rounded-lg border border-slate-300 px-2.5 py-1.5 text-sm"
                            />
                          </td>
                          <td className="px-5 py-4 text-right">
                            <button
                              type="button"
                              disabled={savingId === item.product_id}
                              onClick={() => saveStock(item.product_id)}
                              className="inline-flex items-center gap-1 rounded-lg bg-brand-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-brand-800 disabled:opacity-50"
                            >
                              <Save className="h-3.5 w-3.5" />
                              {savingId === item.product_id ? "Saving..." : "Save"}
                            </button>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </DashboardLayout>
  );
}
