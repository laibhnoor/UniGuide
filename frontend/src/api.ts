// Typed client for the UniGuide backend. These types mirror app/rag/schemas.py.
// The browser only ever talks to /api (proxied in dev); no keys or secrets live in the frontend.

export type Level = "ug" | "pg";

export interface Citation {
  number: number;
  chunk_id: string;
  university: string;
  level: string;
  document: string;
  version: string;
  effective_date: string | null;
  chapter: string | null;
  annex: string | null;
  section: string;
  pages: string | null; // printed page(s), as the student sees them in the handbook
  pdf_pages: string;
  quotes: string[];
  excerpt: string;
}

export type NoticeKind = "missing_source" | "version_conflict" | "not_covered" | "removed_unverified" | "sources";

export interface Notice {
  kind: NoticeKind;
  message: string;
  details: Record<string, unknown>;
}

export type AbstainReason = "no_sources" | "low_relevance" | "not_in_handbook" | "unverifiable" | "generation_failed";

export interface ChatResponse {
  session_id: string;
  message_id: number;
  answer: string;
  abstained: boolean;
  abstain_reason: AbstainReason | null;
  citations: Citation[];
  notices: Notice[];
  standalone_question: string | null;
}

export interface Source {
  university: string;
  university_name: string;
  level: string;
  title: string;
  version: string;
  effective_date: string | null;
  pages: number;
}

export interface ChatRequest {
  question: string;
  session_id: string | null;
  universities: string[] | null;
  level: Level | null;
}

export const MAX_QUESTION_CHARS = 500; // matches the backend default (MAX_QUESTION_CHARS)

/** An error with a message that is safe to show to students. status 0 = could not reach the server. */
export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

const BASE: string = import.meta.env.VITE_API_BASE ?? "";

function friendly(status: number, detail: unknown): string {
  if (status === 429) return "You're sending questions too quickly. Please wait a minute and try again.";
  if (status === 422) {
    if (typeof detail === "string") return detail; // e.g. "Question is too long (max 500 characters)."
    return "That question couldn't be processed. Please check it and try again.";
  }
  if (status >= 500) return "Something went wrong on our side. Please try again in a moment.";
  return typeof detail === "string" ? detail : "The request failed. Please try again.";
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    });
  } catch {
    throw new ApiError(0, "Can't reach the server. Check your connection and try again.");
  }
  if (!res.ok) {
    let detail: unknown;
    try {
      detail = (await res.json()).detail;
    } catch {
      /* non-JSON error body */
    }
    throw new ApiError(res.status, friendly(res.status, detail));
  }
  return (await res.json()) as T;
}

export const sendChat = (body: ChatRequest, signal?: AbortSignal) =>
  request<ChatResponse>("/api/chat", { method: "POST", body: JSON.stringify(body), signal });

export const sendFeedback = (messageId: number, rating: 1 | -1) =>
  request<{ id: number }>("/api/feedback", {
    method: "POST",
    body: JSON.stringify({ message_id: messageId, rating }),
  });

export const fetchSources = () => request<Source[]>("/api/sources");
