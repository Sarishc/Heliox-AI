/** One row per GPU pool: what was paid, and how much of that time the GPUs were busy. */

import { nameOf, usd } from "@/lib/overview";

export interface Pool {
  id: string;
  provider: string;
  gpu_type: string;
  cost_usd: number;
  utilization_percent: number | null;
  idle_waste_usd: number;
}

const IDLE = "repeating-linear-gradient(135deg, var(--idle) 0 2px, transparent 2px 7px)";

export function PaidVsUsed({ pools }: { pools: Pool[] }) {
  if (pools.length === 0)
    return <p className="py-16 text-center text-sm text-muted-foreground">No GPUs with spend in this period.</p>;
  const largest = Math.max(...pools.map((pool) => pool.cost_usd)) || 1;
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
        {pools.some((pool) => pool.utilization_percent === null) && (
          <span className="flex items-center gap-2">
            <span className="h-2.5 w-2.5 rounded-full" style={{ background: "var(--series-other)" }} />
            Not measured
          </span>
        )}
      </p>
      <ul className="space-y-1">
        {pools.map((pool) => {
          const busy = pool.utilization_percent;
          return (
            <li key={pool.id} data-pool={pool.id} className="data-row">
              <div className="flex items-baseline justify-between gap-3 text-[13px]">
                <span className="min-w-0 truncate font-medium text-foreground">
                  {nameOf(pool.gpu_type)} <span className="font-normal text-muted-foreground">{nameOf(pool.provider)}</span>
                </span>
                <span className="font-semibold tabular-nums text-foreground">{usd(pool.cost_usd)}</span>
              </div>
              <div
                aria-hidden="true"
                className="grow-x my-1.5 flex h-6 gap-0.5 overflow-hidden rounded-lg"
                style={{ width: `${Math.max((pool.cost_usd / largest) * 100, 4)}%` }}
              >
                {busy === null ? (
                  <span className="flex-1" style={{ background: "var(--series-other)" }} />
                ) : (
                  <>
                    <span className="rounded-lg" style={{ width: `${busy}%`, background: "var(--brand-data)" }} />
                    <span className="flex-1 rounded-lg border" style={{ background: IDLE, borderColor: "var(--idle)" }} />
                  </>
                )}
              </div>
              <p className="text-xs text-muted-foreground">
                {busy === null ? (
                  "Install the Heliox agent to see how busy these are."
                ) : (
                  <>
                    {busy}% busy, <span className="tabular-nums">{usd(pool.idle_waste_usd)}</span> paid for idle time
                  </>
                )}
              </p>
            </li>
          );
        })}
      </ul>
    </div>
  );
}
