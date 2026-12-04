import { ApiError, fetchSources, sendChat, sendFeedback } from "./api";
import { answer, json, mockApi, SOURCES } from "./test/fixtures";

const REQ = { question: "q", session_id: null, universities: null, level: null } as const;

describe("api client", () => {
  it("posts the chat request as JSON to /api/chat and returns the parsed response", async () => {
    const api = mockApi({ "/api/chat": () => json(answer()) });
    const res = await sendChat({ ...REQ, question: "When is probation?", universities: ["nust"], level: "ug" });
    expect(res.message_id).toBe(7);
    expect(api.to("/api/chat")[0].body).toEqual({ question: "When is probation?", session_id: null, universities: ["nust"], level: "ug" });
    const init = api.fn.mock.calls[0][1] as RequestInit;
    expect(init.method).toBe("POST");
    expect((init.headers as Record<string, string>)["Content-Type"]).toBe("application/json");
  });

  it("maps 429 to a friendly rate-limit message", async () => {
    mockApi({ "/api/chat": () => json({ detail: "Too many requests." }, 429) });
    await expect(sendChat(REQ)).rejects.toMatchObject({ status: 429, message: expect.stringContaining("too quickly") });
  });

  it("surfaces the server's validation message for 422", async () => {
    mockApi({ "/api/chat": () => json({ detail: "Question is too long (max 500 characters)." }, 422) });
    await expect(sendChat(REQ)).rejects.toMatchObject({ status: 422, message: "Question is too long (max 500 characters)." });
  });

  it("uses a generic message for pydantic's array-shaped 422 detail", async () => {
    mockApi({ "/api/chat": () => json({ detail: [{ loc: ["body", "level"], msg: "bad" }] }, 422) });
    await expect(sendChat(REQ)).rejects.toMatchObject({ status: 422, message: expect.stringContaining("couldn't be processed") });
  });

  it("never shows server internals for 5xx", async () => {
    mockApi({ "/api/chat": () => new Response("Traceback: secret /srv/app.py sk-123", { status: 500 }) });
    const err = await sendChat(REQ).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err.message).not.toMatch(/Traceback|secret|sk-/);
    expect(err.message).toMatch(/Something went wrong/);
  });

  it("reports an unreachable server as status 0", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    await expect(sendChat(REQ)).rejects.toMatchObject({ status: 0, message: expect.stringContaining("Can't reach the server") });
  });

  it("sends feedback with the message id and rating", async () => {
    const api = mockApi({ "/api/feedback": () => json({ id: 1 }, 201) });
    await sendFeedback(7, -1);
    expect(api.to("/api/feedback")[0].body).toEqual({ message_id: 7, rating: -1 });
  });

  it("fetches the active sources", async () => {
    mockApi({ "/api/sources": () => json(SOURCES) });
    expect(await fetchSources()).toHaveLength(2);
  });

  it("only ever calls relative /api paths (no hard-coded hosts or keys in the bundle)", async () => {
    const api = mockApi({ "/api/chat": () => json(answer()), "/api/sources": () => json(SOURCES) });
    await sendChat(REQ);
    await fetchSources();
    expect(api.calls.every((c) => c.path.startsWith("/api/"))).toBe(true);
  });
});
