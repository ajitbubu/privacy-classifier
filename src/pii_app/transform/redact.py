"""Redaction writers, keyed by file extension (ui eng D1, D15).

WRITERS is the single source for which file types can get a redacted copy;
GET /v1/limits derives its "redactable" list from it, so the UI never states a
capability the backend lacks.

A writer takes the original bytes and the approved spans, already merged so no
two overlap (RedactionService, ui eng D24), and returns the redacted bytes.
Positions are never found by searching for text: each span is the stored
canonical position (store.canonical_position) of an occurrence, mapped back to
the source through the same parse extraction used:

  TXT  loci "text" (whole file) or "txt/chars" (chunked): absolute offsets in
       the decoded text, so the span is replaced in place.
  CSV  locus "csv/row/<n>": offsets into the synthesized "Header: value" row
       segment; each must fall inside one cell's value (or one header cell whose
       text extraction kept as-is) or the file is refused, never half-masked.

Verification (ui eng D15), both must pass or no output is produced:
  1. positional: the output is parsed the same way and every span's new position
     holds exactly its masked form;
  2. re-scan (rescan()): detection over the output finds nothing that overlaps a
     masked position. Label tokens like [EMAIL ADDRESS] are not values: a finding
     wholly inside a masked position whose stored text has the style's shape
     (MASK_SHAPES) is about the mask (gap T38).

TXT and CSV are fully covered by extraction, so nothing is stripped and the
removal inventory is empty. Errors carry fixed codes only, never values.

Styles (gap T26a adds the last three before partial):
  blackout, asterisks, label, partial   PRD X1-X7
  hash          the first 16 hex characters of HMAC-SHA256(key, normalized value)
  pseudonymize  the label with 12 of those characters: [PERSON 7F3A9C21B04D]
  tokenize      the label with a vault token: [PERSON tok_...] (gap T26c); reversible only
                through the vault (transform/vault.py), one audited request at a time
  generalize    a coarser value where one is defined (GENERALIZED), else the label
hash and pseudonymize give the same output for the same value in every file and scan
while the key (PII_PSEUDONYM_KEY_FILE) is the same; without a key they are refused.
Their output is pseudonymous, not anonymous: equal values stay linkable.
"""

import bisect
import csv
import hashlib
import hmac
import io
import ipaddress
import json
import re
import unicodedata
import zipfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from functools import partial
from typing import Any, NamedTuple, Protocol

from ..audit.keys import PseudonymKey  # noqa: F401  (re-exported: the type of StyleOptions.key)
from ..audit.normalize import normalize
from ..audit.normalize import text as plain_text
from ..extract.core import _decode_text, csv_dialect, table_segments
from ..extract.structured import key_name
from ..policy.catalog import is_data_type, label_for
from ..schema import Document, ScanError
from ..store.store import canonical_position
from .redact_image import IMAGE_FORMATS, IMAGE_REMOVALS, redact_image
from .redact_pdf import PDF_REMOVALS, redact_pdf

# Writers for files over the in-memory redaction size (Wave 3, ui T11): output
# streamed into storage. Locus per extension, as for the in-memory writers.
LARGE_WRITERS = {".txt": "text", ".md": "text", ".log": "log", ".csv": "csv"}  # gap T42
# File types whose copy is a picture: values are covered with boxes, whatever the style.
BOXED = {*IMAGE_FORMATS, ".pdf"}

# Strictest first: when overlapping spans merge, the earlier style wins (ui eng D17).
STYLES = ("blackout", "asterisks", "label", "hash", "pseudonymize", "tokenize", "generalize",
          "partial")
# gap T26c: the style whose output the vault can reverse (transform/vault.py).
VAULT_STYLES = ("tokenize",)
# gap T43 (plan R-POL-2): planned, not offered. Asking for one is refused by name.
PLANNED_STYLES = ("fpe",)


class FormatPreservingEncryption(Protocol):
    """gap T43: format-preserving encryption, an interface only (plan R-POL-2). A value would
    keep its shape (16 digits stay 16 digits) and be reversible with a key, so a key leak
    would reverse every copy: docs/designs/tokenize-vault.md, "Alternatives"."""

    def encrypt(self, value: str, entity: str) -> str: ...

    def decrypt(self, value: str, entity: str) -> str: ...


class NoFormatPreservingEncryption:
    """The only implementation: refuses."""

    def encrypt(self, value: str, entity: str) -> str:
        raise NotImplementedError("fpe_not_implemented")

    def decrypt(self, value: str, entity: str) -> str:
        raise NotImplementedError("fpe_not_implemented")
# gap T26a (plan R-POL-3): styles that need the pseudonym key.
KEYED_STYLES = ("hash", "pseudonymize")
HASH_HEX = 16  # 64 bits of the MAC
PSEUDONYM_HEX = 12  # 48 bits, beside the label
_MAC_CONTEXT = b"pii-app/redaction-pseudonym/v1\x00"
# gap T38, T39: what each style writes, as the re-scan checks it in the stored copy, for
# every style. Detectors read masks as values ("[PASSWORD OR SECRET]" after "Password:", a
# run of asterisks as a date, the last four digits a partial mask keeps); a finding inside
# a masked position whose text has this shape is about the mask. Any other text there is a
# value that remains. The writer reports each position's style; the shape is what makes
# that claim worth anything, so every style has one (none is skipped).
_LABEL_SHAPE = re.compile(
    r"\[[^\[\]<>{}\n]{1,80}\]|<[^\[\]<>{}\n]{1,80}>|\{\{[^\[\]<>{}\n]{1,80}\}\}")
_GENERALIZED_SHAPE = re.compile(
    r"(?:19|20)\d{2}|\d0-\d9|90\+|\d{1,3}\.\d{1,3}\.\d{1,3}\.0")


def _starred(text: str, visible: int) -> bool:
    """At most `visible` letters or digits left, and at least as many asterisks."""
    shown, stars = sum(ch.isalnum() for ch in text), text.count("*")
    return shown <= visible and stars >= max(shown, 1)


MASK_SHAPES: dict[str, Callable[[str], bool]] = {
    "blackout": lambda held: re.fullmatch("█+", held) is not None,
    "asterisks": lambda held: re.fullmatch(r"\*+|X+|#+", held) is not None,
    "label": lambda held: _LABEL_SHAPE.fullmatch(held) is not None,
    "hash": lambda held: re.fullmatch(r"[0-9a-f]{%d}" % HASH_HEX, held) is not None,
    "pseudonymize": lambda held: _LABEL_SHAPE.fullmatch(held) is not None,
    "tokenize": lambda held: _LABEL_SHAPE.fullmatch(held) is not None,  # gap T26c
    "partial": lambda held: _starred(held, max(PARTIAL_KEEP_RANGE)),
    "generalize": lambda held: (_GENERALIZED_SHAPE.fullmatch(held) is not None
                                or _LABEL_SHAPE.fullmatch(held) is not None
                                or _starred(held, 3)),
}
PARTIAL_KEEP = 4  # trailing letters/digits a partial mask keeps
PARTIAL_MIN = 8  # values with fewer letters/digits are masked completely
BOM = "﻿"


class RedactionError(Exception):
    def __init__(self, code: str, detail: str | None = None):
        super().__init__(code)
        self.code = code
        # gap T146: which of a writer's checks refused the copy, a fixed code (never a value)
        self.detail = detail


# Options of the styles (PRD X3, X4, X5, X7). One set per scan, chosen with the
# style before detection starts and kept with each approval.
ASTERISK_CHARS = ("*", "X", "#")
FIXED_LENGTH = 8  # a fixed-length mask hides how long the value was (web K17, W9: 8, as drawn)
BRACKETS = {"square": ("[", "]"), "angle": ("<", ">"), "curly": ("{{", "}}")}
LABEL_CASES = ("upper", "title")
PARTIAL_SIDES = ("end", "start")
PARTIAL_KEEP_RANGE: range = range(1, 7)
NAME_TYPES = frozenset({"PERSON", "FIRST_NAME", "MIDDLE_NAME", "LAST_NAME"})  # gap T75
# A label's own text (X4): letters, digits, spaces, "_" and "-", so it can hold
# no markup and nothing that reads as a bracket.
LABEL_TEXT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,39}$")


class StyleOptions(NamedTuple):
    asterisk_char: str = "*"
    asterisk_fixed: bool = False  # True: always FIXED_LENGTH characters
    label_brackets: str = "square"
    label_case: str = "upper"
    partial_keep: int = PARTIAL_KEEP  # letters/digits left visible
    partial_side: str = "end"  # which end they are kept at
    # (data type, text) pairs, sorted: the label written for that type instead
    # of its name, exactly as typed. Stored as an object {data type: text}.
    label_text: tuple[tuple[str, str], ...] = ()
    # Numbered labels (X6): "[PERSON 1]". The number comes with each span.
    label_numbered: bool = False
    # gap T75: a partial mask of a name keeps each word's first letter ("J*** S****"), so a
    # reviewer can tell people apart; partially masked, not anonymous.
    partial_names: bool = False


DEFAULT_OPTIONS = StyleOptions()


def style_options(raw: dict[str, Any] | None) -> StyleOptions:
    """Options from a stored scan configuration or approval. None is the
    defaults; an unknown key or value refuses rather than being ignored."""
    raw = dict(raw or {})
    texts = raw.pop("label_text", None) or {}
    if not isinstance(texts, dict) or not all(
            is_data_type(entity) and isinstance(text, str) and LABEL_TEXT.match(text)
            for entity, text in texts.items()):
        raise RedactionError("unknown_style_option")
    try:
        options = StyleOptions(**raw, label_text=tuple(sorted(texts.items())))
    except TypeError:
        raise RedactionError("unknown_style_option") from None
    if (options.asterisk_char not in ASTERISK_CHARS
            or not isinstance(options.asterisk_fixed, bool)
            or not isinstance(options.label_numbered, bool)
            or not isinstance(options.partial_names, bool)
            or options.label_brackets not in BRACKETS
            or options.label_case not in LABEL_CASES
            or isinstance(options.partial_keep, bool)
            or options.partial_keep not in PARTIAL_KEEP_RANGE
            or options.partial_side not in PARTIAL_SIDES):
        raise RedactionError("unknown_style_option")
    return options


class Span(NamedTuple):
    locus: str
    start: int
    end: int
    entity: str
    style: str
    options: StyleOptions = DEFAULT_OPTIONS
    number: int | None = None  # the value's number within its data type, if known
    # gap T26a: the pseudonym key, for the hash and pseudonymize styles. Set by the
    # service from PII_PSEUDONYM_KEY_FILE; never stored.
    key: bytes = b""
    # gap T26c: the vault token for a tokenize span, set by the service before the
    # writer runs; the writer never sees the vault or its key.
    token: str = ""


@dataclass
class Redacted:
    data: bytes
    masked: int  # spans replaced and verified
    removals: list[str] = field(default_factory=list)  # parts stripped (none for TXT/CSV)
    # (locus, start, end, style) of each masked form in the output, for rescan().
    placed: list[tuple[str, int, int, str]] = field(default_factory=list)


