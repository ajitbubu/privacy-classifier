import { describe, expect, it } from "vitest";

import { availableStyles, cleanLabelText, DEFAULT_STYLE_OPTIONS as D, exampleTypes, optionsSummary, sample, STYLES } from "./styleSamples";
import { CATALOG } from "./test/catalog";

const [person, phone] = CATALOG.data_types;

describe("style samples", () => {
  // gap T26b
  it("show the three newer styles without a value", () => {
    expect(sample("hash", phone)).toBe("5f1c9a20e7b3d846");
    expect(sample("pseudonymize", phone)).toBe("[PHONE NUMBER 5F1C9A20E7B3]");
    expect(sample("pseudonymize", phone, { ...D, label_brackets: "angle", label_case: "title", label_numbered: true }))
      .toBe("<Phone Number 5F1C9A20E7B3>");  // a code, never a number
    expect(sample("generalize", phone)).toBe("[PHONE NUMBER]");  // no coarser form: the label
    expect(sample("generalize", { id: "DATE_OF_BIRTH", label: "DATE OF BIRTH", masked_example: "**/**/****" })).toBe("1985");
    expect(sample("generalize", { id: "AGE", label: "AGE", masked_example: "**" })).toBe("30-39");
  });

  // gap T26c
  it("show an example token for Tokenize, never a value", () => {
    expect(sample("tokenize", phone)).toBe("[PHONE NUMBER tok_7Q2MXF4KD3]");
    expect(sample("tokenize", phone, { ...D, label_brackets: "angle", label_case: "title" }))
      .toBe("<Phone Number tok_7Q2MXF4KD3>");
    expect(availableStyles({ styles: ["label", "tokenize"] } as never)).toEqual(["label", "tokenize"]);
  });

  // gap T26b
  it("offer what the server can write, else every style without a key", () => {
    expect(STYLES).toEqual(["blackout", "asterisks", "label", "partial", "generalize", "pseudonymize",
      "tokenize", "hash"]);  // gap T26c: tokenize
    expect(availableStyles(null)).toEqual(["blackout", "asterisks", "label", "partial", "generalize"]);
    expect(availableStyles({ styles: ["hash", "label"] } as never)).toEqual(["label", "hash"]);
  });

  it("mirror the backend writers without showing a value", () => {
    expect(sample("blackout", person)).toBe("█".repeat(12));
    expect(sample("asterisks", person)).toBe("*".repeat(12));
    expect(sample("label", phone)).toBe("[PHONE NUMBER]");
    // web K1: the same positions as redact.mask("+91 98765 43210", "PHONE", "partial") keeps
    // (tests/unit/test_redact.py), shown as "·": no character of a value.
    expect(sample("partial", phone)).toBe("+** ***** *····");
    // Kept characters of a name are shown as "·", never invented.
    expect(sample("partial", person)).toBe("***** **····");
  });

  it("mirror the backend's style options", () => {
    // Each line matches redact.mask(...) with the same options in tests/unit/test_redact.py.
    expect(sample("asterisks", person, { ...D, asterisk_char: "X" })).toBe("X".repeat(12));
    expect(sample("asterisks", person, { ...D, asterisk_char: "#", asterisk_fixed: true })).toBe("########");  // web K17
    expect(sample("label", phone, { ...D, label_brackets: "angle" })).toBe("<PHONE NUMBER>");
    expect(sample("label", phone, { ...D, label_brackets: "curly", label_case: "title" }))
      .toBe("{{Phone Number}}");
    expect(sample("partial", phone, { ...D, partial_keep: 2 })).toBe("+** ***** ***··");
    // The example is a shape ("+XX XXXXX XXXXX"): kept positions show as "·".
    expect(sample("partial", phone, { ...D, partial_side: "start" })).toBe("+·· ··*** *****");
    // Kept only when at least as many are masked: 12 characters can keep 6, 11 cannot.
    expect(sample("partial", phone, { ...D, partial_keep: 6 })).toBe("+** ****· ·····");
    expect(sample("partial", person, { ...D, partial_keep: 6 })).toBe("***** ******");
    // Options of one style never change another.
    const every = { asterisk_char: "X", asterisk_fixed: true, label_brackets: "angle",
                    label_case: "title", partial_keep: 2, partial_side: "start", label_text: {}, label_numbered: false } as const;
    expect(sample("blackout", person, every)).toBe("█".repeat(12));
    for (const style of ["blackout", "asterisks", "label", "partial"] as const) {
      expect(sample(style, phone, D)).toBe(sample(style, phone));
    }
  });

  it("writes a data type's own label text as typed", () => {
    const options = { ...D, label_brackets: "angle" as const, label_case: "title" as const,
                      label_text: { PHONE: "TEL" } };
    expect(sample("label", phone, options)).toBe("<TEL>");          // not "Tel": as typed
    expect(sample("label", person, options)).toBe("<Person>");      // others keep their name
    expect(sample("asterisks", phone, options)).toBe(sample("asterisks", phone));
    // Only letters, digits, spaces, "_" and "-": nothing that reads as markup or a bracket.
    expect(cleanLabelText(" <b>Work</b> [email]_1-x ")).toBe("bWorkb email_1-x ");
    expect(cleanLabelText("x".repeat(50))).toHaveLength(40);
  });

  it("shows a numbered label with number 1", () => {
    // Matches redact.mask(..., "label", numbered options, 1) in tests/unit/test_redact.py.
    expect(sample("label", phone, { ...D, label_numbered: true })).toBe("[PHONE NUMBER 1]");
    expect(sample("label", phone, { ...D, label_numbered: true, label_brackets: "curly",
                                    label_text: { PHONE: "TEL" } })).toBe("{{TEL 1}}");
    expect(sample("asterisks", phone, { ...D, label_numbered: true })).toBe(sample("asterisks", phone));
  });

  it("builds the example sentence from selected types only", () => {
    expect(exampleTypes(CATALOG.data_types, ["EMAIL", "BANK_ACCOUNT"]).map((t) => t.id))
      .toEqual(["EMAIL", "BANK_ACCOUNT"]);
  });

  // gap T75: names keep each word's first letter (as redact._initials), only for name types
  it("keeps the first letter of names when asked, as the writer does", () => {
    const names = { ...D, partial_names: true };
    const person = { id: "PERSON", label: "PERSON", masked_example: "XXXXX XXXXXX" };
    expect(sample("partial", person, names)).toBe("·**** ·*****");
    expect(sample("partial", { ...person, masked_example: "X. XX" }, names)).toBe("*. **");  // too short
    expect(sample("partial", { ...person, masked_example: "X X X X X X X X" }, names)).toBe("* * * * * * * *");
    expect(sample("partial", person)).toBe("***** **····");  // off: the partial mask as before
    const phone = { id: "PHONE", label: "PHONE NUMBER", masked_example: "+XX XXXXX XXXXX" };
    expect(sample("partial", phone, names)).toBe(sample("partial", phone));
    expect(optionsSummary(names)).toContain("partial mask keeps the first letter of names");
  });
});
