"use client";

import { useEffect, useState } from "react";
import { AlertCircle, Loader2, ShieldAlert, Info } from "lucide-react";
import { LoadError } from "@/components/ui/LoadError";
import { fetchJson } from "@/lib/api";
import { isDemoMode } from "@/lib/demoData";
import MetricExplainDrawer from "@/components/ui/MetricExplainDrawer";

interface AnomalyItem {
  type: string;
  message: string;
  severity: string;
  probability?: number;
  value?: number;
  baseline_mean?: number;
  baseline_std?: number;
  baseline_window_days?: number;
  spike_std_multiplier?: number;
  explain?: MetricExplain;
}

interface AnomalyResponse {
  anomalies: AnomalyItem[];
  breach_probability: number;
  projected_monthly_spend: number;
  budget_usd_monthly?: number | null;
  breach_probability_explain?: MetricExplain;
  point_explain?: Record<string, MetricExplain>;
}

interface MetricExplain {
  value: number | string;
  unit: string;
  window: string;
  confidence: number;
  confidence_reasons: string[];
  explanation: {
    formula: string;
    components: Array<{
      name: string;
      value: number | string;
      unit?: string | null;
      source?: string | null;
    }>;
    assumptions: string[];
  };
}

const DEMO_ANOMALIES: AnomalyResponse = {
  anomalies: [
    {
      type: "spend_spike",
      message: "GPU compute spend jumped 340% vs 7-day baseline — training-resnet-v2 consumed 847 GPU-hours in 6h window.",
      severity: "critical",
      probability: 0.94,
      value: 18420,
      baseline_mean: 4200,
      baseline_std: 620,
      baseline_window_days: 7,
      spike_std_multiplier: 4.1,
    },
    {
      type: "idle_gpu_detected",
      message: "inference-cluster-prod has maintained <5% GPU utilization for 142 minutes. Idle A100 costs accumulating.",
      severity: "high",
      probability: 0.87,
      value: 0.04,
      baseline_mean: 0.72,
      baseline_std: 0.08,
      baseline_window_days: 14,
    },
    {
      type: "cost_forecast_breach",
      message: "At current burn rate, monthly spend will reach $1.84M — 13.6% over the $1.62M budget.",
      severity: "medium",
      probability: 0.71,
    },
  ],
  breach_probability: 0.71,
  projected_monthly_spend: 1_840_000,
  budget_usd_monthly: 1_620_000,
};

const TYPE_NAMES: Record<string, string> = {
  spend_spike: "Spend jumped",
  utilization_spike: "GPU use jumped",
  idle_gpu_detected: "Idle GPUs",
  cost_forecast_breach: "Budget at risk",
};

const typeName = (type: string) =>
  TYPE_NAMES[type] ?? (type.charAt(0).toUpperCase() + type.slice(1)).replace(/_/g, " ");

const confidenceBadge = (score: number) => {
  if (score >= 0.8) return { label: "High", classes: "bg-emerald-100 text-emerald-700" };
  if (score >= 0.6) return { label: "Medium", classes: "bg-amber-100 text-amber-700" };
  return { label: "Low", classes: "bg-rose-100 text-rose-700" };
};

