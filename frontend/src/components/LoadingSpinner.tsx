export function LoadingSpinner({ label = "Loading..." }: { label?: string }) {
  return (
    <div
      className="flex flex-col items-center justify-center gap-3 py-12"
      role="status"
      aria-live="polite"
    >
      <div aria-hidden="true" className="h-8 w-8 rounded-full border-4 border-brand-100 border-t-brand-600 motion-safe:animate-spin" />
      <p className="text-sm font-medium text-slate-600">{label}</p>
    </div>
  );
}
