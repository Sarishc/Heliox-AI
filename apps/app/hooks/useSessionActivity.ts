"use client";

import { useEffect } from "react";
import { fetchApi } from "@/lib/api";
import { goToLogin } from "@/lib/session";

const REPORT_EVERY_MS = 60_000;
const INPUT_EVENTS = ["pointerdown", "keydown", "wheel", "touchstart"];
let lastReport = 0;

/**
 * Tell the server the person is here when they click, type or scroll, at most once a minute. Only this keeps
 * the session from going idle; background requests don't count.
 */
export function useSessionActivity(signedIn: boolean): void {
  useEffect(() => {
    if (!signedIn) return;

    function report(event: Event) {
      if (!event.isTrusted || Date.now() - lastReport < REPORT_EVERY_MS) return;
      lastReport = Date.now();
      fetchApi("/api/v1/auth/activity", { method: "POST", skipAuthRedirect: true })
        .then((response) => {
          if (response.status === 401) goToLogin();
          else if (!response.ok) lastReport = 0;
        })
        .catch(() => {
          lastReport = 0; // try again at the next input
        });
    }

    const options = { capture: true, passive: true };
    INPUT_EVENTS.forEach((name) => window.addEventListener(name, report, options));
    return () => INPUT_EVENTS.forEach((name) => window.removeEventListener(name, report, options));
  }, [signedIn]);
}
