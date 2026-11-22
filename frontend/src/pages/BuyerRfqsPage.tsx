import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import {
  Calendar,
  ChevronLeft,
  ChevronRight,
  ClipboardList,
  FileText,
  MapPin,
  Package,
  Store,
  UserPlus,
  XCircle,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { api, ApiError } from "../lib/api";
import { formatPkr } from "../lib/format";
import type { PublicSupplierSummary } from "../types/marketplace";
import type { RFQDetail, RFQStatus } from "../types/rfq";

const MAX_INVITED_SUPPLIERS = 20;

const STATUS_FILTERS: Array<{ label: string; value: RFQStatus | "ALL" }> = [
  { label: "All RFQs", value: "ALL" },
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

export function BuyerRfqsPage() {
  const [statusFilter, setStatusFilter] = useState<RFQStatus | "ALL">("ALL");
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [rfqs, setRfqs] = useState<RFQDetail[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const [cancelDrafts, setCancelDrafts] = useState<Record<string, string>>({});
  const [inviteDrafts, setInviteDrafts] = useState<Record<string, string[]>>({});
  const [submittingIds, setSubmittingIds] = useState<Record<string, boolean>>({});
  const [staleConflictIds, setStaleConflictIds] = useState<Record<string, boolean>>({});

  const [suppliers, setSuppliers] = useState<PublicSupplierSummary[]>([]);
  const [suppliersLoaded, setSuppliersLoaded] = useState(false);
  const [suppliersLoading, setSuppliersLoading] = useState(false);
  const [suppliersError, setSuppliersError] = useState<string | null>(null);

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

  const ensureSuppliersLoaded = useCallback(async () => {
    if (suppliersLoaded || suppliersLoading) return;
    setSuppliersLoading(true);
    setSuppliersError(null);
    try {
      const list = await api.getMarketplaceSuppliers();
      if (!mountedRef.current) return;
      setSuppliers(Array.isArray(list) ? list : []);
      setSuppliersLoaded(true);
    } catch (err) {
      if (!mountedRef.current) return;
      setSuppliersError(
        err instanceof ApiError
          ? err.message
          : "Unable to load marketplace suppliers."
      );
    } finally {
      if (mountedRef.current) {
        setSuppliersLoading(false);
      }
    }
  }, [suppliersLoaded, suppliersLoading]);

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
        const res = await api.getBuyerRfqs({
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
            : "Failed to load your quotation requests."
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

  const handleOpenInvitePanel = (rfqId: string) => {
    setCancelDrafts((prev) => {
      const next = { ...prev };
      delete next[rfqId];
      return next;
    });
    setInviteDrafts((prev) => ({
      ...prev,
      [rfqId]: prev[rfqId] ?? [],
    }));
    setError(null);
    void ensureSuppliersLoaded();
  };

  const toggleInviteSupplier = (rfqId: string, supplierId: string) => {
    setInviteDrafts((prev) => {
      const current = prev[rfqId] ?? [];
      const next = current.includes(supplierId)
        ? current.filter((id) => id !== supplierId)
        : [...current, supplierId];
      return { ...prev, [rfqId]: next };
    });
  };

  const handleConfirmInvite = async (rfqId: string) => {
    const selectedIds = inviteDrafts[rfqId] ?? [];
    if (selectedIds.length === 0) {
      setError("Select at least one supplier to invite.");
      return;
    }
    if (selectedIds.length > MAX_INVITED_SUPPLIERS) {
      setError(
        `You can invite at most ${MAX_INVITED_SUPPLIERS} suppliers per request.`
      );
      return;
    }

    setSubmittingIds((prev) => ({ ...prev, [rfqId]: true }));
    setError(null);
    setFeedback(null);
    try {
      const updated = await api.inviteSuppliersToRfq(rfqId, selectedIds);
      if (!mountedRef.current) {
        return;
      }
      setFeedback(
        `Invited ${selectedIds.length} supplier(s) to ${updated.rfq_number}.`
      );
      setInviteDrafts((prev) => {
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
        err instanceof ApiError
          ? err.message
          : "Failed to invite suppliers to RFQ."
      );
      if (err instanceof ApiError && err.status === 409) {
        setStaleConflictIds((prev) => ({ ...prev, [rfqId]: true }));
        setInviteDrafts((prev) => {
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

  const handleConfirmCancel = async (rfqId: string) => {
    const reasonText = (cancelDrafts[rfqId] ?? "").trim();
    setSubmittingIds((prev) => ({ ...prev, [rfqId]: true }));
    setError(null);
    setFeedback(null);
    try {
      const updated = await api.cancelBuyerRfq(rfqId, {
        reason: reasonText || null,
      });
      if (!mountedRef.current) {
        return;
      }
      setFeedback(`RFQ ${updated.rfq_number} has been cancelled.`);
      setCancelDrafts((prev) => {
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
        err instanceof ApiError ? err.message : "Failed to cancel RFQ."
      );
      if (err instanceof ApiError && err.status === 409) {
        setStaleConflictIds((prev) => ({ ...prev, [rfqId]: true }));
        setCancelDrafts((prev) => {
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

  return (
    <DashboardLayout
      title="My Quotation Requests (RFQs)"
      subtitle="Track bulk quotation inquiries submitted to marketplace suppliers."
    >
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <div
          className="flex flex-wrap gap-2"
          role="group"
          aria-label="Filter buyer RFQs by status"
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
              className={`rounded-lg px-3.5 py-1.5 text-sm font-medium transition ${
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
          to="/marketplace"
          className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-800"
        >
          <Store className="h-4 w-4" />
          Browse Catalog for New RFQ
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
        <LoadingSpinner label="Loading your quotation requests..." />
      ) : error && rfqs.length === 0 ? null : rfqs.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center">
          <ClipboardList className="mx-auto h-10 w-10 text-slate-400" />
          <h2 className="mt-3 text-base font-bold text-slate-900">
            No quotation requests found
          </h2>
          <p className="mt-1 text-sm text-slate-500">
            {statusFilter === "ALL"
              ? "Open any product in the marketplace catalog to submit a formal bulk RFQ."
              : `You currently have no RFQs with status ${statusFilter}.`}
          </p>
        </div>
      ) : (
        <div className="space-y-4">
          <p className="text-xs font-medium text-slate-500">
            Showing {rfqs.length} of {total} quotation request(s)
          </p>
          {rfqs.map((rfq) => {
            const isActiveRfq =
              rfq.status === "OPEN" || rfq.status === "QUOTED";
            const isCancelling = Object.prototype.hasOwnProperty.call(
              cancelDrafts,
              rfq.id
            );
            const isInviting = Object.prototype.hasOwnProperty.call(
              inviteDrafts,
              rfq.id
            );
            const isSubmitting = Boolean(submittingIds[rfq.id]);
            const isStaleBlocked = Boolean(staleConflictIds[rfq.id]);
            const eligibleSet = new Set([
              rfq.supplier_id,
              ...(rfq.eligible_supplier_ids ?? []),
            ]);
            const invitableSuppliers = suppliers.filter(
              (s) => !eligibleSet.has(s.id)
            );
            const selectedInviteIds = inviteDrafts[rfq.id] ?? [];

            return (
              <article
                key={rfq.id}
                className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
                data-testid={`buyer-rfq-card-${rfq.rfq_number}`}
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
                      {eligibleSet.size > 1 && (
                        <span className="rounded-full bg-brand-50 px-2.5 py-0.5 text-xs font-semibold text-brand-800">
                          {eligibleSet.size} eligible suppliers
                        </span>
                      )}
                    </div>
                    <h2 className="mt-1.5 flex items-center gap-1.5 text-base font-bold text-slate-900">
                      <Package className="h-4 w-4 text-brand-700" />
                      {rfq.product_name_snapshot}
                    </h2>
                    <p className="mt-0.5 text-xs text-slate-500">
                      Supplier:{" "}
                      <span className="font-semibold text-slate-700">
                        {rfq.supplier_company_name}
                      </span>
                      {rfq.product_sku_snapshot
                        ? ` · SKU: ${rfq.product_sku_snapshot}`
                        : ""}
                    </p>
                  </div>

                  <div className="text-right">
                    <p className="text-sm font-bold text-slate-900">
                      {rfq.requested_quantity} {rfq.unit_of_measure_snapshot}(s)
                    </p>
                    {rfq.target_unit_price_pkr && (
                      <p className="text-xs font-medium text-slate-600">
                        Target: {formatPkr(rfq.target_unit_price_pkr)} /{" "}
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

                {(isActiveRfq ||
                  rfq.status === "QUOTED" ||
                  rfq.status === "ACCEPTED") && (
                  <div className="mt-4 border-t border-slate-100 pt-3">
                    {isActiveRfq && isInviting ? (
                      <div className="space-y-3 rounded-lg border border-brand-100 bg-brand-50/40 p-4">
                        <div className="flex items-center justify-between gap-2">
                          <p className="text-xs font-bold uppercase tracking-wide text-brand-900">
                            Invite Additional Suppliers to Quote
                          </p>
                          <span
                            className={`text-xs font-semibold ${
                              selectedInviteIds.length > MAX_INVITED_SUPPLIERS
                                ? "text-rose-700"
                                : "text-slate-600"
                            }`}
                          >
                            Selected: {selectedInviteIds.length} /{" "}
                            {MAX_INVITED_SUPPLIERS}
                          </span>
                        </div>
                        {selectedInviteIds.length > MAX_INVITED_SUPPLIERS && (
                          <p className="text-xs font-medium text-rose-700">
                            You can invite at most {MAX_INVITED_SUPPLIERS}{" "}
                            suppliers per request. Please deselect{" "}
                            {selectedInviteIds.length - MAX_INVITED_SUPPLIERS}{" "}
                            supplier(s).
                          </p>
                        )}
                        {suppliersLoading ? (
                          <p className="text-xs text-slate-600">
                            Loading active marketplace suppliers...
                          </p>
                        ) : suppliersError ? (
                          <p className="text-xs text-rose-700">
                            {suppliersError}
                          </p>
                        ) : invitableSuppliers.length === 0 ? (
                          <p className="text-xs text-slate-600">
                            All active marketplace suppliers are already eligible for this RFQ.
                          </p>
                        ) : (
                          <div className="max-h-40 space-y-1.5 overflow-y-auto rounded-lg border border-slate-200 bg-white p-2.5">
                            {invitableSuppliers.map((sup) => (
                              <label
                                key={sup.id}
                                className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-xs text-slate-700 hover:bg-slate-50"
                              >
                                <input
                                  type="checkbox"
                                  checked={selectedInviteIds.includes(sup.id)}
                                  onChange={() =>
                                    toggleInviteSupplier(rfq.id, sup.id)
                                  }
                                  className="h-3.5 w-3.5 rounded border-slate-300 text-brand-700"
                                />
                                <span className="font-semibold text-slate-900">
                                  {sup.company_name}
                                </span>
                                {sup.city && (
                                  <span className="text-slate-500">
                                    ({sup.city})
                                  </span>
                                )}
                              </label>
                            ))}
                          </div>
                        )}
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={
                              isSubmitting ||
                              isStaleBlocked ||
                              suppliersLoading ||
                              invitableSuppliers.length === 0
                            }
                            onClick={() => void handleConfirmInvite(rfq.id)}
                            className="rounded-lg bg-brand-700 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-brand-800 disabled:opacity-50"
                          >
                            {isSubmitting
                              ? "Inviting..."
                              : "Send Invitations"}
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setInviteDrafts((prev) => {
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
                    ) : isActiveRfq && isCancelling ? (
                      <div className="space-y-2">
                        {rfq.status === "QUOTED" && (
                          <p className="text-xs text-amber-800">
                            Cancelling this quoted RFQ will atomically withdraw
                            all pending supplier quotations.
                          </p>
                        )}
                        <label
                          htmlFor={`cancel-reason-${rfq.id}`}
                          className="block text-xs font-semibold text-slate-700"
                        >
                          Cancellation Reason (Optional)
                        </label>
                        <input
                          id={`cancel-reason-${rfq.id}`}
                          type="text"
                          value={cancelDrafts[rfq.id] ?? ""}
                          onChange={(e) =>
                            setCancelDrafts((prev) => ({
                              ...prev,
                              [rfq.id]: e.target.value,
                            }))
                          }
                          placeholder="e.g., Procurement timeline changed"
                          className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                        />
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={isSubmitting || isStaleBlocked}
                            onClick={() => void handleConfirmCancel(rfq.id)}
                            className="rounded-lg bg-rose-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                          >
                            {isSubmitting
                              ? "Cancelling..."
                              : "Confirm Cancellation"}
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setCancelDrafts((prev) => {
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
                        {(rfq.status === "QUOTED" ||
                          rfq.status === "ACCEPTED") && (
                          <Link
                            to={`/buyer/quotations?rfq_id=${rfq.id}`}
                            className="inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-brand-800"
                          >
                            <FileText className="h-3.5 w-3.5" />
                            Compare Quotations
                          </Link>
                        )}
                        {isActiveRfq && (
                          <button
                            type="button"
                            disabled={isSubmitting || isStaleBlocked}
                            onClick={() => handleOpenInvitePanel(rfq.id)}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-brand-200 bg-brand-50 px-3 py-1.5 text-xs font-semibold text-brand-800 hover:bg-brand-100 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <UserPlus className="h-3.5 w-3.5" />
                            Invite Suppliers
                          </button>
                        )}
                        {isActiveRfq && (
                          <button
                            type="button"
                            disabled={isSubmitting || isStaleBlocked}
                            onClick={() => {
                              setInviteDrafts((prev) => {
                                const next = { ...prev };
                                delete next[rfq.id];
                                return next;
                              });
                              setCancelDrafts((prev) => ({
                                ...prev,
                                [rfq.id]: "",
                              }));
                            }}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <XCircle className="h-3.5 w-3.5" />
                            Cancel RFQ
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
              aria-label="Buyer RFQ pagination"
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