def _label(entity: str, options: StyleOptions, suffix: str = "") -> str:
    opening, closing = BRACKETS[options.label_brackets]
    own = dict(options.label_text).get(entity)
    if own is not None:  # written as typed; the case option is for names
        return f"{opening}{own}{suffix}{closing}"
    label = label_for(entity)
    return (f"{opening}{label.title() if options.label_case == 'title' else label}"
            f"{suffix}{closing}")


def _keyed_digest(value: str, entity: str, key: bytes) -> str:
    """gap T26a: hex HMAC-SHA256 of the value's identity form (normalize.py), so "A@x.org"
    and "a@x.org" give one output. The data type is not part of it: the same value found
    as two types still joins."""
    if not key:
        raise RedactionError("pseudonym_key_missing")
    try:
        identity = normalize(entity, value)
    except ScanError:  # a merged span's entity may have no rule for this text
        identity = plain_text(value)
    return hmac.new(bytes(key), _MAC_CONTEXT + identity.encode("utf-8"), hashlib.sha256).hexdigest()


_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
# gap T26a: data types the generalize style has a coarser value for. Others get the label.
GENERALIZED = {
    "DATE_OF_BIRTH": "the year", "PRIVATE_DATE": "the year", "AGE": "a ten-year band",
    "POSTAL_CODE": "the first three characters", "IP_ADDRESS": "the IPv4 /24 network",
}


def generalized(value: str, entity: str) -> str | None:
    """The coarser form of a value, or None when this value has none."""
    if entity in ("DATE_OF_BIRTH", "PRIVATE_DATE"):
        years = set(_YEAR.findall(value))
        return years.pop() if len(years) == 1 else None
    if entity == "AGE":
        if not re.fullmatch(r"\d{1,3}", value.strip()):
            return None
        age = int(value)
        return "90+" if age >= 90 else f"{age // 10 * 10}-{age // 10 * 10 + 9}"
    if entity == "POSTAL_CODE":
        if sum(ch.isalnum() for ch in value) < 5:
            return None
        out, seen = [], 0
        for ch in value:
            seen += ch.isalnum()
            out.append("*" if ch.isalnum() and seen > 3 else ch)
        return "".join(out)
    if entity == "IP_ADDRESS":
        try:
            address = ipaddress.ip_address(value.strip())
        except ValueError:
            return None
        if address.version != 4:
            return None
        return ".".join(value.strip().split(".")[:3]) + ".0"
    return None


def mask(value: str, entity: str, style: str,
         options: StyleOptions = DEFAULT_OPTIONS, number: int | None = None,
         key: bytes = b"", token: str = "") -> str:
    """The masked form of one value. Only the writer, in memory, sees `value`."""
    if style == "blackout":
        return "█" * len(value)
    if style == "asterisks":
        return options.asterisk_char * (FIXED_LENGTH if options.asterisk_fixed else len(value))
    if style == "label":
        suffix = f" {number}" if options.label_numbered and number is not None else ""
        return _label(entity, options, suffix)
    if style == "hash":
        return _keyed_digest(value, entity, key)[:HASH_HEX]
    if style == "pseudonymize":
        code = _keyed_digest(value, entity, key)[:PSEUDONYM_HEX].upper()
        return _label(entity, options, f" {code}")
    if style in PLANNED_STYLES:  # gap T43
        return NoFormatPreservingEncryption().encrypt(value, entity)
    if style == "tokenize":  # gap T26c
        if not token:
            raise RedactionError("vault_token_missing")
        return _label(entity, options, f" {token}")
    if style == "generalize":
        coarser = generalized(value, entity)
        return _label(entity, options) if coarser is None else coarser
    if style == "partial" and options.partial_names and entity in NAME_TYPES:
        return _initials(value)
    if style == "partial":
        # Kept only when at least as many characters are masked as stay visible
        # (the default keeps 4 of 8 or more); shorter values are masked completely.
        alnum = sum(ch.isalnum() for ch in value)
        keep = options.partial_keep if alnum >= 2 * options.partial_keep else 0
        out, seen = [], 0
        for ch in value:
            if ch.isalnum():
                seen += 1
                visible = seen <= keep if options.partial_side == "start" else seen > alnum - keep
                out.append(ch if visible else "*")
            else:
                out.append(ch)  # separators keep the value's shape
        return "".join(out)
    raise RedactionError("unknown_style")


def _initials(value: str) -> str:
    """gap T75: each word's first letter or digit kept, the rest masked; separators kept. A
    combining mark (a Devanagari vowel sign, an accent) belongs to its word. The initials stay
    only while at least as many characters are masked as shown and no more than a partial mask
    may show (MASK_SHAPES["partial"]); otherwise every character is masked."""
    def in_word(ch: str) -> bool:
        return ch.isalnum() or unicodedata.category(ch).startswith("M")
    out: list[str] = []
    shown = hidden = 0
    start = True
    for ch in value:
        if not in_word(ch):
            out.append(ch)
            start = True
        elif start and ch.isalnum():
            out.append(ch)
            shown += 1
            start = False
        else:
            out.append("*")
            hidden += ch.isalnum()
    if 0 < shown <= max(PARTIAL_KEEP_RANGE) and hidden >= shown:
        return "".join(out)
    return "".join("*" if in_word(ch) else ch for ch in value)


def _check(spans: list[Span]) -> list[Span]:
    ordered = sorted(spans, key=lambda s: (s.locus, s.start, s.end))
    for span in ordered:
        if span.style not in STYLES:
            raise RedactionError("unknown_style")
        if span.start < 0 or span.end <= span.start:
            raise RedactionError("position_out_of_range")
    for before, after in zip(ordered, ordered[1:]):
        if before.locus == after.locus and after.start < before.end:
            raise RedactionError("overlapping_spans")
    return ordered


def _apply(text: str, spans: list[tuple[int, int, str]]) -> tuple[str, list[tuple[int, int]]]:
    """Replace sorted, non-overlapping (start, end, replacement) ranges; return
    the new text and each replacement's position in it."""
    parts, placed, cursor, shift = [], [], 0, 0
    for start, end, replacement in spans:
        parts.append(text[cursor:start])
        parts.append(replacement)
        placed.append((start + shift, start + shift + len(replacement)))
        shift += len(replacement) - (end - start)
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts), placed


# --- TXT ---------------------------------------------------------------------------

# Plain-text formats: the whole decoded file is one coordinate space. The
# extractor names it after the format and, for large files, chunks it with
# loci "<kind>/chars" whose offsets are also absolute (store.canonical_position).
PLAIN_LOCI = {"text": "txt/chars", "log": "log/chars"}


def _decode(data: bytes) -> str:
    try:
        return _decode_text(data)
    except ScanError as exc:
        raise RedactionError(exc.code) from None


def redact_txt(data: bytes, spans: Iterable[Span]) -> Redacted:
    return _redact_plain(data, spans, "text")


def redact_log(data: bytes, spans: Iterable[Span]) -> Redacted:
    return _redact_plain(data, spans, "log")


def _redact_plain(data: bytes, spans: Iterable[Span], locus: str) -> Redacted:
    ordered = _check(list(spans))
    if any(span.locus not in (locus, PLAIN_LOCI[locus]) for span in ordered):
        raise RedactionError("position_unmapped")
    # "<locus>" and "<kind>/chars" both count from the start of the decoded
    # file, so spans from a chunked and an unchunked scan share one space.
    ordered.sort(key=lambda s: (s.start, s.end))
    for before, after in zip(ordered, ordered[1:]):
        if after.start < before.end:
            raise RedactionError("overlapping_spans")
    text = _decode(data)
    if ordered and ordered[-1].end > len(text):
        raise RedactionError("position_out_of_range")
    replacements = [(s.start, s.end, mask(text[s.start:s.end], s.entity, s.style, s.options, s.number, s.key, s.token))
                    for s in ordered]
    output, placed = _apply(text, replacements)
    out = _decode(_encode(output, data))
    for (start, end), (_s, _e, replacement) in zip(placed, replacements):
        if out[start:end] != replacement:
            raise RedactionError("verification_failed")
    return Redacted(data=_encode(output, data), masked=len(ordered),
                    placed=[(locus, start, end, s.style)
                            for (start, end), s in zip(placed, ordered)])


def redact_plain_stream(source: Any, spans: Iterable[Span], locus: str,
                        write: Callable[[bytes], None]) -> tuple[int, list[tuple[Any, ...]]]:
    """_redact_plain for a large file (Wave 3): `source` is a seekable binary
    file object, decoded block by block; the output goes to `write` as it is
    made, so neither the file nor its copy is held in memory. Same span rules
    and refusals. Returns (masked count, placed) with placed as in Redacted;
    the caller verifies positions (verify_plain_stream) and re-scans."""
    from ..extract.core import _decoded_blocks

    ordered = _check(list(spans))
    if any(span.locus not in (locus, PLAIN_LOCI[locus]) for span in ordered):
        raise RedactionError("position_unmapped")
    ordered.sort(key=lambda s: (s.start, s.end))
    for before, after in zip(ordered, ordered[1:]):
        if after.start < before.end:
            raise RedactionError("overlapping_spans")
    head = b""
    while len(head) < 3 and (piece := source.read(3 - len(head))):
        head += piece  # a raw stream may return short reads
    bom = head == BOM.encode("utf-8")
    source.seek(0)
    if bom:
        write(BOM.encode("utf-8"))

    placed, index, position, out_position = [], 0, 0, 0
    value: list[str] | None = None  # the span being read, across blocks
    try:
        for block in _decoded_blocks(source):
            cursor = 0
            while cursor < len(block):
                if value is not None:
                    span = ordered[index]
                    piece = block[cursor:cursor + span.end - (position + cursor)]
                    value.append(piece)
                    cursor += len(piece)
                    if position + cursor == span.end:
                        replacement = mask("".join(value), span.entity, span.style, span.options, span.number, span.key, span.token)
                        write(replacement.encode("utf-8"))
                        placed.append((locus, out_position, out_position + len(replacement),
                                       span.style, replacement))
                        out_position += len(replacement)
                        value, index = None, index + 1
                elif index < len(ordered) and ordered[index].start < position + len(block):
                    plain = block[cursor:ordered[index].start - position]
                    write(plain.encode("utf-8"))
                    out_position += len(plain)
                    cursor += len(plain)
                    value = []
                else:
                    plain = block[cursor:]
                    write(plain.encode("utf-8"))
                    out_position += len(plain)
                    cursor = len(block)
            position += len(block)
    except ScanError as exc:
        raise RedactionError(exc.code) from None
    if value is not None or index < len(ordered):
        raise RedactionError("position_out_of_range")
    return len(ordered), placed


def verify_plain_stream(output: Any, placed: list[tuple[Any, ...]]) -> None:
    """Positional check for redact_plain_stream: decode the written output
    block by block and confirm each placed range holds exactly its masked
    form. `placed` entries are (locus, start, end, style, replacement)."""
    from ..extract.core import _decoded_blocks

    index, position, held = 0, 0, ""
    try:
        for block in _decoded_blocks(output):
            held += block
            while index < len(placed) and placed[index][2] <= position + len(held):
                _locus, start, end, _style, replacement = placed[index]
                if held[start - position:end - position] != replacement:
                    raise RedactionError("verification_failed")
                index += 1
            keep = min(placed[index][1] - position, len(held)) if index < len(placed) \
                else len(held)
            held, position = held[keep:], position + keep
    except ScanError:
        raise RedactionError("verification_failed") from None
    if index < len(placed):
        raise RedactionError("verification_failed")


