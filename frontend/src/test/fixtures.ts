import { vi } from "vitest";
import type { ChatResponse, Citation, Source } from "../api";

export const citation = (over: Partial<Citation> = {}): Citation => ({
  number: 1,
  chunk_id: "nust-ug-fall-2026-entry:0027",
  university: "nust",
  level: "ug",
  document: "NUST Undergraduate Student Handbook",
  version: "Fall 2026 entry",
  effective_date: null,
  chapter: "Chapter 2: Scheme of Studies",
  annex: null,
  section: "Para 25. Award of F, I, & W Grades",
  pages: "15",
  pdf_pages: "19",
  quotes: ["attendance is less than 75%"],
  excerpt: "a. Award of Grade F. ... his/her attendance is less than 75%, and s/he shall be awarded XF grade.",
  ...over,
});

export const answer = (over: Partial<ChatResponse> = {}): ChatResponse => ({
  session_id: "11111111-1111-4111-8111-111111111111",
  message_id: 7,
  answer: "NUST (UG):\n- A student whose attendance is below 75% may not sit the final examination [1].",
  abstained: false,
  abstain_reason: null,
  citations: [citation()],
  notices: [],
  standalone_question: null,
  ...over,
});

export const abstained = (over: Partial<ChatResponse> = {}): ChatResponse =>
  answer({
    answer: "I couldn't find this in the handbooks available to me (NUST UG (Fall 2026 entry)).",
    abstained: true,
    abstain_reason: "low_relevance",
    citations: [],
    ...over,
  });

export const SOURCES: Source[] = [
  { university: "nust", university_name: "National University of Sciences and Technology", level: "ug", title: "NUST Undergraduate Student Handbook", version: "Fall 2026 entry", effective_date: null, pages: 122 },
  { university: "nust", university_name: "National University of Sciences and Technology", level: "pg", title: "NUST Postgraduate Student Handbook", version: "Fall 2026 entry", effective_date: null, pages: 104 },
];

export const json = (data: unknown, status = 200) =>
  new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });

type Handler = (body: any) => Response | Promise<Response>;

/** Replace fetch with a router. Handlers may be a function or an array consumed one call at a time. */
export function mockApi(routes: Record<string, Handler | Handler[]>) {
  const calls: { path: string; body: any }[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = String(input);
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ path, body });
    const h = routes[path];
    if (!h) throw new Error(`unhandled request: ${path}`);
    const handler = Array.isArray(h) ? h.shift() : h;
    if (!handler) throw new Error(`no more responses queued for ${path}`);
    return handler(body);
  });
  vi.stubGlobal("fetch", fn);
  return { calls, fn, to: (path: string) => calls.filter((c) => c.path === path) };
}
