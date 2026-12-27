"use client";

/**
 * Sample data for a team with no data of its own (HLX-076). The notice is on every signed-in page,
 * so made-up figures are never taken for real ones.
 */

import { useEffect, useState } from "react";
import { fetchJson } from "@/lib/api";
import { Button } from "@/components/ui/Button";

interface SampleDataStatus {
  loaded: boolean;
  can_manage: boolean;
}

const URL = "/api/v1/sample-data";

let known: SampleDataStatus | null = null; // kept between pages, so the notice doesn't push the page down each time

function useSampleData() {
  const [status, setStatus] = useState(known);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchJson<SampleDataStatus>(URL, { skipAuthRedirect: true })
      .then((answer) => {
        known = answer;
        if (!cancelled) setStatus(answer);
      })
      .catch(() => {
        // The page's own requests report auth or network problems
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const change = async (method: "POST" | "DELETE") => {
    setBusy(true);
    setError(null);
    try {
      await fetchJson(URL, { method });
      window.location.reload(); // every figure on the page changes
    } catch (e) {
      setError(e instanceof Error ? e.message : "Please try again.");
      setBusy(false);
    }
  };

  return { status, busy, error, change };
}

export function SampleDataNotice() {
  const { status, busy, error, change } = useSampleData();
  if (!status?.loaded) return null;
  return (
    <section
      aria-label="Sample data"
      className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 rounded-md border border-border bg-card px-3 py-1.5 text-[13px] text-foreground"
    >
      <span className="ops-sample-badge">Sample data</span>
      <span className="min-w-0 flex-1 basis-60">
        These figures belong to a made-up team. They disappear when your own data arrives.
      </span>
      {status.can_manage && (
        <Button variant="outline" size="sm" loading={busy} disabled={busy} onClick={() => change("DELETE")}>
          Remove sample data
        </Button>
      )}
      {error && (
        <p role="alert" className="w-full text-sm">
          The sample data couldn&apos;t be removed. {error}
        </p>
      )}
    </section>
  );
}

export function LoadSampleDataButton() {
  const { status, busy, error, change } = useSampleData();
  if (!status?.can_manage || status.loaded) return null;
  return (
    <div className="mt-4">
      <Button variant="outline" loading={busy} disabled={busy} onClick={() => change("POST")}>
        Explore with sample data
      </Button>
      {error && (
        <p role="alert" className="mt-2 text-sm">
          The sample data couldn&apos;t be loaded. {error}
        </p>
      )}
    </div>
  );
}