def _encode(text: str, original: bytes) -> bytes:
    prefix = BOM if original.startswith(BOM.encode("utf-8")) else ""
    return (prefix + text).encode("utf-8")


# --- CSV ---------------------------------------------------------------------------


@dataclass
class _Cell:
    start: int  # value range inside the row segment
    end: int
    column: int
    mappable: bool  # False for a header cell extraction normalized


def _row_cells(rows: list[list[str]], path: str = "csv") -> dict[int, tuple[str, list[_Cell]]]:
    """Row number -> (segment text, cells), rebuilt with table_segments' rules and
    checked against its output so a drift between the two refuses the file."""
    expected = {spec["path"]: spec["text"] for spec in table_segments(rows, path)}
    built, header = {}, None
    for number, row in enumerate(rows, start=1):
        if header is None:
            if not any(value.strip() for value in row):
                continue
            header = [" ".join(value.split()) for value in row]
            lines, cells, position = [], [], 0
            for index, name in enumerate(header):
                if not name:
                    continue
                lines.append(name)
                cells.append(_Cell(position, position + len(name), index, name == row[index]))
                position += len(name) + 1
        else:
            lines, cells, position = [], [], 0
            for index, value in enumerate(row):
                if not value.strip():
                    continue
                name = header[index] if index < len(header) else ""
                prefix = f"{name}: " if name else ""
                lines.append(prefix + value)
                start = position + len(prefix)
                cells.append(_Cell(start, start + len(value), index, True))
                position += len(prefix) + len(value) + 1
        built[number] = ("\n".join(lines), cells)
    if {f"{path}/row/{n}": text for n, (text, _cells) in built.items()} != expected:
        raise RedactionError("source_map_mismatch")
    return built


# A detected value in a header cell is masked like any other, but the header is
# also the "Header: " label of its column in every data row's segment. So a
# masked header changes those rows' text, and moves the positions after it.

def _renamed_headers(segment: str, cells: list[_Cell],
                     spans: list[Span]) -> dict[int, tuple[int, str]]:
    """Header cells holding a masked value: column -> (old label length, new label)."""
    renamed = {}
    for cell in cells:
        inside = sorted((s for s in spans if cell.start <= s.start and s.end <= cell.end),
                        key=lambda s: s.start)
        if inside:
            old = segment[cell.start:cell.end]
            new, _placed = _apply(old, [
                (s.start - cell.start, s.end - cell.start,
                 mask(segment[s.start:s.end], s.entity, s.style, s.options, s.number, s.key, s.token)) for s in inside])
            renamed[cell.column] = (len(old), new)
    return renamed


def _masked_segment(segment: str, cells: list[_Cell], spans: list[Span],
                    renamed: dict[int, tuple[int, str]]) -> tuple[str, list[tuple[int, int, str, Span]]]:
    """A row's segment after its masks and, for a data row, its changed labels.
    Returns the text and (start, end, replacement, span) per mask, positions in
    the new text. Pass renamed={} for the header row itself."""
    changes: list[tuple[int, int, str, Span | None]] = [
        (s.start, s.end, mask(segment[s.start:s.end], s.entity, s.style, s.options, s.number, s.key, s.token), s)
        for s in spans]
    changes += [(c.start - 2 - renamed[c.column][0], c.start - 2, renamed[c.column][1], None)
                for c in cells if c.column in renamed]  # "<label>: <value>"
    changes.sort(key=lambda change: change[0])
    text, positions = _apply(segment, [change[:3] for change in changes])
    return text, [(start, end, replacement, span)
                  for (start, end), (_a, _b, replacement, span) in zip(positions, changes)
                  if span is not None]


def _parse_csv(text: str, dialect: Any) -> list[list[str]]:
    try:
        return list(csv.reader(io.StringIO(text, newline=""), dialect))
    except csv.Error:
        raise RedactionError("csv_parse_failed") from None


def _row_number(locus: str) -> int:
    prefix = "csv/row/"
    if not locus.startswith(prefix) or not locus[len(prefix):].isdigit():
        raise RedactionError("position_unmapped")
    return int(locus[len(prefix):])


def redact_csv(data: bytes, spans: Iterable[Span]) -> Redacted:
    ordered = _check(list(spans))
    text = _decode(data)
    dialect = csv_dialect(text)
    rows = _parse_csv(text, dialect)
    cells_by_row = _row_cells(rows)

    # Map each span to (row index, column, start, end) inside the cell value.
    edits: dict[tuple[int, int], list[tuple[int, int, Span]]] = {}
    for span in ordered:
        number = _row_number(span.locus)
        if number not in cells_by_row:
            raise RedactionError("position_unmapped")
        segment, cells = cells_by_row[number]
        if span.end > len(segment):
            raise RedactionError("position_out_of_range")
        cell = next((c for c in cells if c.start <= span.start and span.end <= c.end), None)
        if cell is None or not cell.mappable:
            raise RedactionError("position_unmapped")  # crosses a label or a cell
        edits.setdefault((number - 1, cell.column), []).append(
            (span.start - cell.start, span.end - cell.start, span))

    for (row, column), cell_spans in edits.items():
        value = rows[row][column]
        rows[row][column], _placed = _apply(value, [
            (start, end, mask(value[start:end], span.entity, span.style, span.options, span.number, span.key, span.token))
            for start, end, span in cell_spans])

    terminator = "\r\n" if "\r\n" in text else "\n"
    buffer = io.StringIO(newline="")
    csv.writer(buffer, dialect, lineterminator=terminator).writerows(rows)
    output = buffer.getvalue()

    # Positional check: parse the output the same way and look at every span.
    out_rows = _row_cells(_parse_csv(output, dialect))
    placed = []
    by_locus: dict[str, list[Span]] = {}
    for span in ordered:
        by_locus.setdefault(span.locus, []).append(span)
    header = min(cells_by_row, default=None)
    renamed = {} if header is None else _renamed_headers(
        *cells_by_row[header], by_locus.get(f"csv/row/{header}", []))
    for locus, locus_spans in by_locus.items():
        number = _row_number(locus)
        source, cells = cells_by_row[number]
        _expected, masks = _masked_segment(source, cells, locus_spans,
                                           {} if number == header else renamed)
        out_row = out_rows.get(number)
        for start, end, replacement, span in masks:
            if out_row is None or out_row[0][start:end] != replacement:
                raise RedactionError("verification_failed")
            placed.append((locus, start, end, span.style))
    return Redacted(data=_encode(output, data), masked=len(ordered), placed=placed)


def _stream_row_cells(rows: Iterable[list[str]], path: str = "csv"
                      ) -> Iterator[tuple[int, list[str], str | None, list[_Cell] | None]]:
    """(number, row, segment text, cells) per row, as _row_cells builds them, one
    row at a time; blank rows before the header (no segment) come with None.
    Each row's text is checked against table_segments for that row (rows
    depend only on the header), so drift refuses the file."""
    header_row = None
    for number, row in enumerate(rows, start=1):
        if header_row is None and not any(value.strip() for value in row):
            yield number, row, None, None
            continue
        context = [row] if header_row is None else [header_row, row]
        built = _row_cells(context, path)
        text, cells = built[len(context)]
        if header_row is None:
            header_row = row
        yield number, row, text, cells


def _has_crlf(source: Any) -> bool:
    """Whether the decoded file contains "\r\n" (the in-memory writer's rule for
    the line terminator), read block by block."""
    from ..extract.core import _decoded_blocks

    previous = ""
    for block in _decoded_blocks(source):
        if "\r\n" in block or (previous == "\r" and block.startswith("\n")):
            return True
        previous = block[-1:]
    return False


def redact_csv_stream(source: Any, spans: Iterable[Span],
                      write: Callable[[bytes], None]) -> tuple[int, list[tuple[Any, ...]]]:
    """redact_csv for a large file (Wave 3): rows are read from the seekable
    `source`, masked and written one at a time. Same mapping rules and refusals.
    Returns (masked count, placed) with placed entries (locus, start, end,
    style, replacement); the caller verifies (verify_csv_stream) and re-scans."""
    from ..extract.core import _csv_rows, _decoded_blocks

    ordered = _check(list(spans))
    by_row: dict[int, list[Span]] = {}
    for span in ordered:
        by_row.setdefault(_row_number(span.locus), []).append(span)
    try:
        terminator = "\r\n" if _has_crlf(source) else "\n"
        source.seek(0)
        head = b""
        while len(head) < 3 and (piece := source.read(3 - len(head))):
            head += piece
        source.seek(0)
        if head == BOM.encode("utf-8"):
            write(BOM.encode("utf-8"))
        rows = _csv_rows(_decoded_blocks(source))
        buffer = io.StringIO(newline="")
        writer = None
        placed: list[tuple[Any, ...]] = []
        seen: set[Any] = set()
        renamed = None  # set at the header row (the first row with a segment)
        for number, row, segment, cells in _stream_row_cells(rows):
            row_spans = by_row.get(number) if segment is not None else None
            is_header = segment is not None and renamed is None
            if is_header and segment is not None and cells is not None:
                renamed = _renamed_headers(segment, cells, row_spans or [])
            if row_spans:
                # A row with spans has a segment and cells, and the header came first.
                if segment is None or cells is None or renamed is None:
                    raise RedactionError("position_unmapped")
                seen.add(number)
                edits: dict[int, list[tuple[int, int, Span]]] = {}
                for span in row_spans:
                    if span.end > len(segment):
                        raise RedactionError("position_out_of_range")
                    cell = next((c for c in cells
                                 if c.start <= span.start and span.end <= c.end), None)
                    if cell is None or not cell.mappable:
                        raise RedactionError("position_unmapped")
                    edits.setdefault(cell.column, []).append(
                        (span.start - cell.start, span.end - cell.start, span))
                row = list(row)
                for column, cell_spans in edits.items():
                    value = row[column]
                    row[column], _p = _apply(value, [
                        (start, end, mask(value[start:end], span.entity, span.style, span.options, span.number, span.key, span.token))
                        for start, end, span in cell_spans])
                _expected, masks = _masked_segment(segment, cells, row_spans,
                                                   {} if is_header else renamed)
                placed.extend((f"csv/row/{number}", start, end, span.style, replacement)
                              for start, end, replacement, span in masks)
            if writer is None:
                writer = csv.writer(buffer, rows.dialect, lineterminator=terminator)
            writer.writerow(row)
            write(buffer.getvalue().encode("utf-8"))
            buffer.seek(0)
            buffer.truncate()
    except ScanError as exc:
        raise RedactionError(exc.code) from None
    except csv.Error:
        raise RedactionError("csv_parse_failed") from None
    if seen != set(by_row):
        raise RedactionError("position_unmapped")  # a row the file doesn't have
    return len(ordered), placed


