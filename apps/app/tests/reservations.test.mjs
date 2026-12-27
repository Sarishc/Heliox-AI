import assert from "node:assert/strict";
import test from "node:test";
import { advice, endsSoon, endText } from "../lib/reservations.ts";

const block = (more) => ({ gpu_count: 12, paid_usd: 1200, not_measured_usd: 200, working_usd: 600, idle_usd: 50, unused_usd: 350, measured_by: "machines", ends_on: "2027-03-01", days_left: 65, ...more });

test("says how many GPUs never run, from measured days only", () => {
  assert.match(advice(block()), /^About 4 of 12 GPUs never run/); // 350 of 1000 measured
  assert.doesNotMatch(advice(block()), /renew/);
  assert.match(advice(block({ days_left: 10 })), /renew a smaller size/);
});

test("never calls a reservation unused when that isn't known", () => {
  assert.match(advice(block({ measured_by: null, unused_usd: 0 })), /Nothing shows yet/);
  assert.match(advice(block({ measured_by: "jobs" })), /wasn't reported/);
  assert.match(advice(block({ paid_usd: 0 })), /none of the days/);
});

test("reads end dates", () => {
  assert.equal(endText(block()), "Ends in 65 days");
  assert.equal(endText(block({ days_left: 200 })), "Ends Mar 1, 2027");
  assert.equal(endText(block({ days_left: -3 })), "Ended Mar 1, 2027");
  assert.deepEqual([-1, 0, 30, 31].map((days_left) => endsSoon(block({ days_left }))), [false, true, true, false]);
});
