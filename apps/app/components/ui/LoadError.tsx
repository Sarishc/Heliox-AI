/** Says what couldn't be loaded, why, and lets the person try again. */
export function LoadError({
  what,
  reason,
  onRetry,
  className = "",
}: {
  /** Starts the sentence "… couldn't be loaded." */
  what: string;
  reason?: string | null;
  onRetry: () => void;
  className?: string;
}) {
  return (
    <div
      role="alert"
      className={`rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700 dark:border-rose-500/40 dark:bg-rose-500/10 dark:text-rose-200 ${className}`}
    >
      <p className="font-semibold">{what} couldn&apos;t be loaded.</p>
      {reason && <p className="mt-1 break-words">{reason}</p>}
      <button type="button" onClick={onRetry} className="mt-2 font-semibold underline">
        Try again
      </button>
    </div>
  );
}

/** The reason a request failed, for LoadError. */
export const reasonOf = (error: unknown) => (error instanceof Error ? error.message : null);
