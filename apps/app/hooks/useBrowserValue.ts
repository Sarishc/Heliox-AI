import { useSyncExternalStore } from "react";

const noSubscription = () => () => {};

/**
 * A value only the browser knows (storage, the page's classes), read during render.
 * The server render and hydration use `serverValue`; the browser value follows right after.
 * `read` must return a primitive, or the same object each time.
 */
export function useBrowserValue<T>(read: () => T, serverValue: T): T {
  return useSyncExternalStore(noSubscription, read, () => serverValue);
}
