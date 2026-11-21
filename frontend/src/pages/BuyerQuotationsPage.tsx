import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Calendar,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  FileText,
  Package,
  Store,
  XCircle,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { api, ApiError } from "../lib/api";
import { formatPkr } from "../lib/format";
import type { QuotationDetail, QuotationStatus } from "../types/quotation";

const STATUS_FILTERS: Array<{ label: string; value: QuotationStatus | "ALL" }> = [
  { label: "All Quotations", value: "ALL" },
  { label: "Pending", value: "PENDING" },
  { label: "Accepted", value: "ACCEPTED" },
  { label: "Rejected", value: "REJECTED" },
  { label: "Withdrawn", value: "WITHDRAWN" },
  { label: "Expired", value: "EXPIRED" },
];

function quotationBadgeClass(status: QuotationStatus, isExpired: boolean): string {
  if (isExpired && status === "PENDING") {
    return "bg-amber-100 text-amber-800";
  }
  switch (status) {
    case "PENDING":
      return "bg-sky-100 text-sky-800";
    case "ACCEPTED":
      return "bg-emerald-100 text-emerald-800";
    case "REJECTED":
      return "bg-rose-100 text-rose-800";
    case "WITHDRAWN":
      return "bg-slate-200 text-slate-700";
    case "EXPIRED":
      return "bg-amber-100 text-amber-800";
    default:
      return "bg-slate-100 text-slate-700";
  }
}