def verify_csv_stream(output: Any, placed: list[tuple[Any, ...]]) -> None:
    """Positional check for redact_csv_stream: parse the written output row by
    row the same way and confirm each placed range holds its masked form."""
    from ..extract.core import _csv_rows, _decoded_blocks

    expected: dict[str, list[tuple[Any, ...]]] = {}
    for entry in placed:
        expected.setdefault(entry[0], []).append(entry)
    try:
        for number, _row, segment, _cells in _stream_row_cells(
                _csv_rows(_decoded_blocks(output))):
            if segment is None:
                continue
            for _locus, start, end, _style, replacement in expected.pop(
                    f"csv/row/{number}", ()):
                if segment[start:end] != replacement:
                    raise RedactionError("verification_failed")
    except (ScanError, csv.Error):
        raise RedactionError("verification_failed") from None
    if expected:
        raise RedactionError("verification_failed")


# --- JSON --------------------------------------------------------------------------
#
# Extraction flattens each object into "key: value" lines (structured.
# tree_segments). With targets on, the same walk says which parsed value or key
# each line came from, so a position maps to exactly one value or one key. The
# writer edits the parsed document and serializes it again: formatting is
# normalised (indentation kept as indented or compact), content is not. A key
# whose mask would collide with another key, or a span across a key and its
# value, refuses the file rather than guessing.


def _json_specs(document: Any) -> dict[str, dict[str, Any]]:
    from ..extract.structured import tree_segments

    return {spec["path"]: spec for spec in tree_segments(document, "json")}


def _json_load(text: str) -> Any:
    try:
        return json.loads(text)
    except (json.JSONDecodeError, RecursionError):
        raise RedactionError("json_invalid") from None


def redact_json(data: bytes, spans: Iterable[Span]) -> Redacted:
    ordered = _check(list(spans))
    text = _decode(data)
    document = _json_load(text)
    holder = [document]  # so a scalar document is replaceable like any value
    specs = _json_specs(document)

    Edit = tuple[str, Any, Any, list[tuple[int, int, Span]]]  # base, container, slot, edits
    value_edits: dict[tuple[int, Any], Edit] = {}
    key_edits: dict[tuple[int, Any], Edit] = {}
    for span in ordered:
        spec = specs.get(span.locus)
        if spec is None or span.end > len(spec["text"]):
            raise RedactionError("position_unmapped")
        line = next((i for i, (a, b, _f) in enumerate(spec["field_spans"])
                     if a <= span.start and span.end <= b), None)
        target = spec["targets"][line] if line is not None else None
        if target is None:
            raise RedactionError("position_unmapped")
        line_start, line_end, _field = spec["field_spans"][line]
        line_text = spec["text"][line_start:line_end]
        has_key = "key" in target and "value" in target  # a "key: value" line
        key_text = str(target["key"][1]) if "key" in target else ""  # read only with has_key
        start, end = span.start - line_start, span.end - line_start
        if has_key and end <= len(key_text):
            where, base, offset = "key", key_text, 0
        elif has_key and start >= len(key_text) + 2:
            where, base, offset = "value", line_text[len(key_text) + 2:], len(key_text) + 2
        elif not has_key and "key" in target:
            where, base, offset = "key", line_text, 0
        elif not has_key:
            where, base, offset = "value", line_text, 0
        else:
            raise RedactionError("position_unmapped")  # across key and value
        container, slot = target[where]
        ref = (id(container), slot) if container is not None else (id(holder), 0)
        bucket = key_edits if where == "key" else value_edits
        entry = bucket.setdefault(ref, (base, container if container is not None else holder,
                                        slot if container is not None else 0, []))
        entry[3].append((start - offset, end - offset, span))

    def masked(base: str, edits: list[tuple[int, int, Span]]) -> str:
        edits.sort(key=lambda e: e[0])
        out, _ = _apply(base, [(a, b, mask(base[a:b], s.entity, s.style, s.options, s.number, s.key, s.token)) for a, b, s in edits])
        return out

    for base, container, slot, edits in value_edits.values():
        container[slot] = masked(base, edits)  # a masked number becomes a string
    renames: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {}
    for base, container, slot, edits in key_edits.values():
        name = masked(base, edits)
        # Extraction reads a plain name as a field label, not as text. A mask
        # that is a plain name (a run of the letter X) would not read back as
        # the masked value, so it is refused with its own reason.
        if key_name(name) != "{key}":
            raise RedactionError("key_mask_reads_as_field_name")
        renames.setdefault(id(container), (container, {}))[1][slot] = name
    for container, names in renames.values():
        items = list(container.items())
        new_keys = [names.get(k, k) for k, _v in items]
        if len(set(new_keys)) != len(new_keys):
            raise RedactionError("key_collision")
        container.clear()
        container.update(zip(new_keys, (v for _k, v in items)))

    indented = "\n" in text.strip()
    output = json.dumps(holder[0], ensure_ascii=False, indent=2 if indented else None)
    if text.endswith("\n"):
        output += "\n"

    # Verify: every touched segment of the output equals its source segment
    # with exactly these masks at exactly these positions.
    out_specs = _json_specs(_json_load(output))
    placed = []
    by_locus: dict[str, list[Span]] = {}
    for span in ordered:
        by_locus.setdefault(span.locus, []).append(span)
    for locus, locus_spans in by_locus.items():
        source = specs[locus]["text"]
        replacements = [(s.start, s.end, mask(source[s.start:s.end], s.entity, s.style, s.options, s.number, s.key, s.token))
                        for s in sorted(locus_spans, key=lambda s: s.start)]
        expected, positions = _apply(source, replacements)
        if out_specs.get(locus, {}).get("text") != expected:
            raise RedactionError("verification_failed")
        placed += [(locus, a, b, s.style) for (a, b), s in
                   zip(positions, sorted(locus_spans, key=lambda s: s.start))]
    return Redacted(data=_encode(output, data), masked=len(ordered), placed=placed)


# --- XML ---------------------------------------------------------------------------
#
# The same parse and walk as extraction (structured.xml_parse / xml_walk), with
# targets naming the attribute or text node of each line. Values are masked in
# place, keeping the whitespace around them. Re-serializing drops what the
# safe parser never reads (comments, processing instructions, the DOCTYPE):
# those are listed by removal_inventory before approval (ui eng D15, design 3B).
# Spans over a tag or attribute name refuse the file.

_XML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_XML_PI = re.compile(r"<\?(?!xml[\s?])[^?]*(?:\?(?!>)[^?]*)*\?>")
_XML_DOCTYPE = re.compile(r"<!DOCTYPE", re.I)
_XML_DECL = re.compile(r"^\s*<\?xml[^>]*\?>")


def _plural(count: int, one: str, many: str) -> str:
    return f"{count} {one if count == 1 else many}"


def xml_removals(text: str) -> list[str]:
    removed = []
    if comments := len(_XML_COMMENT.findall(text)):
        removed.append(_plural(comments, "comment", "comments"))
    if pis := len(_XML_PI.findall(_XML_COMMENT.sub("", text))):
        removed.append(_plural(pis, "processing instruction", "processing instructions"))
    if _XML_DOCTYPE.search(_XML_COMMENT.sub("", text)):
        removed.append("the document type declaration")
    return removed


def _xml_specs(root: Any) -> dict[str, dict[str, Any]]:
    from ..extract.structured import xml_walk

    return {spec["path"]: spec for spec in xml_walk(root)}


def _xml_namespaces(data: bytes) -> list[tuple[str, str]]:
    from defusedxml.ElementTree import iterparse

    try:
        return [ns for _event, ns in iterparse(io.BytesIO(data), events=("start-ns",))]
    except Exception:
        return []


def redact_xml(data: bytes, spans: Iterable[Span]) -> Redacted:
    from xml.etree import ElementTree

    from ..extract.structured import StructureError, xml_parse

    ordered = _check(list(spans))
    text = _decode(data)
    try:
        root = xml_parse(data)
    except StructureError as exc:
        raise RedactionError(exc.code) from None
    specs = _xml_specs(root)

    edits: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    for span in ordered:
        spec = specs.get(span.locus)
        if spec is None or span.end > len(spec["text"]):
            raise RedactionError("position_unmapped")
        line = next((i for i, (a, b, _f) in enumerate(spec["field_spans"])
                     if a <= span.start and span.end <= b), None)
        target = spec["targets"][line] if line is not None else None
        if target is None:
            raise RedactionError("position_unmapped")
        line_start, line_end, _field = spec["field_spans"][line]
        value_text = spec["text"][line_start:line_end]
        kind, node, attr = target["value"]
        raw = node.attrib[attr] if kind == "attr" else (node.text if kind == "text" else node.tail)
        if kind == "attr":
            prefix = len(value_text) - len(raw)
            lead = 0
        else:
            prefix = len(value_text) - len(raw.strip())
            lead = len(raw) - len(raw.lstrip())
        start, end = span.start - line_start - prefix, span.end - line_start - prefix
        if start < 0:
            raise RedactionError("position_unmapped")  # a tag or attribute name
        entry = edits.setdefault((kind, id(node), attr), (kind, node, attr, raw, lead, []))
        entry[5].append((start + lead, end + lead, span))

    for kind, node, attr, raw, _lead, items in edits.values():
        items.sort(key=lambda e: e[0])
        new, _ = _apply(raw, [(a, b, mask(raw[a:b], s.entity, s.style, s.options, s.number, s.key, s.token)) for a, b, s in items])
        if kind == "attr":
            node.set(attr, new)
        elif kind == "text":
            node.text = new
        else:
            node.tail = new

    for ns_prefix, ns_uri in _xml_namespaces(data):
        try:
            ElementTree.register_namespace(ns_prefix, ns_uri)  # keep the source's prefixes
        except ValueError:
            pass  # reserved form such as ns0: ElementTree picks one
    output = ElementTree.tostring(root, encoding="unicode")
    if declaration := _XML_DECL.match(text):
        output = declaration.group(0).strip() + "\n" + output
    if text.endswith("\n"):
        output += "\n"

    try:
        out_specs = _xml_specs(xml_parse(output.encode("utf-8")))
    except StructureError:
        raise RedactionError("verification_failed") from None
    placed = []
    by_locus: dict[str, list[Span]] = {}
    for span in ordered:
        by_locus.setdefault(span.locus, []).append(span)
    for locus, locus_spans in by_locus.items():
        source = specs[locus]["text"]
        locus_spans.sort(key=lambda s: s.start)
        replacements = [(s.start, s.end, mask(source[s.start:s.end], s.entity, s.style, s.options, s.number, s.key, s.token))
                        for s in locus_spans]
        expected, positions = _apply(source, replacements)
        if out_specs.get(locus, {}).get("text") != expected:
            raise RedactionError("verification_failed")
        placed += [(locus, a, b, s.style) for (a, b), s in zip(positions, locus_spans)]
    return Redacted(data=_encode(output, data), masked=len(ordered),
                    removals=xml_removals(text), placed=placed)


# --- XLSX --------------------------------------------------------------------------
#
# Cells are read as extraction reads them (cached values, rows from A1, cell_text)
# and the writer first checks that its cell map rebuilds extraction's segments
# exactly; otherwise the file is refused. Masked cells become text. Everything
# extraction doesn't scan is dropped and listed (ui eng D15): formulas (replaced by
# their last saved values), hidden sheets, defined names, cell comments,
# hyperlink targets, charts and images, headers and footers, document
# properties, and sheet names (replaced with Sheet 1, Sheet 2, ...).

