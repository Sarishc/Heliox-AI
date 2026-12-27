import assert from "node:assert/strict";
import test from "node:test";
import { detail, duration, stoppedRate } from "../lib/auto-stop.ts";

const request = (more) => ({ status: "stopped", machines_removed: true, hourly_usd: 4, idle_seconds: 7200, note: null, ...more });

test("only stopped workloads whose machine is gone count as money not spent", () => {
  const all = [request(), request({ machines_removed: false }), request({ status: "started" }), request({ hourly_usd: null })];
  assert.equal(stoppedRate(all), 4);
});

test("says that a machine that is still on still costs money", () => {
  assert.match(detail(request({ machines_removed: false })), /still costs money/);
  assert.doesNotMatch(detail(request()), /still/);
  assert.equal(detail(request({ status: "failed", note: "No permission" })), "No permission");
});

test("reads durations", () => {
  assert.deepEqual([900, 7200, 172800].map(duration), ["15 min", "2 hours", "2 days"]);
});
