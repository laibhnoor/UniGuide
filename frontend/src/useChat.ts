import { useCallback, useRef, useState } from "react";
import { ApiError, sendChat, type ChatResponse, type Level } from "./api";

export interface Filters {
  universities: string[]; // empty = let the backend decide / search all
  level: Level | null; // null = both levels
}

export type Message =
  | { id: number; role: "user"; text: string }
  | { id: number; role: "assistant"; response: ChatResponse }
  | { id: number; role: "error"; text: string; retry: string };

export function useChat(getFilters: () => Filters) {
  const [messages, setMessages] = useState<Message[]>([]);
  const [loading, setLoading] = useState(false);
  const sessionId = useRef<string | null>(null);
  const nextId = useRef(1);
  const generation = useRef(0); // bumped by reset() so late responses from an old chat are ignored
  const busy = useRef(false);

  const send = useCallback(
    async (raw: string) => {
      const question = raw.trim();
      if (!question || busy.current) return;
      busy.current = true;
      const gen = generation.current;
      setMessages((m) => [...m.filter((x) => x.role !== "error"), { id: nextId.current++, role: "user", text: question }]);
      setLoading(true);
      const { universities, level } = getFilters();
      try {
        const response = await sendChat({
          question,
          session_id: sessionId.current,
          universities: universities.length ? universities : null,
          level,
        });
        if (gen !== generation.current) return;
        sessionId.current = response.session_id;
        setMessages((m) => [...m, { id: nextId.current++, role: "assistant", response }]);
      } catch (e) {
        if (gen !== generation.current) return;
        const text = e instanceof ApiError ? e.message : "Something went wrong. Please try again.";
        setMessages((m) => [...m, { id: nextId.current++, role: "error", text, retry: question }]);
      } finally {
        // Only the current chat's request may release the lock; a stale request must not unlock a newer one.
        if (gen === generation.current) {
          setLoading(false);
          busy.current = false;
        }
      }
    },
    [getFilters],
  );

  const reset = useCallback(() => {
    generation.current += 1;
    sessionId.current = null;
    busy.current = false;
    setMessages([]);
    setLoading(false);
  }, []);

  return { messages, loading, send, reset };
}
