import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Composer } from "./Composer";

const box = () => screen.getByRole("textbox", { name: /your question/i });
const send = () => screen.getByRole("button", { name: "Send question" });

describe("Composer", () => {
  it("is disabled until there is text", async () => {
    render(<Composer onSend={vi.fn()} disabled={false} />);
    expect(send()).toBeDisabled();
    await userEvent.type(box(), "   ");
    expect(send()).toBeDisabled();
    await userEvent.type(box(), "hello");
    expect(send()).toBeEnabled();
  });

  it("sends trimmed text on Enter and clears the box", async () => {
    const onSend = vi.fn();
    render(<Composer onSend={onSend} disabled={false} />);
    await userEvent.type(box(), "  When is probation?  {Enter}");
    expect(onSend).toHaveBeenCalledExactlyOnceWith("When is probation?");
    expect(box()).toHaveValue("");
  });

  it("Shift+Enter inserts a new line instead of sending", async () => {
    const onSend = vi.fn();
    render(<Composer onSend={onSend} disabled={false} />);
    await userEvent.type(box(), "line one{Shift>}{Enter}{/Shift}line two");
    expect(onSend).not.toHaveBeenCalled();
    expect(box()).toHaveValue("line one\nline two");
  });

  it("does not send while disabled (a request is in flight)", async () => {
    const onSend = vi.fn();
    render(<Composer onSend={onSend} disabled />);
    await userEvent.type(box(), "question{Enter}");
    expect(onSend).not.toHaveBeenCalled();
    expect(send()).toBeDisabled();
  });

  it("blocks questions over the 500 character limit and shows the count", async () => {
    const onSend = vi.fn();
    render(<Composer onSend={onSend} disabled={false} />);
    await userEvent.click(box());
    await userEvent.paste("x".repeat(501));
    expect(send()).toBeDisabled();
    expect(screen.getByText("501/500")).toBeInTheDocument();
    await userEvent.keyboard("{Enter}");
    expect(onSend).not.toHaveBeenCalled();
  });
});
