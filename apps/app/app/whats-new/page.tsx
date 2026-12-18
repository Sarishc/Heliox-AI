import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Metadata } from "next";
import { EnterpriseLayout } from "@/components/layout/EnterpriseLayout";
import { PageHeader } from "@/components/ui/PageHeader";
import { parseChangelog } from "@/lib/changelog";

export const metadata: Metadata = { title: "What's new | Heliox" };
export const dynamic = "force-static"; // the file is read once, when the app is built

export default function WhatsNewPage() {
  const releases = parseChangelog(readFileSync(join(process.cwd(), "CHANGELOG.md"), "utf8"));
  return (
    <EnterpriseLayout>
      <div className="max-w-3xl">
        <PageHeader title="What's new" description="Changes to Heliox that you can notice, newest first." />
        {releases.map((release) => (
          <section key={release.name} className="mb-10">
            <h2 className="mb-4 text-lg font-semibold text-foreground">{release.name}</h2>
            <ul className="space-y-5 border-l border-border pl-5">
              {release.changes.map((change) => (
                <li key={change.title}>
                  <h3 className="text-sm font-semibold text-foreground">{change.title}</h3>
                  <p className="mt-1 text-sm text-muted-foreground">{change.text}</p>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </EnterpriseLayout>
  );
}
