import assert from "node:assert/strict";
import test from "node:test";

import { activityDetails, activityTitle } from "../lib/activity.ts";

test("actions read as sentences, also ones the app doesn't know yet", () => {
  assert.equal(activityTitle("budget_changed"), "Changed a budget");
  assert.equal(activityTitle("cost_ledger.inventory_enrolled"), "Cost ledger inventory enrolled");
});

test("details leave out ids and empty values", () => {
  const recorded = { member_id: "x", id: "y", role: "admin", domains: [], note: null, enabled: false };
  assert.equal(activityDetails(recorded), "role: admin · enabled: false");
});
