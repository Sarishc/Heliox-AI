/** Amounts ranked by size: the name in full, a bar for its share of the largest, and the figure. */
export interface BarListItem {
  id: string;
  name: string;
  value: number;
  detail?: string;
}

export function BarList({ items, format }: { items: BarListItem[]; format: (value: number) => string }) {
  const largest = Math.max(...items.map((item) => item.value), 0) || 1;
  return (
    <ul className="space-y-1">
      {items.map((item) => (
        <li key={item.id} className="data-row">
          <div className="flex items-baseline justify-between gap-3 text-[13px]">
            <span className="min-w-0 truncate font-medium text-foreground" title={item.name}>
              {item.name}
            </span>
            <span className="shrink-0 tabular-nums">
              {item.detail && <span className="mr-3 text-xs text-muted-foreground">{item.detail}</span>}
              <span className="font-semibold text-foreground">{format(item.value)}</span>
            </span>
          </div>
          <div aria-hidden="true" className="mt-2 h-2 rounded-full" style={{ background: "var(--muted)" }}>
            <div
              className="grow-x h-full rounded-full"
              style={{ width: `${Math.max((item.value / largest) * 100, 0.5)}%`, background: "var(--brand-data)" }}
            />
          </div>
        </li>
      ))}
    </ul>
  );
}

export function BarListSkeleton({ rows = 5 }: { rows?: number }) {
  return (
    <div aria-hidden="true" className="space-y-4">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="animate-pulse space-y-2">
          <div className="h-3 w-1/3 rounded bg-muted" />
          <div className="h-1.5 rounded bg-muted" style={{ width: `${100 - i * 15}%` }} />
        </div>
      ))}
    </div>
  );
}
