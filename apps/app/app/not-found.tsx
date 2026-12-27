import type { Metadata } from "next";
import Link from "next/link";
import { BrandMark } from "@/components/brand/BrandLogo";

export const metadata: Metadata = { title: "Page not found" };

export default function NotFound() {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center bg-background px-4 text-center">
      <BrandMark className="h-12 w-12" />
      <h1 className="mt-6 text-xl font-semibold text-foreground">Page not found</h1>
      <p className="mt-2 max-w-sm text-sm text-muted-foreground">
        The address may be mistyped, or the page may have moved.
      </p>
      <Link href="/" className="mt-6 rounded-md bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700">
        Go to the overview
      </Link>
    </main>
  );
}
