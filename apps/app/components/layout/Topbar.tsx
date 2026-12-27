"use client";

/**
 * Enterprise Topbar — Top 0.1% Design
 * Stripe / Linear / Vercel inspired
 */

import { useEffect, useState } from "react";
import { Search, ChevronDown, Moon, Sun, Menu, LogOut, Clock3 } from "lucide-react";
import { fetchJson } from "@/lib/api";
import { markSignedOut } from "@/lib/session";
import { chooseTeam, forgetTeam, teamFromCookies } from "@/lib/team";
import { chooseTheme, isLightTheme } from "@/lib/theme";
import { reasonOf } from "../ui/LoadError";
import { lastDays } from "@/lib/overview";
import { openCommandPalette } from "../ui/CommandPalette";
import { DemoModeToggle } from "../ui/DemoModeToggle";
import { NotificationBell } from "@/components/NotificationBell";
import { useDashboardFilters } from "@/components/DashboardFiltersContext";
import { useBrowserValue } from "@/hooks/useBrowserValue";

/** A team this session can't reach yet: it was opened through another team's identity provider. */
interface OtherTeam {
  id: string;
  name: string;
  needs_own_sign_in: boolean;
}

const RANGES = [7, 14, 30, 90];

interface TopbarProps {
  teamName?: string;
  menuOpen?: boolean;
  onMenuClick?: () => void;
}

/** Kept between pages, so the names don't blink. Changing team or account reloads the tab. */
let known: { teamId: string; email: string; teams: { id: string; name: string }[] } | null = null;

