import assert from "node:assert/strict";
import { test } from "node:test";

import { formatAsOf } from "../lib/as-of.ts";

test("formats an ISO date without shifting it by time zone", () => {
  assert.equal(formatAsOf("2026-12-12"), "Data through Dec 12, 2026");
  assert.equal(formatAsOf("2026-01-01"), "Data through Jan 1, 2026");
});

test("returns null for missing or malformed values", () => {
  for (const v of [undefined, null, "", "yesterday", "2026-13-01", 20261212]) {
    assert.equal(formatAsOf(v), null);
  }
});
