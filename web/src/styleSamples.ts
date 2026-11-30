/**
 * Style previews built from catalog masked examples (ui design 7B). They mirror
 * the backend writers (src/pii_app/transform/redact.py `mask`) exactly, and never show a
 * value: the input is already a masked example. For Partial Mask, a "·" marks
 * a character that stays visible in the real output.
 *
 * gap T26b: Hash and Pseudonymize depend on the value and a key the browser never has,
 * so their examples are illustrative codes (EXAMPLE_HASH), not what the file will hold.
 * Generalize shows a typical coarser value per type. web K1: examples are shapes (every
 * character masked) and Preview shows these styles as their label, never output made from a value.
 */
import type { DataType, Limits, Style, StyleOptions } from "./api/types";

/** The backend's defaults (redact.DEFAULT_OPTIONS). */
export const DEFAULT_STYLE_OPTIONS: StyleOptions = {
  asterisk_char: "*", asterisk_fixed: false, label_brackets: "square", label_case: "upper",
  partial_keep: 4, partial_side: "end", label_text: {}, label_numbered: false, partial_names: false,
};
/** What a label's own text may hold (backend: redact.LABEL_TEXT), as it is typed. */
export const cleanLabelText = (text: string) =>
  text.replace(/[^A-Za-z0-9 _-]/g, "").replace(/^[ _-]+/, "").slice(0, 40);
const FIXED_LENGTH = 8;  // redact.FIXED_LENGTH (web K17, W9)
const BRACKETS = { square: ["[", "]"], angle: ["<", ">"], curly: ["{{", "}}"] } as const;

/** Python's str.title(): a letter is upper case after a non-letter, else lower. */
const titleCase = (text: string) =>
  text.toLowerCase().replace(/(^|[^\p{L}])(\p{L})/gu, (_m, before: string, letter: string) =>
    before + letter.toUpperCase());

/** Every style, in the order pages offer them. */
export const STYLES: Style[] = ["blackout", "asterisks", "label", "partial", "generalize", "pseudonymize",
  "tokenize", "hash"];
/** Styles that need something only the server has: the pseudonym key
 *  (backend: redact.KEYED_STYLES) or the vault (redact.VAULT_STYLES, gap T26c). */
export const KEYED_STYLES: Style[] = ["pseudonymize", "tokenize", "hash"];

/** gap T26b: the styles to offer: what the server says it can write, else every style
 *  that needs no key. */
export function availableStyles(limits: Limits | null | undefined): Style[] {
  const allowed = limits?.styles;
  return STYLES.filter((s) => (allowed ? allowed.includes(s) : !KEYED_STYLES.includes(s)));
}

export const STYLE_NAMES: Record<Style, string> = {
  blackout: "Black Out", asterisks: "Asterisks", label: "Label", partial: "Partial Mask",
  generalize: "Generalize", pseudonymize: "Pseudonymize", tokenize: "Tokenize", hash: "Hash",
};

export const STYLE_HOW: Record<Style, { short: string; how: string }> = {
  blackout: { short: "Solid bars. Nothing underneath can be read or copied.",
              how: "Each value becomes solid bars, one per character. The original text is " +
                   "removed from the file, not just covered." },
  asterisks: { short: "Replaces each character with an asterisk.",
               how: "Each character becomes the asterisk character you choose. By default the mask " +
                    "is as long as the value was; a fixed length hides how long it was." },
  label: { short: "Swaps the value for the name of its data type.",
           how: "Each value becomes its data type in brackets, for example [EMAIL ADDRESS]. " +
                "You can change the brackets and the case." },
  partial: { short: "Keeps a few characters so people can still match records.",
             how: "A value keeps a few letters and digits (4 at the end by default) when at least " +
                  "as many are masked; shorter values are fully masked. Spaces, dots, dashes and @ " +
                  "stay so the shape is recognisable." },
  generalize: { short: "Keeps a coarser value: the year, an age range, an area.",
                how: "Dates keep only the year, ages become a ten-year range, postal codes keep their " +
                     "first three characters and IP addresses their network. Other data types get " +
                     "their label. Preview shows the label; the redacted copy holds the coarser value." },
  pseudonymize: { short: "The label with a code that is the same for the same value everywhere.",
                  how: "Each value becomes its label with a 12-character code, for example " +
                       "[PERSON 7F3A9C21B04D]. The same value gets the same code in every file and scan, " +
                       "so records can still be joined. This is pseudonymous, not anonymous: anyone with " +
                       "the server's key can check a guessed value. The codes shown here are examples." },
  tokenize: { short: "The label with a token that someone allowed can turn back into the value.",
              how: "Each value becomes its label with a token, for example [PERSON tok_7Q2M…]. The " +
                   "value is kept, encrypted, in the server's vault, and the same value gets the same " +
                   "token. Only people given the detokenize permission can get a value back, one " +
                   "recorded request at a time. Tokens expire after the vault's retention period. " +
                   "The tokens shown here are examples." },
  hash: { short: "A 16-character code that is the same for the same value everywhere.",
          how: "Each value becomes a 16-character code made with the server's secret key. The same " +
               "value gets the same code in every file and scan. This is pseudonymous, not " +
               "anonymous: anyone with the key can check a guessed value. The codes shown here are " +
               "examples." },
};

/** An illustrative vault token (gap T26c): the real one is random, made at redaction. */
export const EXAMPLE_TOKEN = "tok_7Q2MXF4KD3";
/** An illustrative code: the real one depends on the value and the server's key. */
export const EXAMPLE_HASH = "5f1c9a20e7b3d846";
/** Typical generalized values (backend: redact.GENERALIZED); other types get the label. */
const GENERALIZED_EXAMPLE: Record<string, string> = {
  DATE_OF_BIRTH: "1985", PRIVATE_DATE: "2019", AGE: "30-39", POSTAL_CODE: "560***",
  IP_ADDRESS: "192.168.1.0",
};

