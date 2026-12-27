"use client";

/**
 * Demo Mode Toggle - For Investor Presentations
 * Loads realistic enterprise-scale mock data
 */

import { useState } from "react";
import { Sparkles, X } from "lucide-react";
import { isDemoMode, isDemoModeAvailable, setDemoMode } from "@/lib/demoData";
import { useBrowserValue } from "@/hooks/useBrowserValue";

export function DemoModeToggle() {
  const isDemo = useBrowserValue(isDemoMode, false);
  const [bannerClosed, setBannerClosed] = useState(false);
  const showBanner = isDemo && !bannerClosed;

  const handleToggle = () => {
    setDemoMode(!isDemo);
  };

  if (!isDemoModeAvailable()) return null;

  return (
    <>
      {/* Toggle Button in Topbar */}
      <button
        onClick={handleToggle}
        className={`
          flex items-center gap-2 px-3 py-1.5 rounded-full text-[12px] font-medium
          transition-all duration-200
          ${
            isDemo
              ? "bg-brand-600 text-white hover:bg-brand-700"
              : "border border-border bg-card text-foreground hover:bg-muted"
          }
        `}
        title={isDemo ? "Disable Demo Mode" : "Enable Demo Mode"}
      >
        <Sparkles className="h-3.5 w-3.5" />
        <span className="hidden sm:inline">
          {isDemo ? "Demo Active" : "Demo Mode"}
        </span>
      </button>

      {/* Demo Mode Banner */}
      {showBanner && (
        <div className="fixed top-0 left-0 right-0 z-50 bg-brand-600 text-white">
          <div className="container mx-auto px-4 py-2 flex items-center justify-between">
            <div className="flex items-center gap-3">
              <Sparkles className="w-5 h-5" />
              <div>
                <div className="font-semibold text-sm">
                  Demo Data Mode Active
                </div>
                <div className="text-xs opacity-90">
                  Made-up figures for a large company, not your own data
                </div>
              </div>
            </div>
            <button
              aria-label="Hide this message"
              onClick={() => setBannerClosed(true)}
              className="p-1 rounded hover:bg-black/10 transition-colors"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>
      )}
    </>
  );
}
