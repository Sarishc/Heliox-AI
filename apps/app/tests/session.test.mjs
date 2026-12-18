import assert from "node:assert/strict";
import { test } from "node:test";

function browser(path) {
  const store = new Map();
  globalThis.sessionStorage = {
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, value) => store.set(key, value),
    removeItem: (key) => store.delete(key),
  };
  const url = new URL(path, "https://app.example.com");
  globalThis.window = { location: { pathname: url.pathname, search: url.search, href: url.href } };
}

/** A fresh copy of the module, as after a page load. */
const load = (name) => import(`../lib/session.ts?${name}`);

test("a lost session says so, and later refusals do not change where the person goes", async () => {
  browser("/budgets?team=ml&page=2");
  const session = await load("lost");
  session.markSignedIn();
  session.goToLogin();
  const first = window.location.href;
  assert.equal(first, "/login?redirect=%2Fbudgets%3Fteam%3Dml%26page%3D2&reason=signed_out");
  session.goToLogin();
  assert.equal(window.location.href, first);
});

test("no explanation without an earlier session, or after signing out", async () => {
  for (const before of [() => {}, (s) => (s.markSignedIn(), s.markSignedOut())]) {
    browser("/budgets");
    const session = await load(String(Math.random()));
    before(session);
    session.goToLogin();
    assert.equal(window.location.href, "/login?redirect=%2Fbudgets");
  }
});

test("the page to return to after SSO is used once", async () => {
  browser("/login");
  const session = await load("sso");
  session.rememberReturnPath("/alerts");
  assert.equal(session.takeReturnPath(), "/alerts");
  assert.equal(session.takeReturnPath(), null);
});
