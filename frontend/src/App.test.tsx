import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";
import { abstained, answer, json, mockApi, SOURCES } from "./test/fixtures";

const ask = async (text: string) => {
  await userEvent.type(screen.getByRole("textbox", { name: /your question/i }), `${text}{Enter}`);
};
const ready = () => screen.findByText("What would you like to know?");

function setup(chat: Parameters<typeof mockApi>[0]["/api/chat"], sources: Parameters<typeof mockApi>[0]["/api/sources"] = () => json(SOURCES)) {
  const api = mockApi({ "/api/sources": sources, "/api/chat": chat, "/api/feedback": () => json({ id: 1 }, 201) });
  render(<App />);
  return api;
}

describe("App", () => {
  describe("NUST-only header and clean footer", () => {
    it("shows NUST as the only university and offers no UOG anywhere", async () => {
      setup(() => json(answer()));
      await ready();
      expect(screen.getByText("NUST")).toBeInTheDocument();
      expect(screen.queryByText(/UOG/i)).not.toBeInTheDocument();
      expect(screen.queryByText(/Gujrat/i)).not.toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "NUST" })).not.toBeInTheDocument(); // a fixed label, not a toggle
    });

    it("does not show the keyboard hint, the 'based on' line or the disclaimer", async () => {
      setup(() => json(answer()));
      await ready();
      expect(screen.queryByText(/Shift\+Enter/)).not.toBeInTheDocument();
      expect(screen.queryByText(/Enter to send/)).not.toBeInTheDocument();
      expect(screen.queryByText(/Answers are based on/)).not.toBeInTheDocument();
      expect(screen.queryByText(/not an official source/i)).not.toBeInTheDocument();
      expect(screen.queryByText(/Confirm important decisions/i)).not.toBeInTheDocument();
    });
  });

  it("always scopes questions to NUST and sends the chosen level", async () => {
    const api = setup(() => json(answer()));
    await ready();
    await userEvent.click(screen.getByRole("radio", { name: "Undergraduate" }));
    await ask("What attendance do I need?");

    expect(await screen.findByRole("article", { name: "Source 1" })).toBeInTheDocument();
    expect(screen.getByText("What attendance do I need?")).toBeInTheDocument();
    expect(api.to("/api/chat")[0].body).toEqual({
      question: "What attendance do I need?",
      session_id: null,
      universities: ["nust"],
      level: "ug",
    });
  });

  it("sends level null when 'Both' is selected", async () => {
    const api = setup(() => json(answer()));
    await ready();
    await ask("Anything");
    await screen.findByRole("article", { name: "Source 1" });
    expect(api.to("/api/chat")[0].body).toMatchObject({ universities: ["nust"], level: null });
  });

  it("keeps the same session for follow-ups and starts fresh after New chat", async () => {
    const api = setup([
      () => json(answer({ session_id: "aaaa", message_id: 1 })),
      () => json(answer({ session_id: "aaaa", message_id: 2 })),
      () => json(answer({ session_id: "bbbb", message_id: 3 })),
    ]);
    await ready();
    await ask("first");
    await screen.findAllByRole("article", { name: "Source 1" });
    await ask("and for PG?");
    await waitFor(() => expect(api.to("/api/chat")).toHaveLength(2));
    expect(api.to("/api/chat")[0].body.session_id).toBeNull();
    expect(api.to("/api/chat")[1].body.session_id).toBe("aaaa");

    await userEvent.click(screen.getByRole("button", { name: /New chat/ }));
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
    expect(screen.getByText("What would you like to know?")).toBeInTheDocument();
    await ask("fresh start");
    await waitFor(() => expect(api.to("/api/chat")).toHaveLength(3));
    expect(api.to("/api/chat")[2].body.session_id).toBeNull();
  });

  it("shows a spinner while waiting and blocks a second send", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    const api = setup(async () => {
      await gate;
      return json(answer());
    });
    await ready();
    await ask("slow question");
    expect(await screen.findByRole("status")).toHaveTextContent(/Searching the handbooks/);
    expect(screen.getByRole("button", { name: "Send question" })).toBeDisabled();
    await ask("second while waiting");
    expect(api.to("/api/chat")).toHaveLength(1);
    release();
    await screen.findByRole("article", { name: "Source 1" });
    expect(screen.queryByText(/Searching the handbooks/)).not.toBeInTheDocument();
  });

  it("renders an honest 'not found' answer for abstentions", async () => {
    setup(() => json(abstained()));
    await ready();
    await ask("parking fee?");
    expect(await screen.findByRole("heading", { name: /Not found in the handbooks/ })).toBeInTheDocument();
  });

  it("shows a friendly error with a working 'Try again' for rate limits", async () => {
    const api = setup([() => json({ detail: "Too many requests." }, 429), () => json(answer())]);
    await ready();
    await ask("my question");
    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("too quickly");
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByRole("article", { name: "Source 1" });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(api.to("/api/chat").map((c) => c.body.question)).toEqual(["my question", "my question"]);
  });

  it("answers an example question when clicked, and offers only NUST examples", async () => {
    const api = setup(() => json(answer()));
    await userEvent.click(await screen.findByRole("button", { name: /When is a student placed on academic probation/ }));
    await screen.findByRole("article", { name: "Source 1" });
    expect(api.to("/api/chat")[0].body.question).toBe("When is a student placed on academic probation?");
  });

  it("warns when the server is unreachable but stays usable", async () => {
    setup(() => json(answer()), () => json({ detail: "x" }, 500));
    expect(await screen.findByText(/Can't reach the server right now/)).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: /your question/i })).toBeEnabled();
  });

  it("ignores a late response that arrives after New chat", async () => {
    let release!: () => void;
    const gate = new Promise<void>((r) => (release = r));
    setup(async () => {
      await gate;
      return json(answer());
    });
    await ready();
    await ask("old question");
    await screen.findByRole("status");
    await userEvent.click(screen.getByRole("button", { name: /New chat/ }));
    release();
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole("article")).not.toBeInTheDocument();
    expect(screen.getByText("What would you like to know?")).toBeInTheDocument();
  });
});
