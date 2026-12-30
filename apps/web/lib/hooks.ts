"use client";

import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from "react";
import { get, isAbortError, toApiError, type ApiError, type ApiMeta } from "@/lib/api";

export type UseApiOptions = {
  enabled?: boolean;
  refreshKey?: string | number;
};

export type UseApiResult<T> = {
  data: T | null;
  meta: ApiMeta;
  loading: boolean;
  error: ApiError | null;
  refresh: () => void;
  setData: Dispatch<SetStateAction<T | null>>;
};

/**
 * Minimal data-fetching hook with explicit loading/error state.
 * When the request key changes, stale data is cleared immediately so a scope
 * switch can never leave the previous scope's cards on screen.
 */
export function useApi<T = unknown>(
  path: string | null | undefined,
  options: UseApiOptions = {},
): UseApiResult<T> {
  const enabled = options.enabled ?? true;
  const refreshKey = options.refreshKey ?? "";
  const [data, setData] = useState<T | null>(null);
  const [meta, setMeta] = useState<ApiMeta>({});
  const [loading, setLoading] = useState<boolean>(Boolean(path) && enabled);
  const [error, setError] = useState<ApiError | null>(null);
  const [tick, setTick] = useState(0);
  const lastKeyRef = useRef<string>("__initial__");

  useEffect(() => {
    const key = `${enabled ? path ?? "" : "__disabled__"}|${String(refreshKey)}`;
    const keyChanged = lastKeyRef.current !== key;
    lastKeyRef.current = key;

    if (!path || !enabled) {
      setData(null);
      setMeta({});
      setError(null);
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    let alive = true;
    if (keyChanged) {
      setData(null);
      setMeta({});
    }
    setLoading(true);
    setError(null);

    get<T>(path, { signal: controller.signal })
      .then((result) => {
        if (!alive) return;
        setData(result.data);
        setMeta(result.meta);
      })
      .catch((err: unknown) => {
        if (!alive || isAbortError(err)) return;
        setError(toApiError(err));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });

    return () => {
      alive = false;
      controller.abort();
    };
  }, [path, enabled, refreshKey, tick]);

  const refresh = useCallback(() => setTick((value) => value + 1), []);

  return { data, meta, loading, error, refresh, setData };
}

export function useDebouncedValue<T>(value: T, delay = 250): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

export function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState(false);
  useEffect(() => {
    const media = window.matchMedia(query);
    const update = () => setMatches(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, [query]);
  return matches;
}

export function useClientReady(): boolean {
  const [ready, setReady] = useState(false);
  useEffect(() => setReady(true), []);
  return ready;
}
