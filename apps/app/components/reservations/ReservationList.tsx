"use client";

import { useState } from "react";
import { Trash2 } from "lucide-react";
import { IDLE } from "@/components/overview/FigureVisuals";
import { Badge } from "@/components/ui/Badge";
import { ConfirmDialog } from "@/components/ui/Modal";
import { dayLabel, nameOf, usd } from "@/lib/overview";
import { advice, endsSoon, endText, type Reservation } from "@/lib/reservations";

const PARTS = [
  { key: "unused_usd", label: "Never used", background: "var(--idle)" },
  { key: "idle_usd", label: "On but idle", background: IDLE },
  { key: "working_usd", label: "Working", background: "var(--brand-data)" },
] as const;

/** One column per day: what was paid, split into what it was used for. */
function Days({ reservation }: { reservation: Reservation }) {
  const largest = Math.max(1, ...reservation.days.map((d) => d.paid_usd));
  return (
    <div aria-hidden="true" className="flex h-16 items-end gap-[3px]">
      {reservation.days.map((day) => (
        <div
          key={day.date}
          title={day.measured
            ? `${dayLabel(day.date)}: ${usd(day.paid_usd)} paid, ${usd(day.working_usd)} working, ${usd(day.idle_usd)} on but idle, ${usd(day.unused_usd)} never used`
            : `${dayLabel(day.date)}: ${usd(day.paid_usd)} paid, not measured`}
          className="flex min-w-0 max-w-4 flex-1 flex-col gap-px overflow-hidden rounded-[3px] transition-opacity hover:opacity-70"
          style={{ height: `${Math.max((day.paid_usd / largest) * 100, 4)}%` }}
        >
          {day.measured
            ? PARTS.map((part) => day[part.key] > 0 && <span key={part.key} style={{ flex: `${day[part.key]} 0 0`, background: part.background }} />)
            : <span className="flex-1" style={{ background: "var(--series-other)" }} />}
        </div>
      ))}
    </div>
  );
}

function Figure({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 text-sm font-medium tabular-nums text-foreground">{value}{note && <span className="font-normal text-muted-foreground"> {note}</span>}</dd>
    </div>
  );
}

export function ReservationList({ reservations, canManage, busy, onRemove }: {
  reservations: Reservation[];
  canManage: boolean;
  busy: boolean;
  onRemove: (reservation: Reservation) => Promise<void>;
}) {
  const [removing, setRemoving] = useState<Reservation | null>(null);
  return (
    <section aria-labelledby="reservations-title" className="panel overflow-hidden border border-border bg-card">
      <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
        <h2 id="reservations-title" className="text-base font-medium text-foreground">What each day&apos;s money was used for</h2>
        <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
          {[...PARTS].reverse().map((part) => (
            <span key={part.key} className="flex items-center gap-1.5">
              <span aria-hidden="true" className="h-2.5 w-2.5 rounded-[3px]" style={{ background: part.background }} />{part.label}
            </span>
          ))}
          {reservations.some((r) => r.not_measured_usd > 0) && (
            <span className="flex items-center gap-1.5"><span aria-hidden="true" className="h-2.5 w-2.5 rounded-[3px]" style={{ background: "var(--series-other)" }} />Not measured</span>
          )}
        </p>
      </div>
      <ul className="border-t border-border">
        {reservations.map((r) => (
          <li key={r.id} data-reservation={r.name} className="grid gap-x-8 gap-y-4 border-t border-border px-5 py-5 first:border-t-0 lg:grid-cols-[minmax(200px,1fr)_minmax(260px,1.6fr)_minmax(230px,1fr)]">
            <div className="min-w-0">
              <p className="truncate text-sm font-medium text-foreground" title={r.name}>{r.name}</p>
              <p className="text-xs text-muted-foreground">
                {r.gpu_count ? `${r.gpu_count} × ` : ""}{nameOf(r.gpu_type)} on {nameOf(r.provider)}
                {r.usd_per_gpu_hour !== null && `, ${usd(r.usd_per_gpu_hour, 2)} per GPU-hour`}
              </p>
              <div className="mt-2 flex flex-wrap items-center gap-2">
                {endText(r) && <Badge size="sm" variant={endsSoon(r) ? "warning" : "default"}>{endText(r)}</Badge>}
                {r.from_bill && <Badge size="sm">From your bill</Badge>}
                {canManage && !r.from_bill && (
                  <button type="button" aria-label={`Remove ${r.name}`} disabled={busy} onClick={() => setRemoving(r)} className="rounded-md p-1.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-2 focus-visible:outline-brand-500">
                    <Trash2 aria-hidden="true" className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
            </div>
            <Days reservation={r} />
            <div className="min-w-0">
              <dl className="grid grid-cols-3 gap-4">
                <Figure label="Paid" value={usd(r.paid_usd)} />
                <Figure label="On but idle" value={r.measured_by === "machines" ? usd(r.idle_usd) : "Unknown"} />
                <Figure label="Never used" value={r.measured_by ? usd(r.unused_usd) : "Unknown"} note={r.unused_pct !== null && r.unused_pct >= 1 ? `${Math.round(r.unused_pct)}%` : undefined} />
              </dl>
              <p className="mt-2.5 text-[13px] text-muted-foreground">{advice(r)}</p>
            </div>
          </li>
        ))}
      </ul>
      <ConfirmDialog
        isOpen={removing !== null}
        onClose={() => setRemoving(null)}
        onConfirm={() => { if (removing) void onRemove(removing).then(() => setRemoving(null)); }}
        title={`Remove ${removing?.name ?? ""}?`}
        message="Heliox stops tracking it. Your contract with the cloud doesn't change."
        confirmText="Remove"
        loading={busy}
      />
    </section>
  );
}
