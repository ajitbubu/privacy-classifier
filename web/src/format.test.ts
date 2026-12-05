import { describe, expect, it } from "vitest";

import { compact } from "./format";

// web W129: a chip's count, short from 10,000 up, never rounded up past what it is
describe("compact", () => {
  it("keeps small counts exact and shortens large ones by tenths, rounding down", () => {
    expect(compact(9_999)).toBe("9,999");
    expect(compact(243_400)).toBe("243K");  // whole from 100 of a unit
    expect(compact(12_345)).toBe("12.3K");
    expect(compact(999_950)).toBe("999K");
    expect(compact(1_415_335)).toBe("1.4M");
    expect(compact(12_000_000_000)).toBe("12B");
    expect(compact(0)).toBe("0");
  });
});