export function Topbar({ teamName: teamNameProp, menuOpen, onMenuClick }: TopbarProps) {
  // The signed-in user's real team; a prop overrides it (e.g. the hosted demo tenant)
  const [teams, setTeams] = useState(known?.teams ?? []);
  const [teamId, setTeamId] = useState<string | null>(known?.teamId ?? null);
  const [email, setEmail] = useState(known?.email ?? "");
  const [otherTeams, setOtherTeams] = useState<OtherTeam[]>([]);
  const [switching, setSwitching] = useState(false);
  const [switchError, setSwitchError] = useState<string | null>(null);

  // Every tab sends the same team cookie. A tab left open on the old team must not act on the new one.
  useEffect(() => {
    const shown = teamFromCookies(document.cookie);
    const reloadIfSwitched = () => {
      if (teamFromCookies(document.cookie) !== shown) window.location.reload();
    };
    window.addEventListener("focus", reloadIfSwitched);
    document.addEventListener("visibilitychange", reloadIfSwitched);
    return () => {
      window.removeEventListener("focus", reloadIfSwitched);
      document.removeEventListener("visibilitychange", reloadIfSwitched);
    };
  }, []);
  useEffect(() => {
    if (teamNameProp) return;
    let cancelled = false;
    Promise.all([
      fetchJson<{ team_id: string; email?: string | null }>("/api/v1/me", { skipAuthRedirect: true }),
      fetchJson<{ id: string; name: string }[]>("/api/v1/teams/", { skipAuthRedirect: true }),
    ])
      .then(([me, mine]) => {
        known = {
          teamId: me.team_id,
          email: me.email ?? "",
          teams: [...mine].sort((a, b) => a.name.localeCompare(b.name)),
        };
        if (cancelled) return;
        setTeamId(known.teamId);
        setEmail(known.email);
        setTeams(known.teams);
      })
      .catch(() => {
        // Keep the neutral label; the page's own requests report auth or network problems
      });
    fetchJson<OtherTeam[]>("/api/v1/auth/switchable-teams", { skipAuthRedirect: true })
      .then((others) => !cancelled && Array.isArray(others) && setOtherTeams(others))
      .catch(() => {
        // Without it the person still sees the team they are in
      });
    return () => {
      cancelled = true;
    };
  }, [teamNameProp]);
  const teamName = teamNameProp ?? teams.find((team) => team.id === teamId)?.name ?? "Workspace";
  // The page's theme until the person switches it here
  const pageIsDark = useBrowserValue(() => !isLightTheme(), true);
  const [chosenDark, setChosenDark] = useState<boolean | null>(null);
  const darkMode = chosenDark ?? pageIsDark;
  const [userOpen, setUserOpen] = useState(false);
  useEffect(() => {
    if (!userOpen) return;
    const closeOnEscape = (event: KeyboardEvent) => event.key === "Escape" && setUserOpen(false);
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [userOpen]);
  const { startDate, endDate, setStartDate, setEndDate } = useDashboardFilters();
  const range = RANGES.find((days) => {
    const preset = lastDays(days);
    return preset.start === startDate && preset.end === endDate;
  });

  const switchTeam = async (id: string) => {
    if (otherTeams.some((team) => team.id === id)) {
      setSwitching(true);
      setSwitchError(null);
      try {
        await fetchJson("/api/v1/auth/switch-team", {
          method: "POST",
          body: JSON.stringify({ team_id: id }),
        });
      } catch (e) {
        setSwitchError(`You're still in ${teamName}. ${reasonOf(e) ?? "Please try again."}`);
        setSwitching(false);
        return;
      }
    }
    chooseTeam(id);
    window.location.reload(); // every figure on the page belongs to the other team
  };

  const handleLogout = async () => {
    setUserOpen(false);
    try {
      await fetchJson("/api/v1/auth/logout", { method: "POST" });
    } catch {
      // ignore
    }
    markSignedOut();
    forgetTeam();
    window.location.href = "/login";
  };

  const toggleDarkMode = () => {
    const nextDarkMode = !darkMode;
    setChosenDark(nextDarkMode);
    chooseTheme(!nextDarkMode);
  };

  const setRange = (days: number) => {
    const { start, end } = lastDays(days);
    setStartDate(start);
    setEndDate(end);
  };

  return (
    <header
      className="sticky top-0 z-40 w-full"
      style={{
        background: "color-mix(in srgb, var(--background) 94%, transparent)",
        borderBottom: "1px solid var(--border)",
      }}
    >
      <div className="flex h-14 items-center justify-between gap-3 px-4">

        {/* ── Left: mobile menu + search ────────────── */}
        <div className="flex flex-1 items-center gap-3 sm:min-w-0">
          <button
            onClick={onMenuClick}
            aria-label="Open menu"
            aria-expanded={menuOpen}
            aria-controls="main-menu"
            className="lg:hidden rounded-lg p-1.5 text-muted-foreground transition-colors hover:bg-muted"
          >
            <Menu className="h-5 w-5" />
          </button>

          {/* Search bar */}
          <div className="relative w-9 shrink-0 sm:w-full sm:max-w-[320px] sm:shrink">
            <Search
              className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2"
              style={{ color: "var(--heliox-text-muted)" }}
            />
            <button
              type="button"
              onClick={openCommandPalette}
              aria-keyshortcuts="Meta+K Control+K"
              className="h-8 w-full truncate rounded-full border border-border bg-card text-left sm:pl-9 sm:pr-10 text-[12px] text-muted-foreground transition-colors duration-150 hover:border-[var(--brand-500)]"
            >
              <span className="sr-only sm:not-sr-only">Jump to a page…</span>
            </button>
            <kbd
              className="pointer-events-none absolute right-3 top-1/2 hidden -translate-y-1/2 rounded-md px-1.5 sm:block py-0.5 text-[10px] font-medium"
              style={{
                background: "var(--muted)",
                color: "var(--muted-foreground)",
                border: "1px solid var(--border)",
              }}
            >
              ⌘K
            </kbd>
          </div>
        </div>

        {/* ── Right: controls ───────────────────────── */}
        <div className="flex min-w-0 items-center gap-2">

          {/* Team: a choice only for people in several teams */}
          <div className="flex min-w-0 items-center gap-2 rounded-full border border-border bg-card px-2 py-1 text-[12px] font-medium text-foreground sm:px-2.5">
            <span
              aria-hidden="true"
              className="hidden h-5 w-5 items-center justify-center rounded-full text-[10px] font-bold sm:flex"
              style={{ background: "var(--action)", color: "var(--on-action)" }}
            >
              {teamName.charAt(0)}
            </span>
            {teams.length > 0 && teams.length + otherTeams.length > 1 ? (
              <select
                aria-label="Team"
                value={teamId ?? ""}
                disabled={switching}
                onChange={(event) => switchTeam(event.target.value)}
                className="max-w-[130px] truncate bg-card"
              >
                {teams.map((team) => (
                  <option key={team.id} value={team.id}>
                    {team.name}
                  </option>
                ))}
                {otherTeams.map((team) => (
                  <option key={team.id} value={team.id} disabled={team.needs_own_sign_in}>
                    {team.needs_own_sign_in ? `${team.name} (needs its own sign-in)` : team.name}
                  </option>
                ))}
              </select>
            ) : (
              <span className="max-w-[100px] truncate">{teamName}</span>
            )}
          </div>

          {/* Demo mode toggle */}
          <DemoModeToggle />

          <div className="hidden items-center rounded-full border border-border bg-card md:flex">
            <Clock3 className="ml-2 h-3.5 w-3.5 text-muted-foreground" />
            <select
              aria-label="Global time range"
              value={range ?? "custom"}
              onChange={(event) => setRange(Number(event.target.value))}
              className="bg-transparent px-2 py-1.5 text-[12px] text-foreground"
            >
              {RANGES.map((days) => (
                <option key={days} value={days}>
                  Last {days} days
                </option>
              ))}
              {/* Dates picked on a page; not something to choose here */}
              {range === undefined && (
                <option value="custom" disabled>
                  Custom dates
                </option>
              )}
            </select>
          </div>

          {/* Dark mode */}
          <button
            onClick={toggleDarkMode}
            className="rounded-full p-1.5 transition-colors"
            style={{ color: "var(--muted-foreground)" }}
            onMouseEnter={(e) => ((e.currentTarget as HTMLButtonElement).style.background = "var(--muted)")}
            onMouseLeave={(e) => ((e.currentTarget as HTMLButtonElement).style.background = "transparent")}
            aria-label={darkMode ? "Use the light theme" : "Use the dark theme"}
          >
            {darkMode ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>

          {/* Notifications */}
          <NotificationBell />

          {/* User avatar */}
          <div className="relative">
            <button
              aria-label="Account"
              aria-expanded={userOpen}
              onClick={() => setUserOpen(!userOpen)}
              className="flex items-center gap-2 rounded-full px-2 py-1.5 transition-colors"
              onMouseEnter={(e) => ((e.currentTarget as HTMLButtonElement).style.background = "var(--muted)")}
              onMouseLeave={(e) => ((e.currentTarget as HTMLButtonElement).style.background = "transparent")}
            >
              <div
                className="flex h-7 w-7 items-center justify-center rounded-full text-[12px] font-bold"
                style={{ background: "var(--action)", color: "var(--on-action)" }}
              >
                {(email || teamName).charAt(0).toUpperCase()}
              </div>
              <ChevronDown
                className="hidden h-3.5 w-3.5 sm:block"
                style={{ color: "var(--muted-foreground)" }}
              />
            </button>

            {userOpen && (
              <>
                <div
                  className="fixed inset-0 z-40"
                  onClick={() => setUserOpen(false)}
                  aria-hidden="true"
                />
                <div
                  className="absolute right-0 top-full z-50 mt-1.5 w-56 overflow-hidden rounded-xl py-1"
                  style={{
                    background: "var(--card)",
                    border: "1px solid var(--border)",
                    boxShadow: "var(--pop-shadow)",
                  }}
                >
                  {email && (
                    <p className="truncate border-b border-border-muted px-4 py-2 text-xs text-muted-foreground" title={email}>
                      {email}
                    </p>
                  )}
                  <button
                    onClick={handleLogout}
                    className="flex w-full items-center gap-2.5 px-4 py-2.5 text-[13px] font-medium transition-colors"
                    style={{ color: "var(--foreground)" }}
                    onMouseEnter={(e) => ((e.currentTarget as HTMLButtonElement).style.background = "var(--muted)")}
                    onMouseLeave={(e) => ((e.currentTarget as HTMLButtonElement).style.background = "transparent")}
                  >
                    <LogOut className="h-4 w-4" style={{ color: "var(--muted-foreground)" }} />
                    Log out
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      </div>
      {switchError && (
        <p role="alert" className="border-t border-border bg-card px-4 py-2 text-sm text-foreground">
          {switchError}
        </p>
      )}
    </header>
  );
}
