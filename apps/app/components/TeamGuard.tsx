"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { BrandMark } from "@/components/brand/BrandLogo";
import { useSessionActivity } from "@/hooks/useSessionActivity";
import { fetchApi } from "@/lib/api";
import { safeReturnPath } from "@/lib/return-path";
import { goToLogin, markSignedIn, takeReturnPath } from "@/lib/session";
import { forgetTeam, teamFromCookies } from "@/lib/team";

interface MeResponse {
  team_id: string;
  role: string;
  feature_flags?: Record<string, boolean>;
}

const PUBLIC_PATHS = ["/login", "/signup", "/onboarding"];

/**
 * Whether this tab has passed the check since it loaded. Later pages then show at once and are checked
 * behind the scenes; the API refuses data to anyone signed out either way.
 */
let passed = false;

export function TeamGuard({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [ready, setReady] = useState(passed);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [signedIn, setSignedIn] = useState(passed);
  useSessionActivity(signedIn);
  // Public pages need no session check
  const isPublic = PUBLIC_PATHS.some((p) => pathname?.startsWith(p));

  useEffect(() => {
    if (typeof window === "undefined" || isPublic) return;

    // NOTE: demo mode (heliox_demo_mode localStorage flag) only controls which
    // DATA is displayed (demo data vs real data). It does NOT bypass authentication.
    // All protected routes must still pass the /api/v1/me check regardless of demo mode.

    let cancelled = false;
    fetchApi("/api/v1/me", { skipAuthRedirect: true })
      .then(async (response) => {
        if (cancelled) return;
        if (response.status === 401) {
          goToLogin();
          return;
        }
        if (response.status === 403 && teamFromCookies(document.cookie)) {
          // Removed from the chosen team, or signed in as someone else: back to their first team
          forgetTeam();
          window.location.reload();
          return;
        }
        if (!response.ok) throw new Error(response.statusText);
        const me: MeResponse = await response.json();
        if (cancelled) return;
        if (!me.team_id) {
          window.location.href = "/onboarding";
          return;
        }
        markSignedIn();
        const returnTo = safeReturnPath(takeReturnPath(), window.location.origin);
        if (window.location.pathname === "/" && returnTo !== "/") {
          window.location.replace(returnTo);
          return;
        }
        setSignedIn(true);
        setFailed(false);
        passed = true;
        setReady(true);
      })
      .catch(() => {
        if (!cancelled && !passed) setFailed(true); // once inside, the page's own requests say what failed
      });

    return () => {
      cancelled = true;
    };
  }, [pathname, isPublic, attempt]);

  if (!isPublic && !ready && failed) {
    return (
      <div className="min-h-screen flex flex-col items-center justify-center gap-4 px-6 text-center" role="alert">
        <p>We couldn&apos;t reach Heliox. Check your connection and try again.</p>
        <button type="button" className="auth-primary px-5" onClick={() => {
            setFailed(false);
            setAttempt((n) => n + 1);
          }}>
          Try again
        </button>
      </div>
    );
  }

  if (!isPublic && !ready) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <div role="status" className="animate-pulse">
          <BrandMark className="h-12 w-12" />
          <span className="sr-only">Opening Heliox</span>
        </div>
      </div>
    );
  }

  return <>{children}</>;
}
