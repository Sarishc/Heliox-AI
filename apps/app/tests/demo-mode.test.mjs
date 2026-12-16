import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

let run = 0;

/** Load the module as a build with these settings would, in a browser that has demo mode saved. */
async function load({ nodeEnv, flag, saved = "true" }) {
  process.env.NODE_ENV = nodeEnv;
  if (flag === undefined) delete process.env.NEXT_PUBLIC_DEMO_MODE_ENABLED;
  else process.env.NEXT_PUBLIC_DEMO_MODE_ENABLED = flag;
  const store = new Map(saved === null ? [] : [["heliox_demo_mode", saved]]);
  globalThis.window = {};
  globalThis.localStorage = {
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, value) => store.set(key, value),
    removeItem: (key) => store.delete(key),
  };
  return { store, demo: await import(`../lib/demo-mode.ts?run=${run++}`) };
}

const original = { ...process.env };
afterEach(() => {
  process.env = { ...original };
  delete globalThis.window;
  delete globalThis.localStorage;
});

for (const flag of [undefined, "", "false", "1"]) {
  test(`production with the flag ${JSON.stringify(flag)} never shows sample data, even if the browser saved it`, async () => {
    const { demo, store } = await load({ nodeEnv: "production", flag });
    assert.equal(demo.isDemoModeAvailable(), false);
    assert.equal(demo.isDemoMode(), false);
    demo.setDemoMode(true, false);
    assert.equal(store.has("heliox_demo_mode"), false);
  });
}

test("a demo site and local development can switch it on and off", async () => {
  for (const build of [{ nodeEnv: "production", flag: "true" }, { nodeEnv: "development" }]) {
    const { demo } = await load({ ...build, saved: null });
    assert.equal(demo.isDemoModeAvailable(), true);
    assert.equal(demo.isDemoMode(), false);
    demo.setDemoMode(true, false);
    assert.equal(demo.isDemoMode(), true);
    demo.setDemoMode(false, false);
    assert.equal(demo.isDemoMode(), false);
  }
});
