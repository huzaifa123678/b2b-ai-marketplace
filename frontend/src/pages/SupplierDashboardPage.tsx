import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  BadgeCheck,
  Building2,
  ClipboardList,
  Package,
  Store,
  Users,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { api, ApiError } from "../lib/api";
import type { SupplierDashboardResponse } from "../types/auth";

export function SupplierDashboardPage() {
  const [data, setData] = useState<SupplierDashboardResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    api
      .getSupplierDashboard()
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err) => {
        if (active) {
          setError(
            err instanceof ApiError
              ? err.message
              : "Failed to load supplier dashboard."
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
      title={data ? data.profile.company_name : "Supplier Dashboard"}
      subtitle="Manage your verified supplier profile, catalog readiness, and buyer network."
    >
      {loading && <LoadingSpinner label="Loading supplier workspace..." />}
      {error && <AlertBanner variant="error" message={error} />}

      {data && (
        <div className="space-y-6">
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase tracking-wide text-slate-500">
                Verification Status
                <BadgeCheck className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2">
                <span
                  className={`inline-flex rounded-full px-2.5 py-1 text-xs font-bold ${
                    data.metrics.verification_status === "VERIFIED"
                      ? "bg-emerald-100 text-emerald-800"
                      : "bg-amber-100 text-amber-800"
                  }`}
                >
                  {data.metrics.verification_status}
                </span>
              </p>
              <p className="mt-2 text-xs text-slate-500">
                Profile completeness: {data.metrics.profile_completion_percent}%
              </p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase tracking-wide text-slate-500">
                Registered Buyers
                <Users className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.registered_buyers_count}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                Active buyers on platform
              </p>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase tracking-wide text-slate-500">
                Listed Products
                <Package className="h-4 w-4 text-brand-600" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.total_listed_products}
              </p>
              <Link
                to="/supplier/products"
                className="mt-1 inline-block text-xs font-semibold text-brand-700 hover:underline"
              >
                Manage catalog &rarr;
              </Link>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
              <div className="flex items-center justify-between text-xs font-medium uppercase tracking-wide text-slate-500">
                Pending Quotations
                <ClipboardList className="h-4 w-4 text-slate-400" />
              </div>
              <p className="mt-2 text-2xl font-bold text-slate-900">
                {data.metrics.pending_quotations}
              </p>
              <p className="mt-1 text-xs text-slate-500">
                Received orders: {data.metrics.total_received_orders}
              </p>
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-100 pb-4">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-brand-50 text-brand-700">
                  <Store className="h-5 w-5" />
                </div>
                <div>
                  <h2 className="text-base font-bold text-slate-900">
                    Company Business Profile
                  </h2>
                  <p className="text-xs text-slate-500">
                    {data.profile.business_type || "Supplier"} &bull;{" "}
                    {data.profile.registration_number || "No registration # yet"}
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap gap-2">
                <Link
                  to="/supplier/products/new"
                  className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-4 py-2 text-sm font-medium text-white hover:bg-brand-800"
                >
                  <Package className="h-4 w-4" />
                  Add Product
                </Link>
                <Link
                  to="/supplier/inventory"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
                >
                  Inventory
                </Link>
                <Link
                  to="/supplier/rfqs"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
                >
                  <ClipboardList className="h-4 w-4" />
                  Incoming RFQs
                </Link>
                <Link
                  to="/supplier/quotations"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
                >
                  Quotations
                </Link>
                <Link
                  to="/supplier/orders"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
                >
                  Orders
                </Link>
                <Link
                  to="/profile"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
                >
                  <Building2 className="h-4 w-4" />
                  Edit Company Profile
                </Link>
              </div>
            </div>

            <dl className="mt-5 grid gap-4 text-sm sm:grid-cols-2 lg:grid-cols-3">
              <div>
                <dt className="text-xs font-medium uppercase text-slate-400">
                  Primary Contact
                </dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {data.profile.full_name}
                </dd>
              </div>
              <div>
                <dt className="text-xs font-medium uppercase text-slate-400">
                  Contact Email
                </dt>
                <dd className="mt-1 font-medium text-slate-800">
                  {data.profile.contact_email || data.email}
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
                  Tax ID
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
            </dl>

            {data.profile.description && (
              <div className="mt-5 rounded-lg bg-slate-50 p-4 text-sm text-slate-700">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-400">
                  About Company
                </p>
                <p className="mt-1">{data.profile.description}</p>
              </div>
            )}
          </div>
        </div>
      )}
    </DashboardLayout>
  );
}
