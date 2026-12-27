// Prepaid GPUs: the shapes the API sends, and how a reservation reads on the page.

export interface ReservationDay {
  date: string;
  paid_usd: number;
  working_usd: number;
  idle_usd: number;
  unused_usd: number;
  measured: boolean;
}

export interface Reservation {
  id: string;
  name: string;
  provider: string;
  gpu_type: string;
  gpu_count: number | null;
  usd_per_gpu_hour: number | null;
  starts_on: string | null;
  ends_on: string | null;
  days_left: number | null;
  from_bill: boolean;
  measured_by: "bill" | "machines" | "jobs" | null;
  paid_usd: number;
  working_usd: number;
  idle_usd: number;
  unused_usd: number;
  not_measured_usd: number;
  unused_pct: number | null;
  days: ReservationDay[];
}

export interface Reservations {
  can_manage: boolean;
  start_date: string;
  end_date: string;
  paid_usd: number;
  idle_usd: number;
  unused_usd: number;
  reservations: Reservation[];
}

export const SOON = 30; // days

export const endsSoon = (r: Reservation) => r.days_left !== null && r.days_left >= 0 && r.days_left <= SOON;

const dayOf = (iso: string) =>
  new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });

export function endText(r: Reservation): string {
  if (r.ends_on === null || r.days_left === null) return "";
  if (r.days_left < 0) return `Ended ${dayOf(r.ends_on)}`;
  if (r.days_left === 0) return "Ends today";
  if (r.days_left <= 90) return `Ends in ${r.days_left === 1 ? "1 day" : `${r.days_left} days`}`;
  return `Ends ${dayOf(r.ends_on)}`;
}

/** The one thing to take away from a reservation, given how much of it was used. */
export function advice(r: Reservation): string {
  if (r.paid_usd === 0) return "It covers none of the days shown.";
  if (r.measured_by === null) return "Nothing shows yet whether it is used. Install the Heliox agent on its machines, or send the jobs that run on them.";
  if (r.measured_by === "jobs") return "Based on the jobs you reported. Time that shows as unused may be work that wasn't reported.";
  const measured = r.paid_usd - r.not_measured_usd;
  if (r.unused_usd >= measured * 0.1) {
    const spare = r.gpu_count ? Math.floor((r.gpu_count * r.unused_usd) / measured) : 0;
    const size = spare > 0 ? `About ${spare} of ${r.gpu_count} GPUs never run. ` : "";
    return `${size}Move work here that you pay for by the hour${endsSoon(r) ? ", or renew a smaller size" : ""}.`;
  }
  if (r.idle_usd >= measured * 0.3) return "Its machines are on, but their GPUs often do nothing.";
  return endsSoon(r) ? "Well used. Renew it before it ends, or you pay the hourly price." : "Well used.";
}
