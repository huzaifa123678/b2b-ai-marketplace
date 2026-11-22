import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  ChevronLeft,
  ChevronRight,
  Clock,
  MapPin,
  Package,
  ShieldCheck,
  ShoppingBag,
  Store,
  XCircle,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import { api, ApiError } from "../lib/api";
import { formatPkr } from "../lib/format";
import type { OrderDetail, OrderStatus, ReservationStatus } from "../types/order";

const STATUS_FILTERS: Array<{ label: string; value: OrderStatus | "ALL" }> = [
  { label: "All Orders", value: "ALL" },
  { label: "Confirmed", value: "CONFIRMED" },
  { label: "Cancelled", value: "CANCELLED" },
];

function orderStatusBadgeClass(status: OrderStatus): string {
  switch (status) {
    case "CONFIRMED":
      return "bg-emerald-100 text-emerald-800";
    case "CANCELLED":
      return "bg-rose-100 text-rose-800";
    default:
      return "bg-slate-100 text-slate-700";
  }
}

function reservationBadge(status: ReservationStatus, qty: number, uom: string): {
  label: string;
  className: string;
} {
  if (status === "RESERVED") {
    return {
      label: `Stock Reserved: ${qty} ${uom}(s)`,
      className: "bg-sky-100 text-sky-800",
    };
  }
  if (status === "RELEASED") {
    return {
      label: "Stock Reservation Released",
      className: "bg-amber-100 text-amber-800",
    };
  }
  return {
    label: "External Supplier Fulfillment",
    className: "bg-slate-100 text-slate-700",
  };
}

