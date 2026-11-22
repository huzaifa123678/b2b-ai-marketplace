import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Building2,
  Calendar,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  FileText,
  MapPin,
  Package,
  XCircle,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { api, ApiError } from "../lib/api";
import { formatPkr } from "../lib/format";
import type { RFQDetail, RFQStatus } from "../types/rfq";

const MAX_QUOTED_QUANTITY = 10_000_000;
const MAX_LEAD_TIME_DAYS = 365;
const MAX_UNIT_PRICE_PAISAS = 99_999_999_999n; // Rs. 999,999,999.99
const MAX_TOTAL_PRICE_PAISAS = 99_999_999_999_999n; // Rs. 999,999,999,999.99
const DECIMAL_PRICE_RE = /^\d+(?:\.\d{1,2})?$/;
const ISO_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;

interface QuoteDraft {
  quantity: string;
  unitPrice: string;
  leadDays: string;
  validUntil: string;
  notes: string;
}

function normalizeDecimalPriceInput(raw: string): string {
  const trimmed = raw.trim();
  if (trimmed.startsWith(".")) {
    return `0${trimmed}`;
  }
  return trimmed;
}

function parsePkrToPaisas(raw: string): bigint | null {
  const normalized = normalizeDecimalPriceInput(raw);
  if (!DECIMAL_PRICE_RE.test(normalized)) {
    return null;
  }
  const [whole, frac = ""] = normalized.split(".");
  return BigInt(whole) * 100n + BigInt(frac.padEnd(2, "0"));
}

function formatPaisasToDecimalString(paisas: bigint): string {
  const wholePart = paisas / 100n;
  const fracPart = (paisas % 100n).toString().padStart(2, "0");
  return `${wholePart.toString()}.${fracPart}`;
}

function computeExactPkrTotal(qtyRaw: string, unitPriceRaw: string): string | null {
  const trimmedQty = qtyRaw.trim();
  const parsedQty = trimmedQty === "" ? Number.NaN : Number(trimmedQty);
  if (!Number.isSafeInteger(parsedQty) || parsedQty < 1 || parsedQty > MAX_QUOTED_QUANTITY) {
    return null;
  }
  const paisas = parsePkrToPaisas(unitPriceRaw);
  if (paisas === null || paisas <= 0n || paisas > MAX_UNIT_PRICE_PAISAS) {
    return null;
  }
  const totalPaisas = paisas * BigInt(parsedQty);
  if (totalPaisas > MAX_TOTAL_PRICE_PAISAS) {
    return null;
  }
  return formatPaisasToDecimalString(totalPaisas);
}

