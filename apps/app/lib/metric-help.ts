/**
 * "How is this calculated?" for every headline figure (HLX-103). Keep each entry true to the code that
 * computes it: the source is named beside it.
 */
export const METRIC_HELP = {
  // backend/app/api/routes/costs.py: get_kpis
  spendThisMonth:
    "All imported spend dated from the 1st of this month to today. The change compares it with the same days of last month.",
  activeGpuTypes: "How many different GPU types have spend this month.",
  spendAllTime: "All spend Heliox has ever imported for this team.",
  // costs.py: _resource_breakdown
  totalSpend:
    "All imported spend in the selected dates. The change compares it with the period of the same length just before.",
  costPerGpuHour:
    "Spend divided by allocated GPU-hours. Only days with usage from the Heliox agent count, on both sides, so days without it don't distort the price.",
  allocatedGpuHours: "Hours that GPUs were available to you, busy or idle, as reported by the Heliox agent.",
  gpuTypes: "How many combinations of cloud provider and GPU type have spend in the selected dates.",
  // services/forecasting.py
  forecastTotal:
    "The sum of the daily forecasts. Each day starts from recent spend and adds the trend of your past days. It needs at least 7 days of data.",
  forecastAverage: "The forecast total divided by its number of days.",
  forecastPeak: "The day with the highest forecast spend.",
  // services/roi_dashboard.py, services/recommendations.py, services/anomaly.py
  roiSpend: "All imported spend in the selected dates.",
  potentialSavings:
    "The sum of the estimates of all savings opportunities found in the selected dates. Open an opportunity to see its own calculation. These are estimates, not money already saved.",
  savingsRate: "Potential savings divided by total spend, at most 100%.",
  anomalies:
    "Unusual rises in spend or usage on the latest day of data: at least 25% above the average of the 14 days before, and more than their normal variation.",
  opportunities: "How many savings opportunities match your filters, out of all found in the selected dates.",
  highSeverity: "How many of the opportunities that match your filters are rated high severity.",
  // Sample figures of the demo mode (lib/demoData.ts)
  demo: "A made-up figure for the demo. It isn't calculated from any data.",
} as const;

export type Metric = keyof typeof METRIC_HELP;

/** The overview's figures arrive from the API with only a label. */
export const OVERVIEW_METRICS: Record<string, Metric> = {
  "GPU Spend (MTD)": "spendThisMonth",
  "Active GPU Types": "activeGpuTypes",
  "Total Spend (All Time)": "spendAllTime",
};
