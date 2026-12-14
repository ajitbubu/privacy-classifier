import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import "../ds";
import { SCAN_STATES } from "../status/badges";
import DevComponents from "./DevComponents";

describe("/dev/components", () => {
  it("shows every scan state with its label, every category tile and the chart", () => {
    render(<DevComponents />);
    for (const spec of Object.values(SCAN_STATES)) expect(screen.getAllByText(spec.label).length).toBeGreaterThan(0);
    for (const state of ["draft", "queued", "running", "pausing", "paused", "completed", "stopped", "failed"]) {
      expect(screen.getByText(state, { selector: "code" })).toBeTruthy();
    }
    expect(screen.getByRole("img", { name: "Credentials: 11,500 of 17,500 redacted" })).toBeTruthy();
    expect(screen.getByRole("img", { name: "Nothing found: 0 of 0 redacted" })).toBeTruthy();
    expect(screen.getAllByRole("group", { name: /^Found and redacted by week/ })).toHaveLength(2);  // web W118
  });
});
