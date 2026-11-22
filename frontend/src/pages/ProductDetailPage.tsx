import { type FormEvent, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  ArrowLeft,
  BadgeCheck,
  Calculator,
  ClipboardList,
  Layers,
  MapPin,
  Package,
  Store,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { useAuth } from "../context/AuthContext";
import { api, ApiError, resolveMediaUrl } from "../lib/api";
import { formatPkr } from "../lib/format";
import type {
  PriceCalculationResponse,
  ProductDetail,
  PublicSupplierSummary,
} from "../types/marketplace";
import type { RFQDetail } from "../types/rfq";

export function ProductDetailPage() {
  const { productId } = useParams<{ productId: string }>();
  const { user } = useAuth();

  const [product, setProduct] = useState<ProductDetail | null>(null);
  const [selectedImageIdx, setSelectedImageIdx] = useState(0);
  const [quantityInput, setQuantityInput] = useState("1");
  const [quote, setQuote] = useState<PriceCalculationResponse | null>(null);
  const [quoteError, setQuoteError] = useState<string | null>(null);
  const [calculating, setCalculating] = useState(false);

  // Stage 3A/3B RFQ Form state (BUYER only)
  const [rfqQuantity, setRfqQuantity] = useState("1");
  const [rfqTargetPrice, setRfqTargetPrice] = useState("");
  const [rfqDeliveryCity, setRfqDeliveryCity] = useState("");
  const [rfqDeliveryDate, setRfqDeliveryDate] = useState("");
  const [rfqRequirements, setRfqRequirements] = useState("");
  const [availableSuppliers, setAvailableSuppliers] = useState<
    PublicSupplierSummary[]
  >([]);
  const [selectedInvitedSupplierIds, setSelectedInvitedSupplierIds] = useState<
    string[]
  >([]);
  const [rfqSubmitting, setRfqSubmitting] = useState(false);
  const [rfqError, setRfqError] = useState<string | null>(null);
  const [createdRfq, setCreatedRfq] = useState<RFQDetail | null>(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!productId) return;
    let active = true;
    setLoading(true);
    setError(null);
    api
      .getMarketplaceProduct(productId)
      .then((res) => {
        if (!active) return;
        setProduct(res);
        setSelectedImageIdx(0);
        setQuantityInput(String(res.min_order_quantity));
        setRfqQuantity(String(res.min_order_quantity));
      })
      .catch((err) => {
        if (active) {
          setError(
            err instanceof ApiError
              ? err.message
              : "Unable to load product details."
          );
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [productId]);

  useEffect(() => {
    if (!product) return;
    const qty = Number.parseInt(quantityInput, 10);
    if (!Number.isInteger(qty) || qty < 1) {
      setQuote(null);
      setQuoteError("Please enter a valid positive whole number quantity.");
      return;
    }

    let active = true;
    setCalculating(true);
    setQuoteError(null);

    api
      .calculateBulkPrice(product.id, qty)
      .then((res) => {
        if (active) setQuote(res);
      })
      .catch((err) => {
        if (active) {
          setQuote(null);
          setQuoteError(
            err instanceof ApiError
              ? err.message
              : "Failed to calculate bulk price."
          );
        }
      })
      .finally(() => {
        if (active) setCalculating(false);
      });

    return () => {
      active = false;
    };
  }, [product, quantityInput]);

  useEffect(() => {
    if (user?.role !== "BUYER") return;
    let active = true;
    api
      .getMarketplaceSuppliers()
      .then((list) => {
        if (active && Array.isArray(list)) {
          setAvailableSuppliers(list);
        }
      })
      .catch(() => {
        // Non-blocking: primary supplier remains eligible even if directory fails to load
      });
    return () => {
      active = false;
    };
  }, [user?.role]);

  const MAX_RFQ_QUANTITY = 10_000_000;
  const MAX_INVITED_SUPPLIERS = 20;

  const additionalInviteSuppliers = product
    ? availableSuppliers.filter((s) => s.id !== product.supplier_id)
    : [];

  const toggleInvitedSupplier = (supplierId: string) => {
    setSelectedInvitedSupplierIds((prev) =>
      prev.includes(supplierId)
        ? prev.filter((id) => id !== supplierId)
        : [...prev, supplierId]
    );
  };

  const handleRfqSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!product) return;

    const trimmedQty = rfqQuantity.trim();
    const parsedQty = trimmedQty === "" ? Number.NaN : Number(trimmedQty);
    if (!Number.isSafeInteger(parsedQty)) {
      setRfqError("Requested quantity must be a valid whole number.");
      return;
    }
    if (parsedQty < product.min_order_quantity) {
      setRfqError(
        `Requested quantity must be at least ${product.min_order_quantity}.`
      );
      return;
    }
    if (parsedQty > MAX_RFQ_QUANTITY) {
      setRfqError("Requested quantity cannot exceed 10,000,000 units.");
      return;
    }
    if (rfqRequirements.trim().length < 10) {
      setRfqError(
        "Please provide at least 10 characters describing your bulk requirements."
      );
      return;
    }
    if (selectedInvitedSupplierIds.length > MAX_INVITED_SUPPLIERS) {
      setRfqError(
        `You can invite at most ${MAX_INVITED_SUPPLIERS} additional suppliers when creating an RFQ.`
      );
      return;
    }

    setRfqSubmitting(true);
    setRfqError(null);
    setCreatedRfq(null);
    const rawTargetPrice = rfqTargetPrice.trim();
    const normalizedTargetPrice = rawTargetPrice
      ? rawTargetPrice.startsWith(".")
        ? `0${rawTargetPrice}`
        : rawTargetPrice
      : null;
    try {
      const payload = {
        product_id: product.id,
        requested_quantity: parsedQty,
        target_unit_price_pkr: normalizedTargetPrice,
        delivery_city: rfqDeliveryCity.trim() || null,
        required_delivery_date: rfqDeliveryDate || null,
        requirements: rfqRequirements.trim(),
        ...(selectedInvitedSupplierIds.length > 0
          ? { invited_supplier_ids: selectedInvitedSupplierIds }
          : {}),
      };
      const rfq = await api.createBuyerRfq(payload);
      setCreatedRfq(rfq);
      setRfqRequirements("");
      setRfqTargetPrice("");
      setRfqDeliveryDate("");
      setSelectedInvitedSupplierIds([]);
    } catch (err) {
      setRfqError(
        err instanceof ApiError
          ? err.message
          : "Failed to submit quotation request."
      );
    } finally {
      setRfqSubmitting(false);
    }
  };

  return (
    <DashboardLayout
      title={product ? product.name : "Product Details"}
      subtitle="Verified supplier listing with backend-calculated PKR bulk pricing."
    >
      <div className="mb-4">
        <Link
          to="/marketplace"
          className="inline-flex items-center gap-1.5 text-sm font-medium text-brand-700 hover:underline"
        >
          <ArrowLeft className="h-4 w-4" />
          Back to Marketplace Catalog
        </Link>
      </div>

      {loading && <LoadingSpinner label="Loading product details..." />}
      {error && <AlertBanner variant="error" message={error} />}

      {product && (
        <div className="grid gap-6 lg:grid-cols-12">
          <div className="space-y-4 lg:col-span-7">
            <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="aspect-[16/10] bg-slate-100">
                {product.images[selectedImageIdx] ? (
                  <img
                    src={resolveMediaUrl(product.images[selectedImageIdx].url)}
                    alt={product.name}
                    className="h-full w-full object-cover"
                  />
                ) : (
                  <div className="flex h-full w-full items-center justify-center text-slate-400">
                    <Package className="h-14 w-14" />
                  </div>
                )}
              </div>

              {product.images.length > 1 && (
                <div className="flex gap-2 overflow-x-auto border-t border-slate-200 p-3">
                  {product.images.map((img, idx) => (
                    <button
                      key={img.id}
                      type="button"
                      onClick={() => setSelectedImageIdx(idx)}
                      className={`h-16 w-20 shrink-0 overflow-hidden rounded-lg border-2 ${
                        idx === selectedImageIdx
                          ? "border-brand-600"
                          : "border-transparent opacity-75 hover:opacity-100"
                      }`}
                    >
                      <img
                        src={resolveMediaUrl(img.url)}
                        alt={img.original_filename}
                        className="h-full w-full object-cover"
                      />
                    </button>
                  ))}
                </div>
              )}
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
              <div className="flex flex-wrap items-center gap-2 text-xs font-semibold">
                <span className="rounded-full bg-brand-50 px-2.5 py-1 text-brand-800">
                  {product.category_name}
                </span>
                {product.subcategory_name && (
                  <span className="rounded-full bg-slate-100 px-2.5 py-1 text-slate-700">
                    {product.subcategory_name}
                  </span>
                )}
                {product.sku && (
                  <span className="text-slate-400">SKU: {product.sku}</span>
                )}
              </div>

              <h2 className="mt-4 text-lg font-bold text-slate-900">
                Product Description
              </h2>
              <p className="mt-2 whitespace-pre-line text-sm leading-relaxed text-slate-700">
                {product.description}
              </p>

              <div className="mt-6 rounded-xl border border-slate-200 bg-slate-50 p-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <Store className="h-4 w-4 text-brand-700" />
                      <span className="font-bold text-slate-900">
                        {product.supplier.company_name}
                      </span>
                      <span className="inline-flex items-center gap-1 rounded-full bg-white px-2 py-0.5 text-[11px] font-semibold text-slate-700">
                        <BadgeCheck className="h-3.5 w-3.5 text-brand-600" />
                        {product.supplier.verification_status}
                      </span>
                    </div>
                    <p className="mt-1 flex items-center gap-1 text-xs text-slate-500">
                      <MapPin className="h-3.5 w-3.5" />
                      {[product.supplier.city, product.supplier.country]
                        .filter(Boolean)
                        .join(", ") || "Location not specified"}
                      {product.supplier.business_type
                        ? ` · ${product.supplier.business_type}`
                        : ""}
                    </p>
                  </div>
                  <Link
                    to={`/marketplace/suppliers/${product.supplier.id}`}
                    className="rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-100"
                  >
                    View Supplier Profile
                  </Link>
                </div>
              </div>
            </div>
          </div>

          <div className="space-y-4 lg:col-span-5">
            <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                  Base Wholesale Price
                </span>
                <span
                  className={`rounded-full px-2.5 py-1 text-xs font-bold ${
                    product.inventory.stock_status === "LOW_STOCK"
                      ? "bg-amber-100 text-amber-800"
                      : "bg-emerald-100 text-emerald-800"
                  }`}
                >
                  {product.inventory.available_quantity} {product.unit_of_measure}
                  (s) available
                </span>
              </div>

              <p className="mt-2 text-3xl font-extrabold text-slate-900">
                {formatPkr(product.base_price_pkr)}
                <span className="ml-1.5 text-sm font-medium text-slate-500">
                  / {product.unit_of_measure}
                </span>
              </p>
              <p className="mt-1 text-xs text-slate-500">
                Minimum Order Quantity: {product.min_order_quantity}{" "}
                {product.unit_of_measure}(s)
              </p>

              {product.pricing_tiers.length > 0 && (
                <div className="mt-5">
                  <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-600">
                    <Layers className="h-4 w-4 text-brand-700" />
                    Quantity-Based Bulk Pricing Tiers
                  </div>
                  <div className="overflow-hidden rounded-lg border border-slate-200">
                    <table className="min-w-full divide-y divide-slate-200 text-sm">
                      <thead className="bg-slate-50 text-xs font-semibold uppercase text-slate-500">
                        <tr>
                          <th className="px-3.5 py-2 text-left">Quantity</th>
                          <th className="px-3.5 py-2 text-right">Unit Price</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {product.pricing_tiers.map((tier) => {
                          const isApplied = quote?.applied_tier_id === tier.id;
                          return (
                            <tr
                              key={tier.id}
                              className={
                                isApplied
                                  ? "bg-brand-50 font-semibold text-brand-900"
                                  : ""
                              }
                            >
                              <td className="px-3.5 py-2">{tier.label}</td>
                              <td className="px-3.5 py-2 text-right">
                                {formatPkr(tier.unit_price_pkr)}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              <div className="mt-6 border-t border-slate-200 pt-5">
                <div className="flex items-center gap-2 text-sm font-bold text-slate-900">
                  <Calculator className="h-4 w-4 text-brand-700" />
                  Bulk Price Calculator (Backend Exact PKR)
                </div>

                <div className="mt-3">
                  <label
                    htmlFor="bulk-quantity-input"
                    className="block text-xs font-medium text-slate-700"
                  >
                    Select Quantity (max {product.inventory.available_quantity})
                  </label>
                  <input
                    id="bulk-quantity-input"
                    type="number"
                    min={product.min_order_quantity}
                    max={product.inventory.available_quantity}
                    value={quantityInput}
                    onChange={(e) => setQuantityInput(e.target.value)}
                    className="mt-1.5 block w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm font-semibold"
                  />
                </div>

                {quoteError && (
                  <div className="mt-3">
                    <AlertBanner variant="error" message={quoteError} />
                  </div>
                )}

                {calculating && (
                  <p className="mt-3 text-xs font-medium text-slate-500">
                    Calculating exact PKR total...
                  </p>
                )}

                {quote && !quoteError && (
                  <div
                    className="mt-4 space-y-2 rounded-xl border border-brand-100 bg-brand-50/60 p-4 text-sm"
                    data-testid="bulk-price-summary"
                  >
                    <div className="flex justify-between">
                      <span className="text-slate-600">Applied Tier</span>
                      <span className="font-semibold text-brand-900">
                        {quote.applied_tier_label}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-600">Applicable Unit Price</span>
                      <span className="font-semibold text-slate-900">
                        {formatPkr(quote.unit_price_pkr)}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-600">Selected Quantity</span>
                      <span className="font-semibold text-slate-900">
                        {quote.quantity} {product.unit_of_measure}(s)
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-slate-600">Available Stock</span>
                      <span className="font-semibold text-slate-900">
                        {quote.available_stock}
                      </span>
                    </div>
                    {Number(quote.savings_pkr) > 0 && (
                      <div className="flex justify-between text-emerald-700">
                        <span>Bulk Savings</span>
                        <span className="font-semibold">
                          {formatPkr(quote.savings_pkr)}
                        </span>
                      </div>
                    )}
                    <div className="flex justify-between border-t border-brand-200 pt-2.5 text-base font-extrabold text-slate-900">
                      <span>Total Amount</span>
                      <span data-testid="bulk-total-amount">
                        {formatPkr(quote.total_amount_pkr)}
                      </span>
                    </div>
                  </div>
                )}
              </div>
            </div>

            {user?.role === "BUYER" && (
              <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
                <div className="flex items-center gap-2 text-sm font-bold text-slate-900">
                  <ClipboardList className="h-4 w-4 text-brand-700" />
                  Request Bulk Quotation (RFQ)
                </div>
                <p className="mt-1 text-xs text-slate-500">
                  Send custom quantity, pricing, and delivery specifications directly to{" "}
                  <span className="font-semibold text-slate-700">
                    {product.supplier.company_name}
                  </span>
                  .
                </p>

                {createdRfq && (
                  <div className="mt-3 space-y-2">
                    <AlertBanner
                      variant="success"
                      message={`RFQ ${createdRfq.rfq_number} submitted with status ${createdRfq.status}.`}
                    />
                    <Link
                      to="/buyer/rfqs"
                      className="inline-flex items-center text-xs font-semibold text-brand-700 hover:underline"
                    >
                      View My RFQs &rarr;
                    </Link>
                  </div>
                )}

                {rfqError && (
                  <div className="mt-3">
                    <AlertBanner variant="error" message={rfqError} />
                  </div>
                )}

                <form onSubmit={handleRfqSubmit} className="mt-4 space-y-3">
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label
                        htmlFor="rfq-quantity-input"
                        className="block text-xs font-medium text-slate-700"
                      >
                        RFQ Quantity (min {product.min_order_quantity})
                      </label>
                      <input
                        id="rfq-quantity-input"
                        type="number"
                        required
                        min={product.min_order_quantity}
                        max={MAX_RFQ_QUANTITY}
                        value={rfqQuantity}
                        onChange={(e) => setRfqQuantity(e.target.value)}
                        className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                      />
                    </div>
                    <div>
                      <label
                        htmlFor="rfq-target-price-input"
                        className="block text-xs font-medium text-slate-700"
                      >
                        Target Unit Price (PKR, Optional)
                      </label>
                      <input
                        id="rfq-target-price-input"
                        type="number"
                        step="0.01"
                        min="0.01"
                        placeholder="e.g., 21500.00"
                        value={rfqTargetPrice}
                        onChange={(e) => setRfqTargetPrice(e.target.value)}
                        className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                      />
                    </div>
                  </div>

                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label
                        htmlFor="rfq-delivery-city-input"
                        className="block text-xs font-medium text-slate-700"
                      >
                        Delivery City (Optional)
                      </label>
                      <input
                        id="rfq-delivery-city-input"
                        type="text"
                        placeholder="e.g., Lahore"
                        value={rfqDeliveryCity}
                        onChange={(e) => setRfqDeliveryCity(e.target.value)}
                        className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                      />
                    </div>
                    <div>
                      <label
                        htmlFor="rfq-delivery-date-input"
                        className="block text-xs font-medium text-slate-700"
                      >
                        Required Delivery Date (Optional)
                      </label>
                      <input
                        id="rfq-delivery-date-input"
                        type="date"
                        value={rfqDeliveryDate}
                        onChange={(e) => setRfqDeliveryDate(e.target.value)}
                        className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                      />
                    </div>
                  </div>

                  <div>
                    <label
                      htmlFor="rfq-requirements-input"
                      className="block text-xs font-medium text-slate-700"
                    >
                      Specifications &amp; Delivery Requirements
                    </label>
                    <textarea
                      id="rfq-requirements-input"
                      rows={3}
                      required
                      minLength={10}
                      placeholder="Specify packaging, quality standards, inspection terms, or delivery schedule..."
                      value={rfqRequirements}
                      onChange={(e) => setRfqRequirements(e.target.value)}
                      className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                    />
                  </div>

                  {additionalInviteSuppliers.length > 0 && (
                    <fieldset className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                      <legend className="px-1 text-xs font-semibold text-slate-700">
                        Invite Additional Suppliers for Competing Quotes (Optional)
                      </legend>
                      <div className="mb-2 flex items-center justify-between gap-2 text-[11px]">
                        <span className="text-slate-500">
                          {product.supplier.company_name} is automatically included. Select up to {MAX_INVITED_SUPPLIERS} other active suppliers.
                        </span>
                        <span
                          className={`shrink-0 font-semibold ${
                            selectedInvitedSupplierIds.length > MAX_INVITED_SUPPLIERS
                              ? "text-rose-700"
                              : "text-slate-600"
                          }`}
                        >
                          {selectedInvitedSupplierIds.length} / {MAX_INVITED_SUPPLIERS}
                        </span>
                      </div>
                      {selectedInvitedSupplierIds.length > MAX_INVITED_SUPPLIERS && (
                        <p className="mb-2 text-[11px] font-medium text-rose-700">
                          At most {MAX_INVITED_SUPPLIERS} additional suppliers can be invited per RFQ.
                        </p>
                      )}
                      <div className="max-h-36 space-y-1.5 overflow-y-auto">
                        {additionalInviteSuppliers.map((sup) => (
                          <label
                            key={sup.id}
                            className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-xs text-slate-700 hover:bg-white"
                          >
                            <input
                              type="checkbox"
                              checked={selectedInvitedSupplierIds.includes(sup.id)}
                              onChange={() => toggleInvitedSupplier(sup.id)}
                              className="h-3.5 w-3.5 rounded border-slate-300 text-brand-700"
                            />
                            <span className="font-medium text-slate-900">
                              {sup.company_name}
                            </span>
                            {sup.city && (
                              <span className="text-slate-500">({sup.city})</span>
                            )}
                          </label>
                        ))}
                      </div>
                    </fieldset>
                  )}

                  <button
                    type="submit"
                    disabled={rfqSubmitting}
                    className="w-full rounded-lg bg-brand-700 px-4 py-2.5 text-sm font-semibold text-white shadow-sm hover:bg-brand-800 disabled:opacity-50"
                  >
                    {rfqSubmitting ? "Submitting RFQ..." : "Submit RFQ"}
                  </button>
                </form>
              </div>
            )}
          </div>
        </div>
      )}
    </DashboardLayout>
  );
}