def _xlsx_open(data: bytes, data_only: bool) -> Any:
    import openpyxl
    from openpyxl import xml as openpyxl_xml

    from ..extract.core import validate_xlsx

    try:
        validate_xlsx(data)
    except ScanError as exc:
        raise RedactionError(exc.code) from None
    if not openpyxl_xml.DEFUSEDXML:
        raise RedactionError("xlsx_requires_defusedxml")
    try:
        return openpyxl.load_workbook(io.BytesIO(data), data_only=data_only)
    except Exception:
        raise RedactionError("xlsx_invalid") from None


def _sheet_grid(sheet: Any) -> tuple[list[list[Any]], list[list[str]]]:
    from ..extract.core import cell_text

    cells = [list(row) for row in sheet.iter_rows(min_row=1, min_col=1,
                                                   max_row=sheet.max_row,
                                                   max_col=sheet.max_column)]
    return cells, [[cell_text(cell.value) for cell in row] for row in cells]


def _xlsx_segments(data: bytes) -> dict[str, str]:
    from ..extract.core import extract

    try:
        document = extract(data, "upload.xlsx", ocr=False)
    except ScanError as exc:
        raise RedactionError(exc.code) from None
    return {segment.anchor.path: segment.text for segment in document.segments}


_PROPERTY_FIELDS = ("creator", "title", "subject", "description", "keywords",
                    "lastModifiedBy", "category", "contentStatus", "identifier")


def _xlsx_unscanned(formulas_book: Any, book: Any) -> dict[str, int]:
    found = {"formulas": 0, "hidden": 0, "names": len(book.defined_names), "comments": 0,
             "links": 0, "drawings": 0, "headers": 0, "custom": len(book.custom_doc_props),
             "validations": 0, "conditional": 0, "tables": 0, "pivots": 0, "filters": 0,
             "scenarios": 0}
    for sheet in formulas_book.worksheets:
        found["formulas"] += sum(1 for row in sheet.iter_rows() for c in row if c.data_type == "f")
    for sheet in book.worksheets:
        found["hidden"] += sheet.sheet_state != "visible"
        found["names"] += len(sheet.defined_names)
        found["drawings"] += len(sheet._charts) + len(sheet._images)
        found["validations"] += len(sheet.data_validations.dataValidation)
        found["conditional"] += sum(len(rules) for rules in sheet.conditional_formatting._cf_rules.values())
        found["tables"] += len(sheet.tables)
        found["pivots"] += len(sheet._pivots)
        found["filters"] += bool(sheet.auto_filter.ref or sheet.auto_filter.filterColumn)
        found["scenarios"] += len(sheet.scenarios.scenario)
        hf = sheet.HeaderFooter
        found["headers"] += any(part is not None and (part.left.text or part.center.text or part.right.text)
                                for part in (hf.oddHeader, hf.oddFooter, hf.evenHeader,
                                             hf.evenFooter, hf.firstHeader, hf.firstFooter))
        for row in sheet.iter_rows():
            for cell in row:
                found["comments"] += cell.comment is not None
                found["links"] += cell.hyperlink is not None
    found["properties"] = any(getattr(book.properties, f, None) for f in _PROPERTY_FIELDS)
    return found


def xlsx_removals(data: bytes) -> list[str]:
    found = _xlsx_unscanned(_xlsx_open(data, data_only=False), _xlsx_open(data, data_only=True))
    removed = []
    if found["formulas"]:
        removed.append(f"{_plural(found['formulas'], 'formula', 'formulas')} "
                       f"(replaced by their last saved values)")
    if found["hidden"]:
        removed.append(_plural(found["hidden"], "hidden sheet", "hidden sheets"))
    if found["names"]:
        removed.append(_plural(found["names"], "defined name", "defined names"))
    if found["comments"]:
        removed.append(_plural(found["comments"], "cell comment", "cell comments"))
    if found["links"]:
        removed.append(_plural(found["links"], "hyperlink target", "hyperlink targets"))
    if found["drawings"]:
        removed.append(_plural(found["drawings"], "chart or image", "charts and images"))
    if found["headers"]:
        removed.append("page headers and footers")
    if found["properties"]:
        removed.append("document properties (author, title and similar)")
    if found["custom"]:
        removed.append("custom document properties")
    if found["validations"]:
        removed.append(_plural(found["validations"], "data validation rule", "data validation rules"))
    if found["conditional"]:
        removed.append(_plural(found["conditional"], "conditional formatting rule",
                               "conditional formatting rules"))
    if found["tables"]:
        removed.append(_plural(found["tables"], "table definition", "table definitions")
                       + " (the cells stay)")
    if found["pivots"]:
        removed.append(_plural(found["pivots"], "pivot table", "pivot tables"))
    if found["filters"]:
        removed.append(_plural(found["filters"], "sheet filter", "sheet filters"))
    if found["scenarios"]:
        removed.append(_plural(found["scenarios"], "scenario", "scenarios"))
    removed.append("sheet names (replaced with Sheet 1, Sheet 2, ...)")
    return removed


def redact_xlsx(data: bytes, spans: Iterable[Span]) -> Redacted:
    from openpyxl.formatting.formatting import ConditionalFormattingList
    from openpyxl.packaging.core import DocumentProperties
    from openpyxl.packaging.custom import CustomPropertyList
    from openpyxl.worksheet.datavalidation import DataValidationList
    from openpyxl.worksheet.filters import AutoFilter
    from openpyxl.worksheet.header_footer import HeaderFooter
    from openpyxl.worksheet.scenario import ScenarioList

    ordered = _check(list(spans))
    source = _xlsx_segments(data)
    book = _xlsx_open(data, data_only=True)  # formulas come back as cached values
    sheets = list(book.worksheets)
    grids, maps, mine = {}, {}, {}
    for index, sheet in enumerate(sheets, start=1):
        cells, texts = _sheet_grid(sheet)
        path = f"xlsx/sheet/{index}"
        grids[index] = cells
        maps[index] = _row_cells(texts, path)
        mine.update({f"{path}/row/{n}": text for n, (text, _c) in maps[index].items()})
    if mine != source:
        raise RedactionError("source_map_mismatch")

    edits: dict[tuple[int, int, int], list[tuple[int, int, Span]]] = {}
    for span in ordered:
        parts = span.locus.split("/")
        if (len(parts) != 5 or parts[:2] != ["xlsx", "sheet"] or parts[3] != "row"
                or not parts[2].isdigit() or not parts[4].isdigit()):
            raise RedactionError("position_unmapped")
        index, number = int(parts[2]), int(parts[4])
        row_segment, row_cells = maps.get(index, {}).get(number, (None, None))
        if row_segment is None or row_cells is None or span.end > len(row_segment):
            raise RedactionError("position_unmapped")
        cell = next((c for c in row_cells if c.start <= span.start and span.end <= c.end), None)
        if cell is None or not cell.mappable:
            raise RedactionError("position_unmapped")
        edits.setdefault((index, number - 1, cell.column), []).append(
            (span.start - cell.start, span.end - cell.start, span))

    for (index, row, column), items in edits.items():
        target = grids[index][row][column]
        from ..extract.core import cell_text

        value = cell_text(target.value)
        items.sort(key=lambda e: e[0])
        target.value, _ = _apply(value, [(a, b, mask(value[a:b], s.entity, s.style, s.options, s.number, s.key, s.token))
                                         for a, b, s in items])

    # Drop what extraction doesn't scan (ui eng D15); listed by xlsx_removals.
    kept = [(index, sheet) for index, sheet in enumerate(sheets, start=1)
            if sheet.sheet_state == "visible"]
    if not kept:
        raise RedactionError("no_visible_sheets")
    for sheet in sheets:
        if sheet.sheet_state != "visible":
            book.remove(sheet)
    book.defined_names.clear()
    book.properties = DocumentProperties(creator=None)  # not even a tool name
    book.custom_doc_props = CustomPropertyList()
    for position, (_index, sheet) in enumerate(kept, start=1):
        sheet.title = f"__redacted_{position}"
    for position, (_index, sheet) in enumerate(kept, start=1):
        sheet.title = f"Sheet {position}"
        sheet.defined_names.clear()
        sheet._charts, sheet._images = [], []
        sheet.HeaderFooter = HeaderFooter()
        # openpyxl reads these back and saves them; none is scanned (pivot caches
        # hold copies of source values, the rest can hold literal text).
        sheet.data_validations = DataValidationList()
        sheet.conditional_formatting = ConditionalFormattingList()
        sheet.tables.clear()
        sheet._pivots = []
        sheet.auto_filter = AutoFilter()  # filter values are copies of cell values
        sheet.scenarios = ScenarioList()  # so are scenario input values
        for row in sheet.iter_rows():
            for cell in row:
                cell.comment = None
                cell.hyperlink = None
    buffer = io.BytesIO()
    book.save(buffer)
    output = buffer.getvalue()

    # Verify: each kept sheet's segments are the source's with exactly these masks.
    renumber = {index: position for position, (index, _s) in enumerate(kept, start=1)}
    out = _xlsx_segments(output)
    by_locus: dict[str, list[Span]] = {}
    for span in ordered:
        by_locus.setdefault(span.locus, []).append(span)
    placed, expected = [], {}
    headers = {index: min(rows) for index, rows in maps.items() if rows}
    renamed = {index: _renamed_headers(*maps[index][number],
                                       by_locus.get(f"xlsx/sheet/{index}/row/{number}", []))
               for index, number in headers.items()}
    for locus, text in source.items():
        index, number = int(locus.split("/")[2]), int(locus.split("/")[4])
        if index not in renumber:
            continue  # a hidden sheet: removed
        new_locus = f"xlsx/sheet/{renumber[index]}/" + "/".join(locus.split("/")[3:])
        new_text, masks = _masked_segment(
            text, maps[index][number][1], by_locus.get(locus, []),
            {} if number == headers[index] else renamed[index])
        expected[new_locus] = new_text
        placed += [(new_locus, a, b, s.style) for a, b, _replacement, s in masks]
    if out != expected:
        raise RedactionError("verification_failed")
    return Redacted(data=output, masked=len(ordered), removals=xlsx_removals(data),
                    placed=placed)


# --- DOCX --------------------------------------------------------------------------
#
# Paragraphs come from the same walk as extraction (extract.docx_paragraphs) and
# the writer first checks that its paragraph texts equal extraction's; otherwise
# the file is refused. A paragraph's text is the concatenation of its runs (and
# the runs inside hyperlinks), so a mask is written across the runs it covers:
# the first run takes the mask, the others lose the covered characters. A
# paragraph reached twice (merged table cells, linked headers) is edited once.
# Everything extraction doesn't read is dropped and listed (ui eng D15): tracked
# changes, comments, footnotes and endnotes, field codes, content controls,
# images, shapes and text boxes, hyperlink targets (link text stays) and
# document properties.

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DOCX_DROP_ELEMENTS = ("ins", "del", "moveFrom", "moveTo", "sdt", "drawing", "pict", "object",
                       "fldSimple", "instrText", "commentRangeStart", "commentRangeEnd",
                       "commentReference", "footnoteReference", "endnoteReference", "altChunk")
