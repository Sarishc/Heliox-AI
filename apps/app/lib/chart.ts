/** What Recharts passes to a custom tooltip or legend; P is the chart's row type. */
export interface ChartTooltipProps<P = Record<string, unknown>, V = number> {
  active?: boolean;
  label?: string | number;
  payload?: ReadonlyArray<{
    value?: V;
    name?: string | number;
    dataKey?: string | number | ((row: P) => unknown);
    color?: string;
    payload?: P;
  }>;
}

export interface ChartLegendProps {
  payload?: ReadonlyArray<{ value?: string | number; color?: string }>;
}
