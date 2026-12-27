// Profit per customer: the shapes the API sends, and reading a pasted or uploaded revenue file.

export type MarginStatus = "loss" | "thin" | "healthy" | "no_revenue";

export interface CustomerMargin {
  customer_id: string | null;
  name: string;
  revenue_usd: number | null;
  gpu_cost_usd: number;
  api_cost_usd: number;
  cost_usd: number;
  margin_usd: number | null;
  margin_pct: number | null;
  status: MarginStatus;
  requests: number;
  tokens: number;
  models: { model_name: string; cost_usd: number; requests: number }[];
}

export interface MarginReport {
  start_date: string;
  end_date: string;
  revenue_usd: number;
  cost_usd: number;
  margin_usd: number;
  margin_pct: number | null;
  customers: CustomerMargin[];
  untagged: CustomerMargin;
  gpu_spend_usd: number;
  other_gpu_spend_usd: number;
  days_without_cost: number;
}

export interface RevenueRow {
  customer_id: string;
  month: string;
  revenue_usd: string;
  customer_name: string | null;
}

export const STATUS: Record<MarginStatus, { label: string; badge: "danger" | "warning" | "success" | "default" }> = {
  loss: { label: "Losing money", badge: "danger" },
  thin: { label: "Thin margin", badge: "warning" },
  healthy: { label: "Profitable", badge: "success" },
  no_revenue: { label: "No revenue yet", badge: "default" },
};

function cells(line: string): string[] {
  const found: string[] = [];
  let cell = "";
  let quoted = false;
  for (let i = 0; i < line.length; i++) {
    const c = line[i];
    if (c === '"') {
      if (quoted && line[i + 1] === '"') cell += line[++i];
      else quoted = !quoted;
    } else if (c === "," && !quoted) {
      found.push(cell);
      cell = "";
    } else cell += c;
  }
  return [...found, cell].map((value) => value.trim());
}

/** Reads customer_id, month (YYYY-MM), revenue_usd and an optional customer_name, in any order. */
export function parseRevenueCsv(text: string): { rows: RevenueRow[]; error: string | null } {
  const lines = text.replace(/^\uFEFF/, "").split(/\r?\n/).filter((line) => line.trim());
  const header = cells(lines[0] ?? "").map((name) => name.toLowerCase());
  const at = (name: string) => header.indexOf(name);
  const missing = ["customer_id", "month", "revenue_usd"].filter((name) => at(name) < 0);
  if (missing.length) return { rows: [], error: `The first line must name these columns: ${missing.join(", ")}.` };
  if (lines.length < 2) return { rows: [], error: "The file has no rows below its first line." };
  if (lines.length > 1001) return { rows: [], error: "A file can have at most 1,000 rows. Split it into smaller files." };
  const rows: RevenueRow[] = [];
  for (const [index, line] of lines.slice(1).entries()) {
    const row = cells(line);
    const month = (row[at("month")] ?? "").slice(0, 7);
    const amount = row[at("revenue_usd")] ?? "";
    const customer = row[at("customer_id")] ?? "";
    if (!customer) return { rows: [], error: `Line ${index + 2} has no customer_id.` };
    if (!/^20\d{2}-(0[1-9]|1[0-2])$/.test(month)) return { rows: [], error: `Line ${index + 2}: write the month as YYYY-MM.` };
    if (!/^\d+(\.\d{1,2})?$/.test(amount))
      return { rows: [], error: `Line ${index + 2}: write revenue as plain dollars, such as 1200.50.` };
    rows.push({ customer_id: customer, month, revenue_usd: amount, customer_name: row[at("customer_name")] || null });
  }
  return { rows, error: null };
}
