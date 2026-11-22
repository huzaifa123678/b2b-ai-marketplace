import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Building2,
  Calendar,
  ChevronLeft,
  ChevronRight,
  Clock,
  FileText,
  Package,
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

export function SupplierQuotationsPage() {
  const [statusFilter, setStatusFilter] = useState<QuotationStatus | "ALL">("ALL");
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [quotations, setQuotations] = useState<QuotationDetail[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const requestSeqRef = useRef(0);
  const mountedRef = useRef(true);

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
        const res = await api.getSupplierQuotations({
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
          setPage(computedTotalPages);
        }
      } catch (err) {
        if (!mountedRef.current || seq !== requestSeqRef.current) {
          return;
        }
        setQuotations([]);
        setTotal(0);
        setTotalPages(1);
        setError(
          err instanceof ApiError
            ? err.message
            : "Failed to load your submitted quotations."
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

  return (
    <DashboardLayout
      title="Submitted Quotations"
      subtitle="Track formal PKR wholesale quotations submitted in response to buyer RFQs."
    >
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <div
          className="flex flex-wrap gap-2"
          role="group"
          aria-label="Filter supplier quotations by status"
        >
          {STATUS_FILTERS.map((opt) => (
            <button
              key={opt.value}
              type="button"
              onClick={() => {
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
          to="/supplier/rfqs"
          className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-4 py-2 text-sm font-medium text-white hover:bg-brand-800"
        >
          View Incoming RFQs
        </Link>
      </div>

      {error && (
        <div className="mb-4">
          <AlertBanner variant="error" message={error} />
        </div>
      )}

      {loading ? (
        <LoadingSpinner label="Loading submitted quotations..." />
      ) : error && quotations.length === 0 ? null : quotations.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center">
          <FileText className="mx-auto h-10 w-10 text-slate-400" />
          <h2 className="mt-3 text-base font-bold text-slate-900">
            No quotations submitted yet
          </h2>
          <p className="mt-1 text-sm text-slate-500">
            {statusFilter === "ALL"
              ? "Open Incoming RFQs to submit formal PKR quotations to buyers."
              : `No quotations found with status ${statusFilter}.`}
          </p>
        </div>
      ) : (
        <div className="space-y-4">
          <p className="text-xs font-medium text-slate-500">
            Showing {quotations.length} of {total} quotation(s)
          </p>

          {quotations.map((q) => (
            <article
              key={q.id}
              className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
              data-testid={`supplier-quotation-card-${q.quotation_number}`}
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
                  <h2 className="mt-1.5 flex items-center gap-1.5 text-base font-bold text-slate-900">
                    <Package className="h-4 w-4 text-brand-700" />
                    {q.product_name_snapshot}
                  </h2>
                  <p className="mt-0.5 flex items-center gap-1.5 text-xs text-slate-500">
                    <Building2 className="h-3.5 w-3.5" />
                    Buyer:{" "}
                    <span className="font-semibold text-slate-700">
                      {q.buyer_company_name}
                    </span>
                    {q.buyer_city ? ` (${q.buyer_city})` : ""}
                  </p>
                </div>

                <div className="text-right">
                  <p className="text-base font-extrabold text-slate-900">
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
                    Lead Time: {q.delivery_lead_time_days} day(s)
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
                {q.decision_reason && (
                  <div className="rounded-lg bg-slate-50 px-3 py-2 text-xs text-slate-700">
                    <span className="font-semibold">Buyer Decision Note:</span>{" "}
                    {q.decision_reason}
                  </div>
                )}
              </div>
            </article>
          ))}

          {totalPages > 1 && (
            <nav
              aria-label="Supplier quotation pagination"
              className="flex items-center justify-between rounded-xl border border-slate-200 bg-white px-4 py-3 shadow-sm"
            >
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => setPage((prev) => Math.max(1, prev - 1))}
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
                onClick={() =>
                  setPage((prev) => Math.min(totalPages, prev + 1))
                }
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
