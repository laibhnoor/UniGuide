import type { Theme } from "../useTheme";
import { MoonIcon, SunIcon } from "./Icons";

interface Props {
  theme: Theme;
  onToggle: () => void;
}

export function ThemeToggle({ theme, onToggle }: Props) {
  const toDark = theme === "light";
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-label={toDark ? "Switch to dark theme" : "Switch to light theme"}
      title={toDark ? "Dark theme" : "Light theme"}
      className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-neutral-400 hover:bg-neutral-100 focus-visible:outline-2 focus-visible:outline-black dark:border-neutral-600 dark:hover:bg-neutral-900 dark:focus-visible:outline-white"
    >
      {/* Shows what you will get: a moon in light mode, a sun in dark mode. */}
      {toDark ? <MoonIcon /> : <SunIcon />}
    </button>
  );
}
