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

test("our own values become words, and what people typed stays as it is", () => {
  const recorded = { email: "not_set_up", member_email: "john_doe@x.com", domains: ["my_team.com"] };
  assert.equal(activityDetails(recorded), "email: not set up · member email: john_doe@x.com · domains: my_team.com");
});
