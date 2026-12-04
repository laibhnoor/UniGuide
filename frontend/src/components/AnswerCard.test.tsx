import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AnswerCard } from "./AnswerCard";
import { abstained, answer, citation, json, mockApi } from "../test/fixtures";

describe("AnswerCard", () => {
  it("renders the answer with citation markers as buttons and a source card per citation", () => {
    render(<AnswerCard response={answer()} />);
    expect(screen.getByText("NUST (UG):")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Go to source 1" })).toBeInTheDocument();
    const src = screen.getByRole("article", { name: "Source 1" });
    expect(within(src).getByText(/NUST · Undergraduate/)).toBeInTheDocument();
    expect(within(src).getByText(/Fall 2026 entry/)).toBeInTheDocument();
    expect(within(src).getByText(/Chapter 2: Scheme of Studies · Para 25/)).toBeInTheDocument();
    expect(within(src).getByText(/page 15/)).toBeInTheDocument();
    expect(within(src).getByText(/PDF 19/)).toBeInTheDocument();
    expect(within(src).getByText("“attendance is less than 75%”")).toBeInTheDocument();
    expect(within(src).getByText("effective date not recorded")).toBeInTheDocument();
  });

  it("shows a page range and annex location correctly", () => {
    const c = citation({ pages: "19-20", pdf_pages: "23-24", chapter: null, annex: "Annex A", section: "Annex A" });
    render(<AnswerCard response={answer({ citations: [c], answer: "A rule [1]." })} />);
    expect(screen.getByText(/pages 19–20/)).toBeInTheDocument();
    expect(screen.getByText(/Annex A · Annex A/)).toBeInTheDocument();
  });

  it("clicking a marker highlights and scrolls to its source", async () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    render(<AnswerCard response={answer()} />);
    const src = screen.getByRole("article", { name: "Source 1" });
    expect(src).toHaveAttribute("data-active", "false");
    await userEvent.click(screen.getByRole("button", { name: "Go to source 1" }));
    expect(src).toHaveAttribute("data-active", "true");
    expect(scroll).toHaveBeenCalled();
  });

  it("never renders a marker that has no matching source", () => {
    render(<AnswerCard response={answer({ answer: "Real claim [1]. Phantom claim [9]." })} />);
    expect(screen.getAllByRole("button", { name: /Go to source/ })).toHaveLength(1);
    expect(screen.queryByText("9")).not.toBeInTheDocument();
  });

  it("lets the user expand the full passage", async () => {
    render(<AnswerCard response={answer()} />);
    const details = screen.getByText("Show full passage").closest("details")!;
    expect(details).not.toHaveAttribute("open");
    await userEvent.click(screen.getByText("Show full passage"));
    expect(details).toHaveAttribute("open");
    expect(screen.getByText(/shall be awarded XF grade/)).toBeInTheDocument();
  });

  it("renders an abstention distinctly: no sources section, no feedback buttons", () => {
    render(<AnswerCard response={abstained()} />);
    expect(screen.getByRole("heading", { name: /Not found in the handbooks/ })).toBeInTheDocument();
    expect(screen.getByText(/couldn't find this in the handbooks/)).toBeInTheDocument();
    expect(screen.queryByText("Sources")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Helpful" })).not.toBeInTheDocument();
  });

  describe("notices", () => {
    it("shows a missing-handbook notice and the sources line", () => {
      render(
        <AnswerCard
          response={answer({
            notices: [
              { kind: "missing_source", message: "No UOG (UG) handbook is available yet.", details: {} },
              { kind: "sources", message: "Based on: NUST UG handbook, Fall 2026 entry (effective date not recorded)", details: {} },
            ],
          })}
        />,
      );
      expect(screen.getByRole("note")).toHaveTextContent("No UOG (UG) handbook is available yet.");
      expect(screen.getByText(/Based on: NUST UG handbook/)).toBeInTheDocument();
    });

    it("lets the user compare two handbook versions side by side on a conflict", async () => {
      render(
        <AnswerCard
          response={answer({
            notices: [
              {
                kind: "version_conflict",
                message: "The older Fall 2025 entry handbook differs from the current Fall 2026 entry: threshold changed. The current version applies.",
                details: { current_excerpt: "CGPA below 2.00", older_excerpt: "CGPA below 1.80", current_version: "Fall 2026 entry", older_version: "Fall 2025 entry" },
              },
            ],
          })}
        />,
      );
      expect(screen.getByRole("note")).toHaveTextContent("The current version applies.");
      await userEvent.click(screen.getByText("Compare the two versions"));
      expect(screen.getByText("Current · Fall 2026 entry")).toBeInTheDocument();
      expect(screen.getByText("CGPA below 1.80")).toBeInTheDocument();
    });
  });

  describe("feedback", () => {
    it("sends a rating once and then thanks the user", async () => {
      const api = mockApi({ "/api/feedback": () => json({ id: 1 }, 201) });
      render(<AnswerCard response={answer()} />);
      await userEvent.click(screen.getByRole("button", { name: "Helpful" }));
      expect(await screen.findByRole("status")).toHaveTextContent("Thanks for the feedback.");
      expect(api.to("/api/feedback")).toHaveLength(1);
      expect(api.to("/api/feedback")[0].body).toEqual({ message_id: 7, rating: 1 });
      expect(screen.queryByRole("button", { name: "Not helpful" })).not.toBeInTheDocument();
    });

    it("tells the user when feedback fails and allows another try", async () => {
      const api = mockApi({ "/api/feedback": [() => json({ detail: "x" }, 500), () => json({ id: 2 }, 201)] });
      render(<AnswerCard response={answer()} />);
      await userEvent.click(screen.getByRole("button", { name: "Not helpful" }));
      expect(await screen.findByRole("alert")).toHaveTextContent("Couldn't send feedback");
      await userEvent.click(screen.getByRole("button", { name: "Not helpful" }));
      expect(await screen.findByRole("status")).toBeInTheDocument();
      expect(api.to("/api/feedback")).toHaveLength(2);
    });

    it("gives the two rating buttons distinct accessible names", () => {
      render(<AnswerCard response={answer()} />);
      expect(screen.getByRole("button", { name: "Helpful" })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: "Not helpful" })).toBeInTheDocument();
    });
  });
});
