import { BarChart3, PieChart } from "lucide-react";
import { formatPkr } from "../lib/format";
import type { MonthlyOrderTrendPoint, OrderStatusBucket } from "../types/auth";

const STATUS_BAR_COLORS: Record<string, string> = {
  CONFIRMED: "bg-sky-500",
  PROCESSING: "bg-indigo-500",
  SHIPPED: "bg-amber-500",
  DELIVERED: "bg-emerald-500",
  CANCELLED: "bg-rose-400",
};

const STATUS_LABELS: Record<string, string> = {
  CONFIRMED: "Confirmed",
  PROCESSING: "Processing",
  SHIPPED: "Shipped",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};

export function OrderStatusDistributionCard({
  buckets,
}: {
  buckets: OrderStatusBucket[];
}) {
  const total = buckets.reduce((sum, item) => sum + item.count, 0);

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-100 pb-3">
        <div>
          <h3 className="text-sm font-bold text-slate-900">
            Order Status Distribution
          </h3>
          <p className="text-xs text-slate-500">
            Live breakdown across all fulfillment stages
          </p>
        </div>
        <PieChart className="h-4 w-4 text-brand-600" />
      </div>

      {total === 0 ? (
        <div className="py-8 text-center text-xs text-slate-500">
          No orders recorded yet. Status distribution will populate automatically once bulk orders are placed.
        </div>
      ) : (
        <div className="mt-4 space-y-3">
          {buckets.map((bucket) => {
            const pct = total > 0 ? Math.round((bucket.count / total) * 100) : 0;
            return (
              <div key={bucket.status}>
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-slate-700">
                    {STATUS_LABELS[bucket.status] || bucket.status}
                  </span>
                  <span className="font-mono text-slate-600">
                    {bucket.count} ({pct}%)
                  </span>
                </div>
                <div className="mt-1 h-2 w-full overflow-hidden rounded-full bg-slate-100">
                  <div
                    className={`h-full rounded-full transition-all ${
                      STATUS_BAR_COLORS[bucket.status] || "bg-slate-400"
                    }`}
                    style={{ width: `${pct}%` }}
                  />
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}

export function MonthlyOrderTrendsCard({
  trends,
}: {
  trends: MonthlyOrderTrendPoint[];
}) {
  const totalOrders = trends.reduce((sum, item) => sum + item.order_count, 0);
  const maxValue = Math.max(
    ...trends.map((item) => Number(item.order_value_pkr) || 0),
    1
  );

  return (
    <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex items-center justify-between border-b border-slate-100 pb-3">
        <div>
          <h3 className="text-sm font-bold text-slate-900">
            Monthly Order Trends (6 Months)
          </h3>
          <p className="text-xs text-slate-500">
            Confirmed order volume &amp; value (excludes cancelled orders)
          </p>
        </div>
        <BarChart3 className="h-4 w-4 text-brand-600" />
      </div>

      {totalOrders === 0 ? (
        <div className="py-8 text-center text-xs text-slate-500">
          No confirmed order trend data yet. Monthly totals will appear here as orders are completed.
        </div>
      ) : (
        <div className="mt-5 grid grid-cols-6 items-end gap-2 sm:gap-3">
          {trends.map((point) => {
            const numericVal = Number(point.order_value_pkr) || 0;
            const heightPct =
              numericVal > 0 ? Math.max(12, Math.round((numericVal / maxValue) * 100)) : 4;
            return (
              <div
                key={point.month}
                className="flex flex-col items-center gap-1.5"
                title={`${point.label}: ${point.order_count} order(s), ${formatPkr(point.order_value_pkr)}`}
              >
                <span className="text-[10px] font-semibold text-slate-500">
                  {point.order_count}
                </span>
                <div className="flex h-28 w-full items-end justify-center rounded-md bg-slate-50 px-1.5 py-1">
                  <div
                    className={`w-full max-w-[28px] rounded-t-md transition-all ${
                      point.order_count > 0 ? "bg-brand-600" : "bg-slate-200"
                    }`}
                    style={{ height: `${heightPct}%` }}
                  />
                </div>
                <span className="text-[10px] font-medium text-slate-600">
                  {point.label.split(" ")[0]}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
