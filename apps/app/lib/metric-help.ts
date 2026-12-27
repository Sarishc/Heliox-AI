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
  // lib/overview.ts: expectedThisMonth
  expectedMonth:
    "Spend on the finished days of this month plus the forecast for the days left. It is an estimate and changes as bills arrive.",
  // costs.py: _resource_breakdown
  totalSpend:
    "All imported spend in the selected dates. The change compares it with the period of the same length just before.",
  costPerGpuHour:
    "Spend divided by allocated GPU-hours. Only days with usage from the Heliox agent count, on both sides, so days without it don't distort the price.",
  allocatedGpuHours: "Hours that GPUs were available to you, busy or idle, as reported by the Heliox agent.",
  idleSpend:
    "For each day and GPU type the Heliox agent measured: that day's spend times the share of GPU-hours that were idle. Days it didn't measure are left out.",
  utilization: "Busy GPU-hours divided by the GPU-hours available to you, as measured by the Heliox agent in the selected dates.",
  gpuTypes: "How many combinations of cloud provider and GPU type have spend in the selected dates.",
  // services/forecasting.py
  forecastTotal:
    "The sum of the daily forecasts. Each day starts from the average of your last week, follows your recent trend as far as it is steady, and adds your usual weekday pattern. It needs at least 7 days of data.",
  forecastAverage: "The forecast total divided by its number of days.",
  forecastPeak: "The day with the highest forecast spend.",
  // services/roi_dashboard.py, services/recommendations.py, services/anomaly.py
  roiSpend: "All imported spend in the selected dates.",
  potentialSavings:
    "The sum of the estimates of all savings opportunities found in the selected dates. Open an opportunity to see its own calculation. Opportunities can overlap, so acting on all of them may save less. These are estimates, not money already saved.",
  savingsRate: "Potential savings divided by total spend, at most 100%.",
  anomalies:
    "Unusual rises in spend or usage on the latest day of data: at least 25% above the average of the 14 days before, and more than their normal variation.",
  opportunities: "How many savings opportunities match your filters, out of all found in the selected dates.",
  highSeverity: "How many of the opportunities that match your filters are rated high severity.",
  // services/customer_margins.py
  customerRevenue:
    "What your customers pay, as you entered it, for the days shown. A month's amount is spread evenly over its days and holds for later months until you enter a new one.",
  costToServe:
    "Each day's GPU bill shared between that day's requests by seconds times GPUs, plus what API models charged. If jobs show that part of the GPUs' time went to training, that part is left out.",
  customerProfit: "Revenue less the cost to serve, including requests that name no customer. Salaries and other costs are not in it.",
  customersAtLoss: "Customers that cost more to serve than they pay in the days shown. Customers without revenue on record are not counted.",
  autoStopSaved: "What the GPUs of stopped workloads would have cost, from the moment your cluster removed their machines until they were started again, for at most 30 days each. The price per GPU-hour comes from your own bills and the agent's hours. Requests from the last 90 days.",
  autoStopRate: "What the GPUs of workloads that are stopped now, and whose machines are gone, cost per hour before.",
  autoStopWaiting: "Workloads whose machines had no GPU activity at all for the time you set. Nothing stops until a team admin approves it.",
  reservedPaid: "What your reservations cost in the days shown, whether the GPUs ran or not. For one you entered: GPUs × 24 hours × price. Upfront payments in a cloud bill are spread over the days they cover.",
  reservedUnused: "Reserved GPU-hours in which no machine was running, at the reserved price. Cloud bills state this themselves. For reservations you entered, it is measured from the machines or jobs that report to Heliox.",
  reservedIdle: "Reserved GPUs whose machine was on while the GPU did nothing. Only known where the Heliox agent runs.",
  reservedEnding: "Reservations whose last day is in the next 30 days. After that, the same GPUs cost the hourly price.",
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
