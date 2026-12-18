"use client";

import { useEffect, useState } from "react";
import { getApiUrl } from "@/lib/api";

type Status = "checking" | "ok" | "down";

const CHECK_EVERY_MS = 60_000;

const VIEW: Record<Status, { label: string; dot: string; background: string; border: string }> = {
  checking: {
    label: "Checking status…",
    dot: "var(--heliox-text-muted)",
    background: "transparent",
    border: "var(--border)",
  },
  ok: {
    label: "API and database are up",
    dot: "var(--ops-healthy)",
    background: "rgba(16,185,129,0.06)",
    border: "rgba(16,185,129,0.15)",
  },
  down: {
    label: "Heliox is having problems",
    dot: "#ef4444",
    background: "rgba(239,68,68,0.08)",
    border: "rgba(239,68,68,0.25)",
  },
};

/** Sidebar footer: the result of a real check of the API and its database, and when it was made. */
export function SystemStatus() {
  const [status, setStatus] = useState<Status>("checking");
  const [checkedAt, setCheckedAt] = useState<Date | null>(null);

  useEffect(() => {
    let active = true;
    const check = async () => {
      let ok = false;
      try {
        const response = await fetch(getApiUrl("/health/db"), {
          cache: "no-store",
          signal: AbortSignal.timeout(10_000),
        });
        ok = response.ok;
      } catch {
        // Unreachable or too slow: reported as down
      }
      if (!active) return;
      setStatus(ok ? "ok" : "down");
      setCheckedAt(new Date());
    };
    void check();
    const timer = setInterval(check, CHECK_EVERY_MS);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);

  const view = VIEW[status];
  return (
    <div
      className="rounded-sm px-2.5 py-2"
      style={{ background: view.background, border: `1px solid ${view.border}` }}
    >
      <div className="mb-0.5 flex items-center gap-2">
        <span className="inline-block h-1.5 w-1.5 rounded-full" style={{ background: view.dot }} />
        {/* Only the result is announced: the time below changes every minute */}
        <p role="status" className="text-[11px] font-semibold text-foreground">
          {view.label}
        </p>
      </div>
      {checkedAt && (
        <p className="pl-[14px] text-[10px]" style={{ color: "var(--heliox-text-muted)" }}>
          Checked at {checkedAt.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}
        </p>
      )}
    </div>
  );
}
