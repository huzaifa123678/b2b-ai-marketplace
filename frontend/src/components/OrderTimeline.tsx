import {
  CheckCircle2,
  ClipboardCheck,
  Cog,
  PackageCheck,
  Truck,
  XCircle,
} from "lucide-react";
import type { OrderStatus } from "../types/order";

export const ORDER_MILESTONES: Array<{
  status: Exclude<OrderStatus, "CANCELLED">;
  label: string;
  description: string;
}> = [
  {
    status: "CONFIRMED",
    label: "Confirmed",
    description: "Order placed & terms locked",
  },
  {
    status: "PROCESSING",
    label: "Processing",
    description: "Supplier preparing shipment",
  },
  {
    status: "SHIPPED",
    label: "Shipped",
    description: "Dispatched with carrier",
  },
  {
    status: "DELIVERED",
    label: "Delivered",
    description: "Fulfillment completed",
  },
];

const MILESTONE_INDEX: Record<string, number> = {
  CONFIRMED: 0,
  PROCESSING: 1,
  SHIPPED: 2,
  DELIVERED: 3,
};

export function orderStatusBadgeClass(status: string): string {
  switch (status) {
    case "CONFIRMED":
      return "bg-sky-100 text-sky-800 border border-sky-200";
    case "PROCESSING":
      return "bg-indigo-100 text-indigo-800 border border-indigo-200";
    case "SHIPPED":
      return "bg-amber-100 text-amber-800 border border-amber-200";
    case "DELIVERED":
      return "bg-emerald-100 text-emerald-800 border border-emerald-200";
    case "CANCELLED":
      return "bg-rose-100 text-rose-800 border border-rose-200";
    default:
      return "bg-slate-100 text-slate-700 border border-slate-200";
  }
}

export function formatShortTimestamp(iso?: string | null): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function MilestoneIcon({
  status,
  className,
}: {
  status: Exclude<OrderStatus, "CANCELLED">;
  className: string;
}) {
  switch (status) {
    case "CONFIRMED":
      return <ClipboardCheck className={className} />;
    case "PROCESSING":
      return <Cog className={className} />;
    case "SHIPPED":
      return <Truck className={className} />;
    case "DELIVERED":
      return <PackageCheck className={className} />;
  }
}

interface OrderTimelineProps {
  status: OrderStatus;
  confirmedAt?: string | null;
  processingAt?: string | null;
  shippedAt?: string | null;
  deliveredAt?: string | null;
  cancelledAt?: string | null;
  cancelledByRole?: "BUYER" | "SUPPLIER" | null;
  cancellationReason?: string | null;
}

export function OrderTimeline({
  status,
  confirmedAt,
  processingAt,
  shippedAt,
  deliveredAt,
  cancelledAt,
  cancelledByRole,
  cancellationReason,
}: OrderTimelineProps) {
  if (status === "CANCELLED") {
    const cancelTime = formatShortTimestamp(cancelledAt);
    return (
      <div
        className="rounded-xl border border-rose-200 bg-rose-50/80 p-4"
        data-testid="order-timeline-cancelled"
      >
        <div className="flex items-start gap-3">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-rose-100 text-rose-700">
            <XCircle className="h-5 w-5" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm font-bold text-rose-900">Order Cancelled</p>
              {cancelledByRole && (
                <span className="rounded-full bg-rose-100 px-2 py-0.5 text-[11px] font-semibold text-rose-800">
                  By {cancelledByRole}
                </span>
              )}
              {cancelTime && (
                <span className="text-xs text-rose-700">{cancelTime}</span>
              )}
            </div>
            <p className="mt-1 text-xs text-rose-800">
              {cancellationReason
                ? `Reason: ${cancellationReason}`
                : "This order was cancelled prior to fulfillment processing."}
            </p>
          </div>
        </div>
      </div>
    );
  }

  const currentIdx = MILESTONE_INDEX[status] ?? 0;
  const timestamps: Record<Exclude<OrderStatus, "CANCELLED">, string | null | undefined> = {
    CONFIRMED: confirmedAt,
    PROCESSING: processingAt,
    SHIPPED: shippedAt,
    DELIVERED: deliveredAt,
  };

  return (
    <div
      className="rounded-xl border border-slate-200 bg-slate-50/70 p-4"
      aria-label="Order fulfillment timeline"
      data-testid="order-timeline"
    >
      <ol className="grid gap-3 sm:grid-cols-4">
        {ORDER_MILESTONES.map((step, idx) => {
          const isCompleted = idx < currentIdx || (idx === 3 && currentIdx === 3);
          const isCurrent = idx === currentIdx && !(idx === 3 && currentIdx === 3);
          const ts = formatShortTimestamp(timestamps[step.status]);

          return (
            <li
              key={step.status}
              className={`relative flex items-start gap-3 rounded-lg border p-3 transition sm:flex-col sm:gap-2 ${
                isCompleted
                  ? "border-emerald-200 bg-emerald-50/70"
                  : isCurrent
                    ? "border-brand-300 bg-white shadow-sm ring-1 ring-brand-200"
                    : "border-slate-200/80 bg-white/60 opacity-70"
              }`}
              data-testid={`timeline-step-${step.status.toLowerCase()}`}
              data-state={
                isCompleted ? "completed" : isCurrent ? "current" : "upcoming"
              }
            >
              <div className="flex items-center gap-2">
                <span
                  className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full ${
                    isCompleted
                      ? "bg-emerald-600 text-white"
                      : isCurrent
                        ? "bg-brand-700 text-white"
                        : "bg-slate-200 text-slate-500"
                  }`}
                >
                  {isCompleted ? (
                    <CheckCircle2 className="h-4 w-4" />
                  ) : (
                    <MilestoneIcon status={step.status} className="h-4 w-4" />
                  )}
                </span>
                <div>
                  <p
                    className={`text-xs font-bold ${
                      isCompleted
                        ? "text-emerald-900"
                        : isCurrent
                          ? "text-brand-900"
                          : "text-slate-500"
                    }`}
                  >
                    {step.label}
                  </p>
                  <p className="text-[11px] text-slate-500">{step.description}</p>
                </div>
              </div>
              <p className="mt-auto text-[11px] font-medium text-slate-500">
                {ts ? ts : isCurrent ? "Current stage" : "Pending"}
              </p>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

export function OrderStatusMiniBar({ status }: { status: string }) {
  if (status === "CANCELLED") {
    return (
      <div className="flex items-center gap-1.5 text-[11px] font-medium text-rose-700">
        <span className="h-1.5 w-16 rounded-full bg-rose-300" />
        <span>Cancelled</span>
      </div>
    );
  }
  const idx = MILESTONE_INDEX[status] ?? 0;
  return (
    <div
      className="flex items-center gap-1"
      aria-label={`Order progress: ${status}`}
    >
      {[0, 1, 2, 3].map((step) => (
        <span
          key={step}
          className={`h-1.5 w-5 rounded-full ${
            step <= idx
              ? status === "DELIVERED"
                ? "bg-emerald-500"
                : "bg-brand-600"
              : "bg-slate-200"
          }`}
        />
      ))}
    </div>
  );
}
