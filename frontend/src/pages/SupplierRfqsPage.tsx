import { useCallback, useEffect, useRef, useState } from "react";
import {
  Building2,
  Calendar,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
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

  const [decliningId, setDecliningId] = useState<string | null>(null);
  const [declineReason, setDeclineReason] = useState("");
  const [submittingId, setSubmittingId] = useState<string | null>(null);

  const requestSeqRef = useRef(0);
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
    };
  }, []);

  const loadRfqs = useCallback(
    async (selectedStatus: RFQStatus | "ALL", targetPage: number) => {
      const seq = ++requestSeqRef.current;
      setLoading(true);
      setError(null);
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
  }, [loadRfqs, statusFilter, page]);

  const handleConfirmDecline = async (rfqId: string) => {
    setSubmittingId(rfqId);
    setError(null);
    setFeedback(null);
    try {
      const updated = await api.declineSupplierRfq(rfqId, {
        reason: declineReason.trim() || null,
      });
      if (!mountedRef.current) {
        return;
      }
      setFeedback(`RFQ ${updated.rfq_number} has been declined.`);
      setDecliningId(null);
      setDeclineReason("");
      await loadRfqs(statusFilterRef.current, pageRef.current);
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setError(
        err instanceof ApiError ? err.message : "Failed to decline RFQ."
      );
    } finally {
      if (mountedRef.current) {
        setSubmittingId(null);
      }
    }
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
        <span className="rounded-lg bg-slate-100 px-3 py-1.5 text-xs font-medium text-slate-600">
          Quotation submission arrives in Stage 3B
        </span>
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
      ) : rfqs.length === 0 ? (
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
          {rfqs.map((rfq) => (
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

              {rfq.status === "OPEN" && (
                <div className="mt-4 border-t border-slate-100 pt-3">
                  {decliningId === rfq.id ? (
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
                        value={declineReason}
                        onChange={(e) => setDeclineReason(e.target.value)}
                        placeholder="e.g., Unable to meet delivery deadline"
                        className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                      />
                      <div className="flex flex-wrap gap-2">
                        <button
                          type="button"
                          disabled={submittingId === rfq.id}
                          onClick={() => void handleConfirmDecline(rfq.id)}
                          className="rounded-lg bg-rose-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                        >
                          {submittingId === rfq.id
                            ? "Declining..."
                            : "Confirm Decline"}
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setDecliningId(null);
                            setDeclineReason("");
                          }}
                          className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                        >
                          Keep Open
                        </button>
                      </div>
                    </div>
                  ) : (
                    <button
                      type="button"
                      onClick={() => {
                        setDecliningId(rfq.id);
                        setDeclineReason("");
                      }}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100"
                    >
                      <XCircle className="h-3.5 w-3.5" />
                      Decline RFQ
                    </button>
                  )}
                </div>
              )}
            </article>
          ))}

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
