import { vi } from "vitest";

/** jsdom has no matchMedia. This stub reports the given system theme and lets a test change it live. */
export function mockSystemTheme(initialDark: boolean) {
  let dark = initialDark;
  const listeners = new Set<() => void>();
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      get matches() {
        return query.includes("prefers-color-scheme: dark") ? dark : false;
      },
      media: query,
      addEventListener: (_: string, cb: () => void) => listeners.add(cb),
      removeEventListener: (_: string, cb: () => void) => listeners.delete(cb),
    })),
  );
  return {
    set(next: boolean) {
      dark = next;
      listeners.forEach((cb) => cb());
    },
    listenerCount: () => listeners.size,
  };
}
