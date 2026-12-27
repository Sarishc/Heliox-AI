"use client";

import { useEffect, useRef, useState } from "react";

/**
 * Loads something for a key. An answer belongs to the key it was asked for: when the key changes, the old
 * answer is no longer shown and a late one is dropped.
 */
export function useLoad<T>(key: string, load: () => Promise<T>) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ id: string; data: T | null; error: string | null } | null>(null);
  const id = `${key}|${attempt}`;
  const latest = useRef(load);
  useEffect(() => {
    latest.current = load;
  });
  useEffect(() => {
    let cancelled = false;
    latest
      .current()
      .then((data) => !cancelled && setResult({ id, data, error: null }))
      .catch((e) => {
        if (!cancelled) setResult({ id, data: null, error: e instanceof Error ? e.message : "Please try again." });
      });
    return () => {
      cancelled = true;
    };
  }, [id]);
  const current = result?.id === id ? result : null;
  return {
    loading: current === null,
    data: current?.data ?? null,
    error: current?.error ?? null,
    reload: () => setAttempt((n) => n + 1),
  };
}
