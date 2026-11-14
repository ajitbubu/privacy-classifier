/**
 * Style previews built from catalog masked examples (design 7B). They mirror
 * the backend writers (src/pii_app/redact.py `mask`) exactly, and never show a
 * value: the input is already a masked example. For Partial Mask, a "·" marks
 * a character that stays visible in the real output.
 */
import type { DataType, Style } from "./api/types";

export const STYLE_NAMES: Record<Style, string> = {
  blackout: "Black Out", asterisks: "Asterisks", label: "Label", partial: "Partial Mask",
};

export const STYLE_HOW: Record<Style, { short: string; how: string }> = {
  blackout: { short: "Solid bars. Nothing underneath can be read or copied.",
              how: "Each value becomes solid bars, one per character. The original text is " +
                   "removed from the file, not just covered." },
  asterisks: { short: "Replaces each character with an asterisk.",
               how: "Each character becomes *, so the mask is as long as the value was." },
  label: { short: "Swaps the value for the name of its data type.",
           how: "Each value becomes its data type in upper case and square brackets, " +
                "for example [EMAIL ADDRESS]." },
  partial: { short: "Keeps a few characters so people can still match records.",
             how: "Values with 8 or more letters and digits keep their last 4; shorter values " +
                  "are fully masked. Spaces, dots, dashes and @ stay so the shape is recognisable." },
};

const KEEP = 4;
const MIN = 8;

/** The backend's partial rule, applied to a masked example: "·" = kept. */
function partialShape(example: string): string {
  const isChar = (ch: string) => ch === "*" || /[\p{L}\p{N}]/u.test(ch);
  const total = [...example].filter(isChar).length;
  const keep = total >= MIN ? KEEP : 0;
  let seen = 0;
  return [...example].map((ch) => {
    if (!isChar(ch)) return ch;
    seen += 1;
    return seen > total - keep ? (ch === "*" ? "·" : ch) : "*";
  }).join("");
}

export function sample(style: Style, type: Pick<DataType, "masked_example" | "label">): string {
  const example = type.masked_example;
  if (style === "blackout") return "█".repeat([...example].length);
  if (style === "asterisks") return "*".repeat([...example].length);
  if (style === "label") return `[${type.label}]`;
  return partialShape(example);
}

/** The example sentence's types: person, phone, email if available. */
export function exampleTypes(types: DataType[], selected: string[]): DataType[] {
  const preferred = ["PERSON", "PHONE", "EMAIL"].map((id) => types.find((t) => t.id === id))
    .filter((t): t is DataType => !!t && selected.includes(t.id));
  const rest = types.filter((t) => selected.includes(t.id) && !preferred.includes(t));
  return [...preferred, ...rest].slice(0, 3);
}