export function BuyerQuotationsPage() {
  const [statusFilter, setStatusFilter] = useState<QuotationStatus | "ALL">("ALL");
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [quotations, setQuotations] = useState<QuotationDetail[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const [activeAction, setActiveAction] = useState<{
    id: string;
    type: "accept" | "reject";
  } | null>(null);
  const [decisionReason, setDecisionReason] = useState("");
  const [submittingId, setSubmittingId] = useState<string | null>(null);

  const requestSeqRef = useRef(0);
  const mountedRef = useRef(true);
  const statusFilterRef = useRef<QuotationStatus | "ALL">(statusFilter);
  const pageRef = useRef<number>(page);
  statusFilterRef.current = statusFilter;
  pageRef.current = page;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestSeqRef.current += 1;
    };
  }, []);

  const loadQuotations = useCallback(
    async (selectedStatus: QuotationStatus | "ALL", targetPage: number) => {
      const seq = ++requestSeqRef.current;
      setLoading(true);
      setError(null);
      try {
        const res = await api.getBuyerQuotations({
          status: selectedStatus === "ALL" ? undefined : selectedStatus,
          page: targetPage,
          page_size: 50,
        });
        if (!mountedRef.current || seq !== requestSeqRef.current) {
          return;
        }
        const computedTotalPages = Math.max(1, res.total_pages || 1);
        setQuotations(res.items);
        setTotal(res.total);
        setTotalPages(computedTotalPages);
        if (res.items.length === 0 && targetPage > computedTotalPages) {
          pageRef.current = computedTotalPages;
          setPage(computedTotalPages);
        }
      } catch (err) {
        if (!mountedRef.current || seq !== requestSeqRef.current) {
          return;
        }
        setError(
          err instanceof ApiError
            ? err.message
            : "Failed to load received quotations."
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
    void loadQuotations(statusFilter, page);
  }, [loadQuotations, statusFilter, page]);

  const handleConfirmDecision = async (
    quotationId: string,
    action: "accept" | "reject"
  ) => {
    setSubmittingId(quotationId);
    setError(null);
    setFeedback(null);
    try {
      const payload = { reason: decisionReason.trim() || null };
      const updated =
        action === "accept"
          ? await api.acceptBuyerQuotation(quotationId, payload)
          : await api.rejectBuyerQuotation(quotationId, payload);

      if (!mountedRef.current) {
        return;
      }
      setFeedback(
        action === "accept"
          ? `Quotation ${updated.quotation_number} accepted. Terms frozen for Stage 3C order creation.`
          : `Quotation ${updated.quotation_number} rejected. Parent RFQ ${updated.rfq_number} is open again.`
      );
      setActiveAction(null);
      setDecisionReason("");
      await loadQuotations(statusFilterRef.current, pageRef.current);
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setError(
        err instanceof ApiError
          ? err.message
          : `Failed to ${action} quotation.`
      );
    } finally {
      if (mountedRef.current) {
        setSubmittingId(null);
      }
    }
  };

  return (
    <DashboardLayout
      title="Received Quotations & Offer Comparison"
      subtitle="Compare supplier PKR pricing, lead times, and terms before accepting an agreement."
    >
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <div
          className="flex flex-wrap gap-2"
          role="group"
          aria-label="Filter buyer quotations by status"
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
          to="/buyer/rfqs"
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
        >
          View My RFQs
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
        <LoadingSpinner label="Loading received quotations..." />
      ) : quotations.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center">
          <FileText className="mx-auto h-10 w-10 text-slate-400" />
          <h2 className="mt-3 text-base font-bold text-slate-900">
            No quotations received yet
          </h2>
          <p className="mt-1 text-sm text-slate-500">
            {statusFilter === "ALL"
              ? "Once suppliers respond to your RFQs with formal PKR offers, you can compare and accept them here."
              : `No quotations found with status ${statusFilter}.`}
          </p>
        </div>
      ) : (
        <div className="space-y-6">
          {/* Side-by-Side Comparison Summary Table */}
          <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="border-b border-slate-100 px-5 py-3">
              <h2 className="text-sm font-bold text-slate-900">
                Supplier Offer Comparison ({quotations.length} of {total})
              </h2>
            </div>
            <div className="overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                <thead className="bg-slate-50 font-semibold uppercase tracking-wide text-slate-500">
                  <tr>
                    <th className="px-4 py-2.5">Quotation / RFQ</th>
                    <th className="px-4 py-2.5">Supplier</th>
                    <th className="px-4 py-2.5">Product</th>
                    <th className="px-4 py-2.5 text-right">Qty</th>
                    <th className="px-4 py-2.5 text-right">Unit (PKR)</th>
                    <th className="px-4 py-2.5 text-right">Total (PKR)</th>
                    <th className="px-4 py-2.5">Lead Time</th>
                    <th className="px-4 py-2.5">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100 text-slate-700">
                  {quotations.map((q) => (
                    <tr key={`cmp-${q.id}`} className="hover:bg-slate-50/70">
                      <td className="px-4 py-2.5 font-mono font-semibold text-brand-800">
                        <div>{q.quotation_number}</div>
                        <div className="text-[11px] font-normal text-slate-400">
                          {q.rfq_number}
                        </div>
                      </td>
                      <td className="px-4 py-2.5 font-medium text-slate-900">
                        {q.supplier_company_name}
                      </td>
                      <td className="px-4 py-2.5">{q.product_name_snapshot}</td>
                      <td className="px-4 py-2.5 text-right">
                        {q.quoted_quantity}
                      </td>
                      <td className="px-4 py-2.5 text-right">
                        {formatPkr(q.unit_price_pkr)}
                      </td>
                      <td className="px-4 py-2.5 text-right font-bold text-slate-900">
                        {formatPkr(q.total_price_pkr)}
                      </td>
                      <td className="px-4 py-2.5">
                        {q.delivery_lead_time_days} day(s)
                      </td>
                      <td className="px-4 py-2.5">
                        <span
                          className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-bold ${quotationBadgeClass(
                            q.status,
                            q.is_expired
                          )}`}
                        >
                          {q.is_expired && q.status === "PENDING"
                            ? "EXPIRED"
                            : q.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Detailed Quotation Review Cards */}
          <div className="space-y-4">
            {quotations.map((q) => (
              <article
                key={q.id}
                className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
                data-testid={`buyer-quotation-card-${q.quotation_number}`}
              >
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold text-brand-800">
                        {q.quotation_number}
                      </span>
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-xs font-bold ${quotationBadgeClass(
                          q.status,
                          q.is_expired
                        )}`}
                      >
                        {q.status}
                      </span>
                      {q.is_expired && q.status === "PENDING" && (
                        <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-xs font-bold text-amber-800">
                          EXPIRED
                        </span>
                      )}
                      <span className="font-mono text-xs text-slate-400">
                        RFQ: {q.rfq_number}
                      </span>
                    </div>
                    <h3 className="mt-1.5 flex items-center gap-1.5 text-base font-bold text-slate-900">
                      <Package className="h-4 w-4 text-brand-700" />
                      {q.product_name_snapshot}
                    </h3>
                    <p className="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500">
                      <Store className="h-3.5 w-3.5" />
                      Supplier:{" "}
                      <span className="font-semibold text-slate-700">
                        {q.supplier_company_name}
                      </span>
                      {q.supplier_city ? ` (${q.supplier_city})` : ""}
                    </p>
                  </div>

                  <div className="text-right">
                    <p className="text-lg font-extrabold text-slate-900">
                      {formatPkr(q.total_price_pkr)}
                    </p>
                    <p className="text-xs font-medium text-slate-600">
                      {q.quoted_quantity} {q.unit_of_measure_snapshot}(s) &times;{" "}
                      {formatPkr(q.unit_price_pkr)}
                    </p>
                  </div>
                </div>

                <div className="mt-3 space-y-2 text-sm text-slate-700">
                  <div className="flex flex-wrap gap-4 text-xs text-slate-500">
                    <span className="inline-flex items-center gap-1">
                      <Clock className="h-3.5 w-3.5" />
                      Delivery Lead Time: {q.delivery_lead_time_days} day(s)
                    </span>
                    {q.valid_until && (
                      <span className="inline-flex items-center gap-1">
                        <Calendar className="h-3.5 w-3.5" />
                        Valid Until: {q.valid_until}
                      </span>
                    )}
                  </div>
                  {q.supplier_notes && (
                    <p className="whitespace-pre-line text-sm text-slate-700">
                      {q.supplier_notes}
                    </p>
                  )}
                  {q.status === "ACCEPTED" && (
                    <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs font-medium text-emerald-900">
                      Accepted Agreement Snapshot locked at {formatPkr(q.total_price_pkr)} ({q.delivery_lead_time_days} day lead time) — ready for Stage 3C order placement.
                    </div>
                  )}
                  {q.decision_reason && (
                    <div className="rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-700">
                      <span className="font-semibold">Decision Note:</span>{" "}
                      {q.decision_reason}
                    </div>
                  )}
                </div>

                {q.status === "PENDING" && (
                  <div className="mt-4 border-t border-slate-100 pt-3">
                    {activeAction?.id === q.id ? (
                      <div className="space-y-2">
                        <label
                          htmlFor={`decision-reason-${q.id}`}
                          className="block text-xs font-semibold text-slate-700"
                        >
                          {activeAction.type === "accept"
                            ? "Acceptance Note (Optional)"
                            : "Rejection Reason (Optional)"}
                        </label>
                        <input
                          id={`decision-reason-${q.id}`}
                          type="text"
                          value={decisionReason}
                          onChange={(e) => setDecisionReason(e.target.value)}
                          placeholder={
                            activeAction.type === "accept"
                              ? "e.g., Approved for wholesale order"
                              : "e.g., Please revise unit pricing"
                          }
                          className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                        />
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={submittingId === q.id}
                            onClick={() =>
                              void handleConfirmDecision(q.id, activeAction.type)
                            }
                            className={`rounded-lg px-3.5 py-1.5 text-xs font-semibold text-white disabled:opacity-50 ${
                              activeAction.type === "accept"
                                ? "bg-emerald-600 hover:bg-emerald-700"
                                : "bg-rose-600 hover:bg-rose-700"
                            }`}
                          >
                            {submittingId === q.id
                              ? "Processing..."
                              : activeAction.type === "accept"
                                ? "Confirm Acceptance"
                                : "Confirm Rejection"}
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setActiveAction(null);
                              setDecisionReason("");
                            }}
                            className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                          >
                            Back
                          </button>
                        </div>
                      </div>
                    ) : (
                      <div className="flex flex-wrap items-center gap-2">
                        <button
                          type="button"
                          disabled={q.is_expired}
                          onClick={() => {
                            setActiveAction({ id: q.id, type: "accept" });
                            setDecisionReason("");
                          }}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:cursor-not-allowed disabled:bg-slate-300"
                        >
                          <CheckCircle2 className="h-3.5 w-3.5" />
                          {q.is_expired ? "Offer Expired" : "Accept Quotation"}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setActiveAction({ id: q.id, type: "reject" });
                            setDecisionReason("");
                          }}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100"
                        >
                          <XCircle className="h-3.5 w-3.5" />
                          Reject Quotation
                        </button>
                      </div>
                    )}
                  </div>
                )}
              </article>
            ))}
          </div>

          {totalPages > 1 && (
            <nav
              aria-label="Buyer quotation pagination"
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
