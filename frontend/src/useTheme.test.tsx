import { act, render, renderHook, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";
import { ThemeToggle } from "./components/ThemeToggle";
import { json, mockApi, SOURCES } from "./test/fixtures";
import { mockSystemTheme } from "./test/matchMedia";
import { THEME_KEY, useTheme } from "./useTheme";

const isDark = () => document.documentElement.classList.contains("dark");

describe("useTheme", () => {
  it("follows the system theme when nothing has been chosen (light)", () => {
    mockSystemTheme(false);
    const { result } = renderHook(() => useTheme());
    expect(result.current.theme).toBe("light");
    expect(isDark()).toBe(false);
  });

  it("follows the system theme when nothing has been chosen (dark)", () => {
    mockSystemTheme(true);
    const { result } = renderHook(() => useTheme());
    expect(result.current.theme).toBe("dark");
    expect(isDark()).toBe(true);
  });

  it("a saved choice beats the system theme", () => {
    mockSystemTheme(true);
    localStorage.setItem(THEME_KEY, "light");
    const { result } = renderHook(() => useTheme());
    expect(result.current.theme).toBe("light");
    expect(isDark()).toBe(false);
  });

  it("ignores a corrupt saved value", () => {
    mockSystemTheme(true);
    localStorage.setItem(THEME_KEY, "purple");
    expect(renderHook(() => useTheme()).result.current.theme).toBe("dark");
  });

  it("toggling flips the theme, updates <html> and remembers the choice", () => {
    mockSystemTheme(false);
    const { result } = renderHook(() => useTheme());
    act(() => result.current.toggle());
    expect(result.current.theme).toBe("dark");
    expect(isDark()).toBe(true);
    expect(localStorage.getItem(THEME_KEY)).toBe("dark");
    act(() => result.current.toggle());
    expect(result.current.theme).toBe("light");
    expect(isDark()).toBe(false);
    expect(localStorage.getItem(THEME_KEY)).toBe("light");
  });

  it("live-follows OS changes until the user chooses, then stops", () => {
    const sys = mockSystemTheme(false);
    const { result } = renderHook(() => useTheme());
    act(() => sys.set(true));
    expect(result.current.theme).toBe("dark");
    act(() => result.current.toggle()); // user picks light
    expect(result.current.theme).toBe("light");
    act(() => sys.set(true)); // OS changes again: the explicit choice must win
    expect(result.current.theme).toBe("light");
  });

  it("still works when storage is unavailable (not remembered, but applied)", () => {
    mockSystemTheme(false);
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("blocked");
    });
    const { result } = renderHook(() => useTheme());
    expect(result.current.theme).toBe("light");
    act(() => result.current.toggle());
    expect(result.current.theme).toBe("dark");
    expect(isDark()).toBe(true);
  });

  it("works where matchMedia does not exist at all (defaults to light)", () => {
    vi.stubGlobal("matchMedia", undefined);
    expect(renderHook(() => useTheme()).result.current.theme).toBe("light");
  });

  it("removes its media listener on unmount", () => {
    const sys = mockSystemTheme(false);
    const { unmount } = renderHook(() => useTheme());
    expect(sys.listenerCount()).toBe(1);
    unmount();
    expect(sys.listenerCount()).toBe(0);
  });
});

describe("ThemeToggle", () => {
  it("offers the action it will perform, with an accessible name", async () => {
    const onToggle = vi.fn();
    const { rerender } = render(<ThemeToggle theme="light" onToggle={onToggle} />);
    await userEvent.click(screen.getByRole("button", { name: "Switch to dark theme" }));
    expect(onToggle).toHaveBeenCalledOnce();
    rerender(<ThemeToggle theme="dark" onToggle={onToggle} />);
    expect(screen.getByRole("button", { name: "Switch to light theme" })).toBeInTheDocument();
  });
});

describe("theme switch in the app", () => {
  it("lives in the header, flips the whole page theme, and survives a reload", async () => {
    mockSystemTheme(false);
    mockApi({ "/api/sources": () => json(SOURCES) });
    const first = render(<App />);
    expect(isDark()).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Switch to dark theme" }));
    expect(isDark()).toBe(true);
    expect(screen.getByRole("button", { name: "Switch to light theme" })).toBeInTheDocument();

    first.unmount();
    document.documentElement.className = ""; // a fresh page load starts without the class...
    render(<App />); // ...and the saved choice restores it
    expect(isDark()).toBe(true);
  });
});
