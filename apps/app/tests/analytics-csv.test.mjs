// Tests for lib/analytics-csv.ts. Run: node --experimental-strip-types --test tests/
import assert from "node:assert/strict";
import { test } from "node:test";

import { csvCell, toCsv } from "../lib/analytics-csv.ts";

test("text that a spreadsheet would run as a formula is neutralised", () => {
  for (const value of ["=HYPERLINK(\"http://x\")", "+1", "-2", "@SUM(A1)", "\tx", "\rx"]) {
    const cell = csvCell(value);
    assert.ok(cell.startsWith("\"'"), cell);
  }
});

test("quotes, commas and newlines stay inside one cell", () => {
  assert.equal(csvCell('a "b", c\nd'), '"a ""b"", c\nd"');
});

test("numbers, including negative ones, are written as numbers", () => {
  assert.equal(csvCell(-12.5), "-12.5");
  assert.equal(csvCell(null), "");
});

test("a row keeps its column count when names contain commas", () => {
  const csv = toCsv([
    {
      provider: "aws,east",
      gpu_type: "=cmd",
      cost_usd: 10,
      previous_cost_usd: 5,
      change_percent: null,
      allocated_gpu_hours: 24,
      busy_gpu_hours: 10,
      utilization_percent: 41.7,
      idle_waste_usd: 5.8,
    },
  ]);
  const [header, row] = csv.split("\n");
  assert.equal(header.split(",").length, 9);
  assert.equal(row, "\"aws,east\",\"'=cmd\",10,5,,24,10,41.7,5.8");
});
