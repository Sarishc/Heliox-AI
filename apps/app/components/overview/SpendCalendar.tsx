"use client";

/** The month as a calendar: the deeper the colour, the more that day cost. */

import { useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { dayLabel, type TimelineDay, unusualDays, usd, weeksOf } from "@/lib/overview";

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const SHADES = [12, 22, 34, 46, 100]; // percent of the full colour

function shadeOf(cost: number, highest: number) {
  const step = Math.min(Math.ceil((cost / highest) * SHADES.length), SHADES.length) - 1;
  return {
    background: `color-mix(in srgb, var(--brand-data) ${SHADES[step]}%, var(--muted))`,
    color: step > 3 ? "var(--on-data)" : "var(--foreground)",
  };
}

export function SpendCalendar({
  days,
  day,
  onDay,
}: {
  days: TimelineDay[];
  day: TimelineDay | null;
  onDay: (date: string) => void;
}) {
  const months = [...new Set(days.map((d) => d.date.slice(0, 7)))];
  const lastBilled = days.filter((d) => d.forecast === null).at(-1);
  const [chosen, setChosen] = useState<string | null>(null);
  const month = chosen && months.includes(chosen) ? chosen : (lastBilled ?? days[0]).date.slice(0, 7);
  const at = months.indexOf(month);
  const byDate = new Map(days.map((d) => [d.date, d]));
  const highest = Math.max(...days.map((d) => d.total)) || 1;
  const unusual = unusualDays(days);
  const name = new Date(`${month}-01T00:00:00Z`).toLocaleDateString("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
  const step = "rounded-full border border-border p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground disabled:opacity-30";

  return (
    <div>
      <div className="mb-4 flex items-center justify-between">
        <h3 aria-live="polite" className="text-base font-medium text-foreground">
          {name}
        </h3>
        <div className="flex gap-1.5">
          <button type="button" aria-label="Earlier month" disabled={at <= 0} onClick={() => setChosen(months[at - 1])} className={step}>
            <ChevronLeft aria-hidden="true" className="h-4 w-4" />
          </button>
          <button type="button" aria-label="Later month" disabled={at >= months.length - 1} onClick={() => setChosen(months[at + 1])} className={step}>
            <ChevronRight aria-hidden="true" className="h-4 w-4" />
          </button>
        </div>
      </div>

      <div className="grid grid-cols-7 gap-1.5 text-center text-[11px] text-muted-foreground" aria-hidden="true">
        {WEEKDAYS.map((weekday) => (
          <span key={weekday}>{weekday}</span>
        ))}
      </div>
      <div key={month} className="chart-enter mt-1.5 grid grid-cols-7 gap-1.5">
        {weeksOf(month)
          .flat()
          .map((date, i) => {
            if (!date) return <span key={i} />;
            const known = byDate.get(date);
            const number = Number(date.slice(8));
            if (!known)
              return (
                <span key={i} className="flex h-11 items-center justify-center rounded-xl text-xs text-muted-foreground opacity-50">
                  {number}
                </span>
              );
            const expected = known.forecast !== null;
            const selected = day?.date === date;
            return (
              <button
                key={i}
                type="button"
                aria-pressed={selected}
                aria-label={`${dayLabel(date, true)}, ${usd(known.forecast ?? known.total)}${expected ? " expected" : ""}${unusual.has(date) ? ", unusually high" : ""}`}
                onClick={() => onDay(date)}
                onMouseEnter={() => onDay(date)}
                className={`relative flex h-11 items-center justify-center !rounded-xl text-xs font-medium tabular-nums ${expected ? "border border-dashed border-border text-muted-foreground" : ""}`}
                style={{
                  ...(expected ? {} : known.total > 0 ? shadeOf(known.total, highest) : { background: "var(--muted)" }),
                  ...(selected ? { outline: "2px solid var(--foreground)", outlineOffset: 1 } : {}),
                }}
              >
                {number}
                {unusual.has(date) && <span aria-hidden="true" className="absolute bottom-1 h-1 w-1 rounded-full bg-current" />}
              </button>
            );
          })}
      </div>

      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 text-[11px] text-muted-foreground">
        <span className="flex items-center gap-1">
          Costs less
          {SHADES.map((shade) => (
            <span
              key={shade}
              aria-hidden="true"
              className="h-2.5 w-2.5 rounded-[4px]"
              style={{ background: `color-mix(in srgb, var(--brand-data) ${shade}%, var(--muted))` }}
            />
          ))}
          more
        </span>
        {unusual.size > 0 && (
          <span className="flex items-center gap-1.5">
            <span aria-hidden="true" className="h-1 w-1 rounded-full bg-current" />
            Unusually high
          </span>
        )}
      </div>

      {day && (
        <div className="mt-4 flex items-end justify-between gap-3 rounded-md border border-border px-4 py-3" style={{ background: "color-mix(in srgb, var(--brand-data) 9%, var(--card))" }}>
          <span className="text-[28px] leading-8 tracking-[-0.03em] tabular-nums text-foreground">{usd(day.forecast ?? day.total)}</span>
          <span className="pb-1 text-xs text-muted-foreground">
            {dayLabel(day.date, true)}
            {day.forecast !== null && ", expected"}
          </span>
        </div>
      )}
    </div>
  );
}
