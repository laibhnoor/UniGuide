import { Fragment, useState } from "react";
import { sendFeedback, type ChatResponse } from "../api";
import { parseAnswer, type Part } from "../lib/answer";
import { CitationCard } from "./CitationCard";
import { SearchOffIcon, ThumbDownIcon, ThumbUpIcon } from "./Icons";
import { Notices } from "./Notices";

type FeedbackState = "idle" | "sending" | "sent" | "error";

function Parts({ parts, known, onCite }: { parts: Part[]; known: Set<number>; onCite: (n: number) => void }) {
  return (
    <>
      {parts.map((p, i) =>
        p.kind === "text" ? (
          <Fragment key={i}>{p.text}</Fragment>
        ) : known.has(p.n) ? (
          <button
            key={i}
            type="button"
            onClick={() => onCite(p.n)}
            aria-label={`Go to source ${p.n}`}
            className="mx-0.5 inline-flex h-[1.15rem] min-w-[1.15rem] -translate-y-0.5 items-center justify-center rounded bg-neutral-200 px-1 align-middle text-[0.7rem] leading-none font-semibold text-black hover:bg-black hover:text-white focus-visible:outline-2 focus-visible:outline-black dark:bg-neutral-800 dark:text-white dark:hover:bg-white dark:hover:text-black dark:focus-visible:outline-white"
          >
            {p.n}
          </button>
        ) : null /* never render a marker that has no matching source */,
      )}
    </>
  );
}

export function AnswerCard({ response }: { response: ChatResponse }) {
  const [active, setActive] = useState<number | null>(null);
  const [feedback, setFeedback] = useState<FeedbackState>("idle");
  const [rating, setRating] = useState<1 | -1 | null>(null);
  const known = new Set(response.citations.map((c) => c.number));
  const domId = (n: number) => `src-${response.message_id}-${n}`;

  function goTo(n: number) {
    setActive(n);
    document.getElementById(domId(n))?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
  }

  async function rate(value: 1 | -1) {
    if (feedback === "sending" || feedback === "sent") return;
    setRating(value);
    setFeedback("sending");
    try {
      await sendFeedback(response.message_id, value);
      setFeedback("sent");
    } catch {
      setFeedback("error");
    }
  }

  if (response.abstained) {
    return (
      <section aria-label="Answer not found" className="space-y-3">
        <div className="rounded-2xl border-2 border-dashed border-neutral-500 bg-neutral-50 p-4 dark:border-neutral-400 dark:bg-neutral-950">
          <h3 className="flex items-center gap-2 font-semibold">
            <SearchOffIcon /> Not found in the handbooks
          </h3>
          <p className="mt-1.5">{response.answer}</p>
        </div>
        <Notices notices={response.notices} />
      </section>
    );
  }

  const blocks = parseAnswer(response.answer);
  return (
    <section aria-label="Answer" className="space-y-3">
      <div className="rounded-2xl border border-neutral-300 bg-white p-4 leading-relaxed dark:border-neutral-700 dark:bg-black">
        {blocks.map((b, i) =>
          b.type === "heading" ? (
            <h3 key={i} className="mt-3 first:mt-0 font-semibold">
              <Parts parts={b.parts} known={known} onCite={goTo} />
            </h3>
          ) : b.type === "bullet" ? (
            <p key={i} className="mt-1.5 flex gap-2 pl-1">
              <span aria-hidden>•</span>
              <span>
                <Parts parts={b.parts} known={known} onCite={goTo} />
              </span>
            </p>
          ) : (
            <p key={i} className="mt-2 first:mt-0">
              <Parts parts={b.parts} known={known} onCite={goTo} />
            </p>
          ),
        )}
      </div>

      {response.citations.length > 0 && (
        <div>
          <h4 className="mb-1.5 text-xs font-semibold tracking-wide text-neutral-500 uppercase dark:text-neutral-400">
            Sources
          </h4>
          <div className="space-y-2">
            {response.citations.map((c) => (
              <CitationCard key={c.number} citation={c} domId={domId(c.number)} active={active === c.number} />
            ))}
          </div>
        </div>
      )}

      <Notices notices={response.notices} />

      <div className="flex items-center gap-2 text-xs text-neutral-500 dark:text-neutral-400">
        {feedback === "sent" ? (
          <span role="status">Thanks for the feedback.</span>
        ) : (
          <>
            <span>Was this helpful?</span>
            {([1, -1] as const).map((v) => (
              <button
                key={v}
                type="button"
                onClick={() => rate(v)}
                disabled={feedback === "sending"}
                aria-label={v === 1 ? "Helpful" : "Not helpful"}
                aria-pressed={rating === v}
                className={`rounded-md p-1.5 hover:bg-neutral-100 focus-visible:outline-2 focus-visible:outline-black disabled:opacity-50 dark:hover:bg-neutral-900 dark:focus-visible:outline-white ${
                  rating === v ? "bg-neutral-200 text-black dark:bg-neutral-800 dark:text-white" : ""
                }`}
              >
                {v === 1 ? <ThumbUpIcon /> : <ThumbDownIcon />}
              </button>
            ))}
            {feedback === "error" && (
              <span role="alert" className="font-medium text-black underline dark:text-white">
                Couldn't send feedback. Try again.
              </span>
            )}
          </>
        )}
      </div>
    </section>
  );
}
