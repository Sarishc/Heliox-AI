"use client";

import { useEffect, useState } from "react";
import { AlertTriangle } from "lucide-react";
import { LoadError } from "@/components/ui/LoadError";
import { fetchJson } from "@/lib/api";
import { isDemoMode } from "@/lib/demoData";
import { Skeleton } from "@/components/ui/Skeleton";

const DEMO_CAPACITY: ScheduleForecastResponse = {
  capacity_gpus: 359,
  projections: [{ date: "", required_gpus: 312 }],
};

interface ScheduleForecastResponse {
  error?: string;
  days_found?: number;
  days_needed?: number;
  /** The level that 95% of past days stayed below. */
  capacity_gpus?: number;
  projections: { date: string; required_gpus: number }[];
}

export default function CapacityRiskCard() {
  const [data, setData] = useState<ScheduleForecastResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      setError(null);
      if (isDemoMode()) {
        setData(DEMO_CAPACITY);
        setLoading(false);
        return;
      }
      try {
        const response = await fetchJson<ScheduleForecastResponse>(
          "/api/v1/schedule/forecast?allow_empty=true"
        );
        setData(response);
      } catch (err) {
        setError(err instanceof Error ? err.message : "Unable to load capacity risk.");
      } finally {
        setLoading(false);
      }
    };
    load();
  }, [attempt]);

  const peak = data?.projections?.reduce<{ required_gpus: number } | null>(
    (highest, day) => (highest === null || day.required_gpus > highest.required_gpus ? day : highest),
    null
  );
  const gpus = (count: number) => count.toLocaleString("en-US", { maximumFractionDigits: 1 });

  return (
    <div className="panel rounded-md border border-border bg-card p-4">
      <h2 className="text-[13px] font-semibold text-foreground">Capacity risk</h2>
      <p className="mt-0.5 text-xs text-muted-foreground">Expected demand against your busiest recent days</p>

      {loading ? (
        <div className="mt-6 space-y-3">
          <Skeleton className="h-3 w-24" />
          <Skeleton className="h-6 w-32" />
        </div>
      ) : error ? (
        <LoadError className="mt-6" what="Capacity risk" reason={error} onRetry={() => setAttempt((n) => n + 1)} />
      ) : data?.error ? (
        <p className="mt-6 text-sm text-slate-500">
          Capacity risk needs {data.days_needed ?? 7} days of GPU usage data; you have{" "}
          {data.days_found ?? 0}. Send usage with the GPU agent or the API to fill this in.
        </p>
      ) : peak && data?.capacity_gpus ? (
        <>
          <dl className="mt-4 space-y-3 text-[13px]">
            {[
              ["GPUs busy on the highest day ahead", gpus(peak.required_gpus)],
              ["Your usual busiest level", gpus(data.capacity_gpus)],
            ].map(([term, value]) => (
              <div key={term} className="flex items-baseline justify-between gap-3">
                <dt className="text-muted-foreground">{term}</dt>
                <dd className="font-semibold tabular-nums text-foreground">{value}</dd>
              </div>
            ))}
          </dl>
          <p className="mt-4 flex items-start gap-2 text-[13px] text-foreground">
            {peak.required_gpus > data.capacity_gpus ? (
              <>
                <AlertTriangle aria-hidden="true" className="mt-0.5 h-4 w-4 shrink-0" style={{ color: "var(--warning-text)" }} />
                Demand is heading above your usual busiest level. Jobs may have to wait unless you add GPUs.
              </>
            ) : (
              "Demand should stay within your usual level over the next 7 days."
            )}
          </p>
        </>
      ) : (
        <p className="mt-6 text-sm text-slate-500">
          No scheduling forecast available.
        </p>
      )}
    </div>
  );
}
