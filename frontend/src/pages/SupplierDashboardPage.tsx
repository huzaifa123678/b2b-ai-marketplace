import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  AlertTriangle,
  ArrowRight,
  BadgeCheck,
  Boxes,
  Building2,
  ClipboardList,
  DollarSign,
  FileText,
  Package,
  PlusCircle,
  RefreshCw,
  ShoppingBag,
  Store,
  Truck,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import {
  MonthlyOrderTrendsCard,
  OrderStatusDistributionCard,
} from "../components/DashboardAnalytics";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import {
  OrderStatusMiniBar,
  orderStatusBadgeClass,
} from "../components/OrderTimeline";
import { api, ApiError } from "../lib/api";
import { formatPkr } from "../lib/format";
import type { SupplierDashboardResponse } from "../types/auth";

function quoteBadgeClass(status: string): string {
  switch (status) {
    case "PENDING":
      return "bg-amber-100 text-amber-800";
    case "ACCEPTED":
      return "bg-emerald-100 text-emerald-800";
    case "REJECTED":
      return "bg-rose-100 text-rose-800";
    default:
      return "bg-slate-100 text-slate-700";
  }
}

export function SupplierDashboardPage() {
  const [data, setData] = useState<SupplierDashboardResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadDashboard = useCallback(async (silent = false) => {
    if (!silent) {
      setLoading(true);
    } else {
      setRefreshing(true);
    }
    setError(null);
    try {
      const res = await api.getSupplierDashboard();
      setData(res);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Failed to load supplier dashboard."
      );
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void loadDashboard(false);
  }, [loadDashboard]);

  const m = data?.metrics;
  const recentProducts = data?.recent_products ?? [];
  const lowStockAlerts = data?.low_stock_alerts ?? [];
  const rfqOpportunities = data?.rfq_opportunities ?? [];
  const recentQuotations = data?.recent_quotations ?? [];
  const recentOrders = data?.recent_orders ?? [];
  const distribution = data?.order_status_distribution ?? [];
  const trends = data?.monthly_order_trends ?? [];

  return (
    <DashboardLayout
      title={data ? data.profile.company_name : "Supplier Dashboard"}
      subtitle="Enterprise fulfillment hub for product catalog, inventory reservations, incoming RFQs, quotations, and order dispatch."
    >
      {loading && <LoadingSpinner label="Loading supplier workspace..." />}

      {error && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div className="flex-1">
            <AlertBanner variant="error" message={error} />
          </div>
          <button
            type="button"
            onClick={() => void loadDashboard(false)}
            className="rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50"
          >
            Retry
          </button>
        </div>
      )}

      {data && m && (
        <div className="space-y-6">
          {/* Top Supplier Action Bar */}
          <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center gap-3">
              <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-brand-50 text-brand-700">
                <Store className="h-5 w-5" />
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <p className="text-base font-bold text-slate-900">
                    Supplier Workspace Overview
                  </p>
                  <span
                    className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-bold ${
                      m.verification_status === "VERIFIED"
                        ? "bg-emerald-100 text-emerald-800"
                        : "bg-amber-100 text-amber-800"
                    }`}
                  >
                    <BadgeCheck className="h-3.5 w-3.5" />
                    {m.verification_status}
                  </span>
                </div>
                <p className="text-xs text-slate-500">
                  {data.profile.business_type || "Supplier"} &bull; Profile{" "}
                  {m.profile_completion_percent}% complete &bull;{" "}
                  {m.registered_buyers_count} registered buyer(s) on platform
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Link
                to="/supplier/products/new"
                className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-3.5 py-2 text-xs font-semibold text-white shadow-sm hover:bg-brand-800"
              >
                <PlusCircle className="h-4 w-4" />
                Add Product
              </Link>
              <Link
                to="/supplier/inventory"
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50"
              >
                <Boxes className="h-4 w-4" />
                Manage Inventory
              </Link>
              <Link
                to="/supplier/rfqs"
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50"
              >
                <ClipboardList className="h-4 w-4" />
                Incoming RFQs
              </Link>
              <Link
                to="/supplier/quotations"
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50"
              >
                <FileText className="h-4 w-4" />
                Quotations
              </Link>
              <Link
                to="/supplier/orders"
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50"
              >
                <Truck className="h-4 w-4" />
                Process Orders
              </Link>
              <button
                type="button"
                onClick={() => void loadDashboard(true)}
                disabled={refreshing}
                aria-label="Refresh supplier dashboard"
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`}
                />
              </button>
            </div>
          </div>

          {/* Stage 4 Supplier KPI Grid */}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
            <div
              className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              data-testid="supplier-kpi-order-value"
            >
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Confirmed Value
                <DollarSign className="h-4 w-4 text-emerald-600" />
              </div>
              <p className="mt-2 text-lg font-extrabold text-slate-900">
                {formatPkr(m.confirmed_order_value_pkr ?? "0.00")}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                Excludes cancelled orders
              </p>
            </div>

            <div
              className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              data-testid="supplier-kpi-orders"
            >
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Orders Received
                <ShoppingBag className="h-4 w-4 text-indigo-600" />
              </div>
              <p className="mt-2 text-2xl font-extrabold text-slate-900">
                {m.total_received_orders}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                Needs action:{" "}
                <span className="font-semibold text-amber-700">
                  {m.orders_requiring_action ?? 0}
                </span>{" "}
                &bull; Delivered: {m.delivered_orders ?? 0}
              </p>
            </div>

            <div
              className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              data-testid="supplier-kpi-products"
            >
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Catalog Listings
                <Package className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2 text-2xl font-extrabold text-slate-900">
                {m.total_listed_products}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                Active listings:{" "}
                <span className="font-semibold text-emerald-700">
                  {m.active_listings_count ?? m.total_listed_products}
                </span>
              </p>
            </div>

            <div
              className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              data-testid="supplier-kpi-inventory"
            >
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Inventory Units
                <Boxes className="h-4 w-4 text-sky-600" />
              </div>
              <p className="mt-2 text-2xl font-extrabold text-slate-900">
                {m.available_inventory_units ?? 0}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                Reserved:{" "}
                <span className="font-semibold text-sky-700">
                  {m.reserved_inventory_units ?? 0}
                </span>{" "}
                &bull; Low: {m.low_stock_products_count ?? 0}
              </p>
            </div>

            <div
              className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              data-testid="supplier-kpi-rfqs"
            >
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                RFQs Received
                <ClipboardList className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2 text-2xl font-extrabold text-slate-900">
                {m.rfqs_received_count ?? 0}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                Awaiting quote:{" "}
                <span className="font-semibold text-brand-700">
                  {m.pending_rfqs_count ?? 0}
                </span>
              </p>
            </div>

            <div
              className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              data-testid="supplier-kpi-quotations"
            >
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Quotations
                <FileText className="h-4 w-4 text-emerald-600" />
              </div>
              <p className="mt-2 text-2xl font-extrabold text-slate-900">
                {m.quotations_submitted_count ?? m.pending_quotations}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                Accepted: {m.quotations_accepted_count ?? 0} &bull; Pending:{" "}
                {m.pending_quotations}
              </p>
            </div>
          </div>

          {/* Low-Stock Warning Banner */}
          {lowStockAlerts.length > 0 && (
            <section
              className="rounded-xl border border-amber-200 bg-amber-50/80 p-4"
              data-testid="supplier-low-stock-alerts"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2 text-sm font-bold text-amber-900">
                  <AlertTriangle className="h-4 w-4 text-amber-700" />
                  Low-Stock Inventory Warnings ({lowStockAlerts.length})
                </div>
                <Link
                  to="/supplier/inventory"
                  className="text-xs font-semibold text-amber-900 underline hover:text-amber-700"
                >
                  Restock in Inventory &rarr;
                </Link>
              </div>
              <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                {lowStockAlerts.map((item) => (
                  <div
                    key={item.id}
                    className="flex items-center justify-between rounded-lg border border-amber-200 bg-white px-3 py-2 text-xs"
                  >
                    <div className="min-w-0">
                      <p className="truncate font-bold text-slate-900">
                        {item.name}
                      </p>
                      <p className="font-mono text-[11px] text-slate-500">
                        {item.sku || "No SKU"} &bull; Reserved:{" "}
                        {item.reserved_quantity}
                      </p>
                    </div>
                    <span className="ml-2 shrink-0 rounded-full bg-amber-100 px-2 py-0.5 font-bold text-amber-900">
                      {item.available_quantity} left
                    </span>
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Analytics Row */}
          <div className="grid gap-6 lg:grid-cols-2">
            <OrderStatusDistributionCard buckets={distribution} />
            <MonthlyOrderTrendsCard trends={trends} />
          </div>

          {/* D. Incoming Orders Overview */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div>
                <h3 className="text-sm font-bold text-slate-900">
                  Incoming Bulk Orders &amp; Fulfillment Queue
                </h3>
                <p className="text-xs text-slate-500">
                  Start processing confirmed orders, record shipments, and mark
                  deliveries
                </p>
              </div>
              <Link
                to="/supplier/orders"
                className="inline-flex items-center gap-1 text-xs font-semibold text-brand-700 hover:underline"
              >
                Manage all orders
                <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </div>

            {recentOrders.length === 0 ? (
              <div className="py-8 text-center">
                <ShoppingBag className="mx-auto h-8 w-8 text-slate-300" />
                <p className="mt-2 text-xs font-medium text-slate-600">
                  No incoming orders yet. Submit competitive quotations on open
                  RFQs to win bulk orders.
                </p>
              </div>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="w-full min-w-[680px] text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-100 text-[11px] font-semibold uppercase text-slate-400">
                      <th className="py-2 pr-3">Order #</th>
                      <th className="py-2 pr-3">Buyer &amp; Product</th>
                      <th className="py-2 pr-3">Fulfillment Stage</th>
                      <th className="py-2 pr-3">Shipment</th>
                      <th className="py-2 pr-3 text-right">Value (PKR)</th>
                      <th className="py-2 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {recentOrders.map((ord) => {
                      const needsAction =
                        ord.status === "CONFIRMED" ||
                        ord.status === "PROCESSING";
                      return (
                        <tr key={ord.id} className="hover:bg-slate-50/70">
                          <td className="py-3 pr-3 font-mono font-bold text-brand-800">
                            {ord.order_number}
                          </td>
                          <td className="py-3 pr-3">
                            <p className="font-semibold text-slate-900">
                              {ord.product_name_snapshot}
                            </p>
                            <p className="text-[11px] text-slate-500">
                              {ord.buyer_company_name} &bull;{" "}
                              {ord.ordered_quantity}{" "}
                              {ord.unit_of_measure_snapshot}(s)
                            </p>
                          </td>
                          <td className="py-3 pr-3">
                            <div className="flex items-center gap-1.5">
                              <span
                                className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-bold ${orderStatusBadgeClass(
                                  ord.status
                                )}`}
                              >
                                {ord.status}
                              </span>
                              {needsAction && (
                                <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-semibold text-amber-800">
                                  Action needed
                                </span>
                              )}
                            </div>
                            <div className="mt-1.5">
                              <OrderStatusMiniBar status={ord.status} />
                            </div>
                          </td>
                          <td className="py-3 pr-3 font-mono text-[11px] text-slate-600">
                            {ord.tracking_number ? (
                              <div>
                                <p className="font-semibold text-slate-800">
                                  {ord.tracking_number}
                                </p>
                                <p className="text-[10px] text-slate-400">
                                  {ord.carrier_name}
                                </p>
                              </div>
                            ) : (
                              <span className="text-slate-400">Not dispatched</span>
                            )}
                          </td>
                          <td className="py-3 pr-3 text-right font-bold text-slate-900">
                            {formatPkr(ord.total_price_pkr)}
                          </td>
                          <td className="py-3 text-right">
                            <Link
                              to={`/supplier/orders/${ord.id}`}
                              className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-brand-700 hover:bg-brand-50"
                            >
                              {needsAction ? "Fulfill" : "View"}
                            </Link>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* B & C. RFQ Opportunities & Quotation Performance */}
          <div className="grid gap-6 lg:grid-cols-2">
            <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between border-b border-slate-100 pb-3">
                <div>
                  <h3 className="text-sm font-bold text-slate-900">
                    Open RFQ Opportunities
                  </h3>
                  <p className="text-xs text-slate-500">
                    Active buyer inquiries matching your catalog or invitations
                  </p>
                </div>
                <Link
                  to="/supplier/rfqs"
                  className="inline-flex items-center gap-1 text-xs font-semibold text-brand-700 hover:underline"
                >
                  All RFQs
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </div>
              {rfqOpportunities.length === 0 ? (
                <p className="py-6 text-center text-xs text-slate-500">
                  No open RFQ opportunities right now.
                </p>
              ) : (
                <ul className="mt-3 divide-y divide-slate-100">
                  {rfqOpportunities.map((rfq) => (
                    <li
                      key={rfq.id}
                      className="flex items-center justify-between gap-3 py-2.5 text-xs"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-mono font-bold text-slate-800">
                            {rfq.rfq_number}
                          </span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${
                              rfq.has_submitted_quotation
                                ? "bg-emerald-100 text-emerald-800"
                                : "bg-sky-100 text-sky-800"
                            }`}
                          >
                            {rfq.has_submitted_quotation
                              ? "Quoted"
                              : "Ready to Quote"}
                          </span>
                        </div>
                        <p className="mt-0.5 truncate font-medium text-slate-700">
                          {rfq.buyer_company_name} &bull;{" "}
                          {rfq.product_name_snapshot} ({rfq.requested_quantity}{" "}
                          {rfq.unit_of_measure_snapshot})
                        </p>
                      </div>
                      <Link
                        to="/supplier/rfqs"
                        className="shrink-0 rounded-md border border-slate-200 px-2.5 py-1 text-[11px] font-semibold text-brand-700 hover:bg-brand-50"
                      >
                        Open
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between border-b border-slate-100 pb-3">
                <div>
                  <h3 className="text-sm font-bold text-slate-900">
                    Recent Quotations
                  </h3>
                  <p className="text-xs text-slate-500">
                    Submitted: {m.quotations_submitted_count ?? 0} &bull;
                    Accepted: {m.quotations_accepted_count ?? 0} &bull; Pending:{" "}
                    {m.pending_quotations}
                  </p>
                </div>
                <Link
                  to="/supplier/quotations"
                  className="inline-flex items-center gap-1 text-xs font-semibold text-brand-700 hover:underline"
                >
                  All Quotations
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </div>
              {recentQuotations.length === 0 ? (
                <p className="py-6 text-center text-xs text-slate-500">
                  No quotations submitted yet.
                </p>
              ) : (
                <ul className="mt-3 divide-y divide-slate-100">
                  {recentQuotations.map((q) => (
                    <li
                      key={q.id}
                      className="flex items-center justify-between gap-3 py-2.5 text-xs"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <span className="font-mono font-bold text-slate-800">
                            {q.quotation_number}
                          </span>
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${quoteBadgeClass(
                              q.status
                            )}`}
                          >
                            {q.status}
                          </span>
                        </div>
                        <p className="mt-0.5 truncate text-slate-600">
                          {q.buyer_company_name} &bull;{" "}
                          {q.product_name_snapshot}
                        </p>
                      </div>
                      <div className="shrink-0 text-right">
                        <p className="font-bold text-brand-800">
                          {formatPkr(q.total_price_pkr)}
                        </p>
                        <p className="text-[10px] text-slate-500">
                          {q.delivery_lead_time_days}d lead
                        </p>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>

          {/* A. Product & Inventory Snapshot */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div>
                <h3 className="text-sm font-bold text-slate-900">
                  Product Catalog &amp; Stock Snapshot
                </h3>
                <p className="text-xs text-slate-500">
                  Latest catalog items with real-time available vs. reserved
                  inventory
                </p>
              </div>
              <Link
                to="/supplier/products"
                className="inline-flex items-center gap-1 text-xs font-semibold text-brand-700 hover:underline"
              >
                Manage catalog
                <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </div>
            {recentProducts.length === 0 ? (
              <p className="py-6 text-center text-xs text-slate-500">
                No products listed yet. Add your first B2B product to start
                receiving RFQs.
              </p>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="w-full min-w-[560px] text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-100 text-[11px] font-semibold uppercase text-slate-400">
                      <th className="py-2 pr-3">Product</th>
                      <th className="py-2 pr-3">SKU</th>
                      <th className="py-2 pr-3 text-right">Base Price</th>
                      <th className="py-2 pr-3 text-right">Available</th>
                      <th className="py-2 pr-3 text-right">Reserved</th>
                      <th className="py-2 text-right">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {recentProducts.map((prod) => (
                      <tr key={prod.id}>
                        <td className="py-2.5 pr-3 font-semibold text-slate-900">
                          {prod.name}
                        </td>
                        <td className="py-2.5 pr-3 font-mono text-[11px] text-slate-500">
                          {prod.sku || "—"}
                        </td>
                        <td className="py-2.5 pr-3 text-right font-medium text-slate-800">
                          {formatPkr(prod.base_price_pkr)}
                        </td>
                        <td className="py-2.5 pr-3 text-right font-bold text-slate-900">
                          {prod.available_quantity}
                        </td>
                        <td className="py-2.5 pr-3 text-right font-semibold text-sky-700">
                          {prod.reserved_quantity}
                        </td>
                        <td className="py-2.5 text-right">
                          {prod.is_admin_suspended ? (
                            <span className="rounded-full bg-rose-100 px-2 py-0.5 text-[10px] font-bold text-rose-800">
                              Suspended
                            </span>
                          ) : prod.is_low_stock ? (
                            <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-bold text-amber-800">
                              Low Stock
                            </span>
                          ) : prod.is_active ? (
                            <span className="rounded-full bg-emerald-100 px-2 py-0.5 text-[10px] font-bold text-emerald-800">
                              Active
                            </span>
                          ) : (
                            <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[10px] font-bold text-slate-600">
                              Inactive
                            </span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* Compact Company Profile Card */}
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
              <h3 className="text-sm font-bold text-slate-900">
                Company Business Profile
              </h3>
              <Link
                to="/profile"
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                <Building2 className="h-3.5 w-3.5" />
                Edit Company Profile
              </Link>
            </div>
            <dl className="mt-4 grid gap-4 text-xs sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <dt className="font-semibold uppercase text-slate-400">
                  Primary Contact
                </dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {data.profile.full_name}
                </dd>
              </div>
              <div>
                <dt className="font-semibold uppercase text-slate-400">
                  Contact Email
                </dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {data.profile.contact_email || data.email}
                </dd>
              </div>
              <div>
                <dt className="font-semibold uppercase text-slate-400">Phone</dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {data.profile.phone || "Not added"}
                </dd>
              </div>
              <div>
                <dt className="font-semibold uppercase text-slate-400">
                  Location
                </dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {[data.profile.city, data.profile.country]
                    .filter(Boolean)
                    .join(", ") || "Not added"}
                </dd>
              </div>
            </dl>
          </div>
        </div>
      )}
    </DashboardLayout>
  );
}
