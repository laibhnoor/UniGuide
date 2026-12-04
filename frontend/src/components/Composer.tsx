import { useRef, useState, type KeyboardEvent } from "react";
import { MAX_QUESTION_CHARS } from "../api";
import { SendIcon } from "./Icons";

interface Props {
  onSend: (text: string) => void;
  disabled: boolean;
}

export function Composer({ onSend, disabled }: Props) {
  const [text, setText] = useState("");
  const ref = useRef<HTMLTextAreaElement>(null);
  const trimmed = text.trim();
  const tooLong = text.length > MAX_QUESTION_CHARS;
  const canSend = trimmed.length > 0 && !tooLong && !disabled;
  const showCount = text.length > MAX_QUESTION_CHARS * 0.8;

  function submit() {
    if (!canSend) return;
    onSend(trimmed);
    setText("");
    if (ref.current) ref.current.style.height = "auto";
  }

  function onKeyDown(e: KeyboardEvent<HTMLTextAreaElement>) {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  }

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      className="mx-auto w-full max-w-3xl"
    >
      <div className="flex items-end gap-2 rounded-2xl border border-neutral-400 bg-white p-2 focus-within:border-black focus-within:ring-2 focus-within:ring-black/20 dark:border-neutral-600 dark:bg-black dark:focus-within:border-white dark:focus-within:ring-white/30">
        <label htmlFor="question" className="sr-only">
          Your question about academic policy
        </label>
        <textarea
          id="question"
          ref={ref}
          value={text}
          rows={1}
          onChange={(e) => {
            setText(e.target.value);
            e.target.style.height = "auto";
            e.target.style.height = `${Math.min(e.target.scrollHeight, 160)}px`;
          }}
          onKeyDown={onKeyDown}
          placeholder="Ask about attendance, grading, probation, withdrawal…"
          className="max-h-40 min-h-[2.5rem] flex-1 resize-none bg-transparent px-2 py-2 text-base outline-none placeholder:text-neutral-400"
          aria-describedby="question-count"
        />
        <button
          type="submit"
          disabled={!canSend}
          aria-label="Send question"
          className="inline-flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-black text-white transition hover:bg-neutral-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-black disabled:cursor-not-allowed disabled:bg-neutral-300 dark:bg-white dark:text-black dark:hover:bg-neutral-300 dark:focus-visible:outline-white dark:disabled:bg-neutral-700"
        >
          <SendIcon />
        </button>
      </div>
      {/* Character counter: only appears when the user is close to the limit. */}
      <p
        id="question-count"
        aria-live="polite"
        className={`px-1 text-right text-xs ${showCount ? "mt-1.5" : ""} ${tooLong ? "font-semibold text-black underline dark:text-white" : "text-neutral-500 dark:text-neutral-400"}`}
      >
        {showCount ? `${text.length}/${MAX_QUESTION_CHARS}` : ""}
      </p>
    </form>
  );
}
