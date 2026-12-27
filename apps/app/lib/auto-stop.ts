// Auto-stop: the shapes the API sends, and how a request reads on the page.

export type StopStatus =
  | "pending" | "approved" | "stopping" | "stopped" | "start_approved" | "starting"
  | "started" | "declined" | "expired" | "failed" | "closed";

export interface StopRequest {
  id: string;
  cluster: string;
  namespace: string;
  kind: string;
  name: string;
  replicas: number;
  gpus: number;
  provider: string;
  gpu_type: string;
  idle_seconds: number;
  hourly_usd: number | null;
  status: StopStatus;
  note: string | null;
  asked_at: string;
  changed_at: string;
  stopped_at: string | null;
  machines_removed: boolean;
  saved_usd: number | null;
}

export interface AutoStop {
  can_manage: boolean;
  enabled: boolean;
  idle_minutes: number;
  machines_reporting: number;
  controller_seen_at: string | null;
  controller_connected: boolean;
  saved_usd: number;
  requests: StopRequest[];
}

export const STATUS: Record<StopStatus, { label: string; badge: "default" | "success" | "warning" | "danger" | "brand" }> = {
  pending: { label: "Waiting for you", badge: "brand" },
  approved: { label: "Stopping", badge: "warning" },
  stopping: { label: "Stopping", badge: "warning" },
  stopped: { label: "Stopped", badge: "success" },
  start_approved: { label: "Starting", badge: "warning" },
  starting: { label: "Starting", badge: "warning" },
  started: { label: "Running again", badge: "default" },
  declined: { label: "Kept running", badge: "default" },
  expired: { label: "Left running", badge: "default" },
  failed: { label: "Not stopped", badge: "danger" },
  closed: { label: "Stopped", badge: "default" },
};

const STOPPED: StopStatus[] = ["approved", "stopping", "stopped", "start_approved", "starting"];

export const isWaiting = (r: StopRequest) => r.status === "pending";
export const isStopped = (r: StopRequest) => STOPPED.includes(r.status);
export const isInProgress = (r: StopRequest) => STATUS[r.status].badge === "warning";

/** Dollars an hour not spent right now. Only counts machines that are really gone. */
export const stoppedRate = (requests: StopRequest[]) =>
  requests.reduce((sum, r) => sum + (r.status === "stopped" && r.machines_removed ? r.hourly_usd ?? 0 : 0), 0);

export function duration(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  if (minutes < 120) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  return hours < 48 ? `${hours} hours` : `${Math.floor(hours / 24)} days`;
}

export const gpusOf = (r: StopRequest) => `${r.gpus} × ${r.gpu_type.toUpperCase()}`;

export function detail(r: StopRequest): string {
  if (r.note) return r.note;
  if (r.status === "pending") return `Idle for ${duration(r.idle_seconds)}`;
  if (r.status === "stopped" && !r.machines_removed) return "Its machine is still on, so it still costs money. Your cluster's autoscaler removes it.";
  if (r.status === "stopped") return "Off, and its machine is gone";
  if (isInProgress(r)) return "Your cluster picks this up within a minute";
  return "";
}
