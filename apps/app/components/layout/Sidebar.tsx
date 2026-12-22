"use client";

/**
 * Enterprise Sidebar — Top 0.1% Design
 * Linear / Stripe / Datadog inspired
 */

import { usePathname } from "next/navigation";
import Link from "next/link";
import { ReactNode, useEffect, useState } from "react";
import { motion, AnimatePresence } from "framer-motion";
import {
  LayoutDashboard,
  Bell,
  FileText,
  TrendingUp,
  AlertTriangle,
  Settings,
  BarChart3,
  Sparkles,
  Blocks,
  CreditCard,
  ChevronDown,
  PiggyBank,
  Users,
  Scale,
  FileWarning,
  KeyRound,
  Gauge,
  X,
  Megaphone,
} from "lucide-react";
import { BrandMark } from "@/components/brand/BrandLogo";
import { ReportProblem } from "../ReportProblem";
import { SystemStatus } from "./SystemStatus";

interface NavItem {
  label: string;
  href: string;
  icon: ReactNode;
  badge?: string;
}

interface NavSection {
  title: string;
  items: NavItem[];
  defaultOpen?: boolean;
}

const navigationSections: NavSection[] = [
  {
    title: "Core",
    defaultOpen: true,
    items: [
      { label: "Overview",     href: "/",          icon: <LayoutDashboard className="h-[15px] w-[15px]" /> },
      { label: "Analytics",    href: "/analytics", icon: <BarChart3       className="h-[15px] w-[15px]" /> },
      { label: "ROI & Savings",href: "/roi",        icon: <PiggyBank       className="h-[15px] w-[15px]" /> },
      { label: "Forecasting",  href: "/forecast",  icon: <TrendingUp      className="h-[15px] w-[15px]" /> },
      { label: "Reports",      href: "/reports",   icon: <FileText        className="h-[15px] w-[15px]" /> },
    ],
  },
  {
    title: "Optimization",
    defaultOpen: true,
    items: [
      { label: "Opportunities",   href: "/optimization", icon: <Sparkles     className="h-[15px] w-[15px]" /> },
      { label: "Budgets",         href: "/budgets",      icon: <AlertTriangle className="h-[15px] w-[15px]" /> },
      { label: "Alerts",          href: "/alerts",       icon: <Bell         className="h-[15px] w-[15px]" /> },
      { label: "Bill Reconciliation", href: "/reconciliation", icon: <Scale className="h-[15px] w-[15px]" /> },
    ],
  },
  {
    title: "Platform",
    defaultOpen: true,
    items: [
      { label: "Integrations", href: "/settings/integrations", icon: <Blocks     className="h-[15px] w-[15px]" /> },
      { label: "Ingestion Errors", href: "/settings/ingestion-errors", icon: <FileWarning className="h-[15px] w-[15px]" /> },
      { label: "Sign-in & SSO", href: "/settings/authentication", icon: <KeyRound className="h-[15px] w-[15px]" /> },
      { label: "Team members", href: "/settings/members",      icon: <Users      className="h-[15px] w-[15px]" /> },
      { label: "Billing",      href: "/billing",               icon: <CreditCard  className="h-[15px] w-[15px]" /> },
      { label: "Usage",        href: "/billing/usage",         icon: <Gauge       className="h-[15px] w-[15px]" /> },
      { label: "Settings",     href: "/settings",              icon: <Settings    className="h-[15px] w-[15px]" /> },
      { label: "What's new",   href: "/whats-new",             icon: <Megaphone   className="h-[15px] w-[15px]" /> },
    ],
  },
];

/** The menu entry for a page: the longest match, so /settings/integrations doesn't also light up Settings. */
function activeHrefFor(pathname: string | null): string | undefined {
  return navigationSections
    .flatMap((section) => section.items.map((item) => item.href))
    .filter((href) => pathname === href || (href !== "/" && pathname?.startsWith(`${href}/`)))
    .sort((a, b) => b.length - a.length)[0];
}

interface SidebarProps {
  /** Small screens: whether the menu is open. Large screens always show it. */
  open: boolean;
  onClose: () => void;
}

