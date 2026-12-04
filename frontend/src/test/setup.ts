import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  // Theme state lives outside React: reset it so tests cannot leak into each other.
  try {
    localStorage.clear();
  } catch {
    /* ignore */
  }
  document.documentElement.className = "";
});
