// Guards the black-and-white design: no hued Tailwind color utilities may creep back into the UI.
// Only black, white and the neutral gray scale are allowed (notices differ by border style, not hue).

const files = import.meta.glob(["./**/*.tsx", "./**/*.css", "../index.html"], {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

const HUES = "slate|gray|zinc|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose";
const HUED_UTILITY = new RegExp(`\\b(?:[a-z-]+:)*(?:bg|text|border|ring|outline|fill|stroke|from|to|via|divide|decoration|accent|caret|shadow)-(?:${HUES})-\\d{2,3}\\b`);
const sources = Object.entries(files).filter(([path]) => !/\.test\./.test(path));

describe("black and white theme", () => {
  it("scans the real UI sources", () => {
    expect(sources.length).toBeGreaterThanOrEqual(8);
    expect(sources.some(([p]) => p.endsWith("App.tsx"))).toBe(true);
  });

  it.each(sources)("%s uses no hued color utilities", (path, text) => {
    const hits = text.split("\n").filter((l) => HUED_UTILITY.test(l));
    expect(hits, `${path}: ${hits[0]?.trim()}`).toEqual([]);
  });

  it("the favicon is black, not a brand color", () => {
    const html = files["../index.html"];
    expect(html).toContain("fill='%23000000'");
  });
});
