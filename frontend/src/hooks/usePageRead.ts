import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, withRequestSignal } from "../lib/api";

const READ_TIMEOUT_MS = 12_000;

type ReadState<T> = {
  key?: string;
  data: T | null;
  phase: "loading" | "refreshing" | "ready" | "error";
  error: string | null;
};

export function usePageRead<T>(
  read: () => Promise<T>,
  fallback: string,
  key?: string,
  onSuccess?: (result: T) => void,
) {
  const [state, setState] = useState<ReadState<T>>({ key, data: null, phase: "loading", error: null });
  const requestRef = useRef<AbortController | null>(null);

  const load = useCallback(async (refresh = false) => {
    requestRef.current?.abort();
    const controller = new AbortController();
    requestRef.current = controller;
    setState((previous) => {
      const data = refresh && previous.key === key ? previous.data : null;
      return { key, data, phase: data === null ? "loading" : "refreshing", error: null };
    });

    const fail = (error: string) => setState({ key, data: null, phase: "error", error });
    const timeout = window.setTimeout(() => {
      if (requestRef.current !== controller) return;
      requestRef.current = null;
      controller.abort();
      fail("The request timed out. Please try again.");
    }, READ_TIMEOUT_MS);
    controller.signal.addEventListener("abort", () => window.clearTimeout(timeout), { once: true });

    try {
      const data = await withRequestSignal(controller.signal, read);
      if (requestRef.current !== controller || controller.signal.aborted) return;
      onSuccess?.(data);
      setState({ key, data, phase: "ready", error: null });
    } catch (error) {
      if (requestRef.current === controller && !controller.signal.aborted) {
        fail(error instanceof ApiError ? error.message : fallback);
      }
    } finally {
      window.clearTimeout(timeout);
      if (requestRef.current === controller) requestRef.current = null;
    }
  }, [fallback, key, onSuccess, read]);

  useEffect(() => {
    let active = true;
    // React StrictMode replays setup and cleanup before this microtask runs.
    void Promise.resolve().then(() => {
      if (active) void load();
    });
    return () => {
      active = false;
      requestRef.current?.abort();
      requestRef.current = null;
    };
  }, [load]);

  const current = state.key === key ? state : null;
  return {
    data: current?.data ?? null,
    error: current?.error ?? null,
    loading: !current || current.phase === "loading",
    refreshing: current?.phase === "refreshing",
    load,
  };
}
