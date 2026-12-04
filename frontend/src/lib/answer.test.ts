import { formatPages, parseAnswer, splitMarkers } from "./answer";

describe("splitMarkers", () => {
  it("splits text and [n] markers in order", () => {
    expect(splitMarkers("Rule applies [1] and also this [2][3].")).toEqual([
      { kind: "text", text: "Rule applies " },
      { kind: "cite", n: 1 },
      { kind: "text", text: " and also this " },
      { kind: "cite", n: 2 },
      { kind: "cite", n: 3 },
      { kind: "text", text: "." },
    ]);
  });
  it("leaves text without markers alone, and ignores non-numeric brackets", () => {
    expect(splitMarkers("No markers [here] at all")).toEqual([{ kind: "text", text: "No markers [here] at all" }]);
  });
});

describe("parseAnswer", () => {
  it("recognises headings, bullets and paragraphs", () => {
    const blocks = parseAnswer("NUST (UG):\n- First point [1].\n• Second point [2].\nA plain sentence [1].\n\n");
    expect(blocks.map((b) => b.type)).toEqual(["heading", "bullet", "bullet", "paragraph"]);
    expect(blocks[1].parts[0]).toEqual({ kind: "text", text: "First point " });
  });
  it("is not confused by repeated calls (no stateful regex)", () => {
    const text = "Heading:\nA claim [1]:\nAnother:";
    expect(parseAnswer(text).map((b) => b.type)).toEqual(["heading", "paragraph", "heading"]);
    expect(parseAnswer(text).map((b) => b.type)).toEqual(["heading", "paragraph", "heading"]);
  });
  it("does not treat a long colon-terminated sentence as a heading", () => {
    expect(parseAnswer(`${"word ".repeat(30)}follows:`)[0].type).toBe("paragraph");
  });
});

describe("formatPages", () => {
  it("formats single pages and ranges", () => {
    expect(formatPages("19")).toBe("page 19");
    expect(formatPages("19-20")).toBe("pages 19–20");
    expect(formatPages(null)).toBeNull();
  });
});
