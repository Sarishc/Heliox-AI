/** The small drawings under the headline figures. Each shows real values from the page, not decoration. */

export const IDLE = "repeating-linear-gradient(135deg, var(--idle) 0 2px, transparent 2px 6px)";

/** Values in order, from zero up. */
export function Sparkline({ values }: { values: number[] }) {
  if (values.length < 2) return null;
  const highest = Math.max(...values) || 1;
  const points = values.map((value, i) => `${(i / (values.length - 1)) * 100},${27 - (value / highest) * 24}`);
  return (
    <svg viewBox="0 0 100 28" preserveAspectRatio="none" className="chart-enter h-7 w-full">
      <polygon points={`0,28 ${points.join(" ")} 100,28`} fill="var(--brand-data)" fillOpacity={0.14} />
      <polyline points={points.join(" ")} fill="none" stroke="var(--brand-data)" strokeWidth={2} strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

/** A share of a whole; `idle` draws it in the stripes that mean unused GPU time. */
export function Meter({ percent, idle = false }: { percent: number; idle?: boolean }) {
  const width = `${Math.min(Math.max(percent, 0), 100)}%`;
  return (
    <div className="flex h-7 items-end">
      <div className="h-3 w-full overflow-hidden rounded-full bg-muted">
        <div
          className="grow-x h-full rounded-full"
          style={idle ? { width, background: IDLE, border: "1px solid var(--idle)" } : { width, background: "var(--brand-data)" }}
        />
      </div>
    </div>
  );
}
