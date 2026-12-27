"use client";

import { useEffect } from "react";
import { BrandMark } from "@/components/brand/BrandLogo";

/** Shown when a page fails to draw. Failed requests are reported by the part of the page that made them. */
export default function PageError({ error, retry }: { error: Error & { digest?: string }; retry: () => void }) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <main className="flex min-h-screen flex-col items-center justify-center bg-background px-4 text-center">
      <BrandMark className="h-12 w-12" />
      <h1 className="mt-6 text-xl font-semibold text-foreground">This page couldn&apos;t be shown</h1>
      <p className="mt-2 max-w-sm text-sm text-muted-foreground">
        Your data is safe. Try again, and if it keeps happening tell us{error.digest ? ` this code: ${error.digest}` : " what you were doing"}.
      </p>
      <button
        type="button"
        onClick={() => retry()}
        className="mt-6 rounded-md bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700"
      >
        Try again
      </button>
    </main>
  );
}
