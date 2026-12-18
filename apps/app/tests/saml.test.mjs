import assert from "node:assert/strict";
import { test } from "node:test";
import { samlMetadataUrl } from "../lib/saml.ts";

const path = "/api/v1/auth/saml/metadata?team_id=t1";

test("the metadata address uses this site when no API URL is set", () => {
  for (const unset of [undefined, ""]) {
    assert.equal(samlMetadataUrl("t1", "https://app.example.com", unset), `https://app.example.com${path}`);
  }
});

test("a configured API URL is used, with or without a trailing slash", () => {
  for (const base of ["https://api.example.com", "https://api.example.com/"]) {
    assert.equal(samlMetadataUrl("t1", "https://app.example.com", base), `https://api.example.com${path}`);
  }
});
