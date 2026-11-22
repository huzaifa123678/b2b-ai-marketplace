import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  Building2,
  CheckCircle2,
  ClipboardList,
  Package,
  Store,
  UserCog,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { api, ApiError } from "../lib/api";
import type { BuyerDashboardResponse } from "../types/auth";

export function BuyerDashboardPage() {
  const [data, setData] = useState<BuyerDashboardResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api
      .getBuyerDashboard()
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err) => {
        if (active) {
          setError(
            err instanceof ApiError
              ? err.message
              : "Failed to load buyer dashboard."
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

  return (
    <DashboardLayout
      title={data ? `Welcome back, ${data.full_name}` : "Buyer Dashboard"}
      subtitle="Manage your wholesale procurement profile and monitor marketplace activity."
    >
      {loading && <LoadingSpinner label="Loading buyer workspace..." />}
      {error && <AlertBanner variant="error" message={error} />}

      {data && (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase tracking-wide text-slate-500">
                Profile Readiness
                <CheckCircle2 className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.profile_completion_percent}%
              </p>
              <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-slate-100">
                <div
                  className="h-full rounded-full bg-brand-600"
                  style={{
                    width: `${data.metrics.profile_completion_percent}%`,
                  }}
                />
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase tracking-wide text-slate-500">
                Platform Suppliers
                <Store className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.available_suppliers_count}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                Registered in database
              </p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase tracking-wide text-slate-500">
                Total Placed Orders
                <Package className="h-4 w-4 text-slate-400" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.total_placed_orders}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                Pending: {data.metrics.pending_orders} &bull; Completed:{" "}
                {data.metrics.completed_orders}
              </p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase tracking-wide text-slate-500">
                Received Quotations
                <ClipboardList className="h-4 w-4 text-slate-400" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.received_quotations}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                RFQ module activates in Stage 3
              </p>
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-100 pb-4">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-brand-50 text-brand-700">
                  <Building2 className="h-5 w-5" />
                </div>
                <div>
                  <h2 className="text-base font-bold text-slate-900">
                    {data.profile.company_name}
                  </h2>
                  <p className="text-xs text-slate-500">
                    {data.profile.industry || "Industry not specified"} &bull;{" "}
                    {data.email}
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <Link
                  to="/marketplace"
                  className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-4 py-2 text-sm font-medium text-white hover:bg-brand-800"
                >
                  <Store className="h-4 w-4" />
                  Browse Marketplace
                </Link>
                <Link
                  to="/buyer/rfqs"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
                >
                  <ClipboardList className="h-4 w-4" />
                  My RFQs
                </Link>
                <Link
                  to="/buyer/quotations"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
                >
                  Quotations
                </Link>
                <Link
                  to="/buyer/orders"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
                >
                  <Package className="h-4 w-4" />
                  My Orders
                </Link>
                <Link
                  to="/profile"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
                >
                  <UserCog className="h-4 w-4" />
                  Edit Buyer Profile
                </Link>
              </div>
            </div>

            <dl className="mt-5 grid gap-4 text-sm sm:grid-cols-2 lg:grid-cols-3">
              <div>
                <dt className="text-xs font-medium uppercase text-slate-400">
                  Contact Person
                </dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {data.profile.full_name}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase text-slate-400">
                  Phone
                </dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {data.profile.phone || "Not added"}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase text-slate-400">
                  Location
                </dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {[data.profile.city, data.profile.country]
                    .filter(Boolean)
                    .join(", ") || "Not added"}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase text-slate-400">
                  Tax ID / NTN
                </dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {data.profile.tax_id || "Not added"}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase text-slate-400">
                  Website
                </dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {data.profile.website || "Not added"}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase text-slate-400">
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
