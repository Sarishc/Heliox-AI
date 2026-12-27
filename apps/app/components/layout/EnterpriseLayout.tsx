"use client";

/**
 * Enterprise Layout Component
 * Premium layout with sidebar, topbar, and content area
 */

import { ReactNode, useCallback, useState } from "react";
import { usePathname } from "next/navigation";
import { MotionConfig } from "framer-motion";
import { Sidebar } from "./Sidebar";
import { Topbar } from "./Topbar";
import { DashboardFiltersProvider } from "../DashboardFiltersContext";
import { PageTransition } from "../ui/PageTransition";
import { TeamGuard } from "../TeamGuard";
import { ConfirmEmailNotice } from "../ConfirmEmailNotice";
import { SampleDataNotice } from "../SampleData";

interface EnterpriseLayoutProps {
  children: ReactNode;
  teamName?: string;
}

export function EnterpriseLayout({ children, teamName }: EnterpriseLayoutProps) {
  const pathname = usePathname();
  const [menuOpen, setMenuOpen] = useState(false);
  const closeMenu = useCallback(() => setMenuOpen(false), []);
  const pageName =
    pathname === "/"
      ? "Overview"
      : pathname
          .split("/")
          .filter(Boolean)
          .map((part) => part.replace(/-/g, " "))
          .map((part) => (part === "roi" ? "ROI" : part.charAt(0).toUpperCase() + part.slice(1)))
          .join(" / ");

  return (
    <TeamGuard>
      {/* Motion follows the setting of the person's computer */}
      <MotionConfig reducedMotion="user">
      <DashboardFiltersProvider>
        <div className="min-h-screen bg-background">
        <a
          href="#content"
          className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[60] focus:rounded-md focus:bg-card focus:px-4 focus:py-2 focus:text-sm"
        >
          Skip to content
        </a>
        {/* Sidebar */}
        <Sidebar open={menuOpen} onClose={closeMenu} />

        {/* Main Content */}
        <div className="lg:pl-64">
          {/* Topbar */}
          <Topbar teamName={teamName} menuOpen={menuOpen} onMenuClick={() => setMenuOpen(true)} />

          {/* Content Area with Page Transition */}
          <main id="content" tabIndex={-1} style={{ outline: "none" }} className="px-4 py-4 lg:px-5 lg:py-4">
            <div className="mx-auto max-w-screen-2xl">
              <div className="ops-breadcrumb mb-2">
                Heliox AI <span aria-hidden="true">/</span> <strong>{pageName}</strong>
              </div>
              <div className="mb-5 flex flex-wrap rounded-md border border-border bg-card empty:hidden">
                <ConfirmEmailNotice />
                <SampleDataNotice />
              </div>
              <PageTransition>{children}</PageTransition>
            </div>
          </main>
        </div>
      </div>
      </DashboardFiltersProvider>
      </MotionConfig>
    </TeamGuard>
  );
}
