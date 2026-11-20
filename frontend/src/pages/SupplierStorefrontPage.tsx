import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, BadgeCheck, Globe, MapPin, Package, Store } from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { api, ApiError, resolveMediaUrl } from "../lib/api";
import { formatPkr } from "../lib/format";
import type { PublicSupplierStorefront } from "../types/marketplace";

export function SupplierStorefrontPage() {
  const { supplierId } = useParams<{ supplierId: string }>();
  const [storefront, setStorefront] = useState<PublicSupplierStorefront | null>(
    null
  );
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!supplierId) return;
    let active = true;
    api
      .getSupplierStorefront(supplierId)
      .then((res) => {
        if (active) setStorefront(res);
      })
      .catch((err) => {
        if (active) {
          setError(
            err instanceof ApiError
              ? err.message
              : "Failed to load supplier profile."
          );
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [supplierId]);

  return (
    <DashboardLayout
      title={storefront ? storefront.company_name : "Supplier Profile"}
      subtitle="Verified B2B supplier overview and active wholesale catalog."
    >
      <div className="mb-4">
        <Link
          to="/marketplace"
          className="inline-flex items-center gap-1.5 text-sm font-medium text-brand-700 hover:underline"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to Marketplace
        </Link>
      </div>

      {loading && <LoadingSpinner label="Loading supplier storefront..." />}
      {error && <AlertBanner variant="error" message={error} />}

      {storefront && (
        <div className="space-y-6">
          <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="flex items-start gap-3">
                <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-brand-50 text-brand-700">
                  <Store className="h-6 w-6" />
                </div>
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-xl font-bold text-slate-900">
                      {storefront.company_name}
                    </h2>
                    <span className="inline-flex items-center gap-1 rounded-full bg-brand-50 px-2.5 py-0.5 text-xs font-semibold text-brand-800">
                      <BadgeCheck className="h-3.5 w-3.5" />
                      {storefront.verification_status}
                    </span>
                  </div>
                  <p className="mt-1 text-sm text-slate-600">
                    {storefront.business_type || "Wholesale Supplier"}
                  </p>
                  <div className="mt-2 flex flex-wrap gap-4 text-xs text-slate-500">
                    <span className="inline-flex items-center gap-1">
                      <MapPin className="h-3.5 w-3.5" />
                      {[storefront.city, storefront.country]
                        .filter(Boolean)
                        .join(", ") || "Location not specified"}
                    </span>
                    {storefront.website && (
                      <span className="inline-flex items-center gap-1">
                        <Globe className="h-3.5 w-3.5" />
                        {storefront.website}
                      </span>
                    )}
                  </div>
                </div>
              </div>
              <div className="rounded-lg bg-slate-50 px-4 py-2 text-right">
                <p className="text-xs font-medium uppercase text-slate-400">
                  Available Listings
                </p>
                <p className="text-2xl font-bold text-slate-900">
                  {storefront.active_products_count}
                </p>
              </div>
            </div>

            {storefront.description && (
              <p className="mt-4 border-t border-slate-100 pt-4 text-sm leading-relaxed text-slate-700">
                {storefront.description}
              </p>
            )}
          </div>

          <div>
            <h3 className="mb-3 text-base font-bold text-slate-900">
              Available Products ({storefront.products.length})
            </h3>
            {storefront.products.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center text-sm text-slate-500">
                This supplier currently has no in-stock active products.
              </div>
            ) : (
              <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
                {storefront.products.map((product) => (
                  <article
                    key={product.id}
                    className="flex flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm"
                  >
                    <Link
                      to={`/marketplace/products/${product.id}`}
                      className="block aspect-[16/10] bg-slate-100"
                    >
                      {product.images[0] ? (
                        <img
                          src={resolveMediaUrl(product.images[0].url)}
                          alt={product.name}
                          className="h-full w-full object-cover"
                        />
                      ) : (
                        <div className="flex h-full w-full items-center justify-center text-slate-400">
                          <Package className="h-10 w-10" />
                        </div>
                      )}
                    </Link>
                    <div className="flex flex-1 flex-col p-4">
                      <p className="text-xs font-medium text-brand-700">
                        {product.category_name}
                      </p>
                      <Link
                        to={`/marketplace/products/${product.id}`}
                        className="mt-1 font-bold text-slate-900 hover:text-brand-700"
                      >
                        {product.name}
                      </Link>
                      <div className="mt-auto flex items-center justify-between pt-4">
                        <span className="font-extrabold text-slate-900">
                          {formatPkr(product.base_price_pkr)}
                        </span>
                        <span className="text-xs text-emerald-700">
                          {product.inventory.available_quantity} in stock
                        </span>
                      </div>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </DashboardLayout>
  );
}
