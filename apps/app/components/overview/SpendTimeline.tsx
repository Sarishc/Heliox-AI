"use client";

/** Daily spend, in total or by GPU type, running on into the forecast. The page keeps the chosen day. */

import { useState } from "react";
import { Area, Bar, CartesianGrid, ComposedChart, Line, ReferenceDot, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { ChartTooltipProps } from "@/lib/chart";
import { dayLabel, type Series, type TimelineDay, usd, usdShort } from "@/lib/overview";

const VIEWS = { total: "Total", gpu: "By GPU", table: "Table" };

function DayTooltip({ active, payload, series }: ChartTooltipProps<TimelineDay> & { series: Series[] }) {
  const day = payload?.[0]?.payload;
  if (!active || !day) return null;
  return (
    <div className="min-w-[190px] rounded-md border border-border bg-card p-3 text-xs shadow-pop">
      <div className="flex justify-between gap-6 font-semibold text-foreground">
        <span>{dayLabel(day.date, true)}</span>
        <span className="tabular-nums">{usd(day.forecast ?? day.total)}</span>
      </div>
      {day.range ? (
        <p className="mt-1.5 text-muted-foreground">
          Forecast. Likely between {usd(day.range[0])} and {usd(day.range[1])}.
        </p>
      ) : (
        <ul className="mt-2 space-y-1">
          {series
            .filter((s) => day.costs[s.key])
            .map((s) => (
              <li key={s.key} className="flex items-center justify-between gap-6 text-muted-foreground">
                <span className="flex items-center gap-2">
                  <span className="h-2 w-2 rounded-full" style={{ background: s.color }} />
                  {s.label}
                </span>
                <span className="tabular-nums text-foreground">{usd(day.costs[s.key])}</span>
              </li>
            ))}
        </ul>
      )}
    </div>
  );
}

function DayTable({ days, series }: { days: TimelineDay[]; series: Series[] }) {
  return (
    <div className="max-h-[300px] overflow-auto" tabIndex={0} role="region" aria-label="Daily spend by GPU type">
      <table className="w-full">
        <thead className="sticky top-0 bg-card">
          <tr>
            <th className="py-2 pr-3 text-left">Day</th>
            {series.map((s) => (
              <th key={s.key} className="px-3 py-2 text-right">
                {s.label}
              </th>
            ))}
            <th className="py-2 pl-3 text-right">Total</th>
          </tr>
        </thead>
        <tbody>
          {[...days].reverse().map((day) => (
            <tr key={day.date} className="border-t border-border-muted">
              <td className="whitespace-nowrap py-1.5 pr-3">
                {dayLabel(day.date)}
                {day.forecast !== null && <span className="ml-2 text-muted-foreground">forecast</span>}
              </td>
              {series.map((s) => (
                <td key={s.key} className="px-3 py-1.5 text-right tabular-nums text-muted-foreground">
                  {day.costs[s.key] ? usd(day.costs[s.key]) : ""}
                </td>
              ))}
              <td className="py-1.5 pl-3 text-right font-medium tabular-nums">{usd(day.forecast ?? day.total)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function SpendTimeline({
  days,
  series,
  day,
  onDay,
}: {
  days: TimelineDay[];
  series: Series[];
  /** The day marked here and in the calendar. */
  day: TimelineDay | null;
  onDay: (date: string) => void;
}) {
  const [view, setView] = useState<keyof typeof VIEWS>("total");
  const [focused, setFocused] = useState<string | null>(null); // the GPU type pointed at in the legend
  const lastBilled = days.filter((d) => d.forecast === null).at(-1);
  const hasForecast = days.some((d) => d.forecast !== null);
  // The forecast line and band start from the last billed day, so there is no gap between known and expected
  const points = days.map((d) => ({
    ...d,
    billed: d.forecast === null ? d.total : null,
    ahead: d === lastBilled && hasForecast ? d.total : d.forecast,
    band: d === lastBilled && hasForecast ? [d.total, d.total] : d.range,
  }));

  return (
    <div>
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <ul className="flex flex-wrap gap-x-5 gap-y-1.5 text-xs text-muted-foreground">
          {view === "total" ? (
            <li className="flex items-center gap-2">
              <span className="h-0.5 w-4 rounded-full" style={{ background: "var(--brand-data)" }} />
              Spend
            </li>
          ) : (
            series.map((s) => (
              <li
                key={s.key}
                onMouseEnter={() => setFocused(s.key)}
                onMouseLeave={() => setFocused(null)}
                className="flex items-center gap-2"
              >
                <span className="h-2.5 w-2.5 rounded-full" style={{ background: s.color }} />
                {s.label}
                <span className="font-medium tabular-nums text-foreground">{usd(s.total)}</span>
              </li>
            ))
          )}
          {hasForecast && (
            <li className="flex items-center gap-2">
              <span className="w-4 border-t-2 border-dashed" style={{ borderColor: "var(--heliox-text-muted)" }} />
              Forecast{view === "total" && " and likely range"}
            </li>
          )}
        </ul>
        <div role="group" aria-label="Show daily spend as" className="segments">
          {(Object.keys(VIEWS) as (keyof typeof VIEWS)[]).map((option) => (
            <button key={option} type="button" aria-pressed={view === option} onClick={() => setView(option)}>
              {VIEWS[option]}
            </button>
          ))}
        </div>
      </div>
      {view === "table" ? (
        <DayTable days={days} series={series} />
      ) : (
        <div key={view} className="chart-enter">
          <ResponsiveContainer width="100%" height={300}>
            <ComposedChart
              data={points}
              barCategoryGap={days.length > 60 ? 1 : "22%"}
              margin={{ top: 10, right: 8, bottom: 0, left: 0 }}
              onMouseMove={(at) => at?.activeLabel && String(at.activeLabel) !== day?.date && onDay(String(at.activeLabel))}
            >
              <defs>
                <linearGradient id="spend-fill" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0" stopColor="var(--brand-data)" stopOpacity={0.32} />
                  <stop offset="1" stopColor="var(--brand-data)" stopOpacity={0} />
                </linearGradient>
              </defs>
              <CartesianGrid stroke="var(--chart-grid)" strokeDasharray="2 6" vertical={false} />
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
              <Tooltip
                content={<DayTooltip series={series} />}
                cursor={view === "total" ? false : { fill: "var(--heliox-text-muted)", fillOpacity: 0.1 }}
              />
              {view === "total" && (
                <Area dataKey="band" stroke="none" fill="var(--heliox-text-muted)" fillOpacity={0.14} activeDot={false} isAnimationActive={false} />
              )}
              {view === "total" && (
                <Area
                  dataKey="billed"
                  type="monotone"
                  className="glow"
                  stroke="var(--brand-data)"
                  strokeWidth={2.5}
                  fill="url(#spend-fill)"
                  activeDot={false}
                  isAnimationActive={false}
                />
              )}
              {view === "total" && (
                <Line
                  dataKey="ahead"
                  type="monotone"
                  stroke="var(--heliox-text-muted)"
                  strokeWidth={2}
                  strokeDasharray="4 5"
                  dot={false}
                  activeDot={false}
                  isAnimationActive={false}
                />
              )}
              {view === "total" && day && <ReferenceLine x={day.date} stroke="var(--heliox-text-muted)" strokeDasharray="4 4" />}
              {view === "total" && day && (
                <ReferenceDot
                  x={day.date}
                  y={day.forecast ?? day.total}
                  r={6}
                  className="glow"
                  fill="var(--foreground)"
                  stroke="var(--brand-data)"
                  strokeWidth={3}
                />
              )}
              {view === "gpu" &&
                series.map((s) => (
                  <Bar
                    key={s.key}
                    dataKey={(d: TimelineDay) => d.costs[s.key] ?? 0}
                    name={s.label}
                    stackId="spend"
                    fill={s.color}
                    fillOpacity={focused === null || focused === s.key ? 1 : 0.2}
                    className="transition-[fill-opacity] duration-150"
                    stroke="var(--card)"
                    strokeWidth={days.length > 60 ? 0 : 2}
                    radius={days.length > 60 ? 0 : 2}
                    maxBarSize={36}
                    isAnimationActive={false}
                  />
                ))}
              {view === "gpu" && (
                <Bar
                  dataKey="forecast"
                  name="Forecast"
                  stackId="spend"
                  fill="var(--muted)"
                  stroke="var(--heliox-text-muted)"
                  strokeDasharray="3 3"
                  radius={days.length > 60 ? 0 : 2}
                  maxBarSize={36}
                  isAnimationActive={false}
                />
              )}
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      )}
    </div>
  );
}
