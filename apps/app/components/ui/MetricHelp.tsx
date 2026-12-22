import { METRIC_HELP, type Metric } from "@/lib/metric-help";

export function MetricHelp({ metric, label }: { metric: Metric; label: string }) {
  return (
    <details className="mt-2 text-xs text-muted-foreground">
      <summary className="cursor-pointer">
        How is this calculated?<span className="sr-only"> {label}</span>
      </summary>
      <p className="mt-1 font-normal normal-case leading-relaxed text-foreground">{METRIC_HELP[metric]}</p>
    </details>
  );
}
