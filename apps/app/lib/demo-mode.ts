/**
 * Demo mode swaps the dashboard for sample data. Customers must never get it by accident, so
 * production builds only offer it with NEXT_PUBLIC_DEMO_MODE_ENABLED=true (a demo site).
 */
const STORAGE_KEY = "heliox_demo_mode";

// Both are inlined at build time, so they have to be read by their full names
const AVAILABLE =
  process.env.NEXT_PUBLIC_DEMO_MODE_ENABLED === "true" || process.env.NODE_ENV === "development";

/** Whether this build offers demo mode at all. */
export function isDemoModeAvailable(): boolean {
  return AVAILABLE;
}

/** Whether demo mode is on. A choice left in the browser is ignored where demo mode isn't offered. */
export function isDemoMode(): boolean {
  if (!AVAILABLE || typeof window === "undefined") return false;
  return localStorage.getItem(STORAGE_KEY) === "true";
}

export function setDemoMode(enabled: boolean, reload = true) {
  if (typeof window === "undefined") return;

  if (enabled && AVAILABLE) {
    localStorage.setItem(STORAGE_KEY, "true");
  } else {
    localStorage.removeItem(STORAGE_KEY);
  }

  if (reload) {
    window.location.reload();
  }
}
