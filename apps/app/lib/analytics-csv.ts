// CSV export for the analytics resource table.

export interface CsvResourceRow {
  provider: string;
  gpu_type: string;
  cost_usd: number;
  previous_cost_usd: number;
  change_percent: number | null;
  allocated_gpu_hours: number | null;
  busy_gpu_hours: number | null;
  utilization_percent: number | null;
  idle_waste_usd: number;
}

/**
 * One CSV cell. Text is quoted, and text a spreadsheet would run as a formula (leading =, +, -, @,
 * tab or CR) is prefixed with ' : provider and GPU names come from ingested data.
 */
export function csvCell(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "number") return String(value);
  const text = /^[=+\-@\t\r]/.test(value) ? `'${value}` : value;
  return `"${text.replace(/"/g, '""')}"`;
}

export function toCsv(rows: CsvResourceRow[]): string {
  const header = [
    "provider",
    "gpu_type",
    "cost_usd",
    "previous_cost_usd",
    "change_percent",
    "allocated_gpu_hours",
    "busy_gpu_hours",
    "utilization_percent",
    "idle_waste_usd",
  ];
  const lines = rows.map((r) =>
    [
      r.provider,
      r.gpu_type,
      r.cost_usd,
      r.previous_cost_usd,
      r.change_percent,
      r.allocated_gpu_hours,
      r.busy_gpu_hours,
      r.utilization_percent,
      r.idle_waste_usd,
    ]
      .map(csvCell)
      .join(",")
  );
  return [header.join(","), ...lines].join("\n");
}