export function Sidebar({ open, onClose }: SidebarProps) {
  const pathname = usePathname();
  const [expandedSections, setExpandedSections] = useState<Record<string, boolean>>(
    navigationSections.reduce((acc, s) => ({ ...acc, [s.title]: s.defaultOpen ?? true }), {})
  );

  const activeHref = activeHrefFor(pathname);

  useEffect(() => {
    if (!open) return;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", closeOnEscape);
    return () => document.removeEventListener("keydown", closeOnEscape);
  }, [open, onClose]);

  const toggleSection = (title: string) =>
    setExpandedSections((prev) => ({ ...prev, [title]: !prev[title] }));

  return (
    <>
    {open && <div className="fixed inset-0 z-40 bg-black/50 lg:hidden" onClick={onClose} aria-hidden="true" />}
    <aside
      id="main-menu"
      className={`${open ? "flex" : "hidden"} fixed inset-y-0 z-50 w-64 flex-col lg:z-auto lg:flex`}
      style={{
        background: "var(--sidebar)",
        borderRight: "1px solid var(--border)",
      }}
    >
      {/* ── Logo ─────────────────────────── */}
      <div
        className="flex items-center gap-2.5 px-4 py-3"
        style={{ borderBottom: "1px solid var(--border)" }}
      >
        <BrandMark className="h-7 w-7 shrink-0" />
        <div className="min-w-0">
          <p className="text-[14px] font-semibold tracking-[-0.04em] text-foreground">heliox<span className="ml-0.5 text-violet-400">.</span></p>
          <p className="text-[10px] font-medium text-muted-foreground">Infrastructure Intelligence</p>
        </div>
        {open && (
          <button
            onClick={onClose}
            autoFocus
            aria-label="Close menu"
            className="ml-auto rounded-lg p-1.5 text-muted-foreground hover:bg-muted lg:hidden"
          >
            <X className="h-5 w-5" />
          </button>
        )}
      </div>

      {/* ── Nav ──────────────────────────── */}
      <nav className="flex-1 overflow-y-auto px-2 py-3" style={{ scrollbarWidth: "none" }}>
        <div className="space-y-3">
          {navigationSections.map((section) => (
            <div key={section.title}>
              {/* Section label */}
              <button
                onClick={() => toggleSection(section.title)}
                className="group mb-1 flex w-full items-center justify-between px-2 py-1"
              >
                <span
                  className="text-[10px] font-bold uppercase tracking-[0.1em]"
                  style={{ color: "var(--heliox-text-muted)" }}
                >
                  {section.title}
                </span>
                <motion.span
                  animate={{ rotate: expandedSections[section.title] ? 0 : -90 }}
                  transition={{ duration: 0.18 }}
                  className="opacity-40 group-hover:opacity-70"
                >
                  <ChevronDown className="h-3 w-3 text-muted-foreground" />
                </motion.span>
              </button>

              {/* Nav items */}
              <AnimatePresence initial={false}>
                {expandedSections[section.title] && (
                  <motion.div
                    initial={{ height: 0, opacity: 0 }}
                    animate={{ height: "auto", opacity: 1 }}
                    exit={{ height: 0, opacity: 0 }}
                    transition={{ duration: 0.18 }}
                    className="overflow-hidden"
                  >
                    <div className="space-y-[2px]">
                      {section.items.map((item, i) => {
                        const active = item.href === activeHref;
                        return (
                          <motion.div
                            key={item.href}
                            initial={{ opacity: 0, x: -6 }}
                            animate={{ opacity: 1, x: 0 }}
                            transition={{ duration: 0.12, delay: i * 0.025 }}
                          >
                            <Link
                              href={item.href}
                              onClick={onClose}
                              aria-current={active ? "page" : undefined}
                              className="group relative flex items-center gap-2 rounded-sm px-2.5 py-[6px] text-[12px] font-medium transition-colors duration-150"
                              style={
                                active
                                  ? {
                                      background: "rgba(99,102,241,0.08)",
                                      color: "var(--brand-text)",
                                    }
                                  : {
                                      color: "var(--heliox-text-secondary)",
                                    }
                              }
                              onMouseEnter={(e) => {
                                if (!active) {
                                  (e.currentTarget as HTMLAnchorElement).style.background =
                                    "var(--muted)";
                                  (e.currentTarget as HTMLAnchorElement).style.color =
                                    "var(--foreground)";
                                }
                              }}
                              onMouseLeave={(e) => {
                                if (!active) {
                                  (e.currentTarget as HTMLAnchorElement).style.background =
                                    "transparent";
                                  (e.currentTarget as HTMLAnchorElement).style.color =
                                    "var(--heliox-text-secondary)";
                                }
                              }}
                            >
                              {/* Active left indicator */}
                              {active && (
                                <motion.span
                                  layoutId="sidebar-active-indicator"
                                  className="absolute left-0 inset-y-[5px] w-[2px]"
                                  style={{ background: "#8b5cf6" }}
                                  transition={{ type: "spring", stiffness: 460, damping: 38 }}
                                />
                              )}

                              <span
                                style={{
                                  color: active ? "var(--brand-text)" : "var(--heliox-text-muted)",
                                }}
                              >
                                {item.icon}
                              </span>
                              <span className="flex-1 leading-none">{item.label}</span>
                              {item.badge && (
                                <span
                                  className="rounded-md px-1.5 py-0.5 text-[10px] font-bold text-white"
                                  style={{ background: "#6366f1" }}
                                >
                                  {item.badge}
                                </span>
                              )}
                            </Link>
                          </motion.div>
                        );
                      })}
                    </div>
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          ))}
        </div>
      </nav>

      {/* ── Status footer ────────────────── */}
      <div
        className="px-3 py-3"
        style={{ borderTop: "1px solid var(--border)" }}
      >
        <ReportProblem />
        <SystemStatus />
      </div>
    </aside>
    </>
  );
}