function getLocalTodayIso(offsetDays = 0): string {
  const d = new Date();
  d.setHours(0, 0, 0, 0);
  d.setDate(d.getDate() + offsetDays);
  const year = d.getFullYear();
  const month = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function isValidCalendarIsoDate(value: string): boolean {
  const match = ISO_DATE_RE.exec(value);
  if (!match) return false;
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const dateObj = new Date(year, month - 1, day);
  return (
    dateObj.getFullYear() === year &&
    dateObj.getMonth() === month - 1 &&
    dateObj.getDate() === day
  );
}

const STATUS_FILTERS: Array<{ label: string; value: RFQStatus | "ALL" }> = [
  { label: "All Incoming", value: "ALL" },
  { label: "Open", value: "OPEN" },
  { label: "Quoted", value: "QUOTED" },
  { label: "Accepted", value: "ACCEPTED" },
  { label: "Declined", value: "DECLINED" },
  { label: "Cancelled", value: "CANCELLED" },
];

function statusBadgeClass(status: RFQStatus): string {
  switch (status) {
    case "OPEN":
      return "bg-sky-100 text-sky-800";
    case "QUOTED":
      return "bg-indigo-100 text-indigo-800";
    case "ACCEPTED":
      return "bg-emerald-100 text-emerald-800";
    case "DECLINED":
      return "bg-rose-100 text-rose-800";
    case "CANCELLED":
      return "bg-slate-200 text-slate-700";
    case "EXPIRED":
      return "bg-amber-100 text-amber-800";
    default:
      return "bg-slate-100 text-slate-700";
  }
}

export function SupplierRfqsPage() {
  const [statusFilter, setStatusFilter] = useState<RFQStatus | "ALL">("ALL");
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [rfqs, setRfqs] = useState<RFQDetail[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  // Per-RFQ isolated drafts, submission states, active-offer tracking, and conflict guards
  const [quoteDrafts, setQuoteDrafts] = useState<Record<string, QuoteDraft>>({});
  const [declineDrafts, setDeclineDrafts] = useState<Record<string, string>>({});
  const [submittingIds, setSubmittingIds] = useState<Record<string, boolean>>({});
  const [staleConflictIds, setStaleConflictIds] = useState<Record<string, boolean>>({});
  const [activePendingRfqIds, setActivePendingRfqIds] = useState<Set<string>>(
    () => new Set()
  );

  const requestSeqRef = useRef(0);
  const offersSeqRef = useRef(0);
  const mountedRef = useRef(true);
  const statusFilterRef = useRef<RFQStatus | "ALL">(statusFilter);
  const pageRef = useRef<number>(page);
  statusFilterRef.current = statusFilter;
  pageRef.current = page;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestSeqRef.current += 1;
      offersSeqRef.current += 1;
    };
  }, []);

  const refreshActivePendingOffers = useCallback(async () => {
    const seq = ++offersSeqRef.current;
    try {
      const pendingRes = await api.getSupplierQuotations({
        status: "PENDING",
        page: 1,
        page_size: 50,
      });
      if (!mountedRef.current || seq !== offersSeqRef.current) {
        return;
      }
      const nextSet = new Set<string>();
      for (const item of pendingRes.items) {
        if (item.status === "PENDING" && !item.is_expired) {
          nextSet.add(item.rfq_id);
        }
      }
      setActivePendingRfqIds(nextSet);
    } catch {
      // Non-blocking fallback: backend rfq.has_active_quotation and local submission tracking still apply
    }
  }, []);

  const loadRfqs = useCallback(
    async (
      selectedStatus: RFQStatus | "ALL",
      targetPage: number,
      options?: { preserveError?: boolean; silent?: boolean }
    ) => {
      const seq = ++requestSeqRef.current;
      if (!options?.silent) {
        setLoading(true);
      }
      if (!options?.preserveError) {
        setError(null);
      }
      try {
        const res = await api.getSupplierRfqs({
          status: selectedStatus === "ALL" ? undefined : selectedStatus,
          page: targetPage,
          page_size: 50,
        });
        if (!mountedRef.current || seq !== requestSeqRef.current) {
          return;
        }
        const computedTotalPages = Math.max(1, res.total_pages || 1);
        setRfqs(res.items);
        setTotal(res.total);
        setTotalPages(computedTotalPages);
        setStaleConflictIds({});
        if (res.items.length === 0 && targetPage > computedTotalPages) {
          pageRef.current = computedTotalPages;
          setPage(computedTotalPages);
        }
      } catch (err) {
        if (!mountedRef.current || seq !== requestSeqRef.current) {
          return;
        }
        setRfqs([]);
        setTotal(0);
        setTotalPages(1);
        setError(
          err instanceof ApiError
            ? err.message
            : "Failed to load incoming quotation requests."
        );
      } finally {
        if (mountedRef.current && seq === requestSeqRef.current) {
          setLoading(false);
        }
      }
    },
    []
  );

  useEffect(() => {
    void loadRfqs(statusFilter, page);
    void refreshActivePendingOffers();
  }, [loadRfqs, refreshActivePendingOffers, statusFilter, page]);

  const handleConfirmDecline = async (rfqId: string) => {
    const reasonText = (declineDrafts[rfqId] ?? "").trim();
    setSubmittingIds((prev) => ({ ...prev, [rfqId]: true }));
    setError(null);
    setFeedback(null);
    try {
      const updated = await api.declineSupplierRfq(rfqId, {
        reason: reasonText || null,
      });
      if (!mountedRef.current) {
        return;
      }
      setFeedback(`RFQ ${updated.rfq_number} has been declined.`);
      setDeclineDrafts((prev) => {
        const next = { ...prev };
        delete next[rfqId];
        return next;
      });
      await loadRfqs(statusFilterRef.current, pageRef.current, {
        silent: true,
      });
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setError(
        err instanceof ApiError ? err.message : "Failed to decline RFQ."
      );
      if (err instanceof ApiError && err.status === 409) {
        setStaleConflictIds((prev) => ({ ...prev, [rfqId]: true }));
        setDeclineDrafts((prev) => {
          const next = { ...prev };
          delete next[rfqId];
          return next;
        });
        await loadRfqs(statusFilterRef.current, pageRef.current, {
          preserveError: true,
          silent: true,
        });
      }
    } finally {
      if (mountedRef.current) {
        setSubmittingIds((prev) => {
          const next = { ...prev };
          delete next[rfqId];
          return next;
        });
      }
    }
  };

  const handleSubmitQuotation = async (rfqId: string) => {
    const draft = quoteDrafts[rfqId];
    if (!draft) return;

    const trimmedQty = draft.quantity.trim();
    const parsedQty = trimmedQty === "" ? Number.NaN : Number(trimmedQty);
    if (
      !Number.isSafeInteger(parsedQty) ||
      parsedQty < 1 ||
      parsedQty > MAX_QUOTED_QUANTITY
    ) {
      setError("Quoted quantity must be a whole number between 1 and 10,000,000.");
      return;
    }

    const normalizedPrice = normalizeDecimalPriceInput(draft.unitPrice);
    const unitPaisas = parsePkrToPaisas(normalizedPrice);
    if (unitPaisas === null || unitPaisas <= 0n) {
      setError(
        "Unit price (PKR) must be a positive amount with up to 2 decimal places."
      );
      return;
    }
    if (unitPaisas > MAX_UNIT_PRICE_PAISAS) {
      setError("Unit price (PKR) cannot exceed Rs. 999,999,999.99.");
      return;
    }

    const totalPaisas = unitPaisas * BigInt(parsedQty);
    if (totalPaisas > MAX_TOTAL_PRICE_PAISAS) {
      setError("Total quotation amount cannot exceed Rs. 999,999,999,999.99.");
      return;
    }

    const trimmedDays = draft.leadDays.trim();
    const parsedDays = trimmedDays === "" ? Number.NaN : Number(trimmedDays);
    if (
      !Number.isSafeInteger(parsedDays) ||
      parsedDays < 1 ||
      parsedDays > MAX_LEAD_TIME_DAYS
    ) {
      setError("Delivery lead time must be a whole number between 1 and 365 days.");
      return;
    }

    const trimmedValidUntil = draft.validUntil.trim();
    if (trimmedValidUntil) {
      if (!isValidCalendarIsoDate(trimmedValidUntil)) {
        setError("Quotation validity date must be a valid YYYY-MM-DD date.");
        return;
      }
      const todayIso = getLocalTodayIso(0);
      const maxIso = getLocalTodayIso(365);
      if (trimmedValidUntil < todayIso) {
        setError("Quotation validity date cannot be in the past.");
        return;
      }
      if (trimmedValidUntil > maxIso) {
        setError("Quotation validity date cannot exceed 365 days from today.");
        return;
      }
    }

    setSubmittingIds((prev) => ({ ...prev, [rfqId]: true }));
    setError(null);
    setFeedback(null);
    try {
      const created = await api.submitSupplierQuotation(rfqId, {
        quoted_quantity: parsedQty,
        unit_price_pkr: normalizedPrice,
        delivery_lead_time_days: parsedDays,
        valid_until: trimmedValidUntil || null,
        supplier_notes: draft.notes.trim() || null,
      });
      if (!mountedRef.current) {
        return;
      }
      setFeedback(
        `Quotation ${created.quotation_number} submitted (${formatPkr(
          created.total_price_pkr
        )}).`
      );
      setActivePendingRfqIds((prev) => {
        const next = new Set(prev);
        next.add(rfqId);
        return next;
      });
      setQuoteDrafts((prev) => {
        const next = { ...prev };
        delete next[rfqId];
        return next;
      });
      await loadRfqs(statusFilterRef.current, pageRef.current, {
        silent: true,
      });
      void refreshActivePendingOffers();
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setError(
        err instanceof ApiError ? err.message : "Failed to submit quotation."
      );
      if (err instanceof ApiError && err.status === 409) {
        setStaleConflictIds((prev) => ({ ...prev, [rfqId]: true }));
        setQuoteDrafts((prev) => {
          const next = { ...prev };
          delete next[rfqId];
          return next;
        });
        await loadRfqs(statusFilterRef.current, pageRef.current, {
          preserveError: true,
          silent: true,
        });
        void refreshActivePendingOffers();
      }
    } finally {
      if (mountedRef.current) {
        setSubmittingIds((prev) => {
          const next = { ...prev };
          delete next[rfqId];
          return next;
        });
      }
    }
  };

  const updateQuoteDraft = (rfqId: string, patch: Partial<QuoteDraft>) => {
    setQuoteDrafts((prev) => {
      const existing = prev[rfqId];
      if (!existing) return prev;
      return {
        ...prev,
        [rfqId]: { ...existing, ...patch },
      };
    });
  };

  return (
    <DashboardLayout
      title="Incoming Quotation Requests (RFQs)"
      subtitle="Review bulk procurement inquiries directed exclusively to your supplier catalog."
    >
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <div
          className="flex flex-wrap gap-2"
          role="group"
          aria-label="Filter incoming supplier RFQs by status"
        >
          {STATUS_FILTERS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              onClick={() => {
                statusFilterRef.current = opt.value;
                pageRef.current = 1;
                setStatusFilter(opt.value);
                setPage(1);
              }}
              className={`rounded-lg px-3.5 py-1.5 text-xs font-semibold transition ${
                statusFilter === opt.value
                  ? "bg-brand-700 text-white shadow-sm"
                  : "border border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
              }`}
            >
              {opt.label}
            </button>
          ))}
        </div>
        <Link
          to="/supplier/quotations"
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-800 hover:bg-slate-50"
        >
          <FileText className="h-3.5 w-3.5" />
          Submitted Quotations
        </Link>
      </div>

      {feedback && (
        <div className="mb-4">
          <AlertBanner variant="success" message={feedback} />
        </div>
      )}
      {error && (
        <div className="mb-4">
          <AlertBanner variant="error" message={error} />
        </div>
      )}

      {loading ? (
        <LoadingSpinner label="Loading incoming RFQs..." />
      ) : error && rfqs.length === 0 ? null : rfqs.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center">
          <ClipboardList className="mx-auto h-10 w-10 text-slate-400" />
          <h2 className="mt-3 text-base font-bold text-slate-900">
            No incoming RFQs found
          </h2>
          <p className="mt-1 text-sm text-slate-500">
            {statusFilter === "ALL"
              ? "When buyers submit bulk quotation requests for your listed products, they will appear here."
              : `There are currently no incoming RFQs with status ${statusFilter}.`}
          </p>
        </div>
      ) : (
        <div className="space-y-4">
          <p className="text-xs font-medium text-slate-500">
            Showing {rfqs.length} of {total} incoming RFQ(s)
          </p>
          {rfqs.map((rfq) => {
            const isInvitedOnly =
              Array.isArray(rfq.eligible_supplier_ids) &&
              rfq.eligible_supplier_ids.length > 0 &&
              !rfq.eligible_supplier_ids.includes(rfq.supplier_id);
            const hasActiveOffer =
              typeof rfq.has_active_quotation === "boolean"
                ? rfq.has_active_quotation
                : activePendingRfqIds.has(rfq.id);
            const canQuote =
              (rfq.status === "OPEN" || rfq.status === "QUOTED") &&
              !hasActiveOffer;
            const canDecline =
              rfq.status === "OPEN" &&
              (rfq.can_decline !== undefined && rfq.can_decline !== null
                ? rfq.can_decline
                : !isInvitedOnly);
            const quoteDraft = quoteDrafts[rfq.id];
            const isDeclining = Object.prototype.hasOwnProperty.call(
              declineDrafts,
              rfq.id
            );
            const isSubmitting = Boolean(submittingIds[rfq.id]);
            const isStaleBlocked = Boolean(staleConflictIds[rfq.id]);
            const previewTotal = quoteDraft
              ? computeExactPkrTotal(quoteDraft.quantity, quoteDraft.unitPrice)
              : null;

            return (
              <article
                key={rfq.id}
                className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
                data-testid={`supplier-rfq-card-${rfq.rfq_number}`}
              >
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold text-brand-800">
                        {rfq.rfq_number}
                      </span>
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-xs font-bold ${statusBadgeClass(
                          rfq.status
                        )}`}
                      >
                        {rfq.status}
                      </span>
                    </div>
                    <h2 className="mt-1.5 flex items-center gap-1.5 text-base font-bold text-slate-900">
                      <Package className="h-4 w-4 text-brand-700" />
                      {rfq.product_name_snapshot}
                    </h2>
                    <p className="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500">
                      <Building2 className="h-3.5 w-3.5" />
                      Buyer:{" "}
                      <span className="font-semibold text-slate-700">
                        {rfq.buyer_company_name}
                      </span>
                      {rfq.buyer_city ? ` (${rfq.buyer_city})` : ""}
                    </p>
                  </div>

                  <div className="text-right">
                    <p className="text-sm font-bold text-slate-900">
                      {rfq.requested_quantity} {rfq.unit_of_measure_snapshot}(s)
                    </p>
                    {rfq.target_unit_price_pkr && (
                      <p className="text-xs font-medium text-slate-600">
                        Buyer Target: {formatPkr(rfq.target_unit_price_pkr)} /{" "}
                        {rfq.unit_of_measure_snapshot}
                      </p>
                    )}
                  </div>
                </div>

                <div className="mt-3 space-y-2 text-sm text-slate-700">
                  <p className="whitespace-pre-line">{rfq.requirements}</p>
                  <div className="flex flex-wrap gap-4 text-xs text-slate-500">
                    {rfq.delivery_city && (
                      <span className="inline-flex items-center gap-1">
                        <MapPin className="h-3.5 w-3.5" />
                        Delivery City: {rfq.delivery_city}
                      </span>
                    )}
                    {rfq.delivery_address && (
                      <span>Address: {rfq.delivery_address}</span>
                    )}
                    {rfq.required_delivery_date && (
                      <span className="inline-flex items-center gap-1">
                        <Calendar className="h-3.5 w-3.5" />
                        Required By: {rfq.required_delivery_date}
                      </span>
                    )}
                  </div>
                  {rfq.status_reason && (
                    <div className="rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-700">
                      <span className="font-semibold">Status Note:</span>{" "}
                      {rfq.status_reason}
                    </div>
                  )}
                </div>

                {(canQuote || canDecline || hasActiveOffer) && (
                  <div className="mt-4 border-t border-slate-100 pt-3">
                    {canQuote && quoteDraft ? (
                      <div className="space-y-3 rounded-lg border border-brand-100 bg-brand-50/40 p-4">
                        <div className="flex items-center justify-between">
                          <p className="text-xs font-bold uppercase tracking-wide text-brand-900">
                            Submit Formal PKR Quotation
                          </p>
                          {previewTotal && (
                            <span
                              className="text-xs font-extrabold text-brand-900"
                              data-testid="quotation-preview-total"
                            >
                              Total: {formatPkr(previewTotal)}
                            </span>
                          )}
                        </div>
                        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                          <div>
                            <label
                              htmlFor={`quote-qty-${rfq.id}`}
                              className="block text-xs font-semibold text-slate-700"
                            >
                              Quoted Quantity
                            </label>
                            <input
                              id={`quote-qty-${rfq.id}`}
                              type="number"
                              min={1}
                              max={MAX_QUOTED_QUANTITY}
                              value={quoteDraft.quantity}
                              onChange={(e) =>
                                updateQuoteDraft(rfq.id, {
                                  quantity: e.target.value,
                                })
                              }
                              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
                            />
                          </div>
                          <div>
                            <label
                              htmlFor={`quote-price-${rfq.id}`}
                              className="block text-xs font-semibold text-slate-700"
                            >
                              Unit Price (PKR)
                            </label>
                            <input
                              id={`quote-price-${rfq.id}`}
                              type="number"
                              step="0.01"
                              min="0.01"
                              max="999999999.99"
                              placeholder="e.g., 21000.00"
                              value={quoteDraft.unitPrice}
                              onChange={(e) =>
                                updateQuoteDraft(rfq.id, {
                                  unitPrice: e.target.value,
                                })
                              }
                              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
                            />
                          </div>
                          <div>
                            <label
                              htmlFor={`quote-days-${rfq.id}`}
                              className="block text-xs font-semibold text-slate-700"
                            >
                              Delivery Lead Time (Days)
                            </label>
                            <input
                              id={`quote-days-${rfq.id}`}
                              type="number"
                              min={1}
                              max={MAX_LEAD_TIME_DAYS}
                              value={quoteDraft.leadDays}
                              onChange={(e) =>
                                updateQuoteDraft(rfq.id, {
                                  leadDays: e.target.value,
                                })
                              }
                              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
                            />
                          </div>
                          <div>
                            <label
                              htmlFor={`quote-valid-${rfq.id}`}
                              className="block text-xs font-semibold text-slate-700"
                            >
                              Valid Until (Optional)
                            </label>
                            <input
                              id={`quote-valid-${rfq.id}`}
                              type="date"
                              min={getLocalTodayIso(0)}
                              max={getLocalTodayIso(365)}
                              value={quoteDraft.validUntil}
                              onChange={(e) =>
                                updateQuoteDraft(rfq.id, {
                                  validUntil: e.target.value,
                                })
                              }
                              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
                            />
                          </div>
                        </div>
                        <div>
                          <label
                            htmlFor={`quote-notes-${rfq.id}`}
                            className="block text-xs font-semibold text-slate-700"
                          >
                            Quotation Terms &amp; Notes (Optional)
                          </label>
                          <textarea
                            id={`quote-notes-${rfq.id}`}
                            rows={2}
                            value={quoteDraft.notes}
                            onChange={(e) =>
                              updateQuoteDraft(rfq.id, {
                                notes: e.target.value,
                              })
                            }
                            placeholder="Packaging, warranty, or freight details..."
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm"
                          />
                        </div>
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={() => void handleSubmitQuotation(rfq.id)}
                            className="rounded-lg bg-brand-700 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-brand-800 disabled:opacity-50"
                          >
                            {isSubmitting ? "Submitting..." : "Confirm Quotation"}
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setQuoteDrafts((prev) => {
                                const next = { ...prev };
                                delete next[rfq.id];
                                return next;
                              })
                            }
                            className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    ) : canDecline && isDeclining ? (
                      <div className="space-y-2">
                        <label
                          htmlFor={`decline-reason-${rfq.id}`}
                          className="block text-xs font-semibold text-slate-700"
                        >
                          Decline Reason (Optional)
                        </label>
                        <input
                          id={`decline-reason-${rfq.id}`}
                          type="text"
                          value={declineDrafts[rfq.id] ?? ""}
                          onChange={(e) =>
                            setDeclineDrafts((prev) => ({
                              ...prev,
                              [rfq.id]: e.target.value,
                            }))
                          }
                          placeholder="e.g., Unable to meet delivery deadline"
                          className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                        />
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={() => void handleConfirmDecline(rfq.id)}
                            className="rounded-lg bg-rose-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                          >
                            {isSubmitting ? "Declining..." : "Confirm Decline"}
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setDeclineDrafts((prev) => {
                                const next = { ...prev };
                                delete next[rfq.id];
                                return next;
                              })
                            }
                            className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                          >
                            Keep Open
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="flex flex-wrap items-center gap-2">
                        {hasActiveOffer && (
                          <Link
                            to="/supplier/quotations"
                            className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-800 hover:bg-indigo-100"
                          >
                            <FileText className="h-3.5 w-3.5" />
                            Active Quotation Submitted
                          </Link>
                        )}
                        {canQuote && (
                          <button
                            type="button"
                            disabled={isSubmitting || isStaleBlocked}
                            onClick={() => {
                              setDeclineDrafts((prev) => {
                                const next = { ...prev };
                                delete next[rfq.id];
                                return next;
                              });
                              setQuoteDrafts((prev) => ({
                                ...prev,
                                [rfq.id]: {
                                  quantity: String(rfq.requested_quantity),
                                  unitPrice: rfq.target_unit_price_pkr || "",
                                  leadDays: "7",
                                  validUntil: "",
                                  notes: "",
                                },
                              }));
                              setError(null);
                            }}
                            className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-brand-800 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <FileText className="h-3.5 w-3.5" />
                            Submit Quotation
                          </button>
                        )}
                        {canDecline && (
                          <button
                            type="button"
                            disabled={isSubmitting || isStaleBlocked}
                            onClick={() => {
                              setQuoteDrafts((prev) => {
                                const next = { ...prev };
                                delete next[rfq.id];
                                return next;
                              });
                              setDeclineDrafts((prev) => ({
                                ...prev,
                                [rfq.id]: "",
                              }));
                            }}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <XCircle className="h-3.5 w-3.5" />
                            Decline RFQ
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </article>
            );
          })}

          {totalPages > 1 && (
            <nav
              aria-label="Supplier RFQ pagination"
              className="flex items-center justify-between rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm"
            >
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => {
                  const nextPage = Math.max(1, page - 1);
                  pageRef.current = nextPage;
                  setPage(nextPage);
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
              >
                <ChevronLeft className="h-4 w-4" />
                Previous
              </button>
              <span className="text-xs font-semibold text-slate-600">
                Page {page} of {totalPages}
              </span>
              <button
                type="button"
                disabled={page >= totalPages}
                onClick={() => {
                  const nextPage = Math.min(totalPages, page + 1);
                  pageRef.current = nextPage;
                  setPage(nextPage);
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:cursor-not-allowed disabled:opacity-50"
              >
                Next
                <ChevronRight className="h-4 w-4" />
              </button>
            </nav>
          )}
        </div>
      )}
    </DashboardLayout>
  );
}
