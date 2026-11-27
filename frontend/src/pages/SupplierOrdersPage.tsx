import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import {
  Building2,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Clock,
  Cog,
  History,
  MapPin,
  Package,
  Phone,
  RefreshCw,
  Search,
  ShieldCheck,
  ShoppingBag,
  Truck,
  XCircle,
} from "lucide-react";
import { AlertBanner } from "../components/AlertBanner";
import { DashboardLayout } from "../components/DashboardLayout";
import { LoadingSpinner } from "../components/LoadingSpinner";
import {
  formatShortTimestamp,
  OrderTimeline,
  orderStatusBadgeClass,
} from "../components/OrderTimeline";
import { api, ApiError, isAbortError, withRequestSignal } from "../lib/api";
import { formatPkr } from "../lib/format";
import type { OrderDetail, OrderStatus, ReservationStatus } from "../types/order";

const STATUS_FILTERS: Array<{ label: string; value: OrderStatus | "ALL" }> = [
  { label: "All Orders", value: "ALL" },
  { label: "Confirmed", value: "CONFIRMED" },
  { label: "Processing", value: "PROCESSING" },
  { label: "Shipped", value: "SHIPPED" },
  { label: "Delivered", value: "DELIVERED" },
  { label: "Cancelled", value: "CANCELLED" },
];

const POLL_INTERVAL_MS = 15_000;
const REQUEST_TIMEOUT_MS = 30_000;

interface ShipmentDraft {
  carrier_name: string;
  tracking_number: string;
  shipment_notes: string;
}

function reservationBadge(
  status: ReservationStatus,
  qty: number,
  uom: string
): {
  label: string;
  className: string;
} {
  if (status === "RESERVED") {
    return {
      label: `Reserved: ${qty} ${uom}(s)`,
      className: "bg-sky-100 text-sky-800",
    };
  }
  if (status === "RELEASED") {
    return {
      label: "Stock Released",
      className: "bg-amber-100 text-amber-800",
    };
  }
  return {
    label: "External Fulfillment",
    className: "bg-slate-100 text-slate-700",
  };
}

