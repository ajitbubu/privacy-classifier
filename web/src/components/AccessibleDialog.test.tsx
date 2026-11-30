import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";

import { AccessibleDialog } from "./AccessibleDialog";

describe("AccessibleDialog", () => {
  // web W88: a parent that holds a field's state re-renders on each keystroke with a new
  // onClose; focus stays in the field (it once jumped back to the autofocus button), and Escape
  // still calls the latest onClose.
  it("keeps focus in a field whose state the parent holds", async () => {
    let closed = 0;
    function Parent() {
      const [text, setText] = useState("");
      return (
        <AccessibleDialog open title="Pick" onClose={() => { closed += 1; setText(""); }}
          footer={<button type="button" data-autofocus>Cancel</button>}>
          <input aria-label="Search" value={text} onChange={(e) => setText(e.target.value)} />
        </AccessibleDialog>
      );
    }
    render(<Parent />);
    const user = userEvent.setup();
    expect(document.activeElement?.textContent).toBe("Cancel");  // opened: the autofocus button
    await user.click(screen.getByRole("textbox", { name: "Search" }));
    await user.keyboard("mongo");
    expect((screen.getByRole("textbox", { name: "Search" }) as HTMLInputElement).value).toBe("mongo");
    await user.keyboard("{Escape}");
    expect(closed).toBe(1);
  });
});
