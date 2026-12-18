export interface Change {
  title: string;
  text: string;
}

export interface Release {
  name: string;
  changes: Change[];
}

/** Reads CHANGELOG.md. An entry that doesn't fit the format fails the build, so that none goes missing unnoticed. */
export function parseChangelog(markdown: string): Release[] {
  const releases: Release[] = [];
  const lines = markdown.replace(/<!--[\s\S]*?-->/g, "").split(/\r?\n/);
  for (const line of lines) {
    if (!line.trim() || line.startsWith("# ")) continue;
    if (line.startsWith("## ")) {
      releases.push({ name: line.slice(3).trim(), changes: [] });
      continue;
    }
    const entry = /^- \*\*(.+?)\.?\*\* (.+)$/.exec(line);
    const release = releases.at(-1);
    if (!entry || !release) throw new Error(`CHANGELOG.md: can't read this line: ${line}`);
    release.changes.push({ title: entry[1], text: entry[2].trim() });
  }
  return releases;
}
