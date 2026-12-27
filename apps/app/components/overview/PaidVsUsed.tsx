/** One column per GPU pool: its height is what was paid, and the striped top is the part that sat idle. */

import { nameOf, usd, usdShort } from "@/lib/overview";
import { IDLE } from "./FigureVisuals";

export interface Pool {
  id: string;
  provider: string;
  gpu_type: string;
  cost_usd: number;
  utilization_percent: number | null;
  idle_waste_usd: number;
}

const HEIGHT = 190; // px of the most expensive pool

export function PaidVsUsed({ pools }: { pools: Pool[] }) {
  if (pools.length === 0)
    return <p className="py-16 text-center text-sm text-muted-foreground">No GPUs with spend in this period.</p>;
  const largest = Math.max(...pools.map((pool) => pool.cost_usd)) || 1;
  const unmeasured = pools.some((pool) => pool.utilization_percent === null);
  return (
    <div>
      <p className="mb-4 flex flex-wrap gap-x-5 gap-y-1 text-xs text-muted-foreground">
        <span className="flex items-center gap-2">
          <span className="h-2.5 w-2.5 rounded-full" style={{ background: "var(--brand-data)" }} />
          Busy
        </span>
        <span className="flex items-center gap-2">
          <span className="h-2.5 w-2.5 rounded-full border" style={{ background: IDLE, borderColor: "var(--idle)" }} />
          Idle
        </span>
        {unmeasured && (
          <span className="flex items-center gap-2">
            <span className="h-2.5 w-2.5 rounded-full" style={{ background: "var(--series-other)" }} />
            Not measured
          </span>
        )}
      </p>
      <ul className="columns-chart grid gap-2" style={{ gridTemplateColumns: `repeat(${pools.length}, minmax(0, 1fr))` }}>
        {pools.map((pool) => {
          const busy = pool.utilization_percent;
          return (
            <li key={pool.id} data-pool={pool.id} className="flex min-w-0 flex-col justify-end text-center">
              <span className="mb-2 text-[13px] font-medium tabular-nums text-foreground">
                <span className="sr-only">{usd(pool.cost_usd)} paid</span>
                <span aria-hidden="true">{usdShort(pool.cost_usd)}</span>
              </span>
              <div
                aria-hidden="true"
                className="grow-y mx-auto flex w-full max-w-16 flex-col gap-1"
                style={{ height: Math.max((pool.cost_usd / largest) * HEIGHT, 14) }}
              >
                {busy === null ? (
                  <span className="flex-1 rounded-xl" style={{ background: "var(--series-other)" }} />
                ) : (
                  <>
                    <span
                      className="rounded-xl border"
                      style={{ flex: `${100 - busy} 0 0`, background: IDLE, borderColor: "var(--idle)" }}
                    />
                    <span className="rounded-xl" style={{ flex: `${busy} 0 0`, background: "var(--brand-data)" }} />
                  </>
                )}
              </div>
              <span className="mt-3 truncate text-[13px] font-medium text-foreground">{nameOf(pool.gpu_type)}</span>
              <span className="truncate text-[11px] text-muted-foreground" title={nameOf(pool.provider)}>
                {nameOf(pool.provider)}
              </span>
              <span className="mt-1.5 text-[11px] tabular-nums" style={{ color: busy === null ? "var(--muted-foreground)" : "var(--warning-text)" }}>
                {busy === null ? "Unknown" : `${usd(pool.idle_waste_usd)} idle`}
              </span>
            </li>
          );
        })}
      </ul>
      {unmeasured && (
        <p className="mt-4 text-xs text-muted-foreground">Install the Heliox agent on every node to see how busy all of them are.</p>
      )}
    </div>
  );
}
