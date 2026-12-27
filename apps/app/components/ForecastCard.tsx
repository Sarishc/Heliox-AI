"use client";

import { LoadError } from "@/components/ui/LoadError";
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { ArrowRight, BarChart3, ChevronDown, ChevronUp, Loader2, Wallet } from "lucide-react";
import {
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  Area,
  ComposedChart,
} from "recharts";

export interface ForecastData {
  error?: string;
  days_found?: number;
  days_needed?: number;
  provider: string | null;
  gpu_type: string | null;
  horizon_days: number;
  forecast_method: string;
  historical: Array<{ date: string; value: number }>;
  forecast: Array<{
    date: string;
    value: number;
    lower_bound: number;
    upper_bound: number;
  }>;
  metadata: {
    historical_data_points: number;
    forecast_generated_at: string;
  };
}

interface RunwayBreakdownItem {
  job_type: string;
  model_name: string;
  environment: string;
  total_cost: number;
  share_of_total: number;
}

interface RunwayResponse {
  monthly_burn: number;
  runway_days: number | null;
  budget_risk_score: number;
  forecast_method: string;
  budget_usd_monthly: number;
  breakdown: RunwayBreakdownItem[];
}

import { fetchJson } from "@/lib/api";
import { isDemoMode, generateDemoForecastApiResponse } from "@/lib/demoData";
import type { ChartTooltipProps } from "@/lib/chart";
import { dayLabel, usd, usdShort } from "@/lib/overview";

