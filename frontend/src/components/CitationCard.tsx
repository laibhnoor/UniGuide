import type { Citation } from "../api";
import { formatPages, LEVEL_LABEL } from "../lib/answer";
import { BookIcon } from "./Icons";

interface Props {
  citation: Citation;
  domId: string;
  active: boolean;
}

export function CitationCard({ citation: c, domId, active }: Props) {
  const where = [c.annex ?? c.chapter, c.section].filter(Boolean).join(" · ");
  const printed = formatPages(c.pages);

  return (
    <article
      id={domId}
      aria-label={`Source ${c.number}`}
      data-active={active}
      className={`rounded-xl border bg-white p-3 text-sm transition dark:bg-black ${
        active
          ? "border-black ring-2 ring-black/20 dark:border-white dark:ring-white/30"
          : "border-neutral-300 dark:border-neutral-700"
      }`}
    >
      <header className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="inline-flex h-5 min-w-5 items-center justify-center rounded-md bg-black px-1 text-xs font-semibold text-white dark:bg-white dark:text-black">
          {c.number}
        </span>
        <span className="font-semibold">
          {c.university.toUpperCase()} · {LEVEL_LABEL[c.level] ?? c.level.toUpperCase()}
        </span>
        <span className="text-neutral-500 dark:text-neutral-400">· {c.version}</span>
        {!c.effective_date && (
          <span className="text-xs text-neutral-400" title="The handbook's effective date has not been recorded">
            effective date not recorded
          </span>
        )}
      </header>

      <p className="mt-1 flex items-start gap-1.5 text-neutral-700 dark:text-neutral-300">
        <BookIcon className="mt-0.5 shrink-0 text-neutral-400" />
        <span>
          {c.document}
          <br />
          <span className="text-neutral-500 dark:text-neutral-400">{where}</span>
          {printed && <span className="font-medium"> · {printed}</span>}
          <span className="text-xs text-neutral-400"> (PDF {c.pdf_pages})</span>
        </span>
      </p>

      {c.quotes.length > 0 && (
        <div className="mt-2 space-y-1.5">
          {c.quotes.map((q, i) => (
            <blockquote
              key={i}
              className="border-l-2 border-neutral-900 pl-3 text-neutral-800 italic dark:border-neutral-100 dark:text-neutral-200"
            >
              “{q}”
            </blockquote>
          ))}
        </div>
      )}

      <details className="group mt-2">
        <summary className="cursor-pointer text-xs font-medium underline select-none">Show full passage</summary>
        <p className="mt-2 max-h-60 overflow-y-auto rounded-lg bg-neutral-100 p-2.5 text-xs leading-relaxed whitespace-pre-wrap text-neutral-800 dark:bg-neutral-900 dark:text-neutral-200">
          {c.excerpt}
        </p>
      </details>
    </article>
  );
}
