import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { safeReturnPath } from "../lib/return-path.ts";

const ORIGIN = "https://app.example.com";

test("keeps a page on this site, with its query and hash", () => {
  for (const path of ["/", "/budgets", "/alerts?status=open#today", "/a?next=https://other.example"]) {
    assert.equal(safeReturnPath(path, ORIGIN), path);
  }
});

test("anything else opens the dashboard", () => {
  const others = [
    null, undefined, "", "budgets", "https://other.example/", "//other.example", "/\\other.example",
    "/\t/other.example", "/\n/other.example", "javascript:alert(1)", " javascript:alert(1)", "data:text/html,x", "//",
  ];
  for (const path of others) assert.equal(safeReturnPath(path, ORIGIN), "/", String(path));
});

test("the result always stays on this site, however the path is written", () => {
  const parts = ["/", "//", ".", "..", "\\", "/./", "/../", "a/..", "%2f", "%2e", "\t", "@", ":", "other.example"];
  for (const a of parts) for (const b of parts) for (const c of parts) for (const d of parts) {
    const path = `/${a}${b}${c}${d}`;
    const result = safeReturnPath(path, ORIGIN);
    assert.equal(new URL(result, ORIGIN).origin, ORIGIN, JSON.stringify(path));
    assert.equal(safeReturnPath(result, ORIGIN), result, JSON.stringify(path));
  }
});

test("the login page opens only checked paths", () => {
  const page = readFileSync(new URL("../app/login/page.tsx", import.meta.url), "utf8");
  for (const use of page.matchAll(/searchParams\.get\("redirect"\)/g)) {
    assert.equal(page.slice(use.index - "safeReturnPath(".length, use.index), "safeReturnPath(");
  }
  assert.match(page, /safeReturnPath\(searchParams/);
});
