// Tests for lib/sso-errors.ts and how the login page uses it.
// Run: node --experimental-strip-types --test tests/   (Node >= 22.6)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { GOOGLE_START_FAILED_MESSAGE, ssoErrorMessage } from "../lib/sso-errors.ts";

const BACKEND_CODES = [
  "oauth_failed",
  "oauth_cancelled",
  "domain_not_allowed",
  "email_not_verified",
  "sso_account_not_linked",
  "sso_team_access_denied",
  "sso_multi_team_unsupported",
  "sso_identity_conflict",
  "account_disabled",
];

test("every code the Google callback returns has its own fixed message", () => {
  const messages = BACKEND_CODES.map(ssoErrorMessage);
  messages.forEach((message, index) => {
    assert.equal(typeof message, "string", BACKEND_CODES[index]);
    assert.ok(!message.includes(BACKEND_CODES[index]), "no raw code in the message");
  });
  assert.equal(new Set(messages).size, BACKEND_CODES.length);
});

test("the backend and the page agree on the codes", () => {
  const backend = readFileSync(new URL("../../../backend/app/api/routes/auth_oauth.py", import.meta.url), "utf8");
  const listed = [...backend.matchAll(/^\s+"([a-z_]+)",$/gm)].map((match) => match[1]).sort();
  assert.deepEqual(listed, [...BACKEND_CODES].sort());
});

test("unknown and hostile codes get no message, and input is never echoed", () => {
  for (const code of [null, "", "saml_failed", "constructor", "__proto__", "toString", "<script>alert(1)</script>", "oauth_failed "]) {
    assert.equal(ssoErrorMessage(code), null, String(code));
  }
});

test("the login page shows fixed Google text and never the ?message= for Google codes", () => {
  const page = readFileSync(new URL("../app/login/page.tsx", import.meta.url), "utf8");
  assert.match(page, /from "@\/lib\/sso-errors"/);
  assert.match(page, /const googleMessage = ssoErrorMessage\(kind\);/);
  assert.ok(!/oauth_failed[^\n]*message/.test(page), "oauth_failed must not interpolate ?message=");
  assert.match(page, /if \(provider === "google"\) setError\(GOOGLE_START_FAILED_MESSAGE\);/);
  assert.ok(GOOGLE_START_FAILED_MESSAGE.length > 0);
});