_DOCX_DROP_RELS = ("/comments", "/commentsExtended", "/commentsIds", "/commentsExtensible",
                   "/people", "/footnotes", "/endnotes", "/image", "/chart", "/diagramData",
                   "/diagramLayout", "/diagramQuickStyle", "/diagramColors", "/diagramDrawing",
                   "/oleObject", "/package", "/hyperlink", "/glossaryDocument",
                   "/aFChunk", "/customXml")
# Settings children extraction never reads: footnote/endnote layout, document
# variables (name/value pairs), the template link and mail merge (query and data
# source, often a user's path).
_DOCX_DROP_SETTINGS = ("footnotePr", "endnotePr", "docVars", "attachedTemplate", "mailMerge")
_DOCX_DROP_SETTINGS_RELS = ("/attachedTemplate", "/mailMergeSource", "/mailMergeHeaderSource",
                            "/recipientData")
_DOCX_PROPERTY_FIELDS = ("author", "title", "subject", "keywords", "comments",
                         "last_modified_by", "category", "content_status", "identifier")


def _docx_open(data: bytes) -> Any:
    from docx import Document as WordDocument

    from ..extract.core import validate_docx

    try:
        validate_docx(data)
    except ScanError as exc:
        raise RedactionError(exc.code) from None
    try:
        return WordDocument(io.BytesIO(data))
    except Exception:
        raise RedactionError("docx_invalid") from None


def _docx_parts(word: Any) -> list[Any]:
    """The main document part and every distinct header/footer part."""
    from ..extract.core import DOCX_PARTS

    parts, seen = [word.part], {id(word.part)}
    for section in word.sections:
        for name in DOCX_PARTS:
            hf = getattr(section, name)
            if not hf.is_linked_to_previous and id(hf.part) not in seen:
                seen.add(id(hf.part))
                parts.append(hf.part)
    return parts


def _docx_count(word: Any) -> dict[str, int]:
    found = dict.fromkeys(("tracked", "comments", "notes", "fields", "controls", "drawings",
                           "links", "chunks", "custom_xml"), 0)
    for part in _docx_parts(word):
        root = part.element
        def count(*names: str, root: Any = root) -> int:
            return sum(1 for n in names for _e in root.iter(_W + n))
        found["tracked"] += count("ins", "del", "moveFrom", "moveTo")
        found["fields"] += count("fldSimple", "instrText")
        found["controls"] += count("sdt")
        found["drawings"] += count("drawing", "pict", "object")
        found["chunks"] += count("altChunk")
        found["links"] += sum(1 for h in root.iter(_W + "hyperlink")
                              if h.get("{http://schemas.openxmlformats.org/officeDocument/"
                                       "2006/relationships}id"))
        for rel in part.rels.values():
            if rel.is_external:
                continue
            if rel.reltype.endswith("/customXml"):
                found["custom_xml"] += 1
            elif rel.reltype.endswith("/comments"):
                found["comments"] += _docx_entries(rel.target_part.blob, "comment")
            elif rel.reltype.endswith(("/footnotes", "/endnotes")):
                found["notes"] += _docx_entries(rel.target_part.blob, None)
    found["properties"] = any(getattr(word.core_properties, f, None)
                              for f in _DOCX_PROPERTY_FIELDS)
    settings = word.settings.element
    found["variables"] = any(True for _e in settings.iter(_W + "docVars"))
    found["template"] = any(True for _e in settings.iter(_W + "attachedTemplate"))
    found["mail_merge"] = any(True for _e in settings.iter(_W + "mailMerge"))
    return found


def _docx_entries(blob: bytes, tag: str | None) -> int:
    """Comments (tag "comment"), or real footnotes/endnotes (tag None: every
    child except the separator entries all such parts carry)."""
    from defusedxml import ElementTree

    root = ElementTree.fromstring(blob)
    if tag:
        return sum(1 for _e in root.iter(_W + tag))
    return sum(1 for note in root if note.get(_W + "type") is None)


def docx_removals(data: bytes) -> list[str]:
    found = _docx_count(_docx_open(data))
    removed = []
    if found["tracked"]:
        removed.append(_plural(found["tracked"], "tracked change", "tracked changes"))
    if found["comments"]:
        removed.append(_plural(found["comments"], "comment", "comments"))
    if found["notes"]:
        removed.append(_plural(found["notes"], "footnote or endnote", "footnotes and endnotes"))
    if found["fields"]:
        removed.append(_plural(found["fields"], "field code", "field codes"))
    if found["controls"]:
        removed.append(_plural(found["controls"], "content control", "content controls"))
    if found["drawings"]:
        removed.append(_plural(found["drawings"], "image, shape or text box",
                               "images, shapes and text boxes"))
    if found["links"]:
        removed.append(_plural(found["links"], "hyperlink target", "hyperlink targets")
                       + " (the link text stays)")
    if found["chunks"]:
        removed.append(_plural(found["chunks"], "embedded document", "embedded documents"))
    if found["custom_xml"]:
        removed.append("custom XML data")
    if found["variables"]:
        removed.append("document variables")
    if found["template"]:
        removed.append("attached template link")
    if found["mail_merge"]:
        removed.append("mail merge settings")
    if found["properties"]:
        removed.append("document properties (author, title and similar)")
    return removed


def _docx_runs(paragraph: Any) -> list[Any]:
    from docx.text.hyperlink import Hyperlink

    runs: list[Any] = []
    for item in paragraph.iter_inner_content():
        runs.extend(item.runs if isinstance(item, Hyperlink) else [item])
    return runs


def _replace_across_runs(texts: list[str], start: int, end: int, new: str) -> None:
    position = 0
    first = True
    for index, text in enumerate(texts):
        run_start, run_end = position, position + len(text)
        position = run_end
        if run_end <= start or run_start >= end:
            continue
        a, b = max(start, run_start) - run_start, min(end, run_end) - run_start
        texts[index] = text[:a] + (new if first else "") + text[b:]
        first = False


def _docx_segments(data: bytes) -> dict[str, str]:
    from ..extract.core import extract

    try:
        document = extract(data, "upload.docx", ocr=False)
    except ScanError as exc:
        raise RedactionError(exc.code) from None
    return {segment.anchor.path: segment.text for segment in document.segments}


def redact_docx(data: bytes, spans: Iterable[Span]) -> Redacted:
    from ..extract.core import docx_paragraphs
    from ..extract.pictures import media_entries

    every = _check(list(spans))
    # web W124: a finding in a picture is redacted by the picture's removal (the copy drops
    # every picture, ui eng D15); checked on the saved bytes below.
    ordered = [span for span in every if not span.locus.startswith("docx/media/")]
    source = _docx_segments(data)
    word = _docx_open(data)  # validated: a zip within the limits
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        media = dict(media_entries(archive, "docx"))
    removed = {span.locus for span in every if span.locus.startswith("docx/media/")}
    if not removed <= media.keys():
        raise RedactionError("position_unmapped")
    paragraphs = list(docx_paragraphs(word))
    if {path: p.text for path, p in paragraphs if p.text.strip()} != source:
        raise RedactionError("source_map_mismatch")
    by_path = dict(paragraphs)
    for path, paragraph in paragraphs:
        if "".join(r.text for r in _docx_runs(paragraph)) != paragraph.text:
            raise RedactionError("source_map_mismatch")

    # Edits per paragraph element: one paragraph may be reached by two paths.
    edits: dict[int, tuple[Any, ...]] = {}
    for span in ordered:
        paragraph = by_path.get(span.locus)
        if paragraph is None or span.end > len(paragraph.text):
            raise RedactionError("position_unmapped")
        key = id(paragraph._p)
        entry = edits.setdefault(key, (paragraph, {}))
        entry[1][(span.start, span.end)] = span
    for paragraph, items in edits.values():
        ordered_items = sorted(items.items())
        # Each item is ((start, end), span): a span may not start before the last one ends.
        for ((_a, b), _span), ((c, _d), _next) in zip(ordered_items, ordered_items[1:]):
            if c < b:
                raise RedactionError("overlapping_spans")
        runs = _docx_runs(paragraph)
        texts = [r.text for r in runs]
        text = paragraph.text
        for (start, end), span in reversed(ordered_items):
            _replace_across_runs(texts, start, end, mask(text[start:end], span.entity, span.style, span.options, span.number, span.key, span.token))
        for run, new in zip(runs, texts):
            if run.text != new:
                run.text = new

    # Drop what extraction doesn't read (ui eng D15); listed by docx_removals.
    for part in _docx_parts(word):
        root = part.element
        for name in _DOCX_DROP_ELEMENTS:
            for element in list(root.iter(_W + name)):
                element.getparent().remove(element)
        for link in list(root.iter(_W + "hyperlink")):  # keep the text, drop the target
            parent, position = link.getparent(), link.getparent().index(link)
            for child in reversed(list(link)):
                parent.insert(position, child)
            parent.remove(link)
        for rid, rel in list(part.rels.items()):
            if rel.reltype.endswith(_DOCX_DROP_RELS):
                part.rels.pop(rid)
    settings = word.settings.element
    for name in _DOCX_DROP_SETTINGS:
        for element in list(settings.iter(_W + name)):
            element.getparent().remove(element)
    settings_rels = word.part._settings_part.rels
    for rid, rel in list(settings_rels.items()):
        if rel.reltype.endswith(_DOCX_DROP_SETTINGS_RELS):
            settings_rels.pop(rid)
    for prop in _DOCX_PROPERTY_FIELDS:
        try:
            setattr(word.core_properties, prop, "")
        except (TypeError, ValueError):
            pass
    package_rels = word.part.package.rels
    for rid, rel in list(package_rels.items()):
        if rel.reltype.endswith(("/extended-properties", "/custom-properties")):
            package_rels.pop(rid)

    buffer = io.BytesIO()
    word.save(buffer)
    output = buffer.getvalue()

    # Verify: every paragraph extraction reads is the source text with exactly
    # these masks (a paragraph edited through one path shows them on every path).
    applied = {}
    for paragraph, items in edits.values():
        ordered_items = sorted(items.items())
        applied[id(paragraph._p)] = ordered_items
    expected, placed = {}, []
    for path, paragraph in paragraphs:
        text = source.get(path)
        if text is None:
            continue
        items = applied.get(id(paragraph._p), [])
        new_text, positions = _apply(text, [(a, b, mask(text[a:b], s.entity, s.style, s.options, s.number, s.key, s.token))
                                            for (a, b), s in items])
        if new_text.strip():
            expected[path] = new_text
        placed += [(path, a, b, s.style) for (a, b), (_k, s) in zip(positions, items)]
    if _docx_segments(output) != expected:
        raise RedactionError("verification_failed")
    with zipfile.ZipFile(io.BytesIO(output)) as archive:
        if {media[locus] for locus in removed} & set(archive.namelist()):
            raise RedactionError("verification_failed")  # web W124: a picture still in the copy
    return Redacted(data=output, masked=len(every), removals=docx_removals(data),
                    placed=placed)


