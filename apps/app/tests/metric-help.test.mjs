import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { METRIC_HELP, OVERVIEW_METRICS } from "../lib/metric-help.ts";

test("every figure the API sends to the overview has an explanation", () => {
  const routes = readFileSync(new URL("../../../backend/app/api/routes/costs.py", import.meta.url), "utf8");
  const labels = [...routes.matchAll(/"label": "([^"]+)"/g)].map((match) => match[1]);
  assert.ok(labels.length >= 3);
  assert.deepEqual(labels.filter((label) => !METRIC_HELP[OVERVIEW_METRICS[label]]), []);
});
