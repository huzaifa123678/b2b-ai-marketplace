import { AlertBanner } from "./AlertBanner";

export function ReadError({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div className="mb-4 flex flex-wrap items-center gap-3">
      <div className="min-w-0 flex-1">
        <AlertBanner variant="error" message={message} />
      </div>
      <button
        type="button"
        onClick={retry}
        className="rounded-lg border border-rose-200 bg-white px-3 py-2 text-sm font-semibold text-rose-700 hover:bg-rose-50"
      >
        Retry
      </button>
    </div>
  );
}
