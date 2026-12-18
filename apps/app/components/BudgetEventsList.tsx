"use client";

import { useEffect, useState } from "react";
import { LoadError } from "@/components/ui/LoadError";
import { fetchJson } from "@/lib/api";
import { isDemoMode } from "@/lib/demoData";

const DEMO_EVENTS: BudgetEvent[] = [
  { id: "1", date: "2026-03-20", threshold: 0.7, spend_usd: 1_134_000, budget_usd: 1_620_000, predicted_breach_date: null, delivered_via: "slack, email" },
  { id: "2", date: "2026-03-18", threshold: 0.85, spend_usd: 1_377_000, budget_usd: 1_620_000, predicted_breach_date: "2026-03-28", delivered_via: "slack" },
  { id: "3", date: "2026-03-15", threshold: 0.7, spend_usd: 842_000, budget_usd: 1_200_000, predicted_breach_date: null, delivered_via: "email" },
];

interface BudgetEvent {
  id: string;
  date: string;
  threshold: number;
  spend_usd: number;
  budget_usd: number;
  predicted_breach_date?: string | null;
  delivered_via: string;
}

export default function BudgetEventsList() {
  const [events, setEvents] = useState<BudgetEvent[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const load = async () => {
      if (isDemoMode()) {
        setEvents(DEMO_EVENTS);
        return;
      }
      setError(null);
      try {
        const response = await fetchJson<BudgetEvent[]>("/api/v1/budgets/events?limit=20");
        setEvents(response);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Unable to load budget events.");
      }
    };
    load();
  }, [attempt]);

  return (
    <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
      <h3 className="text-lg font-semibold text-slate-900">Recent budget events</h3>
      <p className="text-sm text-slate-500 mt-1">
        Threshold crossings and delivery status for the current month.
      </p>

      {error ? (
        <LoadError className="mt-4" what="Budget events" reason={error} onRetry={() => setAttempt((n) => n + 1)} />
      ) : events.length === 0 ? (
        <p className="mt-4 text-sm text-slate-500">No budget events yet.</p>
      ) : (
        <div className="mt-4 space-y-3 text-sm text-slate-600">
          {events.map((event) => (
            <div
              key={event.id}
              className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-100 bg-slate-50 px-3 py-2"
            >
              <div>
                <span className="font-semibold text-slate-900">
                  {(event.threshold * 100).toFixed(0)}% threshold
                </span>
                <span className="ml-2 text-xs text-slate-500">{event.date}</span>
              </div>
              <div>
                ${event.spend_usd.toLocaleString()} / $
                {event.budget_usd.toLocaleString()}
              </div>
              <div className="text-xs text-slate-500">
                Slack: {event.delivered_via}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
