import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { parseChangelog } from "../lib/changelog.ts";

test("reads months and their changes, without the notes for authors", () => {
  const text = "# What's new\n\n<!--\n- **Not this.** A note\n-->\n\n## May 2026\n\n- **Faster pages.** They load at once.\n";
  assert.deepEqual(parseChangelog(text), [
    { name: "May 2026", changes: [{ title: "Faster pages", text: "They load at once." }] },
  ]);
});

test("refuses a line it can't read instead of dropping it", () => {
  assert.throws(() => parseChangelog("## May 2026\n- no title here"), /can't read this line/);
  assert.throws(() => parseChangelog("- **Title.** But no month"), /can't read this line/);
});

test("the real file reads, has no empty month and runs newest first", () => {
  const releases = parseChangelog(readFileSync(new URL("../CHANGELOG.md", import.meta.url), "utf8"));
  assert.ok(releases.length > 0);
  for (const { name, changes } of releases) assert.ok(changes.length > 0, name);
  const months = releases.map(({ name }) => Date.parse(`1 ${name} UTC`));
  assert.ok(months.every((month) => !Number.isNaN(month)));
  assert.deepEqual(months, [...months].sort((a, b) => b - a));
});
