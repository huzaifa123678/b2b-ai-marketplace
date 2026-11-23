import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  ArrowRight,
  Building2,
  CheckCircle2,
  ClipboardList,
  DollarSign,
  FileText,
  Package,
  RefreshCw,
  ShoppingBag,
  Store,
  Truck,
  UserCog,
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
import type { BuyerDashboardResponse } from "../types/auth";

function rfqBadgeClass(status: string): string {
  switch (status) {
    case "OPEN":
      return "bg-sky-100 text-sky-800";
    case "QUOTED":
      return "bg-indigo-100 text-indigo-800";
    case "ACCEPTED":
      return "bg-emerald-100 text-emerald-800";
    case "CANCELLED":
    case "DECLINED":
      return "bg-rose-100 text-rose-800";
    default:
      return "bg-slate-100 text-slate-700";
  }
}

export function BuyerDashboardPage() {
  const [data, setData] = useState<BuyerDashboardResponse | null>(null);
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
      const res = await api.getBuyerDashboard();
      setData(res);
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Failed to load buyer dashboard."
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
  const recentRfqs = data?.recent_rfqs ?? [];
  const recentQuotations = data?.recent_quotations ?? [];
  const recentOrders = data?.recent_orders ?? [];
  const distribution = data?.order_status_distribution ?? [];
  const trends = data?.monthly_order_trends ?? [];

  return (
    <DashboardLayout
      title={data ? `Welcome back, ${data.full_name}` : "Buyer Dashboard"}
      subtitle="Real-time B2B procurement hub for RFQs, supplier quotations, bulk orders, and shipment tracking."
    >
      {loading && <LoadingSpinner label="Loading buyer workspace..." />}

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
          {/* Top Quick Action Command Bar */}
          <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center gap-3">
              <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-brand-50 text-brand-700">
                <Building2 className="h-5 w-5" />
              </div>
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <h2 className="text-base font-bold text-slate-900">
                    {data.profile.company_name}
                  </h2>
                  <span className="rounded-full bg-brand-50 px-2.5 py-0.5 text-[11px] font-semibold text-brand-700">
                    Profile {m.profile_completion_percent}% complete
                  </span>
                </div>
                <p className="text-xs text-slate-500">
                  {data.profile.industry || "Wholesale Procurement"} &bull;{" "}
                  {[data.profile.city, data.profile.country]
                    .filter(Boolean)
                    .join(", ") || data.email}
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Link
                to="/marketplace"
                className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-3.5 py-2 text-xs font-semibold text-white shadow-sm hover:bg-brand-800"
              >
                <Store className="h-4 w-4" />
                Browse Marketplace
              </Link>
              <Link
                to="/buyer/rfqs"
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50"
              >
                <ClipboardList className="h-4 w-4" />
                My RFQs
              </Link>
              <Link
                to="/buyer/quotations"
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50"
              >
                <FileText className="h-4 w-4" />
                View Quotations
              </Link>
              <Link
                to="/buyer/orders"
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-50"
              >
                <Truck className="h-4 w-4" />
                Track Orders
              </Link>
              <button
                type="button"
                onClick={() => void loadDashboard(true)}
                disabled={refreshing}
                aria-label="Refresh buyer dashboard"
                className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
              >
                <RefreshCw
                  className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`}
                />
              </button>
            </div>
          </div>

          {/* Stage 4 KPI Summary Cards */}
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
            <div
              className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              data-testid="buyer-kpi-order-value"
            >
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Confirmed Spend
                <DollarSign className="h-4 w-4 text-emerald-600" />
              </div>
              <p className="mt-2 text-lg font-extrabold text-slate-900">
                {formatPkr(m.total_order_value_pkr ?? "0.00")}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                Excludes cancelled orders
              </p>
            </div>

            <div
              className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              data-testid="buyer-kpi-rfqs"
            >
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Total RFQs
                <ClipboardList className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2 text-2xl font-extrabold text-slate-900">
                {m.total_rfqs ?? 0}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                Active (Open/Quoted):{" "}
                <span className="font-semibold text-brand-700">
                  {m.active_rfqs ?? 0}
                </span>
              </p>
            </div>

            <div
              className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              data-testid="buyer-kpi-quotations"
            >
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Quotations
                <FileText className="h-4 w-4 text-indigo-600" />
              </div>
              <p className="mt-2 text-2xl font-extrabold text-slate-900">
                {m.received_quotations}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                Received from suppliers
              </p>
            </div>

            <div
              className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              data-testid="buyer-kpi-orders"
            >
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Orders Placed
                <ShoppingBag className="h-4 w-4 text-sky-600" />
              </div>
              <p className="mt-2 text-2xl font-extrabold text-slate-900">
                {m.total_placed_orders}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                In progress:{" "}
                <span className="font-semibold text-sky-700">
                  {m.orders_in_progress ?? m.pending_orders}
                </span>
              </p>
            </div>

            <div
              className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm"
              data-testid="buyer-kpi-delivered"
            >
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Delivered
                <CheckCircle2 className="h-4 w-4 text-emerald-600" />
              </div>
              <p className="mt-2 text-2xl font-extrabold text-emerald-700">
                {m.delivered_orders ?? m.completed_orders}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                Cancelled: {m.cancelled_orders ?? 0}
              </p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
              <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                Suppliers
                <Store className="h-4 w-4 text-slate-500" />
              </div>
              <p className="mt-2 text-2xl font-extrabold text-slate-900">
                {m.available_suppliers_count}
              </p>
              <p className="mt-1 text-[11px] text-slate-500">
                Active on marketplace
              </p>
            </div>
          </div>

          {/* Analytics Row */}
          <div className="grid gap-6 lg:grid-cols-2">
            <OrderStatusDistributionCard buckets={distribution} />
            <MonthlyOrderTrendsCard trends={trends} />
          </div>

          {/* C. Recent Orders Overview with Inline Timeline Preview */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div>
                <h3 className="text-sm font-bold text-slate-900">
                  Recent Bulk Orders &amp; Tracking
                </h3>
                <p className="text-xs text-slate-500">
                  Live fulfillment stage and courier references for your latest
                  orders
                </p>
              </div>
              <Link
                to="/buyer/orders"
                className="inline-flex items-center gap-1 text-xs font-semibold text-brand-700 hover:underline"
              >
                View all orders
                <ArrowRight className="h-3.5 w-3.5" />
              </Link>
            </div>

            {recentOrders.length === 0 ? (
              <div className="py-8 text-center">
                <Package className="mx-auto h-8 w-8 text-slate-300" />
                <p className="mt-2 text-xs font-medium text-slate-600">
                  No bulk orders placed yet.
                </p>
                <Link
                  to="/marketplace"
                  className="mt-3 inline-flex items-center gap-1 rounded-lg bg-brand-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-brand-800"
                >
                  Browse Products &amp; Create RFQ
                </Link>
              </div>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="w-full min-w-[680px] text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-100 text-[11px] font-semibold uppercase text-slate-400">
                      <th className="py-2 pr-3">Order #</th>
                      <th className="py-2 pr-3">Product &amp; Supplier</th>
                      <th className="py-2 pr-3">Progress</th>
                      <th className="py-2 pr-3">Tracking</th>
                      <th className="py-2 pr-3 text-right">Total (PKR)</th>
                      <th className="py-2 text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {recentOrders.map((ord) => (
                      <tr key={ord.id} className="hover:bg-slate-50/70">
                        <td className="py-3 pr-3 font-mono font-bold text-brand-800">
                          {ord.order_number}
                        </td>
                        <td className="py-3 pr-3">
                          <p className="font-semibold text-slate-900">
                            {ord.product_name_snapshot}
                          </p>
                          <p className="text-[11px] text-slate-500">
                            {ord.supplier_company_name} &bull;{" "}
                            {ord.ordered_quantity}{" "}
                            {ord.unit_of_measure_snapshot}(s)
                          </p>
                        </td>
                        <td className="py-3 pr-3">
                          <span
                            className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-bold ${orderStatusBadgeClass(
                              ord.status
                            )}`}
                          >
                            {ord.status}
                          </span>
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
                            <span className="text-slate-400">Awaiting dispatch</span>
                          )}
                        </td>
                        <td className="py-3 pr-3 text-right font-bold text-slate-900">
                          {formatPkr(ord.total_price_pkr)}
                        </td>
                        <td className="py-3 text-right">
                          <Link
                            to={`/buyer/orders/${ord.id}`}
                            className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-semibold text-brand-700 hover:bg-brand-50"
                          >
                            Track
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* A & B. RFQs & Quotations Overview */}
          <div className="grid gap-6 lg:grid-cols-2">
            <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between border-b border-slate-100 pb-3">
                <div>
                  <h3 className="text-sm font-bold text-slate-900">
                    Recent RFQs
                  </h3>
                  <p className="text-xs text-slate-500">
                    Your latest requests for quotation and supplier responses
                  </p>
                </div>
                <Link
                  to="/buyer/rfqs"
                  className="inline-flex items-center gap-1 text-xs font-semibold text-brand-700 hover:underline"
                >
                  All RFQs
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </div>
              {recentRfqs.length === 0 ? (
                <p className="py-6 text-center text-xs text-slate-500">
                  No RFQs created yet. Browse the catalog to request bulk quotes.
                </p>
              ) : (
                <ul className="mt-3 divide-y divide-slate-100">
                  {recentRfqs.map((rfq) => (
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
                            className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${rfqBadgeClass(
                              rfq.status
                            )}`}
                          >
                            {rfq.status}
                          </span>
                        </div>
                        <p className="mt-0.5 truncate font-medium text-slate-700">
                          {rfq.product_name_snapshot} ({rfq.requested_quantity}{" "}
                          {rfq.unit_of_measure_snapshot})
                        </p>
                      </div>
                      <div className="shrink-0 text-right">
                        <span className="inline-flex rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-semibold text-slate-700">
                          {rfq.quotation_count} quote(s)
                        </span>
                      </div>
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
                    Compare supplier offers and convert accepted quotes into
                    orders
                  </p>
                </div>
                <Link
                  to="/buyer/quotations"
                  className="inline-flex items-center gap-1 text-xs font-semibold text-brand-700 hover:underline"
                >
                  Compare All
                  <ArrowRight className="h-3.5 w-3.5" />
                </Link>
              </div>
              {recentQuotations.length === 0 ? (
                <p className="py-6 text-center text-xs text-slate-500">
                  No quotations received yet. Suppliers will respond to your open
                  RFQs here.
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
                            className={`rounded-full px-2 py-0.5 text-[10px] font-bold ${rfqBadgeClass(
                              q.status
                            )}`}
                          >
                            {q.status}
                          </span>
                        </div>
                        <p className="mt-0.5 truncate text-slate-600">
                          {q.supplier_company_name} &bull;{" "}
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

          {/* Buyer Business Profile Summary */}
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
              <h3 className="text-sm font-bold text-slate-900">
                Buyer Business Profile
              </h3>
              <Link
                to="/profile"
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                <UserCog className="h-3.5 w-3.5" />
                Edit Buyer Profile
              </Link>
            </div>
            <dl className="mt-4 grid gap-4 text-xs sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <dt className="font-semibold uppercase text-slate-400">
                  Contact Person
                </dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {data.profile.full_name}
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
                  Tax ID / NTN
                </dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {data.profile.tax_id || "Not added"}
                </dd>
              </div>
              <div>
                <dt className="font-semibold uppercase text-slate-400">
                  Shipping / Office Address
                </dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {data.profile.address || "Not added"}
                </dd>
              </div>
            </dl>
          </div>
        </div>
      )}
    </DashboardLayout>
  );
}
