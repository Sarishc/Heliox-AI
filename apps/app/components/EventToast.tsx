"use client";

import { useEffect, useRef, useState } from "react";
import { Info, OctagonAlert, TriangleAlert } from "lucide-react";
import { useRouter } from "next/navigation";
import {
  eventLabel,
  eventPath,
  eventSeverity,
  type HelioxEvent,
} from "@/hooks/useEventStream";

interface ToastItem {
  event: HelioxEvent;
  id: string;
}

interface EventToastProps {
  event: HelioxEvent | null;
}

const SEVERITY_COLOR: Record<string, string> = {
  high: "var(--ops-critical)",
  medium: "var(--ops-warning)",
};

function getToastMessage(event: HelioxEvent): string {
  const p = event.payload;
  switch (event.event_type) {
    case "anomaly.detected":
      return (p.message as string) || "Cost anomaly detected.";
    case "budget.warning":
      return `Budget at ${p.percent_used ?? ""}%: $${p.mtd_spend_usd ?? ""} of $${p.budget_usd ?? ""}`;
    case "budget.breach":
      return `Budget passed: ${p.percent_used ?? ""}% used`;
    case "sync.completed":
      return `${p.provider ?? "Integration"} sync completed (${p.records_saved ?? 0} records)`;
    case "sync.failed":
      return `${p.provider ?? "Integration"} sync failed`;
    case "inference.alert":
      return `${p.model_name ?? "Model"} cost spike: ${p.multiple ?? ""}x baseline`;
    default:
      return eventLabel(event);
  }
}

/** Single toast item — auto-dismisses after 5 s. */
function Toast({
  item,
  onDismiss,
}: {
  item: ToastItem;
  onDismiss: (id: string) => void;
}) {
  const router = useRouter();
  const severity = eventSeverity(item.event);
  const Icon = severity === "high" ? OctagonAlert : severity === "medium" ? TriangleAlert : Info;
  const path = eventPath(item.event);

  useEffect(() => {
    const t = setTimeout(() => onDismiss(item.id), 5000);
    return () => clearTimeout(t);
  }, [item.id, onDismiss]);

  return (
    <div
      className="relative flex cursor-pointer items-start gap-3 rounded-md border border-border bg-card px-4 py-3 shadow-pop animate-slide-in hover:bg-muted"
      onClick={() => {
        onDismiss(item.id);
        router.push(path);
      }}
      role="alert"
    >
      <Icon aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" style={{ color: SEVERITY_COLOR[severity] ?? "var(--brand-text)" }} />
      <div className="flex-1 min-w-0">
        <p className="text-sm font-semibold leading-5 text-foreground">
          {eventLabel(item.event)}
        </p>
        <p className="mt-0.5 truncate text-xs text-muted-foreground">
          {getToastMessage(item.event)}
        </p>
      </div>
      <button
        onClick={(e) => {
          e.stopPropagation();
          onDismiss(item.id);
        }}
        className="ml-1 text-muted-foreground hover:text-foreground transition-colors text-lg leading-none"
        aria-label="Dismiss"
      >
        ×
      </button>
    </div>
  );
}

/**
 * EventToastProvider — renders a toast stack in the top-right corner.
 *
 * Usage: render once near the top of the layout, then call the exported
 * `showEventToast(event)` singleton from anywhere.
 */
let _showToast: ((event: HelioxEvent) => void) | null = null;

export function showEventToast(event: HelioxEvent): void {
  _showToast?.(event);
}

export function EventToastProvider() {
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  useEffect(() => {
    _showToast = (event: HelioxEvent) => {
      const id = `toast-${Date.now()}-${Math.random()}`;
      setToasts((prev) => [...prev.slice(-4), { event, id }]);
    };
    return () => {
      _showToast = null;
    };
  }, []);

  const dismiss = (id: string) =>
    setToasts((prev) => prev.filter((t) => t.id !== id));

  if (toasts.length === 0) return null;

  return (
    <div
      className="fixed top-4 right-4 z-50 flex flex-col gap-2 w-80 max-w-[calc(100vw-2rem)]"
      aria-live="polite"
    >
      {toasts.map((item) => (
        <Toast key={item.id} item={item} onDismiss={dismiss} />
      ))}
    </div>
  );
}
