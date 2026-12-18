import { useEffect, useRef } from "react";

const CONTROLS =
  "a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary";

/** Open dialogs, the one on top last. Only that one listens to the keyboard. */
const openDialogs: HTMLElement[] = [];

/**
 * Keyboard use of a dialog: focus moves in when it opens (to [data-autofocus] if there is one), Tab stays inside,
 * Escape closes it if onClose is given, and focus returns to where it was.
 * Give the element the returned ref and tabIndex={-1}.
 */
export function useDialog(open: boolean, onClose?: () => void) {
  const ref = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  useEffect(() => {
    close.current = onClose;
  });

  useEffect(() => {
    const dialog = ref.current;
    if (!open || !dialog) return;
    const opener = document.activeElement;
    openDialogs.push(dialog);
    (dialog.querySelector<HTMLElement>("[data-autofocus]") ?? dialog).focus();

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || openDialogs.at(-1) !== dialog) return;
      if (event.key === "Escape") {
        event.preventDefault();
        close.current?.();
      }
      if (event.key !== "Tab") return;
      const controls = [...dialog.querySelectorAll<HTMLElement>(CONTROLS)].filter((el) => el.getClientRects().length);
      const inside = controls.includes(document.activeElement as HTMLElement);
      const edge = event.shiftKey ? controls[0] : controls[controls.length - 1];
      if (inside && document.activeElement !== edge) return;
      event.preventDefault();
      (event.shiftKey ? controls[controls.length - 1] : controls[0])?.focus();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      openDialogs.splice(openDialogs.indexOf(dialog), 1);
      const back = opener?.isConnected ? opener : document.querySelector("main");
      if (back instanceof HTMLElement) back.focus();
    };
  }, [open]);

  return ref;
}