const formatCurrency = (value: number) =>
  `$${value.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;

interface ForecastRow {
  date: string;
  historical: number | null;
  forecast: number | null;
  range: [number, number] | null;
}

const CustomForecastTooltip = ({ active, payload }: ChartTooltipProps<ForecastRow>) => {
  const row = payload?.[0]?.payload;
  if (!active || !row) return null;
  return (
    <div className="rounded-md border border-border bg-card p-3 text-xs shadow-pop">
      <p className="text-muted-foreground">{dayLabel(row.date, true)}</p>
      <p className="mt-1 text-sm font-semibold tabular-nums text-foreground">
        {formatCurrency(row.forecast ?? row.historical ?? 0)}
      </p>
      <p className="mt-0.5 text-muted-foreground">
        {row.range ? `Forecast, likely ${usd(row.range[0])} to ${usd(row.range[1])}` : "Billed"}
      </p>
    </div>
  );
};

const RUNWAY_EXPAND_FLAG = "heliox_runway_expand_after_budget";

export default function ForecastCard({ onData }: { onData?: (data: ForecastData | null) => void }) {
  const [forecastData, setForecastData] = useState<ForecastData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [horizonDays, setHorizonDays] = useState(7);
  const [runway, setRunway] = useState<RunwayResponse | null>(null);
  const [runwayError, setRunwayError] = useState<string | null>(null);
  const [topN, setTopN] = useState<number | "all">("all");
  // Opened after the budget form sends people back here (the flag is cleared below)
  const [runwayExpanded, setRunwayExpanded] = useState(
    () => typeof window !== "undefined" && localStorage.getItem(RUNWAY_EXPAND_FLAG) !== null
  );
  const [budgetMissing, setBudgetMissing] = useState(false);

  useEffect(() => {
    fetchForecast();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [horizonDays]);

  useEffect(() => {
    if (!runwayExpanded) return;
    fetchRunway();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [topN, runwayExpanded]);

  useEffect(() => {
    localStorage.removeItem(RUNWAY_EXPAND_FLAG);
  }, []);

  const usable = !loading && !error && forecastData ? forecastData : null;
  useEffect(() => {
    onData?.(usable);
  }, [usable, onData]);

  async function fetchForecast() {
    setLoading(true);
    setError(null);

    if (isDemoMode()) {
      await new Promise((r) => setTimeout(r, 400));
      setForecastData(generateDemoForecastApiResponse(horizonDays) as ForecastData);
      setLoading(false);
      return;
    }

    try {
      const data = await fetchJson<ForecastData>(
        `/api/v1/forecast/spend?horizon_days=${horizonDays}&allow_empty=true`
      );
      setForecastData(data);
      setError(data.error || null);
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Unable to load forecast."
      );
      setForecastData(null);
    } finally {
      setLoading(false);
    }
  }

  async function fetchRunway() {
    setRunwayError(null);
    try {
      const topParam = topN === "all" ? "" : `&top_n=${topN}`;
      const data = await fetchJson<RunwayResponse>(
        `/api/v1/finance/runway?method=ets${topParam}`
      );
      setRunway(data);
      setBudgetMissing(false);
    } catch (err) {
      const message =
        err instanceof Error ? err.message : "Unable to load runway forecast.";
      setRunway(null);
      setRunwayError(message);
      setBudgetMissing(message.toLowerCase().includes("budget"));
    }
  }

  const chartData = useMemo<ForecastRow[]>(() => {
    if (!forecastData) return [];
    const billed = forecastData.historical.slice(-28);
    return [
      // The last billed day also starts the dashed line, so the two join up
      ...billed.map((p, i) => ({
        date: p.date,
        historical: p.value,
        forecast: i === billed.length - 1 ? p.value : null,
        range: null,
      })),
      ...forecastData.forecast.map((p) => ({
        date: p.date,
        historical: null,
        forecast: p.value,
        range: [p.lower_bound, p.upper_bound] as [number, number],
      })),
    ];
  }, [forecastData]);

  const hasData =
    chartData.length > 0 &&
    (forecastData?.historical.length || 0) > 0 &&
    (forecastData?.forecast.length || 0) > 0;

  return (
    <div
      className="panel rounded-md border border-border bg-card p-4"
    >
      {/* ── Header ─────────────────────── */}
      <div className="mb-5 flex items-start justify-between gap-3">
        <div>
          <h2 className="text-[13px] font-semibold text-foreground">Daily spend, billed and forecast</h2>
          <p className="mt-0.5 text-xs text-muted-foreground">The shaded band is where most days should land</p>
        </div>

        {/* Horizon selector */}
        <div className="flex items-center gap-1">
          <div role="group" aria-label="Days to forecast" className="segments">
            {[7, 14, 30].map((days) => (
              <button key={days} type="button" aria-pressed={horizonDays === days} onClick={() => setHorizonDays(days)}>
                {days} days
              </button>
            ))}
          </div>
        </div>
      </div>

      {/* ── Loading ─────────────────────── */}
      {loading && (
        <div className="flex h-60 items-center justify-center">
          <div className="flex flex-col items-center gap-3">
            <Loader2
              className="h-6 w-6 animate-spin"
              style={{ color: "var(--brand-text)" }}
            />
            <p style={{ fontSize: "13px", color: "var(--heliox-text-muted)" }}>
              Working out the forecast…
            </p>
          </div>
        </div>
      )}

      {/* ── Error state ─────────────────── */}
      {!loading && error && !forecastData && (
        <LoadError what="The forecast" reason={error} onRetry={fetchForecast} />
      )}

      {/* ── Empty state ─────────────────── */}
      {!loading && (forecastData ? error || !hasData : !error) && (
        <div
          className="rounded-xl p-6 text-center"
          style={{
            background: "rgba(127, 84, 230,0.04)",
            border: "1px solid rgba(127, 84, 230,0.1)",
          }}
        >
          <div
            className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-xl"
            style={{ background: "rgba(127, 84, 230,0.1)" }}
          >
            <BarChart3 className="h-6 w-6" style={{ color: "var(--brand-text)" }} />
          </div>
          <h3
            style={{
              fontSize: "14px",
              fontWeight: 700,
              color: "var(--foreground)",
              marginBottom: "6px",
            }}
          >
            Not enough history yet
          </h3>
          <p
            style={{
              fontSize: "12px",
              color: "var(--heliox-text-muted)",
              maxWidth: "240px",
              margin: "0 auto 16px",
              lineHeight: 1.5,
            }}
          >
            {`A forecast needs ${forecastData?.days_needed ?? 7} days of spend data; you have ${forecastData?.days_found ?? 0}.`}
          </p>
          <div className="flex flex-col items-center gap-2">
            <Link
              href="/settings/integrations"
              className="inline-flex items-center gap-1.5 rounded-xl px-4 py-2 text-sm font-semibold text-white transition-opacity hover:opacity-90"
              style={{ background: "var(--brand-600)", fontSize: "13px" }}
            >
              Connect data source
              <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </div>
        </div>
      )}

      {/* ── Chart ──────────────────────── */}
      {!loading && !error && hasData && forecastData && (
        <>
          <ResponsiveContainer width="100%" height={260}>
            <ComposedChart data={chartData} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
              <CartesianGrid stroke="var(--chart-grid)" vertical={false} />
              <XAxis
                dataKey="date"
                tickFormatter={(date: string) => dayLabel(date)}
                tick={{ fontSize: 11, fill: "var(--heliox-text-muted)" }}
                axisLine={{ stroke: "var(--border)" }}
                tickLine={false}
                minTickGap={36}
              />
              <YAxis
                tick={{ fontSize: 11, fill: "var(--heliox-text-muted)" }}
                tickFormatter={usdShort}
                axisLine={false}
                tickLine={false}
                width={48}
              />
              <Tooltip content={<CustomForecastTooltip />} cursor={{ stroke: "var(--heliox-text-muted)", strokeWidth: 1 }} />
              <Area dataKey="range" stroke="none" fill="var(--brand-data)" fillOpacity={0.18} activeDot={false} isAnimationActive={false} />
              <Line dataKey="historical" stroke="var(--brand-data)" strokeWidth={2} dot={false} isAnimationActive={false} />
              <Line dataKey="forecast" stroke="var(--brand-data)" strokeWidth={2} strokeDasharray="5 4" dot={false} isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>

          <ul className="mb-5 mt-3 flex flex-wrap gap-x-5 gap-y-1 text-xs text-muted-foreground">
            <li className="flex items-center gap-2">
              <span className="w-5 border-t-2" style={{ borderColor: "var(--brand-data)" }} />
              Billed
            </li>
            <li className="flex items-center gap-2">
              <span className="w-5 border-t-2 border-dashed" style={{ borderColor: "var(--brand-data)" }} />
              Forecast
            </li>
            <li className="flex items-center gap-2">
              <span className="h-3 w-5 rounded-[2px]" style={{ background: "color-mix(in srgb, var(--brand-data) 18%, transparent)" }} />
              Likely range
            </li>
            <li className="ml-auto">From {forecastData.metadata.historical_data_points} days of spend</li>
          </ul>

          {/* ── Runway section ──────────── */}
          <div
            className="rounded-xl"
            style={{
              border: "1px solid var(--border)",
              overflow: "hidden",
            }}
          >
            {/* Runway header */}
            <button
              onClick={() => setRunwayExpanded((p) => !p)}
              className="flex w-full items-center justify-between p-4 transition-colors"
              style={{ background: "var(--muted)", cursor: "pointer", border: "none" }}
              onMouseEnter={(e) =>
                ((e.currentTarget as HTMLButtonElement).style.background = "var(--muted)")
              }
            >
              <div className="flex items-center gap-2.5">
                <Wallet className="h-4 w-4" style={{ color: "var(--success-text)" }} />
                <div className="text-left">
                  <p
                    style={{
                      fontSize: "13px",
                      fontWeight: 600,
                      color: "var(--foreground)",
                    }}
                  >
                    Budget runway
                  </p>
                  <p style={{ fontSize: "11px", color: "var(--heliox-text-muted)" }}>
                    How long the monthly budget lasts, and what uses it
                  </p>
                </div>
              </div>
              {runwayExpanded ? (
                <ChevronUp className="h-4 w-4" style={{ color: "var(--heliox-text-muted)" }} />
              ) : (
                <ChevronDown className="h-4 w-4" style={{ color: "var(--heliox-text-muted)" }} />
              )}
            </button>

            {/* Runway content */}
            {runwayExpanded && (
              <div className="p-4">
                {/* Budget missing */}
                {budgetMissing && (
                  <div
                    className="mb-4 flex items-center justify-between gap-3 rounded-xl p-3"
                    style={{
                      background: "rgba(245,158,11,0.06)",
                      border: "1px solid rgba(245,158,11,0.2)",
                    }}
                  >
                    <p style={{ fontSize: "13px", color: "var(--warning-text)" }}>
                      Set a monthly budget to enable runway forecasts.
                    </p>
                    <Link
                      href="/settings"
                      className="shrink-0 rounded-lg px-3 py-1.5 text-xs font-semibold"
                      style={{
                        background: "rgba(245,158,11,0.12)",
                        color: "var(--warning-text)",
                        fontSize: "12px",
                      }}
                    >
                      Set budget
                    </Link>
                  </div>
                )}

                {/* Runway error (not budget) */}
                {runwayError && !budgetMissing && (
                  <div
                    className="mb-4 rounded-xl p-3"
                    style={{
                      background: "rgba(239,68,68,0.06)",
                      border: "1px solid rgba(239,68,68,0.2)",
                    }}
                  >
                    <p style={{ fontSize: "13px", color: "var(--danger-text)" }}>{runwayError}</p>
                  </div>
                )}

                {/* Top N selector */}
                {!budgetMissing && (
                  <div className="mb-4 flex items-center justify-between">
                    <p style={{ fontSize: "12px", color: "var(--heliox-text-muted)" }}>
                      Top cost drivers
                    </p>
                    <select
                      aria-label="Number of cost drivers"
                      value={topN}
                      onChange={(e) =>
                        setTopN(e.target.value === "all" ? "all" : Number(e.target.value))
                      }
                      style={{
                        fontSize: "12px",
                        color: "var(--foreground)",
                        background: "var(--card)",
                        border: "1px solid var(--border)",
                        borderRadius: "8px",
                        padding: "4px 8px",
                        cursor: "pointer",
                      }}
                    >
                      <option value="all">All</option>
                      <option value="3">Top 3</option>
                      <option value="5">Top 5</option>
                      <option value="10">Top 10</option>
                    </select>
                  </div>
                )}

                {/* Runway stats */}
                {!runwayError && runway && (
                  <>
                    <div className="mb-4 grid grid-cols-3 gap-2">
                      {[
                        { label: "Monthly burn", value: formatCurrency(runway.monthly_burn) },
                        {
                          label: "Runway",
                          value:
                            runway.runway_days !== null
                              ? `${runway.runway_days}d`
                              : "—",
                        },
                        {
                          label: "Budget risk",
                          value: `${(runway.budget_risk_score * 100).toFixed(0)}%`,
                          accent:
                            runway.budget_risk_score > 0.7
                              ? { color: "var(--danger-text)" }
                              : runway.budget_risk_score > 0.4
                              ? { color: "var(--warning-text)" }
                              : { color: "var(--success-text)" },
                        },
                      ].map(({ label, value, accent }) => (
                        <div
                          key={label}
                          className="rounded-xl p-3 text-center"
                          style={{
                            background: "var(--muted)",
                            border: "1px solid var(--border)",
                          }}
                        >
                          <p
                            style={{
                              fontSize: "10px",
                              color: "var(--heliox-text-muted)",
                              marginBottom: "4px",
                            }}
                          >
                            {label}
                          </p>
                          <p
                            style={{
                              fontSize: "15px",
                              fontWeight: 700,
                              color: accent?.color ?? "var(--foreground)",
                              fontVariantNumeric: "tabular-nums",
                            }}
                          >
                            {value}
                          </p>
                        </div>
                      ))}
                    </div>

                    {/* Breakdown */}
                    {runway.breakdown.length > 0 && (
                      <div className="space-y-2">
                        {runway.breakdown.map((item) => (
                          <div
                            key={`${item.job_type}-${item.model_name}`}
                            className="flex items-center justify-between rounded-xl px-3 py-2.5"
                            style={{
                              border: "1px solid var(--border)",
                              background: "var(--card)",
                            }}
                          >
                            <div>
                              <p
                                style={{
                                  fontSize: "13px",
                                  fontWeight: 600,
                                  color: "var(--foreground)",
                                }}
                              >
                                {item.job_type} · {item.model_name}
                              </p>
                              <p
                                style={{
                                  fontSize: "11px",
                                  color: "var(--heliox-text-muted)",
                                }}
                              >
                                {item.environment}
                              </p>
                            </div>
                            <div className="text-right">
                              <p
                                style={{
                                  fontSize: "13px",
                                  fontWeight: 700,
                                  color: "var(--foreground)",
                                  fontVariantNumeric: "tabular-nums",
                                }}
                              >
                                {formatCurrency(item.total_cost)}
                              </p>
                              <p
                                style={{
                                  fontSize: "11px",
                                  color: "var(--heliox-text-muted)",
                                }}
                              >
                                {(item.share_of_total * 100).toFixed(1)}%
                              </p>
                            </div>
                          </div>
                        ))}
                      </div>
                    )}
                  </>
                )}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