# --- EML ---------------------------------------------------------------------------
#
# A redacted email is rebuilt from the parts that were scanned (ui eng D15:
# sanitized reconstruction), using the same walk as extraction
# (structured.eml_walk):
#   - scanned headers (From, To, Cc, Bcc, Reply-To, Subject, Date) masked;
#     every other header is dropped;
#   - text bodies masked; HTML bodies become plain text (only their visible
#     text was scanned; markup, scripts and styles are dropped);
#   - attachments with a writer that works on text positions are redacted by it
#     (not PDFs or images, BOXED: their copy is a picture, which the checks
#     below cannot compare position by position) and renamed
#     attachment-<n><ext> (file names are not scanned); others are dropped;
#   - other parts (inline images, ...) are dropped.
# Everything dropped is listed by eml_removals before approval.

EML_STRUCTURAL = {"mime-version", "content-type", "content-transfer-encoding",
                  "content-disposition"}
EML_ADDRESS = {"from", "to", "cc", "bcc", "reply-to"}


def _eml_policy() -> Any:
    import email.policy

    # UTF-8 headers (RFC 6532), "\n" line endings like the extraction reads.
    return email.policy.SMTPUTF8.clone(linesep="\n")


def _eml_attachment_ext(filename: str) -> str:
    dot = filename.rfind(".")
    return filename[dot:].lower() if dot > 0 else ""


def _eml_attachment_writer(filename: str, payload: bytes) -> Any:
    """The writer the email writer runs on an attachment, or None: then it is dropped."""
    ext = _eml_attachment_ext(filename)
    return WRITERS.get(ext) if ext not in BOXED and ext != ".eml" and payload else None


def unscanned_kept(extension: str, data: bytes, loci: Iterable[str]) -> bool:
    """A part extraction did not scan that the writer would keep (ui eng D15). Only an email
    drops such parts, and only attachments it has no writer for: an attachment whose
    extraction failed but that has a writer would be copied unscanned (/review of PR #8)."""
    loci = list(loci)
    if not loci:
        return False
    if extension == ".docx":  # web W124: the copy removes every picture, read or not
        return any(not locus.startswith("docx/media/") for locus in loci)
    if extension != ".eml":
        return True
    from ..extract.structured import StructureError, eml_message, eml_walk

    try:
        entries = list(eml_walk(eml_message(data)))
    except StructureError:
        return True
    kept = {index for index, (_part, (name, payload)) in enumerate(
        ((part, value) for kind, part, value in entries if kind == "attachment"), start=1)
        if _eml_attachment_writer(name, payload) is not None}
    for locus in loci:
        parts = locus.split("/")
        if parts[:2] == ["eml", "attachment"] and parts[3:5] == ["docx", "media"] \
                and parts[2].isdigit() and int(parts[2]) in kept:
            continue  # web W124: an attached DOCX's copy removes its pictures too
        if parts[:2] != ["eml", "attachment"] or len(parts) < 3 or not parts[2].isdigit() \
                or int(parts[2]) in kept:
            return True
    return False


def eml_removals(message: Any) -> list[str]:
    from ..extract.structured import EML_HEADERS, eml_walk

    scanned = {name.lower() for name in EML_HEADERS}
    other = [k for k in dict.fromkeys(message.keys())
             if k.lower() not in scanned and k.lower() not in EML_STRUCTURAL]
    html = dropped = kept = others = 0
    dropped_types: list[str] = []
    for kind, _part, value in eml_walk(message):
        if kind == "html":
            html += 1
        elif kind == "other":
            others += 1
        elif kind == "attachment":
            ext = _eml_attachment_ext(value[0])
            if ext in WRITERS and ext not in BOXED and ext != ".eml" and value[1]:
                kept += 1
            else:
                dropped += 1
                dropped_types.append(ext[1:].upper() or "unknown type")
    removed = []
    if other:
        names = ", ".join(other[:2]) + (" and others" if len(other) > 2 else "")
        removed.append(f"{_plural(len(other), 'other header', 'other headers')} ({names})")
    if html:
        removed.append(f"HTML formatting of {_plural(html, 'body', 'bodies')} (the text is kept)")
    if dropped:
        types = ", ".join(sorted(set(dropped_types)))
        removed.append(f"{_plural(dropped, 'attachment', 'attachments')} that can't be redacted "
                       f"yet ({types})")
    if kept:
        removed.append("attachment file names (replaced with attachment-1, attachment-2, ...)")
    if others:
        removed.append(_plural(others, "inline part such as an image",
                               "inline parts such as images"))
    return removed


def _eml_headers_text(lines: list[tuple[str, str]]) -> tuple[str, list[tuple[int, int]]]:
    text, regions, position = [], [], 0
    for name, value in lines:
        prefix = f"{name}: "
        regions.append((position + len(prefix), position + len(prefix) + len(value)))
        text.append(prefix + value)
        position += len(prefix) + len(value) + 1
    return "\n".join(text), regions


def redact_eml(data: bytes, spans: Iterable[Span]) -> Redacted:
    import email
    import email.policy
    from email.message import EmailMessage

    from ..extract.structured import StructureError, eml_header_lines, eml_message, eml_walk

    ordered = _check(list(spans))
    try:
        message = eml_message(data)
    except StructureError as exc:
        raise RedactionError(exc.code) from None
    entries = list(eml_walk(message))
    bodies = [(kind, value) for kind, _p, value in entries if kind in ("text", "html")]
    attachments = [(part, value) for kind, part, value in entries if kind == "attachment"]

    header_lines = eml_header_lines(message)
    header_text, regions = _eml_headers_text(header_lines)
    header_spans: list[Span] = []
    body_spans: dict[int, list[Span]] = {}
    attachment_spans: dict[int, list[Span]] = {}
    for span in ordered:
        parts = span.locus.split("/")
        if span.locus == "eml/headers":
            header_spans.append(span)
        elif len(parts) == 3 and parts[:2] == ["eml", "body"] and parts[2].isdigit():
            body_spans.setdefault(int(parts[2]), []).append(span)
        elif len(parts) >= 4 and parts[:2] == ["eml", "attachment"] and parts[2].isdigit():
            attachment_spans.setdefault(int(parts[2]), []).append(
                span._replace(locus="/".join(parts[3:])))
        else:
            raise RedactionError("position_unmapped")

    def masked_text(text: str, items: list[Span]) -> tuple[str, list[tuple[int, int]]]:
        items = sorted(items, key=lambda s: s.start)
        if items and items[-1].end > len(text):
            raise RedactionError("position_out_of_range")
        return _apply(text, [(s.start, s.end, mask(text[s.start:s.end], s.entity, s.style, s.options, s.number, s.key, s.token))
                             for s in items])

    # Headers: a span inside one header's value is used as is. A span across
    # several headers (the "From ... Subject" message-contents finding covers
    # the whole block) is split into its pieces inside each value: the names
    # From:, To: are structure, and every value it touches is masked whole.
    pieces: list[Span] = []
    for span in header_spans:
        inside = [span._replace(start=max(span.start, a), end=min(span.end, b))
                  for a, b in regions if span.start < b and a < span.end]
        if not inside:
            raise RedactionError("position_unmapped")
        pieces += [p for p in inside if p.end > p.start]
    header_spans = pieces
    new_header_text, _positions = masked_text(header_text, header_spans)
    new_values, cursor = [], 0
    for name, value in header_lines:
        prefix = f"{name}: "
        line_end = new_header_text.find("\n", cursor)
        line = new_header_text[cursor:] if line_end < 0 else new_header_text[cursor:line_end]
        if not line.startswith(prefix):
            raise RedactionError("verification_failed")
        new_values.append((name, line[len(prefix):]))
        cursor = len(new_header_text) if line_end < 0 else line_end + 1

    # An address header a mail reader would parse differently (a masked
    # address such as [EMAIL ADDRESS] reads back as "<>") is written as a
    # quoted display name with an empty address: it reads back exactly and
    # still shows what was masked. Expected values are what a reader shows.
    factory = email.policy.default.header_factory
    written = []
    for (name, old), (_name, value) in zip(header_lines, new_values):
        if (name.lower() in EML_ADDRESS and value != old
                and str(factory(name, value)) != value):
            value = '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '" <>'
        written.append((name, value, str(factory(name, value))))
    # SMTPUTF8 (RFC 6532) writes non-ASCII headers as UTF-8. The default
    # policy splits long ones into encoded words that read back with extra
    # spaces, which would change a mask such as Black Out's bars.
    out = EmailMessage(policy=_eml_policy())
    for name, value, _shown in written:
        out[name] = value
    out.make_mixed()
    shown_text, shown_regions = _eml_headers_text([(n, shown) for n, _v, shown in written])
    styles: dict[int, set[str]] = {}
    for span in header_spans:
        index = next(i for i, (a, b) in enumerate(regions) if a <= span.start and span.end <= b)
        styles.setdefault(index, set()).add(span.style)
    # Re-scan check covers the whole value of each masked header: its written
    # form can differ from the plain mask (quoted, or normalised by the parser).
    placed = [("eml/headers", *shown_regions[i],
               "partial" if used == {"partial"} else "label")
              for i, used in styles.items()]
    expected_bodies = []
    for index, (_kind, text) in enumerate(bodies, start=1):
        items = body_spans.pop(index, [])
        new_text, positions = masked_text(text, items)
        part = EmailMessage(policy=_eml_policy())
        part.set_content(new_text)
        out.attach(part)
        expected_bodies.append(new_text)
        placed += [(f"eml/body/{index}", a, b, s.style) for (a, b), s in
                   zip(positions, sorted(items, key=lambda s: s.start))]
    if body_spans:
        raise RedactionError("position_unmapped")

    kept = 0
    for index, (part, (filename, payload)) in enumerate(attachments, start=1):
        ext = _eml_attachment_ext(filename)
        writer = _eml_attachment_writer(filename, payload)
        items = attachment_spans.pop(index, [])
        if writer is None:
            continue  # dropped and listed (eml_removals)
        inner = writer(payload, items)
        kept += 1
        maintype, subtype = part.get_content_type().split("/", 1)
        out.add_attachment(inner.data, maintype=maintype, subtype=subtype,
                           filename=f"attachment-{kept}{ext}")
        placed += [(f"eml/attachment/{kept}/{locus}", a, b, style)
                   for locus, a, b, style in inner.placed]
    if attachment_spans:
        raise RedactionError("position_unmapped")

    output = out.as_bytes()
    # Verify the rebuilt email: same header text with the masks, same bodies.
    try:
        check = eml_message(output)
    except StructureError:
        raise RedactionError("verification_failed") from None
    if _eml_headers_text(eml_header_lines(check))[0] != shown_text:
        raise RedactionError("verification_failed")
    out_bodies = [value for kind, _p, value in eml_walk(check) if kind == "text"]
    if [b.rstrip("\n") for b in out_bodies] != [b.rstrip("\n") for b in expected_bodies]:
        raise RedactionError("verification_failed")
    return Redacted(data=output, masked=len(ordered), removals=eml_removals(message),
                    placed=placed)


