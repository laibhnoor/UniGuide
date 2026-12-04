import { useCallback, useEffect, useRef, useState } from "react";
import { fetchSources, type Level } from "./api";
import { AnswerCard } from "./components/AnswerCard";
import { Composer } from "./components/Composer";
import { FilterBar } from "./components/FilterBar";
import { AlertIcon, BookIcon, PlusIcon } from "./components/Icons";
import { ThemeToggle } from "./components/ThemeToggle";
import { useChat, type Filters } from "./useChat";
import { useTheme } from "./useTheme";

// The product currently serves NUST only; every question is scoped to it.
const UNIVERSITIES = ["nust"];

const EXAMPLES = [
  "When is a student placed on academic probation?",
  "What attendance is required to sit the final exam?",
  "Can I ask for my answer book to be reassessed?",
];

function Spinner() {
  return (
    <div role="status" className="flex items-center gap-2.5 text-sm text-neutral-500 dark:text-neutral-400">
      <span className="h-4 w-4 animate-spin rounded-full border-2 border-black border-t-transparent dark:border-white dark:border-t-transparent" aria-hidden />
      Searching the handbooks and checking the answer…
    </div>
  );
}

export default function App() {
  const [serverDown, setServerDown] = useState(false);
  const [level, setLevel] = useState<Level | null>(null);
  const { theme, toggle: toggleTheme } = useTheme();

  // The chat hook reads the *current* level at send time without re-creating `send` on every change.
  const filters = useRef<Filters>({ universities: UNIVERSITIES, level });
  filters.current = { universities: UNIVERSITIES, level };
  const getFilters = useCallback(() => filters.current, []);
  const { messages, loading, send, reset } = useChat(getFilters);

  // Early warning if the API is unreachable (otherwise the user would only find out on their first question).
  useEffect(() => {
    fetchSources().catch(() => setServerDown(true));
  }, []);

  const bottom = useRef<HTMLDivElement>(null);
  useEffect(() => {
    bottom.current?.scrollIntoView?.({ behavior: "smooth", block: "end" });
  }, [messages, loading]);

  return (
    <div className="flex min-h-dvh flex-col bg-white text-black dark:bg-black dark:text-white">
      {/* Sticky only from md up: on phones the header + filters would otherwise take ~40% of the screen. */}
      <header className="z-10 border-b border-neutral-200 bg-white/95 backdrop-blur md:sticky md:top-0 dark:border-neutral-800 dark:bg-black/95">
        <div className="mx-auto flex w-full max-w-3xl items-center justify-between gap-3 px-4 py-3">
          <div>
            <h1 className="text-lg font-bold tracking-tight">
              UniGuide <span className="font-light">AI</span>
            </h1>
            <p className="text-xs text-neutral-500 dark:text-neutral-400">Academic policy answers, cited to the official handbooks</p>
          </div>
          <div className="flex items-center gap-2">
            <ThemeToggle theme={theme} onToggle={toggleTheme} />
            <button
              type="button"
              onClick={reset}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-neutral-400 px-3 py-1.5 text-sm font-medium whitespace-nowrap hover:bg-neutral-100 focus-visible:outline-2 focus-visible:outline-black dark:border-neutral-600 dark:hover:bg-neutral-900 dark:focus-visible:outline-white"
            >
              <PlusIcon /> New chat
            </button>
          </div>
        </div>
        <FilterBar level={level} onLevel={setLevel} />
      </header>

      <main className="mx-auto w-full max-w-3xl flex-1 px-4 py-5" aria-live="polite">
        {serverDown && (
          <p role="alert" className="mb-4 flex items-center gap-2 rounded-lg border-2 border-black p-2.5 text-sm dark:border-white">
            <AlertIcon /> Can't reach the server right now. You can still type a question, but it may fail.
          </p>
        )}

        {messages.length === 0 && !loading ? (
          <div className="py-8 text-center">
            <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-2xl bg-black text-white dark:bg-white dark:text-black">
              <BookIcon width={24} height={24} />
            </div>
            <h2 className="text-xl font-semibold">What would you like to know?</h2>
            <p className="mx-auto mt-1.5 max-w-md text-sm text-neutral-500 dark:text-neutral-400">
              Ask about attendance, grading, probation, withdrawal and more. Every answer shows the handbook, page and exact
              wording it comes from, and if the handbook doesn't say, we'll tell you instead of guessing.
            </p>
            <div className="mx-auto mt-5 flex max-w-md flex-col gap-2">
              {EXAMPLES.map((q) => (
                <button
                  key={q}
                  type="button"
                  onClick={() => send(q)}
                  className="rounded-xl border border-neutral-300 bg-white px-4 py-2.5 text-left text-sm hover:border-black hover:bg-neutral-50 focus-visible:outline-2 focus-visible:outline-black dark:border-neutral-700 dark:bg-black dark:hover:border-white dark:hover:bg-neutral-900 dark:focus-visible:outline-white"
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
        ) : (
          <ol className="space-y-5">
            {messages.map((m) => (
              <li key={m.id}>
                {m.role === "user" ? (
                  <div className="flex justify-end">
                    <p className="max-w-[85%] rounded-2xl rounded-br-md bg-black px-4 py-2.5 whitespace-pre-wrap text-white dark:bg-white dark:text-black">
                      {m.text}
                    </p>
                  </div>
                ) : m.role === "assistant" ? (
                  <AnswerCard response={m.response} />
                ) : (
                  <div role="alert" className="flex flex-wrap items-center gap-3 rounded-xl border-2 border-black p-3 text-sm dark:border-white">
                    <span className="flex items-center gap-2">
                      <AlertIcon /> {m.text}
                    </span>
                    <button
                      type="button"
                      onClick={() => send(m.retry)}
                      disabled={loading}
                      className="rounded-lg border border-black px-3 py-1 font-medium hover:bg-black hover:text-white focus-visible:outline-2 focus-visible:outline-black disabled:opacity-50 dark:border-white dark:hover:bg-white dark:hover:text-black dark:focus-visible:outline-white"
                    >
                      Try again
                    </button>
                  </div>
                )}
              </li>
            ))}
            {loading && (
              <li>
                <Spinner />
              </li>
            )}
          </ol>
        )}
        <div ref={bottom} />
      </main>

      <footer className="sticky bottom-0 border-t border-neutral-200 bg-white/95 px-4 py-3 backdrop-blur dark:border-neutral-800 dark:bg-black/95">
        <Composer onSend={send} disabled={loading} />
      </footer>
    </div>
  );
}
