/**
 * Headline figures. KPIGrid lines them up.
 */

import { ReactNode } from "react";
import { ArrowDownRight, ArrowUpRight } from "lucide-react";
import type { Metric } from "@/lib/metric-help";
import { MetricHelp } from "./MetricHelp";

interface KPIProps {
  label: string;
  metric: Metric;
  value: string | number;
  /** Percent against the earlier period; null or left out when there is nothing fair to compare with. */
  change?: number | null;
  changeLabel?: string;
  /** A small drawing of the same figure. It repeats what the text says, so it is hidden from screen readers. */
  visual?: ReactNode;
  loading?: boolean;
}

export function KPI({ label, metric, value, change, changeLabel, visual, loading = false }: KPIProps) {
  const Arrow = change && change < 0 ? ArrowDownRight : ArrowUpRight;
  return (
    <div className="panel relative flex min-w-0 flex-col border border-border bg-card px-4 py-4" data-kpi={label}>
      <div className="flex items-start justify-between gap-2">
        <p className="text-xs font-medium text-muted-foreground">{label}</p>
        <MetricHelp metric={metric} label={label} />
      </div>
      {loading ? (
        <div className="mt-2 h-7 w-24 animate-pulse rounded bg-muted" />
      ) : (
        <p className="mt-1.5 truncate text-[28px] font-normal leading-9 tracking-[-0.03em] tabular-nums text-foreground">
          {value}
        </p>
      )}
      <p className="mt-1 min-h-4 text-xs text-muted-foreground">
        {/* Neither colour nor praise: spending more is not good or bad by itself */}
        {!loading && change != null && (
          <span className="mr-1.5 inline-flex items-center rounded-full bg-muted px-1.5 font-medium tabular-nums text-foreground">
            {change !== 0 && <Arrow aria-hidden="true" className="h-3.5 w-3.5" />}
            {change > 0 ? "+" : ""}
            {change}%
          </span>
        )}
        {changeLabel}
      </p>
      {visual && !loading && (
        <div aria-hidden="true" className="mt-auto pt-3">
          {visual}
        </div>
      )}
    </div>
  );
}

const COLUMNS = {
  3: "sm:grid-cols-3",
  4: "sm:grid-cols-2 xl:grid-cols-4",
  6: "sm:grid-cols-3 xl:grid-cols-6",
};

export function KPIGrid({
  children,
  columns = 4,
  className = "",
}: {
  children: ReactNode;
  columns?: keyof typeof COLUMNS;
  className?: string;
}) {
  return (
    <div className={`grid grid-cols-2 gap-3 ${COLUMNS[columns]} ${className}`}>
      {children}
    </div>
  );
}