def removal_inventory(data: bytes, extension: str) -> list[str]:
    """What a redacted copy of this file will drop beyond the masks (ui eng D15),
    worked out from the original so Preview can show it before approval."""
    if extension == ".xml":
        return xml_removals(_decode(data))
    if extension == ".xlsx":
        return xlsx_removals(data)
    if extension == ".docx":
        return docx_removals(data)
    if extension == ".eml":
        from ..extract.structured import StructureError, eml_message

        try:
            return eml_removals(eml_message(data))
        except StructureError as exc:
            raise RedactionError(exc.code) from None
    if extension in IMAGE_FORMATS:
        return list(IMAGE_REMOVALS)
    if extension == ".pdf":
        return list(PDF_REMOVALS)
    return []


WRITERS: dict[str, Callable[[bytes, Iterable[Span]], Redacted]] = {
    ".xml": redact_xml,
    ".eml": redact_eml,
    ".xlsx": redact_xlsx,
    ".docx": redact_docx,
    ".txt": redact_txt,
    ".md": redact_txt,  # gap T42: Markdown is text
    ".log": redact_log,
    ".csv": redact_csv,
    ".json": redact_json,
    # Images: black boxes over the words OCR read (redact_image.py).
    **{extension: partial(redact_image, extension=extension) for extension in IMAGE_FORMATS},
    # PDF: every page becomes an image with black boxes (redact_pdf.py).
    ".pdf": redact_pdf,
}


def redactable_extensions() -> list[str]:
    return sorted(WRITERS)


def _canonical_text_locus(locus: str) -> str:
    for whole, chunked in PLAIN_LOCI.items():
        if locus == chunked:
            return whole
    return locus


def _overlaps(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return (a.get("scan_file_id") == b.get("scan_file_id")
            and _canonical_text_locus(a["locus"]) == _canonical_text_locus(b["locus"])
            and a["locus_start"] < b["locus_end"] and b["locus_start"] < a["locus_end"])


def merge_spans(items: Iterable[dict[str, Any]], key: bytes = b"") -> list[Span]:
    """Approved items (locus, locus_start, locus_end, entity, decision, style, and
    optionally options: the approval's style options) ->
    non-overlapping spans for a writer. Keep items are ignored, so overlapping
    characters are redacted (ui eng D24); overlapping Redact items merge into
    their union with the strictest style, whose entity names the label (ui eng D17).
    key: the pseudonym key, for the hash and pseudonymize styles (gap T26a)."""
    redacts = sorted(
        (i for i in items if i["decision"] == "redact"),
        key=lambda i: (_canonical_text_locus(i["locus"]), i["locus_start"], i["locus_end"]))
    merged: list[dict[str, Any]] = []
    for item in redacts:
        if item["style"] not in STYLES:
            raise RedactionError("unknown_style")
        last = merged[-1] if merged else None
        if last is not None and _overlaps(last, item):
            last["locus_end"] = max(last["locus_end"], item["locus_end"])
            if STYLES.index(item["style"]) < STYLES.index(last["style"]):
                last["style"], last["entity"] = item["style"], item["entity"]
                last["label_number"] = item.get("label_number")
        else:
            merged.append({**item, "locus": _canonical_text_locus(item["locus"])})
    return [Span(m["locus"], m["locus_start"], m["locus_end"], m["entity"], m["style"],
                 style_options(m.get("options")), m.get("label_number"), PseudonymKey(key))
            for m in merged]


def partly_redacted(items: list[dict[str, Any]]) -> set[str]:
    """Occurrence ids of Keep items that overlap a Redact item: Preview marks them
    "Partly redacted: overlaps a redacted finding" (ui eng D24)."""
    # Same rule as _overlaps, without comparing every pair: per (file, canonical
    # locus), Redact ranges sorted by start with a running maximum of their ends;
    # a Keep overlaps one iff some range starting before its end ends after its start.
    groups: dict[tuple[Any, ...], list[tuple[int, int]]] = {}
    for r in items:
        if r["decision"] == "redact":
            key = (r.get("scan_file_id"), _canonical_text_locus(r["locus"]))
            groups.setdefault(key, []).append((r["locus_start"], r["locus_end"]))
    index = {}
    for key, ranges in groups.items():
        ranges.sort()
        starts, reach, furthest = [], [], -1
        for start, end in ranges:
            furthest = max(furthest, end)
            starts.append(start)
            reach.append(furthest)
        index[key] = (starts, reach)
    partly = set()
    for k in items:
        if k["decision"] != "keep":
            continue
        found = index.get((k.get("scan_file_id"), _canonical_text_locus(k["locus"])))
        if found is None:
            continue
        starts, reach = found
        before = bisect.bisect_left(starts, k["locus_end"])  # ranges starting before its end
        if before and reach[before - 1] > k["locus_start"]:
            partly.add(k["occurrence_id"])
    return partly


def rescan(redacted: Redacted, documents: Iterable[Document],
           detect: Callable[[Document], list[Any]]) -> None:
    """Second verification step: run detection over the output's extracted
    documents and refuse if any finding overlaps a masked position.

    `documents` is the extraction of `redacted.data`; `detect` is the pipeline's
    scan_document (no fingerprinter needed). Findings elsewhere are expected:
    they are values the reviewer chose to keep. Every masked position is checked,
    whatever style the writer reports for it (gap T39): partial and generalize keep
    a part of the value by design, and a finding inside their position is accepted
    when the stored text there has their shape (MASK_SHAPES), as for the others.

    A finding is left over when it equals, sits inside, or partly overlaps a
    masked position. A finding that strictly contains masked positions, with
    unmasked text on a side, is about that context (an email's From ... Subject
    block is "message contents" whatever its values), not a value that remains.
    """
    Masked(redacted.placed).check(documents, detect)


MAX_RESIDUALS = 200  # web W14: distinct (code, data type, place) kept per file; the rest counted


class Masked:
    """Masked positions of one output, looked up by locus in O(log n), so a
    re-scan of a large file in batches stays linear (Wave 3).

    web W14 (PRD R7): with collect=True, check() notes every leftover (its code, data type
    and place, never the value) in `residuals` instead of stopping at the first; the caller
    refuses the copy when there is any."""

    def __init__(self, placed: Iterable[tuple[str, int, int, str]],
                 approved: set[tuple[str, str, str]] | None = None, collect: bool = False):
        self._collect = collect
        self._residuals: dict[tuple[str, str, str], int] = {}
        self.residuals_dropped = 0
        # gap T52a: (entity, key_id, digest) of values approved for redaction and never kept.
        # A finding outside every reported mask whose fingerprint is one of them is a value
        # the writer left at a position it did not report: refused (approved_value_left).
        # Needs findings with fingerprints (detect with the key ring's fingerprinter).
        self._approved = approved or set()
        by_locus: dict[str, list[tuple[int, int]]] = {}
        self._styles: dict[tuple[str, int, int], set[str]] = {}
        for locus, start, end, style in placed:
            by_locus.setdefault(locus, []).append((start, end))
            self._styles.setdefault((locus, start, end), set()).add(style)
        self._loci = {}
        for locus, ranges in by_locus.items():
            ranges.sort()
            ends = [end for _start, end in ranges]
            # Non-overlapping ranges have sorted ends too; otherwise look at all.
            ordered = all(a <= b for a, b in zip(ends, ends[1:]))
            self._loci[locus] = (ranges, ends if ordered else None)

    def hit(self, locus: str, start: int, end: int) -> bool:
        entry = self._loci.get(locus)
        if entry is None:
            return False
        ranges, ends = entry
        if ends is None:
            return any(_left_over(start, end, a, b) for a, b in ranges)
        index = bisect.bisect_right(ends, start)  # first range ending after start
        while index < len(ranges) and ranges[index][0] < end:
            if _left_over(start, end, *ranges[index]):
                return True
            index += 1
        return False

    def _holding(self, locus: str, start: int, end: int) -> list[tuple[int, int, set[str]]]:
        """Masked positions that hold all of start..end (equal included)."""
        entry = self._loci.get(locus)
        if entry is None:
            return []
        ranges = entry[0]
        index = bisect.bisect_right(ranges, (start, float("inf")))  # ranges starting <= start
        return [(a, b, self._styles[(locus, a, b)]) for a, b in ranges[:index]
                if a <= start and end <= b]

    def check(self, documents: Iterable[Document], detect: Callable[[Document], list[Any]]) -> None:
        for document in documents:
            texts: dict[str, list[tuple[int, str]]] | None = None
            for finding in detect(document):
                locus, start, end = canonical_position(finding.anchor.path, finding.start,
                                                       finding.end)
                locus = _canonical_text_locus(locus)
                if not self.hit(locus, start, end):
                    fingerprint = getattr(finding, "fingerprint", None)
                    if self._approved and fingerprint is not None and any(
                            (finding.entity, key_id, digest) in self._approved
                            for key_id, digest in ((fingerprint.key_id, fingerprint.digest),
                                                   *fingerprint.retired.items())):
                        self._left("approved_value_left", finding.entity, locus)
                    continue
                # gap T38: wholly inside one masked position that holds a mask's shape in
                # the stored copy: the detector read the mask. The text comes from this
                # extraction, never from the writer.
                if texts is None:
                    texts = {}
                    for segment in document.segments:
                        seg_locus, base, _end = canonical_position(segment.anchor.path, 0,
                                                                   len(segment.text))
                        texts.setdefault(_canonical_text_locus(seg_locus), []).append(
                            (base, segment.text))
                if not any(_mask_shaped(texts.get(locus, ()), a, b, styles)
                           for a, b, styles in self._holding(locus, start, end)):
                    self._left("residual_detection", finding.entity, locus)

    def _left(self, code: str, entity: str, locus: str) -> None:
        if not self._collect:
            raise RedactionError(code)
        key = (code, entity, locus)
        if key in self._residuals or len(self._residuals) < MAX_RESIDUALS:
            self._residuals[key] = self._residuals.get(key, 0) + 1
        else:
            self.residuals_dropped += 1

    @property
    def residuals(self) -> list[dict[str, Any]]:
        """What was left, in the order it was found: {code, entity, locus, count}."""
        return [{"code": code, "entity": entity, "locus": locus, "count": count}
                for (code, entity, locus), count in self._residuals.items()]


def approved_values(items: Iterable[dict[str, Any]]) -> set[tuple[str, str, str]]:
    """gap T52a: (entity, key_id, digest) of the values an approval redacts and nowhere keeps
    (a value kept at one place and redacted at another may rightly stay in the copy)."""
    def key(item: dict[str, Any]) -> tuple[str, str, str] | None:
        if item.get("value_digest") and item.get("key_id"):
            return (item["entity"], item["key_id"], item["value_digest"])
        return None

    redacted = {key(i) for i in items if i["decision"] == "redact"} - {None}
    kept = {key(i) for i in items if i["decision"] != "redact"} - {None}
    return {k for k in redacted - kept if k is not None}


def _mask_shaped(segments: Iterable[tuple[int, str]], start: int, end: int,
                 styles: set[str]) -> bool:
    for base, text in segments:
        if base <= start and end <= base + len(text):
            held = text[start - base:end - base]
            return any(MASK_SHAPES[style](held) for style in styles if style in MASK_SHAPES)
    return False  # not inside one segment: not shown to be a mask


def _left_over(start: int, end: int, m_start: int, m_end: int) -> bool:
    if not (start < m_end and m_start < end):
        return False  # no overlap
    contains = start <= m_start and m_end <= end
    return not (contains and (start < m_start or m_end < end))
