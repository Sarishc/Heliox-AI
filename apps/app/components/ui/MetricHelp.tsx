import { Info } from "lucide-react";
import { METRIC_HELP, type Metric } from "@/lib/metric-help";

export function MetricHelp({ metric, label }: { metric: Metric; label: string }) {
  return (
    <details className="group text-xs">
      <summary
        title="How is this calculated?"
        className="-m-1 flex cursor-pointer list-none rounded p-1 text-muted-foreground hover:text-foreground [&::-webkit-details-marker]:hidden"
      >
        <Info aria-hidden="true" className="h-3.5 w-3.5" />
        <span className="sr-only">How is this calculated? {label}</span>
      </summary>
      <p className="absolute inset-x-2 top-10 z-20 rounded-md border border-border bg-card p-3 font-normal leading-relaxed text-foreground shadow-pop">
        {METRIC_HELP[metric]}
      </p>
    </details>
  );
}
