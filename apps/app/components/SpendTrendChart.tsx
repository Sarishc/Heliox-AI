"use client";

import { LoadError } from "@/components/ui/LoadError";
import { useEffect, useState } from "react";
import { useReducedMotion } from "framer-motion";
import Link from "next/link";
import {
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  ReferenceLine,
} from "recharts";
import { format, eachDayOfInterval, parseISO } from "date-fns";
import { isDemoMode, generateDemoDailySpendBetween } from "@/lib/demoData";
import type { ChartTooltipProps } from "@/lib/chart";

interface SpendTrendChartProps {
  startDate: string;
  endDate: string;
}
interface DailySpend {
  date: string;
  cost: number;
}

const CustomTooltip = ({ active, payload, label }: ChartTooltipProps) => {
  if (!active || !payload?.length) return null;
  const value = payload[0]?.value ?? 0;
  return (
    <div
      style={{
        background: "var(--card)",
        border: "1px solid var(--border)",
        borderRadius: "12px",
        boxShadow: "var(--shadow-lg)",
        padding: "10px 14px",
        minWidth: "130px",
      }}
    >
      <p style={{ fontSize: "11px", color: "var(--heliox-text-muted)", marginBottom: "4px" }}>
        {label}
      </p>
      <p
        style={{
          fontSize: "16px",
          fontWeight: 700,
          color: "var(--foreground)",
          fontVariantNumeric: "tabular-nums",
          letterSpacing: "-0.02em",
        }}
      >
        ${value.toLocaleString(undefined, { maximumFractionDigits: 0 })}
      </p>
      <p style={{ fontSize: "11px", color: "var(--heliox-text-muted)", marginTop: "2px" }}>
        GPU spend
      </p>
    </div>
  );
};

function ChartSkeleton() {
  const bars = [45, 62, 38, 78, 55, 88, 67, 52, 71, 84, 60, 45, 73, 90, 58, 77, 42, 66, 80, 53];
  return (
    <div className="h-80 flex flex-col justify-end px-2 pt-8 pb-6 gap-3">
      <div className="flex items-end gap-1 flex-1">
        {bars.map((h, i) => (
          <div
            key={i}
            className="flex-1 rounded-t-sm animate-pulse"
            style={{ height: `${h}%`, background: "var(--muted)" }}
          />
        ))}
      </div>
      <div className="flex justify-between">
        {[0, 1, 2, 3].map((i) => (
          <div
            key={i}
            className="h-2.5 w-10 rounded animate-pulse"
            style={{ background: "var(--muted)" }}
          />
        ))}
      </div>
    </div>
  );
}

export default function SpendTrendChart({ startDate, endDate }: SpendTrendChartProps) {
  const reduceMotion = useReducedMotion();
  const [attempt, setAttempt] = useState(0);
  // What the last finished load showed, and for which range and attempt
  const [result, setResult] = useState<{ key: string; data: DailySpend[]; error: string | null } | null>(null);
  const key = `${startDate}|${endDate}|${attempt}`;
  const loading = result?.key !== key;
  const data = result?.data ?? [];
  const error = loading ? null : result.error;

  useEffect(() => {
    let cancelled = false;
    const show = (shown: DailySpend[], failure: string | null = null) => {
      if (!cancelled) setResult({ key, data: shown, error: failure });
    };

    const loadData = async () => {
      if (isDemoMode()) {
        await new Promise((r) => setTimeout(r, 400));
        show(generateDemoDailySpendBetween(startDate, endDate));
        return;
      }

      try {
        const { fetchJson } = await import("@/lib/api");
        const spend = await fetchJson<
          Array<{ date: string; cost_usd: number }>
        >(`/api/v1/costs/daily?start_date=${startDate}&end_date=${endDate}`);
        if (cancelled) return;

        const byDate = Object.fromEntries(spend.map((s) => [s.date, s.cost_usd]));
        const days = eachDayOfInterval({
          start: parseISO(startDate),
          end: parseISO(endDate),
        });
        const chartData = days.map((day) => {
          const d = format(day, "yyyy-MM-dd");
          return { date: format(day, "MMM d"), cost: byDate[d] ?? 0 };
        });

        show(chartData.some((d) => d.cost !== 0) ? chartData : []);
      } catch (err) {
        show([], err instanceof Error ? err.message : "Unable to load costs.");
      }
    };

    void loadData();
    return () => {
      cancelled = true;
    };
  }, [key, startDate, endDate]);

  if (loading) return <ChartSkeleton />;
  if (error) {
    return (
      <LoadError what="Daily spend" reason={error} onRetry={() => setAttempt((n) => n + 1)} />
    );
  }
  if (data.length === 0) {
    return (
      <div className="py-12 text-center text-sm" style={{ color: "var(--heliox-text-muted)" }}>
        <p>No spend recorded in this period.</p>
        <Link href="/settings/integrations" className="font-semibold hover:underline" style={{ color: "var(--brand-text)" }}>
          Connect data →
        </Link>
      </div>
    );
  }

  const costs = data.map((d) => d.cost);
  const avg = costs.reduce((a, b) => a + b, 0) / (costs.length || 1);

  return (
    <div className="relative">
      <div>
        <ResponsiveContainer width="100%" height={320}>
          <AreaChart data={data} margin={{ top: 8, right: 4, bottom: 0, left: 0 }}>
            <CartesianGrid
              strokeDasharray="3 4"
              stroke="var(--chart-grid)"
              vertical={false}
              strokeOpacity={1}
            />

            <XAxis
              dataKey="date"
              tick={{ fontSize: 11, fill: "var(--heliox-text-muted)" }}
              axisLine={false}
              tickLine={false}
              interval="preserveStartEnd"
            />

            <YAxis
              tick={{ fontSize: 11, fill: "var(--heliox-text-muted)" }}
              axisLine={false}
              tickLine={false}
              tickFormatter={(v) =>
                v >= 1_000_000
                  ? `$${(v / 1_000_000).toFixed(1)}M`
                  : v >= 1_000
                  ? `$${(v / 1_000).toFixed(0)}k`
                  : `$${v}`
              }
              width={52}
            />

            <Tooltip
              content={<CustomTooltip />}
              cursor={{
                stroke: "rgba(63,185,80,0.35)",
                strokeWidth: 1,
                strokeDasharray: "4 4",
              }}
            />

            <ReferenceLine
              y={avg}
              stroke="#d29922"
              strokeDasharray="5 5"
              strokeOpacity={0.2}
              strokeWidth={1}
            />

            <Area
              type="linear"
              dataKey="cost"
              stroke="#3fb950"
              strokeWidth={1.5}
              fill="transparent"
              dot={false}
              activeDot={{
                r: 5,
                fill: "#3fb950",
                stroke: "#171d26",
                strokeWidth: 1,
              }}
              name="Daily Cost"
              isAnimationActive={!reduceMotion}
              animationDuration={360}
              animationEasing="ease-out"
            />
          </AreaChart>
        </ResponsiveContainer>
      </div>

      <div className="mt-3 flex items-center justify-between">
        <p style={{ fontSize: "12px", color: "var(--heliox-text-muted)" }}>
          Avg daily spend:{" "}
          <span
            style={{
              fontWeight: 600,
              color: "var(--heliox-text-secondary)",
              fontVariantNumeric: "tabular-nums",
            }}
          >
            ${avg.toLocaleString(undefined, { maximumFractionDigits: 0 })}
          </span>
        </p>
      </div>
    </div>
  );
}
