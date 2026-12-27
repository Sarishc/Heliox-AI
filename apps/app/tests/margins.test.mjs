import assert from "node:assert/strict";
import test from "node:test";
import { parseRevenueCsv } from "../lib/margins.ts";

test("reads a revenue file in any column order, with quotes and a byte order mark", () => {
  const { rows, error } = parseRevenueCsv('\uFEFFmonth,customer_name,Customer_ID,revenue_usd\r\n2026-12,"Acme, Inc ""EU""",acme,1200.50\r\n\r\n');
  assert.equal(error, null);
  assert.deepEqual(rows, [{ customer_id: "acme", month: "2026-12", revenue_usd: "1200.50", customer_name: 'Acme, Inc "EU"' }]);
});

test("says which line is wrong, and saves nothing", () => {
  const head = "customer_id,month,revenue_usd\n";
  assert.match(parseRevenueCsv("name,amount\na,1").error, /customer_id, month, revenue_usd/);
  assert.match(parseRevenueCsv(head).error, /no rows/);
  assert.match(parseRevenueCsv(`${head}a,2026-12,10\n,2026-12,10`).error, /Line 3/);
  assert.match(parseRevenueCsv(`${head}a,12\/2026,10`).error, /YYYY-MM/);
  for (const amount of ["$10", "-5", "1e3", ""]) {
    const read = parseRevenueCsv(`${head}a,2026-12,${amount}`);
    assert.match(read.error, /plain dollars/);
    assert.deepEqual(read.rows, []);
  }
});
