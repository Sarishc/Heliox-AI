import Link from "next/link";
import { BrandLogo } from "@/components/brand/BrandLogo";
import { LEGAL, LEGAL_IS_DRAFT } from "@/lib/legal";

export interface LegalSection {
  title: string;
  text: React.ReactNode[];
}

export function LegalPage({ title, intro, sections }: { title: string; intro: string; sections: LegalSection[] }) {
  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="mx-auto flex max-w-3xl items-center justify-between px-6 py-6">
        <BrandLogo href="/" />
        <nav className="flex gap-5 text-sm text-muted-foreground" aria-label="Legal">
          <Link className="hover:text-foreground" href="/terms">Terms</Link>
          <Link className="hover:text-foreground" href="/privacy">Privacy</Link>
        </nav>
      </header>
      <main className="mx-auto max-w-3xl px-6 pb-20 pt-6">
        <h1 className="text-3xl font-semibold tracking-tight">{title}</h1>
        <p className="mt-2 text-sm text-muted-foreground">Last updated {LEGAL.updated}</p>
        {LEGAL_IS_DRAFT && (
          <p role="note" className="mt-6 rounded-lg border border-border bg-card p-4 text-sm">
            <strong>Draft, not in force.</strong> Whoever runs this Heliox hasn&apos;t added their name, contact address and
            governing law yet.
          </p>
        )}
        <p className="mt-6 leading-7">{intro}</p>
        {sections.map((section) => (
          <section key={section.title} className="mt-9">
            <h2 className="text-lg font-semibold">{section.title}</h2>
            {section.text.map((paragraph, index) => (
              <div key={index} className="mt-3 leading-7 text-muted-foreground">{paragraph}</div>
            ))}
          </section>
        ))}
      </main>
    </div>
  );
}

/** Name, address and law as they appear in the text, with a visible gap where one is missing. */
export const OPERATOR = LEGAL.name || "[operator name]";
export const LAW = LEGAL.law || "[place]";
export const CONTACT = LEGAL.email ? (
  <a className="text-foreground underline underline-offset-4" href={`mailto:${LEGAL.email}`}>{LEGAL.email}</a>
) : (
  <>[contact address]</>
);
