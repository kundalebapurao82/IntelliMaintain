import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";

/** Fetch JSON with loading/error state. Re-fetches when `deps` change or `reload()` is called. */
export function useFetch<T>(path: string | null, deps: unknown[] = [], intervalMs?: number) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(!!path);
  const seq = useRef(0);

  const load = useCallback(async () => {
    if (!path) return;
    const id = ++seq.current;
    try {
      const res = await api<T>(path);
      if (id === seq.current) {
        setData(res);
        setError(null);
      }
    } catch (e: any) {
      if (id === seq.current) setError(e.message || String(e));
    } finally {
      if (id === seq.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, ...deps]);

  useEffect(() => {
    load();
    if (!intervalMs) return;
    const t = window.setInterval(load, intervalMs);
    return () => window.clearInterval(t);
  }, [load, intervalMs]);

  return { data, error, loading, reload: load, setData };
}

/** Re-render periodically so relative times ("12s ago") stay fresh. */
export function useTick(ms = 5000) {
  const [, set] = useState(0);
  useEffect(() => {
    const t = window.setInterval(() => set((x) => x + 1), ms);
    return () => window.clearInterval(t);
  }, [ms]);
}