export function BuyerOrdersPage() {
  const { orderId: paramOrderId } = useParams<{ orderId?: string }>();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const focusedOrderId = paramOrderId || searchParams.get("order_id") || "";

  const [statusFilter, setStatusFilter] = useState<OrderStatus | "ALL">("ALL");
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [orders, setOrders] = useState<OrderDetail[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const [cancelDrafts, setCancelDrafts] = useState<Record<string, string>>({});
  const [submittingIds, setSubmittingIds] = useState<Record<string, boolean>>({});
  const [staleConflictIds, setStaleConflictIds] = useState<Record<string, boolean>>({});

  const requestSeqRef = useRef(0);
  const mountedRef = useRef(true);
  const statusFilterRef = useRef<OrderStatus | "ALL">(statusFilter);
  const pageRef = useRef<number>(page);
  const focusedOrderIdRef = useRef<string>(focusedOrderId);
  statusFilterRef.current = statusFilter;
  pageRef.current = page;
  focusedOrderIdRef.current = focusedOrderId;

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestSeqRef.current += 1;
    };
  }, []);

  const loadOrders = useCallback(
    async (
      selectedStatus: OrderStatus | "ALL",
      targetPage: number,
      targetOrderId: string,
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
        if (targetOrderId) {
          const single = await api.getBuyerOrder(targetOrderId);
          if (!mountedRef.current || seq !== requestSeqRef.current) {
            return;
          }
          setOrders([single]);
          setTotal(1);
          setTotalPages(1);
          setStaleConflictIds({});
          return;
        }
        const res = await api.getBuyerOrders({
          status: selectedStatus === "ALL" ? undefined : selectedStatus,
          page: targetPage,
          page_size: 20,
        });
        if (!mountedRef.current || seq !== requestSeqRef.current) {
          return;
        }
        const computedTotalPages = Math.max(1, res.total_pages || 1);
        setOrders(res.items);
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
        setOrders([]);
        setTotal(0);
        setTotalPages(1);
        setError(
          err instanceof ApiError
            ? err.message
            : "Failed to load buyer orders."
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
    void loadOrders(statusFilter, page, focusedOrderId);
  }, [loadOrders, statusFilter, page, focusedOrderId]);

  const handleConfirmCancel = async (orderId: string) => {
    const reasonText = (cancelDrafts[orderId] ?? "").trim();
    setSubmittingIds((prev) => ({ ...prev, [orderId]: true }));
    setError(null);
    setFeedback(null);
    try {
      const updated = await api.cancelBuyerOrder(orderId, {
        reason: reasonText || null,
      });
      if (!mountedRef.current) {
        return;
      }
      setFeedback(
        updated.reservation_status === "RELEASED"
          ? `Order ${updated.order_number} cancelled and ${updated.reserved_quantity} reserved unit(s) returned to available inventory.`
          : `Order ${updated.order_number} cancelled.`
      );
      setCancelDrafts((prev) => {
        const next = { ...prev };
        delete next[orderId];
        return next;
      });
      await loadOrders(
        statusFilterRef.current,
        pageRef.current,
        focusedOrderIdRef.current,
        { silent: true }
      );
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setError(
        err instanceof ApiError ? err.message : "Failed to cancel order."
      );
      if (err instanceof ApiError && err.status === 409) {
        setStaleConflictIds((prev) => ({ ...prev, [orderId]: true }));
        setCancelDrafts((prev) => {
          const next = { ...prev };
          delete next[orderId];
          return next;
        });
        await loadOrders(
          statusFilterRef.current,
          pageRef.current,
          focusedOrderIdRef.current,
          {
            preserveError: true,
            silent: true,
          }
        );
      }
    } finally {
      if (mountedRef.current) {
        setSubmittingIds((prev) => {
          const next = { ...prev };
          delete next[orderId];
          return next;
        });
      }
    }
  };

  return (
    <DashboardLayout
      title="My Bulk Orders"
      subtitle="Track confirmed procurement orders, frozen PKR commercial terms, and inventory reservations."
    >
      <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <div
          className="flex flex-wrap gap-2"
          role="group"
          aria-label="Filter buyer orders by status"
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
                if (focusedOrderId) {
                  focusedOrderIdRef.current = "";
                  navigate("/buyer/orders");
                }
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

        <div className="flex flex-wrap items-center gap-2">
          {focusedOrderId && (
            <Link
              to="/buyer/orders"
              className="inline-flex items-center gap-1.5 rounded-lg border border-brand-200 bg-brand-50 px-3.5 py-2 text-xs font-semibold text-brand-800 hover:bg-brand-100"
            >
              Show All Orders
            </Link>
          )}
          <Link
            to="/buyer/quotations"
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
          >
            View Quotations
          </Link>
        </div>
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
        <LoadingSpinner label="Loading your bulk orders..." />
      ) : error && orders.length === 0 ? null : orders.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center">
          <ShoppingBag className="mx-auto h-10 w-10 text-slate-400" />
          <h2 className="mt-3 text-base font-bold text-slate-900">
            No orders found
          </h2>
          <p className="mt-1 text-sm text-slate-500">
            {statusFilter === "ALL"
              ? "Accept a supplier quotation and place a bulk order to reserve inventory and track it here."
              : "No orders match the selected status filter."}
          </p>
          <Link
            to="/buyer/quotations"
            className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-brand-700 px-4 py-2 text-sm font-semibold text-white hover:bg-brand-800"
          >
            Go to Received Quotations
          </Link>
        </div>
      ) : (
        <div className="space-y-4">
          <p className="text-xs font-medium text-slate-500">
            Showing {orders.length} of {total} order(s)
          </p>

          {orders.map((order) => {
            const resBadge = reservationBadge(
              order.reservation_status,
              order.reserved_quantity,
              order.unit_of_measure_snapshot
            );
            const hasDraft = Object.prototype.hasOwnProperty.call(
              cancelDrafts,
              order.id
            );
            const isSubmitting = Boolean(submittingIds[order.id]);
            const isConflictStale = Boolean(staleConflictIds[order.id]);

            return (
              <article
                key={order.id}
                className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
                data-testid={`buyer-order-card-${order.order_number}`}
              >
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-xs font-bold text-brand-800">
                        {order.order_number}
                      </span>
                      <span
                        className={`rounded-full px-2.5 py-0.5 text-xs font-bold ${orderStatusBadgeClass(
                          order.status
                        )}`}
                      >
                        {order.status}
                      </span>
                      <span
                        className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold ${resBadge.className}`}
                      >
                        <ShieldCheck className="h-3 w-3" />
                        {resBadge.label}
                      </span>
                    </div>
                    <h3 className="mt-1.5 flex items-center gap-1.5 text-base font-bold text-slate-900">
                      <Package className="h-4 w-4 text-brand-700" />
                      {order.product_name_snapshot}
                      {order.product_sku_snapshot && (
                        <span className="font-mono text-xs font-normal text-slate-400">
                          ({order.product_sku_snapshot})
                        </span>
                      )}
                    </h3>
                    <p className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                      <span className="inline-flex items-center gap-1">
                        <Store className="h-3.5 w-3.5" />
                        Supplier:{" "}
                        <strong className="text-slate-700">
                          {order.supplier_company_name}
                        </strong>
                        {order.supplier_city ? ` (${order.supplier_city})` : ""}
                      </span>
                      <span>&bull;</span>
                      <span className="font-mono">
                        Quotation: {order.quotation_number}
                      </span>
                      <span>&bull;</span>
                      <span className="font-mono">RFQ: {order.rfq_number}</span>
                    </p>
                  </div>

                  <div className="text-right">
                    <p className="text-lg font-extrabold text-slate-900">
                      {formatPkr(order.total_price_pkr)}
                    </p>
                    <p className="text-xs font-medium text-slate-600">
                      {order.ordered_quantity} {order.unit_of_measure_snapshot}(s)
                      &times; {formatPkr(order.unit_price_pkr)}
                    </p>
                  </div>
                </div>

                <div className="mt-3 space-y-2 text-xs text-slate-600">
                  <div className="flex flex-wrap gap-4">
                    <span className="inline-flex items-center gap-1">
                      <Clock className="h-3.5 w-3.5 text-slate-400" />
                      Lead Time: {order.delivery_lead_time_days} day(s)
                    </span>
                    {(order.delivery_city || order.delivery_address) && (
                      <span className="inline-flex items-center gap-1">
                        <MapPin className="h-3.5 w-3.5 text-slate-400" />
                        Delivery:{" "}
                        {[order.delivery_city, order.delivery_address]
                          .filter(Boolean)
                          .join(" — ")}
                      </span>
                    )}
                  </div>

                  {order.buyer_notes && (
                    <div className="rounded-lg bg-slate-50 px-3 py-2 text-slate-700">
                      <span className="font-semibold">Order Notes:</span>{" "}
                      {order.buyer_notes}
                    </div>
                  )}

                  {order.status === "CANCELLED" && (
                    <div className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-rose-900">
                      <span className="font-semibold">
                        Cancelled by {order.cancelled_by_role || "USER"}
                      </span>
                      {order.cancellation_reason
                        ? `: ${order.cancellation_reason}`
                        : "."}
                    </div>
                  )}
                </div>

                {order.status === "CONFIRMED" && (
                  <div className="mt-4 border-t border-slate-100 pt-3">
                    {hasDraft ? (
                      <div className="space-y-2">
                        <label
                          htmlFor={`buyer-order-cancel-reason-${order.id}`}
                          className="block text-xs font-semibold text-slate-700"
                        >
                          Cancellation Reason (Optional)
                        </label>
                        <input
                          id={`buyer-order-cancel-reason-${order.id}`}
                          type="text"
                          value={cancelDrafts[order.id]}
                          onChange={(e) =>
                            setCancelDrafts((prev) => ({
                              ...prev,
                              [order.id]: e.target.value,
                            }))
                          }
                          placeholder="e.g., Project schedule updated"
                          className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                        />
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={() => void handleConfirmCancel(order.id)}
                            className="rounded-lg bg-rose-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                          >
                            {isSubmitting
                              ? "Cancelling..."
                              : "Confirm Order Cancellation"}
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              setCancelDrafts((prev) => {
                                const next = { ...prev };
                                delete next[order.id];
                                return next;
                              })
                            }
                            className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                          >
                            Back
                          </button>
                        </div>
                      </div>
                    ) : (
                      <button
                        type="button"
                        disabled={isSubmitting || isConflictStale}
                        onClick={() =>
                          setCancelDrafts((prev) => ({
                            ...prev,
                            [order.id]: "",
                          }))
                        }
                        className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        <XCircle className="h-3.5 w-3.5" />
                        Cancel Order
                      </button>
                    )}
                  </div>
                )}
              </article>
            );
          })}

          {totalPages > 1 && (
            <nav
              aria-label="Buyer order pagination"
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
                <ChevronLeft className="h-3.5 w-3.5" />
                Previous
              </button>
              <span className="text-xs font-medium text-slate-600">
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
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </nav>
          )}
        </div>
      )}
    </DashboardLayout>
  );
}