const formatCurrency = (value: number) =>
  `$${value.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;

// Each anomaly carries its own explanation; older API responses only had one per type.
function explainOf(item: AnomalyItem, data: AnomalyResponse): MetricExplain | undefined {
  return item.explain ?? data.point_explain?.[item.type];
}

export default function AnomalyCard() {
  const [data, setData] = useState<AnomalyResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      setError(null);
      if (isDemoMode()) {
        setData(DEMO_ANOMALIES);
        setLoading(false);
        return;
      }
      try {
        const response = await fetchJson<AnomalyResponse>("/api/v1/anomalies?include_explain=true");
        setData(response);
      } catch (err) {
        setError(
          err instanceof Error
            ? err.message
            : "Unable to load anomalies. Please try again."
        );
      } finally {
        setLoading(false);
      }
    };
    load();
  }, [attempt]);

  return (
    <div className="bg-white rounded-2xl shadow-sm border border-slate-200 p-6">
      <div className="flex items-center gap-3 mb-4">
        <div className="p-2 bg-rose-100 rounded-lg">
          <ShieldAlert className="w-5 h-5 text-rose-600" />
        </div>
        <div>
          <div className="flex items-center gap-2">
            <h2 className="text-lg font-semibold text-slate-900">Unusual activity</h2>
            {data?.breach_probability_explain && (
              <MetricExplainDrawer
                title="Budget breach risk"
                metric={data.breach_probability_explain}
              />
            )}
          </div>
          <p className="text-sm text-slate-500">
            Days that stand out from the two weeks before them
          </p>
        </div>
      </div>

      {loading && (
        <div className="flex items-center gap-2 text-rose-700">
          <Loader2 className="w-4 h-4 animate-spin" />
          <span>Loading anomalies...</span>
        </div>
      )}

      {error && (
        <LoadError className="" what="Anomalies" reason={error} onRetry={() => setAttempt((n) => n + 1)} />
      )}

      {!loading && !error && data && (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 mb-4">
            <div className="border border-slate-200 rounded-lg p-3">
              <p className="text-xs text-slate-500">Projected monthly spend</p>
              <p className="text-lg font-semibold text-slate-900">
                {formatCurrency(data.projected_monthly_spend)}
              </p>
            </div>
            <div className="border border-slate-200 rounded-lg p-3">
              <p className="text-xs text-slate-500">Budget breach risk</p>
              <p className="text-lg font-semibold text-slate-900">
                {(data.breach_probability * 100).toFixed(0)}%
              </p>
            </div>
            <div className="border border-slate-200 rounded-lg p-3">
              <p className="text-xs text-slate-500">Budget</p>
              <p className="text-lg font-semibold text-slate-900">
                {data.budget_usd_monthly
                  ? `${formatCurrency(data.budget_usd_monthly)}/mo`
                  : "Not set"}
              </p>
            </div>
          </div>

          {data.anomalies.length === 0 ? (
            <p className="text-sm text-slate-500">
              No anomalies detected in the current window.
            </p>
          ) : (
            <div className="space-y-2 text-sm">
              {data.anomalies.map((item, idx) => (
                <div
                  key={`${item.type}-${idx}`}
                  className="border border-slate-200 rounded-lg p-3"
                >
                  <div className="flex items-center justify-between">
                    <p className="font-medium text-slate-900">{typeName(item.type)}</p>
                    <div className="flex items-center gap-2 text-xs text-slate-500">
                      {explainOf(item, data) && (
                        <span
                          className={`rounded-full px-2 py-0.5 font-semibold ${
                            confidenceBadge(explainOf(item, data)!.confidence).classes
                          }`}
                        >
                          {confidenceBadge(explainOf(item, data)!.confidence).label} confidence
                        </span>
                      )}
                      <span>{item.severity} severity</span>
                    </div>
                  </div>
                  <p className="text-slate-600 mt-1">{item.message}</p>
                  {explainOf(item, data) && (
                    <div className="mt-2 flex items-center gap-2 text-xs text-slate-500">
                      <span className="relative group inline-flex items-center gap-1 cursor-default">
                        <Info className="h-3.5 w-3.5 text-slate-400" />
                        <span>Explain</span>
                        <span className="absolute left-0 top-6 z-10 hidden w-64 rounded-lg border border-slate-200 bg-white p-3 text-xs text-slate-600 shadow-lg group-hover:block">
                          <span className="font-semibold text-slate-700">Formula:</span>{" "}
                          {explainOf(item, data)!.explanation.formula}
                          <div className="mt-2">
                            <span className="font-semibold text-slate-700">Inputs:</span>
                            <div className="mt-1 border border-slate-200 rounded-md overflow-hidden">
                              {explainOf(item, data)!.explanation.components.map((component, index) => (
                                <div
                                  key={component.name}
                                  className={`flex items-center justify-between px-2 py-1 ${
                                    index % 2 === 0 ? "bg-slate-50" : "bg-white"
                                  }`}
                                >
                                  <span className="truncate">{component.name}</span>
                                  <span className="ml-2 text-slate-700">
                                    {component.value}
                                    {component.unit ? ` ${component.unit}` : ""}
                                  </span>
                                </div>
                              ))}
                            </div>
                          </div>
                          <div className="mt-2">
                            <span className="font-semibold text-slate-700">Assumptions:</span>
                            <div className="mt-1 border border-slate-200 rounded-md overflow-hidden">
                              {explainOf(item, data)!.explanation.assumptions.map((assumption, index) => (
                                <div
                                  key={assumption}
                                  className={`px-2 py-1 ${
                                    index % 2 === 0 ? "bg-slate-50" : "bg-white"
                                  }`}
                                >
                                  {assumption}
                                </div>
                              ))}
                            </div>
                          </div>
                        </span>
                      </span>
                    </div>
                  )}
                  {(item.baseline_mean !== undefined || item.baseline_std !== undefined) && (
                    <p className="text-xs text-slate-500 mt-2">
                      Usual level {item.baseline_mean?.toLocaleString("en-US", { maximumFractionDigits: 0 }) ?? "unknown"}
                      {item.baseline_std !== undefined &&
                        `, give or take ${item.baseline_std.toLocaleString("en-US", { maximumFractionDigits: 0 })}`}
                      {item.baseline_window_days ? `, over ${item.baseline_window_days} days` : ""}
                    </p>
                  )}
                </div>
              ))}
            </div>
          )}
        </>
      )}
    </div>
  );
}
