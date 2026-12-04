import type { Level } from "../api";

interface Props {
  level: Level | null;
  onLevel: (l: Level | null) => void;
}

const LEVELS: { value: Level | null; label: string }[] = [
  { value: null, label: "Both" },
  { value: "ug", label: "Undergraduate" },
  { value: "pg", label: "Postgraduate" },
];

export function FilterBar({ level, onLevel }: Props) {
  return (
    <div className="mx-auto flex w-full max-w-3xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-2 text-sm">
      <div className="flex items-center gap-2">
        <span className="text-neutral-500 dark:text-neutral-400">University</span>
        <span className="rounded-full bg-black px-3 py-1 font-medium text-white dark:bg-white dark:text-black">NUST</span>
      </div>

      <div className="flex items-center gap-2" role="radiogroup" aria-label="Academic level">
        <span className="text-neutral-500 dark:text-neutral-400">Level</span>
        <div className="inline-flex rounded-lg border border-neutral-300 bg-white p-0.5 dark:border-neutral-700 dark:bg-black">
          {LEVELS.map((l) => {
            const on = level === l.value;
            return (
              <button
                key={l.label}
                type="button"
                role="radio"
                aria-checked={on}
                onClick={() => onLevel(l.value)}
                className={`rounded-md px-3 py-1 transition focus-visible:outline-2 focus-visible:outline-black dark:focus-visible:outline-white ${
                  on
                    ? "bg-black font-medium text-white dark:bg-white dark:text-black"
                    : "text-neutral-700 hover:bg-neutral-100 dark:text-neutral-200 dark:hover:bg-neutral-900"
                }`}
              >
                {l.label}
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
