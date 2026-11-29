import React, { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  ChevronLeft,
  ChevronRight,
  Layers,
  Package,
  Search,
  SlidersHorizontal,
  Store,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { api, ApiError, resolveMediaUrl } from "../lib/api";
import { formatPkr } from "../lib/format";
import type {
  Category,
  PaginatedProductsResponse,
  PublicSupplierSummary,
} from "../types/marketplace";

export function MarketplaceCatalogPage() {
  const [categories, setCategories] = useState<Category[]>([]);
  const [suppliers, setSuppliers] = useState<PublicSupplierSummary[]>([]);
  const [catalog, setCatalog] = useState<PaginatedProductsResponse | null>(
    null
  );
  const [loadedQueryKey, setLoadedQueryKey] = useState<string | null>(null);

  const [q, setQ] = useState("");
  const [categoryId, setCategoryId] = useState("");
  const [subcategoryId, setSubcategoryId] = useState("");
  const [supplierId, setSupplierId] = useState("");
  const [minPrice, setMinPrice] = useState("");
  const [maxPrice, setMaxPrice] = useState("");
  const [sortBy, setSortBy] = useState("newest");
  const [page, setPage] = useState(1);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const requestIdRef = useRef(0);

  const activeQueryKey = JSON.stringify({
    q,
    categoryId,
    subcategoryId,
    supplierId,
    minPrice,
    maxPrice,
    sortBy,
    page,
  });

  useEffect(() => {
    let active = true;
    Promise.all([api.getCategories(), api.getMarketplaceSuppliers()])
      .then(([cats, sups]) => {
        if (!active) return;
        setCategories(cats);
        setSuppliers(sups);
      })
      .catch(() => {
        // Non-blocking filter metadata load
      });
    return () => {
      active = false;
    };
  }, []);

  const fetchProducts = useCallback(async () => {
    const requestId = ++requestIdRef.current;
    const requestedKey = JSON.stringify({
      q,
      categoryId,
      subcategoryId,
      supplierId,
      minPrice,
      maxPrice,
      sortBy,
      page,
    });
    setLoading(true);
    setError(null);
    try {
      const res = await api.browseMarketplaceProducts({
        q: q || undefined,
        category_id: categoryId || undefined,
        subcategory_id: subcategoryId || undefined,
        supplier_id: supplierId || undefined,
        min_price: minPrice || undefined,
        max_price: maxPrice || undefined,
        sort_by: sortBy,
        page,
        page_size: 9,
      });
      if (requestIdRef.current !== requestId) {
        return;
      }
      const clampedPage = Math.max(1, res.total_pages);
      if (clampedPage < page) {
        // Strictly decreasing clamp recovers out-of-range pages without infinite loops
        setPage(clampedPage);
        return;
      }
      setCatalog(res);
      setLoadedQueryKey(requestedKey);
    } catch (err) {
      if (requestIdRef.current !== requestId) {
        return;
      }
      setCatalog(null);
      setLoadedQueryKey(null);
      setError(
        err instanceof ApiError
          ? err.message
          : "Failed to load marketplace products."
      );
    } finally {
      if (requestIdRef.current === requestId) {
        setLoading(false);
      }
    }
  }, [q, categoryId, subcategoryId, supplierId, minPrice, maxPrice, sortBy, page]);

  useEffect(() => {
    void fetchProducts();
  }, [fetchProducts]);

  const selectedCategory = categories.find((c) => c.id === categoryId);
  const subcategories = selectedCategory?.subcategories ?? [];

  const handleFilterSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (page !== 1) {
      setPage(1);
    } else {
      void fetchProducts();
    }
  };

  const resetFilters = () => {
    setQ("");
    setCategoryId("");
    setSubcategoryId("");
    setSupplierId("");
    setMinPrice("");
    setMaxPrice("");
    setSortBy("newest");
    setPage(1);
  };

  return (
    <DashboardLayout
      title="Wholesale Marketplace Catalog"
      subtitle="Search active, in-stock B2B products from verified suppliers with tiered PKR bulk pricing."
    >
      <div className="space-y-6">
        <form
          onSubmit={handleFilterSubmit}
          className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
        >
          <div className="mb-4 flex items-center justify-between">
            <div className="flex items-center gap-2 text-sm font-semibold text-slate-800">
              <SlidersHorizontal className="h-4 w-4 text-brand-700" />
              Search &amp; Filters
            </div>
            <button
              type="button"
              onClick={resetFilters}
              className="text-xs font-semibold text-brand-700 hover:underline"
            >
              Reset all
            </button>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="relative sm:col-span-2">
              <Search className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
              <input
                type="search"
                aria-label="Search products"
                value={q}
                onChange={(e) => {
                  setQ(e.target.value);
                  setPage(1);
                }}
                placeholder="Search by product name, keywords, SKU, or supplier..."
                className="w-full rounded-lg border border-slate-300 py-2 pl-9 pr-3 text-sm"
              />
            </div>

            <select
              aria-label="Filter by category"
              value={categoryId}
              onChange={(e) => {
                setCategoryId(e.target.value);
                setSubcategoryId("");
                setPage(1);
              }}
              className="w-full min-w-0 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option value="">All Categories</option>
              {categories.map((cat) => (
                <option key={cat.id} value={cat.id}>
                  {cat.name}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by subcategory"
              value={subcategoryId}
              disabled={!categoryId || subcategories.length === 0}
              onChange={(e) => {
                setSubcategoryId(e.target.value);
                setPage(1);
              }}
              className="w-full min-w-0 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm disabled:bg-slate-100 disabled:text-slate-400"
            >
              <option value="">All Subcategories</option>
              {subcategories.map((sub) => (
                <option key={sub.id} value={sub.id}>
                  {sub.name}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by supplier"
              value={supplierId}
              onChange={(e) => {
                setSupplierId(e.target.value);
                setPage(1);
              }}
              className="w-full min-w-0 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option value="">All Suppliers</option>
              {suppliers.map((sup) => (
                <option key={sup.id} value={sup.id}>
                  {sup.company_name} ({sup.active_products_count})
                </option>
              ))}
            </select>

            <input
              type="number"
              min="0"
              step="1"
              aria-label="Minimum price PKR"
              value={minPrice}
              onChange={(e) => {
                setMinPrice(e.target.value);
                setPage(1);
              }}
              placeholder="Min Price (PKR)"
              className="w-full min-w-0 rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />

            <input
              type="number"
              min="0"
              step="1"
              aria-label="Maximum price PKR"
              value={maxPrice}
              onChange={(e) => {
                setMaxPrice(e.target.value);
                setPage(1);
              }}
              placeholder="Max Price (PKR)"
              className="w-full min-w-0 rounded-lg border border-slate-300 px-3 py-2 text-sm"
            />

            <select
              aria-label="Sort products"
              value={sortBy}
              onChange={(e) => {
                setSortBy(e.target.value);
                setPage(1);
              }}
              className="w-full min-w-0 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
            >
              <option value="newest">Newest Listed</option>
              <option value="price_asc">Price: Low to High</option>
              <option value="price_desc">Price: High to Low</option>
              <option value="name_asc">Name: A to Z</option>
            </select>
          </div>
        </form>

        {error && (
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex-1">
              <AlertBanner variant="error" message={error} />
            </div>
            <button
              type="button"
              onClick={() => void fetchProducts()}
              className="rounded-lg border border-red-300 bg-white px-3.5 py-2 text-xs font-semibold text-red-700 hover:bg-red-50"
            >
              Retry
            </button>
          </div>
        )}
        {loading && <LoadingSpinner label="Loading available products..." />}

        {!loading && !error && catalog && loadedQueryKey === activeQueryKey && (
          <>
            <div className="flex items-center justify-between text-sm text-slate-600">
              <span>
                Showing{" "}
                <strong className="text-slate-900">
                  {catalog.items.length}
                </strong>{" "}
                of <strong className="text-slate-900">{catalog.total}</strong>{" "}
                available products
              </span>
              <span>
                Page {catalog.page} of {catalog.total_pages}
              </span>
            </div>

            {catalog.items.length === 0 ? (
              <div className="rounded-xl border border-dashed border-slate-300 bg-white p-12 text-center">
                <Package className="mx-auto h-10 w-10 text-slate-400" />
                <h2 className="mt-3 text-base font-semibold text-slate-900">
                  No matching available products
                </h2>
                <p className="mt-1 text-sm text-slate-500">
                  Try clearing your filters or adjusting the PKR price range.
                </p>
              </div>
            ) : (
              <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
                {catalog.items.map((product) => {
                  const primaryImage = product.images[0];
                  return (
                    <article
                      key={product.id}
                      className="flex flex-col overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm transition hover:shadow-md"
                    >
                      <Link
                        to={`/marketplace/products/${product.id}`}
                        className="relative block aspect-[16/10] bg-slate-100"
                      >
                        {primaryImage ? (
                          <img
                            src={resolveMediaUrl(primaryImage.url)}
                            alt={product.name}
                            className="h-full w-full object-cover"
                          />
                        ) : (
                          <div className="flex h-full w-full items-center justify-center text-slate-400">
                            <Package className="h-10 w-10" />
                          </div>
                        )}
                        <span
                          className={`absolute right-3 top-3 rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                            product.inventory.stock_status === "LOW_STOCK"
                              ? "bg-amber-100 text-amber-800"
                              : "bg-emerald-100 text-emerald-800"
                          }`}
                        >
                          {product.inventory.available_quantity} in stock
                        </span>
                      </Link>

                      <div className="flex flex-1 flex-col p-4">
                        <p className="text-xs font-medium text-brand-700">
                          {product.category_name}
                          {product.subcategory_name
                            ? ` / ${product.subcategory_name}`
                            : ""}
                        </p>

                        <Link
                          to={`/marketplace/products/${product.id}`}
                          className="mt-1 line-clamp-2 text-base font-bold text-slate-900 hover:text-brand-700"
                        >
                          {product.name}
                        </Link>

                        <Link
                          to={`/marketplace/suppliers/${product.supplier.id}`}
                          className="mt-1.5 inline-flex items-center gap-1 text-xs text-slate-500 hover:text-brand-700"
                        >
                          <Store className="h-3.5 w-3.5" />
                          {product.supplier.company_name}
                          {product.supplier.city
                            ? ` · ${product.supplier.city}`
                            : ""}
                        </Link>

                        <div className="mt-auto pt-4">
                          <div className="flex items-baseline justify-between">
                            <div>
                              <span className="text-lg font-extrabold text-slate-900">
                                {formatPkr(product.base_price_pkr)}
                              </span>
                              <span className="ml-1 text-xs text-slate-500">
                                / {product.unit_of_measure}
                              </span>
                            </div>
                            {product.pricing_tiers.length > 0 && (
                              <span className="inline-flex items-center gap-1 rounded-full bg-brand-50 px-2 py-0.5 text-[11px] font-semibold text-brand-800">
                                <Layers className="h-3 w-3" />
                                From {formatPkr(product.lowest_unit_price_pkr)}
                              </span>
                            )}
                          </div>

                          <Link
                            to={`/marketplace/products/${product.id}`}
                            className="mt-3 block w-full rounded-lg bg-brand-700 py-2 text-center text-sm font-semibold text-white hover:bg-brand-800"
                          >
                            View Bulk Pricing &amp; Details
                          </Link>
                        </div>
                      </div>
                    </article>
                  );
                })}
              </div>
            )}

            {catalog.total_pages > 1 && (
              <div className="flex items-center justify-center gap-3 pt-2">
                <button
                  type="button"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                >
                  <ChevronLeft className="h-4 w-4" />
                  Previous
                </button>
                <span className="text-sm font-medium text-slate-600">
                  Page {catalog.page} of {catalog.total_pages}
                </span>
                <button
                  type="button"
                  disabled={page >= catalog.total_pages}
                  onClick={() =>
                    setPage((p) => Math.min(catalog.total_pages, p + 1))
                  }
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                >
                  Next
                  <ChevronRight className="h-4 w-4" />
                </button>
              </div>
            )}
          </>
        )}
      </div>
    </DashboardLayout>
  );
}