/** The backend's partial rule, applied to a masked example: "·" = kept. Characters
 *  are kept only when at least as many are masked as stay visible. web K1: an example is a
 *  shape, so a kept position is always shown as "·", never as a character. */
/** Person-name types (backend: redact.NAME_TYPES, gap T75). */
export const NAME_TYPES = new Set(["PERSON", "FIRST_NAME", "MIDDLE_NAME", "LAST_NAME"]);
const PARTIAL_MAX = 6;  // redact.PARTIAL_KEEP_RANGE's top: what a partial mask may show

/** gap T75 (backend: redact._initials): each word's first character kept, when at least as
 *  many are masked and no more than PARTIAL_MAX show; on a shape, a kept one is "·". */
function initialsShape(example: string): string {
  const inWord = (ch: string) => ch === "*" || ch === "X" || /[\p{L}\p{N}\p{M}]/u.test(ch);
  const isChar = (ch: string) => ch === "*" || ch === "X" || /[\p{L}\p{N}]/u.test(ch);
  let shown = 0, hidden = 0, start = true;
  const out = [...example].map((ch) => {
    if (!inWord(ch)) { start = true; return ch; }
    if (start && isChar(ch)) { start = false; shown += 1; return "·"; }
    if (isChar(ch)) hidden += 1;
    return "*";
  });
  if (shown > 0 && shown <= PARTIAL_MAX && hidden >= shown) return out.join("");
  return [...example].map((ch) => (inWord(ch) ? "*" : ch)).join("");
}

function partialShape(example: string, options: StyleOptions): string {
  const isChar = (ch: string) => ch === "*" || ch === "X" || /[\p{L}\p{N}]/u.test(ch);
  const total = [...example].filter(isChar).length;
  const keep = total >= 2 * options.partial_keep ? options.partial_keep : 0;
  let seen = 0;
  return [...example].map((ch) => {
    if (!isChar(ch)) return ch;
    seen += 1;
    const visible = options.partial_side === "start" ? seen <= keep : seen > total - keep;
    return visible ? "·" : "*";
  }).join("");
}

// PRD X8: live example
export function sample(style: Style, type: Pick<DataType, "masked_example" | "label"> & { id?: string },
                       options: StyleOptions = DEFAULT_STYLE_OPTIONS): string {
  const example = type.masked_example;
  if (style === "blackout") return "█".repeat([...example].length);
  if (style === "asterisks") {
    return options.asterisk_char.repeat(options.asterisk_fixed ? FIXED_LENGTH : [...example].length);
  }
  // An example can only show one value, so a numbered label shows number 1.
  if (style === "label") return labelOf(type, options, options.label_numbered ? " 1" : "");
  if (style === "hash") return EXAMPLE_HASH;
  if (style === "pseudonymize") return labelOf(type, options, ` ${EXAMPLE_HASH.slice(0, 12).toUpperCase()}`);
  if (style === "tokenize") return labelOf(type, options, ` ${EXAMPLE_TOKEN}`);
  if (style === "generalize") {
    return (type.id && GENERALIZED_EXAMPLE[type.id]) || labelOf(type, options, "");
  }
  if (options.partial_names && type.id && NAME_TYPES.has(type.id)) return initialsShape(example);
  return partialShape(example, options);
}

function labelOf(type: Pick<DataType, "label"> & { id?: string }, options: StyleOptions,
                 suffix: string): string {
  const [open, close] = BRACKETS[options.label_brackets];
  const own = type.id === undefined ? undefined : options.label_text[type.id];
  if (own) return `${open}${own}${suffix}${close}`;  // written as typed
  return `${open}${options.label_case === "title" ? titleCase(type.label) : type.label}${suffix}${close}`;
}

/** The options that differ from the defaults, in words (Configuration Used). */
export function optionsSummary(options: StyleOptions | undefined): string[] {
  if (!options) return [];
  const d = DEFAULT_STYLE_OPTIONS;
  const out: string[] = [];
  if (options.asterisk_char !== d.asterisk_char) out.push(`asterisks written as ${options.asterisk_char}`);
  if (options.asterisk_fixed) out.push(`asterisk masks always ${FIXED_LENGTH} characters`);
  if (options.label_brackets !== d.label_brackets) {
    out.push(`labels in ${BRACKETS[options.label_brackets].join(" ")}`);
  }
  if (options.label_case !== d.label_case) out.push("labels in Title Case");
  if (options.partial_keep !== d.partial_keep || options.partial_side !== d.partial_side) {
    out.push(`partial mask keeps ${options.partial_keep} at the ${options.partial_side}`);
  }
  if (options.label_numbered) out.push("labels numbered per value");
  if (options.partial_names) out.push("partial mask keeps the first letter of names");
  const own = Object.keys(options.label_text ?? {}).length;
  if (own > 0) out.push(`own label text for ${own} data ${own === 1 ? "type" : "types"}`);
  return out;
}

/** The example sentence's types: person, phone, email if available. */
export function exampleTypes(types: DataType[], selected: string[]): DataType[] {
  const preferred = ["PERSON", "PHONE", "EMAIL"].map((id) => types.find((t) => t.id === id))
    .filter((t): t is DataType => !!t && selected.includes(t.id));
  const rest = types.filter((t) => selected.includes(t.id) && !preferred.includes(t));
  return [...preferred, ...rest].slice(0, 3);
}
