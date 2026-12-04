// Turns the model's plain-text answer into renderable blocks, with [n] markers as citation parts.

export type Part = { kind: "text"; text: string } | { kind: "cite"; n: number };

export interface Block {
  type: "heading" | "bullet" | "paragraph";
  parts: Part[];
}

const MARKER = /\[(\d+)\]/g; // used only via matchAll (which clones it), never .test()
const HAS_MARKER = /\[\d+\]/;

export function splitMarkers(text: string): Part[] {
  const parts: Part[] = [];
  let last = 0;
  for (const m of text.matchAll(MARKER)) {
    if (m.index > last) parts.push({ kind: "text", text: text.slice(last, m.index) });
    parts.push({ kind: "cite", n: Number(m[1]) });
    last = m.index + m[0].length;
  }
  if (last < text.length) parts.push({ kind: "text", text: text.slice(last) });
  return parts;
}

export function parseAnswer(answer: string): Block[] {
  const blocks: Block[] = [];
  for (const raw of answer.split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    const bullet = /^(?:[-*•])\s+(.*)$/.exec(line);
    if (bullet) {
      blocks.push({ type: "bullet", parts: splitMarkers(bullet[1]) });
    } else if (line.endsWith(":") && line.length <= 100 && !HAS_MARKER.test(line)) {
      blocks.push({ type: "heading", parts: splitMarkers(line) });
    } else {
      blocks.push({ type: "paragraph", parts: splitMarkers(line) });
    }
  }
  return blocks;
}

/** "19" -> "page 19", "19-20" -> "pages 19–20" */
export function formatPages(pages: string | null): string | null {
  if (!pages) return null;
  return pages.includes("-") ? `pages ${pages.replace("-", "–")}` : `page ${pages}`;
}

export const LEVEL_LABEL: Record<string, string> = { ug: "Undergraduate", pg: "Postgraduate" };
