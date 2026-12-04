import type { Notice } from "../api";
import { AlertIcon, BookIcon } from "./Icons";

function excerpts(n: Notice): { current: string; older: string; cur: string; old: string } | null {
  const d = n.details as Record<string, string | undefined>;
  if (!d.current_excerpt || !d.older_excerpt) return null;
  return { current: d.current_excerpt, older: d.older_excerpt, cur: d.current_version ?? "current", old: d.older_version ?? "older" };
}

// Black-and-white theme: notice types are told apart by border style, not hue.
//   version conflict -> thick solid border (most important)
//   missing handbook -> dashed border
//   everything else  -> thin solid border on a light fill
const TONE: Record<string, string> = {
  version_conflict: "border-2 border-black bg-white dark:border-white dark:bg-black",
  missing_source: "border border-dashed border-neutral-500 bg-neutral-50 dark:border-neutral-400 dark:bg-neutral-950",
};
const DEFAULT_TONE = "border border-neutral-300 bg-neutral-50 dark:border-neutral-700 dark:bg-neutral-950";

export function Notices({ notices }: { notices: Notice[] }) {
  const sources = notices.filter((n) => n.kind === "sources");
  const others = notices.filter((n) => n.kind !== "sources");

  return (
    <div className="space-y-2">
      {others.map((n, i) => {
        const ex = n.kind === "version_conflict" ? excerpts(n) : null;
        return (
          <div key={i} role="note" data-kind={n.kind} className={`rounded-lg p-2.5 text-sm ${TONE[n.kind] ?? DEFAULT_TONE}`}>
            <p className="flex items-start gap-2">
              <AlertIcon className="mt-0.5 shrink-0" />
              <span>{n.message}</span>
            </p>
            {ex && (
              <details className="mt-2 text-xs">
                <summary className="cursor-pointer font-medium underline select-none">Compare the two versions</summary>
                <div className="mt-2 grid gap-2 sm:grid-cols-2">
                  <div className="rounded-md bg-neutral-100 p-2 dark:bg-neutral-900">
                    <p className="mb-1 font-semibold">Current · {ex.cur}</p>
                    <p className="whitespace-pre-wrap">{ex.current}</p>
                  </div>
                  <div className="rounded-md bg-neutral-100 p-2 dark:bg-neutral-900">
                    <p className="mb-1 font-semibold">Older · {ex.old}</p>
                    <p className="whitespace-pre-wrap">{ex.older}</p>
                  </div>
                </div>
              </details>
            )}
          </div>
        );
      })}
      {sources.map((n, i) => (
        <p key={`s${i}`} className="flex items-center gap-1.5 text-xs text-neutral-500 dark:text-neutral-400">
          <BookIcon className="shrink-0" />
          {n.message}
        </p>
      ))}
    </div>
  );
}