export function SupplierOrdersPage() {
  const { orderId: paramOrderId } = useParams<{ orderId?: string }>();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const focusedOrderId = paramOrderId || searchParams.get("order_id") || "";

  const [statusFilter, setStatusFilter] = useState<OrderStatus | "ALL">("ALL");
  const [searchInput, setSearchInput] = useState("");
  const [appliedQuery, setAppliedQuery] = useState("");
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [orders, setOrders] = useState<OrderDetail[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [readError, setReadError] = useState<string | null>(null);
  const [mutationError, setMutationError] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<string | null>(null);

  const [cancelDrafts, setCancelDrafts] = useState<Record<string, string>>({});
  const [shipDrafts, setShipDrafts] = useState<Record<string, ShipmentDraft>>({});
  const [noteDrafts, setNoteDrafts] = useState<Record<string, string>>({});
  const [submittingIds, setSubmittingIds] = useState<Record<string, boolean>>({});
  const [staleConflictIds, setStaleConflictIds] = useState<Record<string, boolean>>({});

  const requestSeqRef = useRef(0);
  const inFlightSeqRef = useRef<number | null>(null);
  const activeControllerRef = useRef<AbortController | null>(null);
  const pollTimerRef = useRef<number | null>(null);
  const requestTimeoutRef = useRef<number | null>(null);
  const mountedRef = useRef(true);
  const statusFilterRef = useRef<OrderStatus | "ALL">(statusFilter);
  const appliedQueryRef = useRef<string>(appliedQuery);
  const pageRef = useRef<number>(page);
  const focusedOrderIdRef = useRef<string>(focusedOrderId);
  const hasActiveDraftRef = useRef(false);
  const hasActiveMutationRef = useRef(false);

  statusFilterRef.current = statusFilter;
  appliedQueryRef.current = appliedQuery;
  pageRef.current = page;
  focusedOrderIdRef.current = focusedOrderId;
  hasActiveDraftRef.current =
    Object.keys(cancelDrafts).length > 0 ||
    Object.keys(shipDrafts).length > 0 ||
    Object.keys(noteDrafts).length > 0;
  hasActiveMutationRef.current = Object.keys(submittingIds).length > 0;

  const clearPollTimer = useCallback(() => {
    if (pollTimerRef.current !== null) {
      window.clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  const clearRequestTimeout = useCallback(() => {
    if (requestTimeoutRef.current !== null) {
      window.clearTimeout(requestTimeoutRef.current);
      requestTimeoutRef.current = null;
    }
  }, []);

  const abortActiveRequest = useCallback(() => {
    if (activeControllerRef.current !== null) {
      const controller = activeControllerRef.current;
      activeControllerRef.current = null;
      controller.abort();
    }
  }, []);

  const loadOrdersRef = useRef<
    | ((
        selectedStatus: OrderStatus | "ALL",
        queryText: string,
        targetPage: number,
        targetOrderId: string,
        options?: { silent?: boolean; isPoll?: boolean }
      ) => Promise<void>)
    | null
  >(null);

  const scheduleNextPoll = useCallback(() => {
    clearPollTimer();
    if (!mountedRef.current) {
      return;
    }
    pollTimerRef.current = window.setTimeout(() => {
      pollTimerRef.current = null;
      if (!mountedRef.current) {
        return;
      }
      if (
        hasActiveDraftRef.current ||
        hasActiveMutationRef.current ||
        inFlightSeqRef.current !== null
      ) {
        scheduleNextPoll();
        return;
      }
      void loadOrdersRef.current?.(
        statusFilterRef.current,
        appliedQueryRef.current,
        pageRef.current,
        focusedOrderIdRef.current,
        { silent: true, isPoll: true }
      );
    }, POLL_INTERVAL_MS);
  }, [clearPollTimer]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      requestSeqRef.current += 1;
      inFlightSeqRef.current = null;
      clearPollTimer();
      clearRequestTimeout();
      abortActiveRequest();
    };
  }, [abortActiveRequest, clearPollTimer, clearRequestTimeout]);

  const loadOrders = useCallback(
    async (
      selectedStatus: OrderStatus | "ALL",
      queryText: string,
      targetPage: number,
      targetOrderId: string,
      options?: { silent?: boolean; isPoll?: boolean }
    ) => {
      if (options?.isPoll && inFlightSeqRef.current !== null) {
        return;
      }
      clearPollTimer();
      clearRequestTimeout();
      abortActiveRequest();
      const seq = ++requestSeqRef.current;
      const controller = new AbortController();
      activeControllerRef.current = controller;
      inFlightSeqRef.current = seq;
      let timedOut = false;

      if (!options?.silent) {
        setLoading(true);
        setReadError(null);
      } else {
        setRefreshing(true);
      }

      const timeoutPromise = new Promise<never>((_, reject) => {
        const timerId = window.setTimeout(() => {
          if (requestTimeoutRef.current === timerId) {
            requestTimeoutRef.current = null;
          }
          timedOut = true;
          if (activeControllerRef.current === controller) {
            activeControllerRef.current = null;
          }
          controller.abort();
          reject(
            new ApiError(
              "Request timed out while loading received orders. Please retry.",
              408
            )
          );
        }, REQUEST_TIMEOUT_MS);
        requestTimeoutRef.current = timerId;
      });

      try {
        if (targetOrderId) {
          const singlePromise = withRequestSignal(controller.signal, () =>
            api.getSupplierOrder(targetOrderId)
          );
          void singlePromise.catch(() => undefined);
          const single = await Promise.race([singlePromise, timeoutPromise]);
          if (!mountedRef.current || seq !== requestSeqRef.current) {
            return;
          }
          setOrders([single]);
          setTotal(1);
          setTotalPages(1);
          setStaleConflictIds({});
          setReadError(null);
          return;
        }
        const listPromise = withRequestSignal(controller.signal, () =>
          api.getSupplierOrders({
            status: selectedStatus === "ALL" ? undefined : selectedStatus,
            q: queryText.trim() || undefined,
            page: targetPage,
            page_size: 20,
          })
        );
        void listPromise.catch(() => undefined);
        const res = await Promise.race([listPromise, timeoutPromise]);
        if (!mountedRef.current || seq !== requestSeqRef.current) {
          return;
        }
        const computedTotalPages = Math.max(1, res.total_pages || 1);
        setOrders(res.items);
        setTotal(res.total);
        setTotalPages(computedTotalPages);
        setStaleConflictIds({});
        setReadError(null);
        if (res.items.length === 0 && targetPage > computedTotalPages) {
          pageRef.current = computedTotalPages;
          setPage(computedTotalPages);
        }
      } catch (err) {
        if (!mountedRef.current || seq !== requestSeqRef.current) {
          return;
        }
        if (!timedOut && isAbortError(err)) {
          return;
        }
        setOrders([]);
        setTotal(0);
        setTotalPages(1);
        setReadError(
          timedOut
            ? "Request timed out while loading received orders. Please retry."
            : err instanceof ApiError
              ? err.message
              : "Failed to load received orders."
        );
      } finally {
        if (activeControllerRef.current === controller) {
          activeControllerRef.current = null;
        }
        if (seq === requestSeqRef.current) {
          clearRequestTimeout();
          inFlightSeqRef.current = null;
          if (mountedRef.current) {
            setLoading(false);
            setRefreshing(false);
            scheduleNextPoll();
          }
        }
      }
    },
    [abortActiveRequest, clearPollTimer, clearRequestTimeout, scheduleNextPoll]
  );

  loadOrdersRef.current = loadOrders;

  useEffect(() => {
    void loadOrders(statusFilter, appliedQuery, page, focusedOrderId);
  }, [loadOrders, statusFilter, appliedQuery, page, focusedOrderId]);

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = searchInput.trim();
    appliedQueryRef.current = cleaned;
    pageRef.current = 1;
    setAppliedQuery(cleaned);
    setPage(1);
    if (focusedOrderId) {
      focusedOrderIdRef.current = "";
      navigate("/supplier/orders");
    }
  };

  const handleStartProcessing = async (orderId: string) => {
    setSubmittingIds((prev) => ({ ...prev, [orderId]: true }));
    setMutationError(null);
    setFeedback(null);
    try {
      const updated = await api.processSupplierOrder(orderId, {
        note: (noteDrafts[orderId] ?? "").trim() || null,
      });
      if (!mountedRef.current) return;
      setFeedback(
        `Order ${updated.order_number} moved to PROCESSING. Buyer can now track fulfillment progress.`
      );
      setNoteDrafts((prev) => {
        const next = { ...prev };
        delete next[orderId];
        return next;
      });
      await loadOrders(
        statusFilterRef.current,
        appliedQueryRef.current,
        pageRef.current,
        focusedOrderIdRef.current,
        { silent: true }
      );
    } catch (err) {
      if (!mountedRef.current) return;
      setMutationError(
        err instanceof ApiError
          ? err.message
          : "Failed to start order processing."
      );
      if (err instanceof ApiError && err.status === 409) {
        setStaleConflictIds((prev) => ({ ...prev, [orderId]: true }));
        await loadOrders(
          statusFilterRef.current,
          appliedQueryRef.current,
          pageRef.current,
          focusedOrderIdRef.current,
          { silent: true }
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

  const handleConfirmShip = async (orderId: string) => {
    const draft = shipDrafts[orderId];
    if (!draft) return;
    const carrier = draft.carrier_name.trim();
    const tracking = draft.tracking_number.trim();
    if (carrier.length < 2 || tracking.length < 2) {
      setMutationError(
        "Please enter both a valid carrier name and tracking number (at least 2 characters each)."
      );
      return;
    }

    setSubmittingIds((prev) => ({ ...prev, [orderId]: true }));
    setMutationError(null);
    setFeedback(null);
    try {
      const updated = await api.shipSupplierOrder(orderId, {
        carrier_name: carrier,
        tracking_number: tracking,
        shipment_notes: draft.shipment_notes.trim() || null,
      });
      if (!mountedRef.current) return;
      setFeedback(
        `Order ${updated.order_number} marked SHIPPED via ${updated.carrier_name} (Tracking: ${updated.tracking_number}).`
      );
      setShipDrafts((prev) => {
        const next = { ...prev };
        delete next[orderId];
        return next;
      });
      await loadOrders(
        statusFilterRef.current,
        appliedQueryRef.current,
        pageRef.current,
        focusedOrderIdRef.current,
        { silent: true }
      );
    } catch (err) {
      if (!mountedRef.current) return;
      setMutationError(
        err instanceof ApiError ? err.message : "Failed to record shipment."
      );
      if (err instanceof ApiError && err.status === 409) {
        setStaleConflictIds((prev) => ({ ...prev, [orderId]: true }));
        setShipDrafts((prev) => {
          const next = { ...prev };
          delete next[orderId];
          return next;
        });
        await loadOrders(
          statusFilterRef.current,
          appliedQueryRef.current,
          pageRef.current,
          focusedOrderIdRef.current,
          { silent: true }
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

  const handleMarkDelivered = async (orderId: string) => {
    setSubmittingIds((prev) => ({ ...prev, [orderId]: true }));
    setMutationError(null);
    setFeedback(null);
    try {
      const updated = await api.deliverSupplierOrder(orderId, {
        note: (noteDrafts[orderId] ?? "").trim() || null,
      });
      if (!mountedRef.current) return;
      setFeedback(
        `Order ${updated.order_number} marked DELIVERED. Fulfillment lifecycle completed.`
      );
      setNoteDrafts((prev) => {
        const next = { ...prev };
        delete next[orderId];
        return next;
      });
      await loadOrders(
        statusFilterRef.current,
        appliedQueryRef.current,
        pageRef.current,
        focusedOrderIdRef.current,
        { silent: true }
      );
    } catch (err) {
      if (!mountedRef.current) return;
      setMutationError(
        err instanceof ApiError
          ? err.message
          : "Failed to mark order as delivered."
      );
      if (err instanceof ApiError && err.status === 409) {
        setStaleConflictIds((prev) => ({ ...prev, [orderId]: true }));
        await loadOrders(
          statusFilterRef.current,
          appliedQueryRef.current,
          pageRef.current,
          focusedOrderIdRef.current,
          { silent: true }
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

  const handleConfirmCancel = async (orderId: string) => {
    const reasonText = (cancelDrafts[orderId] ?? "").trim();
    setSubmittingIds((prev) => ({ ...prev, [orderId]: true }));
    setMutationError(null);
    setFeedback(null);
    try {
      const updated = await api.cancelSupplierOrder(orderId, {
        reason: reasonText || null,
      });
      if (!mountedRef.current) {
        return;
      }
      setFeedback(
        updated.reservation_status === "RELEASED"
          ? `Order ${updated.order_number} cancelled and ${updated.reserved_quantity} reserved unit(s) restored to available stock.`
          : `Order ${updated.order_number} cancelled.`
      );
      setCancelDrafts((prev) => {
        const next = { ...prev };
        delete next[orderId];
        return next;
      });
      await loadOrders(
        statusFilterRef.current,
        appliedQueryRef.current,
        pageRef.current,
        focusedOrderIdRef.current,
        { silent: true }
      );
    } catch (err) {
      if (!mountedRef.current) {
        return;
      }
      setMutationError(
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
          appliedQueryRef.current,
          pageRef.current,
          focusedOrderIdRef.current,
          {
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
      title="Received Bulk Orders & Fulfillment"
      subtitle="Process incoming buyer orders, record courier dispatches, confirm deliveries, and monitor reserved stock."
    >
      <div className="mb-6 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div
            className="flex flex-wrap gap-2"
            role="group"
            aria-label="Filter supplier orders by status"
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
                    navigate("/supplier/orders");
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
                to="/supplier/orders"
                className="inline-flex items-center gap-1.5 rounded-lg border border-brand-200 bg-brand-50 px-3.5 py-2 text-xs font-semibold text-brand-800 hover:bg-brand-100"
              >
                Show All Orders
              </Link>
            )}
            <button
              type="button"
              onClick={() =>
                void loadOrders(
                  statusFilterRef.current,
                  appliedQueryRef.current,
                  pageRef.current,
                  focusedOrderIdRef.current,
                  { silent: true }
                )
              }
              disabled={refreshing}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              <RefreshCw
                className={`h-3.5 w-3.5 ${refreshing ? "animate-spin" : ""}`}
              />
              Refresh
            </button>
            <Link
              to="/supplier/inventory"
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-800 hover:bg-slate-50"
            >
              View Inventory &amp; Reserved Stock
            </Link>
          </div>
        </div>

        <form
          onSubmit={handleSearchSubmit}
          className="flex flex-wrap items-center gap-2"
        >
          <div className="relative min-w-[240px] flex-1 sm:max-w-md">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
            <input
              type="search"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Search by order number, product, or SKU..."
              aria-label="Search supplier orders"
              className="w-full rounded-lg border border-slate-300 bg-white py-2 pl-9 pr-3 text-sm text-slate-900 focus:border-brand-600 focus:outline-none focus:ring-1 focus:ring-brand-600"
            />
          </div>
          <button
            type="submit"
            className="rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800"
          >
            Search
          </button>
          {appliedQuery && (
            <button
              type="button"
              onClick={() => {
                setSearchInput("");
                appliedQueryRef.current = "";
                setAppliedQuery("");
                pageRef.current = 1;
                setPage(1);
              }}
              className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-600 hover:bg-slate-50"
            >
              Clear
            </button>
          )}
        </form>
      </div>

      {feedback && (
        <div className="mb-4">
          <AlertBanner variant="success" message={feedback} />
        </div>
      )}
      {mutationError && (
        <div className="mb-4">
          <AlertBanner variant="error" message={mutationError} />
        </div>
      )}
      {readError && (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div className="flex-1">
            <AlertBanner variant="error" message={readError} />
          </div>
          <button
            type="button"
            onClick={() =>
              void loadOrders(
                statusFilterRef.current,
                appliedQueryRef.current,
                pageRef.current,
                focusedOrderIdRef.current
              )
            }
            className="rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-50"
          >
            Retry
          </button>
        </div>
      )}

      {loading ? (
        <LoadingSpinner label="Loading received orders..." />
      ) : readError && orders.length === 0 ? null : orders.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center">
          <ShoppingBag className="mx-auto h-10 w-10 text-slate-400" />
          <h2 className="mt-3 text-base font-bold text-slate-900">
            No orders received yet
          </h2>
          <p className="mt-1 text-sm text-slate-500">
            {statusFilter === "ALL" && !appliedQuery
              ? "When buyers place bulk orders from your accepted quotations, they will appear here with automatic inventory reservations."
              : "No orders match the current status filter or search term."}
          </p>
        </div>
      ) : (
        <div className="space-y-5">
          <p className="text-xs font-medium text-slate-500">
            Showing {orders.length} of {total} order(s)
          </p>

          {orders.map((order) => {
            const resBadge = reservationBadge(
              order.reservation_status,
              order.reserved_quantity,
              order.unit_of_measure_snapshot
            );
            const hasCancelDraft = Object.prototype.hasOwnProperty.call(
              cancelDrafts,
              order.id
            );
            const shipDraft = shipDrafts[order.id];
            const isSubmitting = Boolean(submittingIds[order.id]);
            const isConflictStale = Boolean(staleConflictIds[order.id]);
            const history = order.status_history ?? [];

            return (
              <article
                key={order.id}
                className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm"
                data-testid={`supplier-order-card-${order.order_number}`}
              >
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Link
                        to={`/supplier/orders/${order.id}`}
                        className="font-mono text-xs font-bold text-brand-800 hover:underline"
                      >
                        {order.order_number}
                      </Link>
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
                    <h2 className="mt-1.5 text-base font-bold text-slate-900">
                      {order.product_name_snapshot}
                    </h2>
                    <p className="mt-0.5 flex flex-wrap items-center gap-2 text-xs text-slate-500">
                      <span className="inline-flex items-center gap-1 font-medium text-slate-700">
                        <Building2 className="h-3.5 w-3.5" />
                        {order.buyer_company_name}
                        {order.buyer_city ? ` (${order.buyer_city})` : ""}
                      </span>
                      <span>&bull;</span>
                      <span className="font-mono">{order.quotation_number}</span>
                      <span>&bull;</span>
                      <span className="font-mono">{order.rfq_number}</span>
                    </p>
                  </div>

                  <div className="text-right">
                    <p className="text-lg font-extrabold text-brand-800">
                      {formatPkr(order.total_price_pkr)}
                    </p>
                    <p className="text-xs text-slate-500">
                      {order.ordered_quantity} {order.unit_of_measure_snapshot}
                      (s) &times; {formatPkr(order.unit_price_pkr)}
                    </p>
                  </div>
                </div>

                {/* Stage 3D Visual Order Fulfillment Timeline */}
                <div className="mt-4">
                  <OrderTimeline
                    status={order.status}
                    confirmedAt={order.confirmed_at}
                    processingAt={order.processing_at}
                    shippedAt={order.shipped_at}
                    deliveredAt={order.delivered_at}
                    cancelledAt={order.cancelled_at}
                    cancelledByRole={order.cancelled_by_role}
                    cancellationReason={order.cancellation_reason}
                  />
                </div>

                {/* Shipment Tracking Info Panel */}
                {(order.carrier_name ||
                  order.tracking_number ||
                  order.shipped_at ||
                  order.delivered_at) && (
                  <div
                    className="mt-4 rounded-xl border border-amber-200 bg-amber-50/70 p-4"
                    data-testid={`supplier-shipment-panel-${order.order_number}`}
                  >
                    <div className="flex items-center gap-2 text-xs font-bold uppercase tracking-wide text-amber-900">
                      <Truck className="h-4 w-4 text-amber-700" />
                      Recorded Shipment &amp; Dispatch Details
                    </div>
                    <dl className="mt-2.5 grid gap-3 text-xs sm:grid-cols-3">
                      <div>
                        <dt className="text-slate-500">Carrier / Courier</dt>
                        <dd className="mt-0.5 font-semibold text-slate-900">
                          {order.carrier_name || "—"}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-slate-500">Tracking Number</dt>
                        <dd className="mt-0.5 font-mono font-bold text-slate-900">
                          {order.tracking_number || "—"}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-slate-500">
                          {order.delivered_at ? "Delivered At" : "Dispatched At"}
                        </dt>
                        <dd className="mt-0.5 font-medium text-slate-800">
                          {formatShortTimestamp(
                            order.delivered_at || order.shipped_at
                          ) || "—"}
                        </dd>
                      </div>
                    </dl>
                    {order.shipment_notes && (
                      <p className="mt-2 border-t border-amber-200/70 pt-2 text-xs text-amber-950">
                        <span className="font-semibold">Dispatch Notes: </span>
                        {order.shipment_notes}
                      </p>
                    )}
                  </div>
                )}

                <div className="mt-4 grid gap-3 text-xs text-slate-600 sm:grid-cols-3">
                  <div className="rounded-lg bg-slate-50 p-3">
                    <p className="font-semibold text-slate-700">
                      Delivery Destination
                    </p>
                    <p className="mt-1 inline-flex items-center gap-1">
                      <Clock className="h-3.5 w-3.5 text-slate-400" />
                      Committed lead time: {order.delivery_lead_time_days} day(s)
                    </p>
                    {order.delivery_city && (
                      <p className="mt-0.5 inline-flex items-center gap-1">
                        <MapPin className="h-3.5 w-3.5 text-slate-400" />
                        {order.delivery_city}
                      </p>
                    )}
                    {order.delivery_address && (
                      <p className="mt-0.5 text-slate-500">
                        {order.delivery_address}
                      </p>
                    )}
                  </div>

                  <div className="rounded-lg bg-slate-50 p-3">
                    <p className="font-semibold text-slate-700">
                      Buyer Contact &amp; SKU
                    </p>
                    {order.buyer_phone && (
                      <p className="mt-1 inline-flex items-center gap-1 text-slate-600">
                        <Phone className="h-3 w-3 text-slate-400" />
                        {order.buyer_phone}
                      </p>
                    )}
                    {order.product_sku_snapshot && (
                      <p className="mt-1 font-mono text-[11px] text-slate-500">
                        SKU: {order.product_sku_snapshot}
                      </p>
                    )}
                    {order.buyer_notes && (
                      <p className="mt-1 text-slate-600">
                        Buyer note: {order.buyer_notes}
                      </p>
                    )}
                    {!order.buyer_phone &&
                      !order.product_sku_snapshot &&
                      !order.buyer_notes && (
                        <p className="mt-1 text-slate-400">
                          No additional buyer notes
                        </p>
                      )}
                  </div>

                  <div className="rounded-lg bg-slate-50 p-3">
                    <p className="font-semibold text-slate-700">
                      Reservation &amp; Audit
                    </p>
                    <p className="mt-1 inline-flex items-center gap-1">
                      <Package className="h-3.5 w-3.5 text-slate-400" />
                      Confirmed:{" "}
                      {new Date(order.confirmed_at).toLocaleDateString()}
                    </p>
                    {order.status === "CANCELLED" && (
                      <p className="mt-1 font-medium text-rose-700">
                        Cancelled by {order.cancelled_by_role || "system"}
                        {order.cancellation_reason
                          ? `: ${order.cancellation_reason}`
                          : ""}
                      </p>
                    )}
                  </div>
                </div>

                {/* Immutable Audit History */}
                {history.length > 0 && (
                  <div className="mt-4 rounded-lg border border-slate-200/80 bg-white p-3.5">
                    <p className="flex items-center gap-1.5 text-xs font-bold text-slate-800">
                      <History className="h-3.5 w-3.5 text-brand-600" />
                      Fulfillment Activity Log ({history.length})
                    </p>
                    <ol className="mt-2.5 space-y-2 border-l-2 border-slate-200 pl-3 text-xs">
                      {history.map((ev) => (
                        <li key={ev.id}>
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="font-bold text-slate-800">
                              {ev.from_status
                                ? `${ev.from_status} → ${ev.to_status}`
                                : `Order ${ev.to_status}`}
                            </span>
                            <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-600">
                              {ev.actor_role}
                            </span>
                            <span className="text-[11px] text-slate-400">
                              {formatShortTimestamp(ev.created_at)}
                            </span>
                          </div>
                          {(ev.carrier_name || ev.tracking_number) && (
                            <p className="mt-0.5 font-mono text-[11px] text-amber-800">
                              {ev.carrier_name} &bull; {ev.tracking_number}
                            </p>
                          )}
                          {ev.note && (
                            <p className="mt-0.5 text-slate-600">{ev.note}</p>
                          )}
                        </li>
                      ))}
                    </ol>
                  </div>
                )}

                {/* Supplier Action Controls strictly gated by lifecycle state */}
                {!isConflictStale && order.status === "CONFIRMED" && (
                  <div className="mt-4 space-y-3 border-t border-slate-100 pt-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <button
                        type="button"
                        disabled={isSubmitting}
                        onClick={() => void handleStartProcessing(order.id)}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-700 px-4 py-2 text-xs font-semibold text-white shadow-sm hover:bg-indigo-800 disabled:opacity-50"
                      >
                        <Cog className="h-3.5 w-3.5" />
                        {isSubmitting ? "Updating..." : "Start Processing"}
                      </button>

                      {!hasCancelDraft && (
                        <button
                          type="button"
                          onClick={() =>
                            setCancelDrafts((prev) => ({
                              ...prev,
                              [order.id]: "",
                            }))
                          }
                          className="inline-flex items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3.5 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100"
                        >
                          <XCircle className="h-3.5 w-3.5" />
                          Cancel Order
                        </button>
                      )}
                    </div>

                    {hasCancelDraft && (
                      <div className="rounded-lg border border-rose-200 bg-rose-50/70 p-3">
                        <label
                          htmlFor={`supplier-cancel-reason-${order.id}`}
                          className="block text-xs font-semibold text-rose-900"
                        >
                          Cancellation reason (optional)
                        </label>
                        <input
                          id={`supplier-cancel-reason-${order.id}`}
                          type="text"
                          value={cancelDrafts[order.id] ?? ""}
                          onChange={(e) =>
                            setCancelDrafts((prev) => ({
                              ...prev,
                              [order.id]: e.target.value,
                            }))
                          }
                          maxLength={1000}
                          placeholder="e.g., Unable to fulfill logistics window"
                          className="mt-1.5 w-full rounded-lg border border-rose-200 bg-white px-3 py-1.5 text-xs text-slate-900"
                        />
                        <div className="mt-2.5 flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={() => void handleConfirmCancel(order.id)}
                            className="inline-flex items-center gap-1.5 rounded-lg bg-rose-700 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-rose-800 disabled:opacity-50"
                          >
                            {isSubmitting
                              ? "Cancelling..."
                              : "Confirm Order Cancellation"}
                          </button>
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={() =>
                              setCancelDrafts((prev) => {
                                const next = { ...prev };
                                delete next[order.id];
                                return next;
                              })
                            }
                            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                          >
                            Keep Order
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {!isConflictStale && order.status === "PROCESSING" && (
                  <div className="mt-4 border-t border-slate-100 pt-3">
                    {!shipDraft ? (
                      <button
                        type="button"
                        onClick={() =>
                          setShipDrafts((prev) => ({
                            ...prev,
                            [order.id]: {
                              carrier_name: "",
                              tracking_number: "",
                              shipment_notes: "",
                            },
                          }))
                        }
                        className="inline-flex items-center gap-1.5 rounded-lg bg-amber-600 px-4 py-2 text-xs font-semibold text-white shadow-sm hover:bg-amber-700"
                      >
                        <Truck className="h-3.5 w-3.5" />
                        Record Shipment &amp; Mark Shipped
                      </button>
                    ) : (
                      <div className="rounded-xl border border-amber-200 bg-amber-50/70 p-4">
                        <p className="text-xs font-bold text-amber-950">
                          Enter Dispatch &amp; Tracking Information
                        </p>
                        <div className="mt-3 grid gap-3 sm:grid-cols-2">
                          <div>
                            <label
                              htmlFor={`ship-carrier-${order.id}`}
                              className="block text-xs font-semibold text-slate-700"
                            >
                              Carrier / Freight Provider *
                            </label>
                            <input
                              id={`ship-carrier-${order.id}`}
                              type="text"
                              value={shipDraft.carrier_name}
                              onChange={(e) =>
                                setShipDrafts((prev) => ({
                                  ...prev,
                                  [order.id]: {
                                    ...prev[order.id],
                                    carrier_name: e.target.value,
                                  },
                                }))
                              }
                              maxLength={120}
                              placeholder="e.g., TCS Cargo Freight"
                              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900"
                            />
                          </div>
                          <div>
                            <label
                              htmlFor={`ship-tracking-${order.id}`}
                              className="block text-xs font-semibold text-slate-700"
                            >
                              Tracking / Bilty Reference *
                            </label>
                            <input
                              id={`ship-tracking-${order.id}`}
                              type="text"
                              value={shipDraft.tracking_number}
                              onChange={(e) =>
                                setShipDrafts((prev) => ({
                                  ...prev,
                                  [order.id]: {
                                    ...prev[order.id],
                                    tracking_number: e.target.value,
                                  },
                                }))
                              }
                              maxLength={120}
                              placeholder="e.g., TCS-PK-884422"
                              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900"
                            />
                          </div>
                        </div>
                        <div className="mt-3">
                          <label
                            htmlFor={`ship-notes-${order.id}`}
                            className="block text-xs font-semibold text-slate-700"
                          >
                            Shipment Notes (optional)
                          </label>
                          <input
                            id={`ship-notes-${order.id}`}
                            type="text"
                            value={shipDraft.shipment_notes}
                            onChange={(e) =>
                              setShipDrafts((prev) => ({
                                ...prev,
                                [order.id]: {
                                  ...prev[order.id],
                                  shipment_notes: e.target.value,
                                },
                              }))
                            }
                            maxLength={1000}
                            placeholder="e.g., Dispatched in 2 sealed pallets; invoice inside"
                            className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900"
                          />
                        </div>
                        <div className="mt-3 flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={() => void handleConfirmShip(order.id)}
                            className="inline-flex items-center gap-1.5 rounded-lg bg-amber-700 px-4 py-1.5 text-xs font-semibold text-white hover:bg-amber-800 disabled:opacity-50"
                          >
                            {isSubmitting ? "Saving Shipment..." : "Confirm Shipment"}
                          </button>
                          <button
                            type="button"
                            disabled={isSubmitting}
                            onClick={() =>
                              setShipDrafts((prev) => {
                                const next = { ...prev };
                                delete next[order.id];
                                return next;
                              })
                            }
                            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {!isConflictStale && order.status === "SHIPPED" && (
                  <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3">
                    <input
                      type="text"
                      value={noteDrafts[order.id] ?? ""}
                      onChange={(e) =>
                        setNoteDrafts((prev) => ({
                          ...prev,
                          [order.id]: e.target.value,
                        }))
                      }
                      maxLength={1000}
                      placeholder="Optional delivery / POD note..."
                      aria-label={`Delivery note for ${order.order_number}`}
                      className="min-w-[220px] flex-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900"
                    />
                    <button
                      type="button"
                      disabled={isSubmitting}
                      onClick={() => void handleMarkDelivered(order.id)}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-700 px-4 py-2 text-xs font-semibold text-white shadow-sm hover:bg-emerald-800 disabled:opacity-50"
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      {isSubmitting ? "Completing..." : "Mark Delivered"}
                    </button>
                  </div>
                )}
              </article>
            );
          })}

          {totalPages > 1 && (
            <div className="flex items-center justify-between pt-2">
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 disabled:opacity-40"
              >
                <ChevronLeft className="h-4 w-4" />
                Previous
              </button>
              <span className="text-xs font-medium text-slate-600">
                Page {page} of {totalPages}
              </span>
              <button
                type="button"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 disabled:opacity-40"
              >
                Next
                <ChevronRight className="h-4 w-4" />
              </button>
            </div>
          )}
        </div>
      )}
    </DashboardLayout>
  );
}
