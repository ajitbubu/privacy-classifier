"""Redaction writers, keyed by file extension (eng D1, D15).

WRITERS is the single source for which file types can get a redacted copy;
GET /v1/limits derives its "redactable" list from it, so the UI never states a
capability the backend lacks.

A writer takes the original bytes and the approved spans, already merged so no
two overlap (RedactionService, eng D24), and returns the redacted bytes.
Positions are never found by searching for text: each span is the stored
canonical position (store.canonical_position) of an occurrence, mapped back to
the source through the same parse extraction used:

  TXT  loci "text" (whole file) or "txt/chars" (chunked): absolute offsets in
       the decoded text, so the span is replaced in place.
  CSV  locus "csv/row/<n>": offsets into the synthesized "Header: value" row
       segment; each must fall inside one cell's value (or one header cell whose
       text extraction kept as-is) or the file is refused, never half-masked.

Verification (eng D15), both must pass or no output is produced:
  1. positional: the output is parsed the same way and every span's new position
     holds exactly its masked form;
  2. re-scan (rescan()): detection over the output finds nothing that overlaps a
     masked position. Label tokens like [EMAIL ADDRESS] are not values.

TXT and CSV are fully covered by extraction, so nothing is stripped and the
removal inventory is empty. Errors carry fixed codes only, never values.
"""

import csv
import io
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import NamedTuple

from .catalog import label_for
from .extract import _decode_text, csv_dialect, table_segments
from .schema import Document, ScanError
from .store import canonical_position

# Strictest first: when overlapping spans merge, the earlier style wins (eng D17).
STYLES = ("blackout", "asterisks", "label", "partial")
PARTIAL_KEEP = 4  # trailing letters/digits a partial mask keeps
PARTIAL_MIN = 8  # values with fewer letters/digits are masked completely
BOM = "﻿"


class RedactionError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class Span(NamedTuple):
    locus: str
    start: int
    end: int
    entity: str
    style: str


@dataclass
class Redacted:
    data: bytes
    masked: int  # spans replaced and verified
    removals: list[str] = field(default_factory=list)  # parts stripped (none for TXT/CSV)
    # (locus, start, end, style) of each masked form in the output, for rescan().
    placed: list[tuple[str, int, int, str]] = field(default_factory=list)


def mask(value: str, entity: str, style: str) -> str:
    """The masked form of one value. Only the writer, in memory, sees `value`."""
    if style == "blackout":
        return "█" * len(value)
    if style == "asterisks":
        return "*" * len(value)
    if style == "label":
        return f"[{label_for(entity)}]"
    if style == "partial":
        alnum = sum(ch.isalnum() for ch in value)
        keep = PARTIAL_KEEP if alnum >= PARTIAL_MIN else 0
        out, seen = [], 0
        for ch in value:
            if ch.isalnum():
                seen += 1
                out.append(ch if seen > alnum - keep else "*")
            else:
                out.append(ch)  # separators keep the value's shape
        return "".join(out)
    raise RedactionError("unknown_style")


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

TXT_LOCI = {"text", "txt/chars"}


def _decode(data: bytes) -> str:
    try:
        return _decode_text(data)
    except ScanError as exc:
        raise RedactionError(exc.code) from None


def redact_txt(data: bytes, spans: Iterable[Span]) -> Redacted:
    ordered = _check(list(spans))
    if any(span.locus not in TXT_LOCI for span in ordered):
        raise RedactionError("position_unmapped")
    # "text" and "txt/chars" both count from the start of the decoded file, so
    # spans from a chunked and an unchunked scan share one coordinate space.
    ordered.sort(key=lambda s: (s.start, s.end))
    for before, after in zip(ordered, ordered[1:]):
        if after.start < before.end:
            raise RedactionError("overlapping_spans")
    text = _decode(data)
    if ordered and ordered[-1].end > len(text):
        raise RedactionError("position_out_of_range")
    replacements = [(s.start, s.end, mask(text[s.start:s.end], s.entity, s.style))
                    for s in ordered]
    output, placed = _apply(text, replacements)
    out = _decode(_encode(output, data))
    for (start, end), (_s, _e, replacement) in zip(placed, replacements):
        if out[start:end] != replacement:
            raise RedactionError("verification_failed")
    return Redacted(data=_encode(output, data), masked=len(ordered),
                    placed=[("text", start, end, s.style)
                            for (start, end), s in zip(placed, ordered)])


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


def _row_cells(rows: list[list[str]]) -> dict[int, tuple[str, list[_Cell]]]:
    """Row number -> (segment text, cells), rebuilt with table_segments' rules and
    checked against its output so a drift between the two refuses the file."""
    expected = {spec["path"]: spec["text"] for spec in table_segments(rows, "csv")}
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
    if {f"csv/row/{n}": text for n, (text, _cells) in built.items()} != expected:
        raise RedactionError("source_map_mismatch")
    return built


def _parse_csv(text: str, dialect) -> list[list[str]]:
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
            (start, end, mask(value[start:end], span.entity, span.style))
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
    for locus, locus_spans in by_locus.items():
        source, _cells = cells_by_row[_row_number(locus)]
        locus_spans.sort(key=lambda s: s.start)
        replacements = [(s.start, s.end, mask(source[s.start:s.end], s.entity, s.style))
                        for s in locus_spans]
        _expected, positions = _apply(source, replacements)
        row = out_rows.get(_row_number(locus))
        for (start, end), (_s, _e, replacement), span in zip(positions, replacements,
                                                              locus_spans):
            if row is None or row[0][start:end] != replacement:
                raise RedactionError("verification_failed")
            placed.append((locus, start, end, span.style))
    return Redacted(data=_encode(output, data), masked=len(ordered), placed=placed)


WRITERS: dict[str, Callable[[bytes, Iterable[Span]], Redacted]] = {
    ".txt": redact_txt,
    ".csv": redact_csv,
}


def redactable_extensions() -> list[str]:
    return sorted(WRITERS)


def _canonical_text_locus(locus: str) -> str:
    return "text" if locus == "txt/chars" else locus


def _overlaps(a: dict, b: dict) -> bool:
    return (a.get("scan_file_id") == b.get("scan_file_id")
            and _canonical_text_locus(a["locus"]) == _canonical_text_locus(b["locus"])
            and a["locus_start"] < b["locus_end"] and b["locus_start"] < a["locus_end"])


def merge_spans(items: Iterable[dict]) -> list[Span]:
    """Approved items (locus, locus_start, locus_end, entity, decision, style) ->
    non-overlapping spans for a writer. Keep items are ignored, so overlapping
    characters are redacted (eng D24); overlapping Redact items merge into
    their union with the strictest style, whose entity names the label (D17)."""
    redacts = sorted(
        (i for i in items if i["decision"] == "redact"),
        key=lambda i: (_canonical_text_locus(i["locus"]), i["locus_start"], i["locus_end"]))
    merged: list[dict] = []
    for item in redacts:
        if item["style"] not in STYLES:
            raise RedactionError("unknown_style")
        last = merged[-1] if merged else None
        if last is not None and _overlaps(last, item):
            last["locus_end"] = max(last["locus_end"], item["locus_end"])
            if STYLES.index(item["style"]) < STYLES.index(last["style"]):
                last["style"], last["entity"] = item["style"], item["entity"]
        else:
            merged.append({**item, "locus": _canonical_text_locus(item["locus"])})
    return [Span(m["locus"], m["locus_start"], m["locus_end"], m["entity"], m["style"])
            for m in merged]


def partly_redacted(items: list[dict]) -> set[str]:
    """Occurrence ids of Keep items that overlap a Redact item: Preview marks them
    "Partly redacted: overlaps a redacted finding" (eng D24)."""
    redacts = [i for i in items if i["decision"] == "redact"]
    return {k["occurrence_id"] for k in items
            if k["decision"] == "keep" and any(_overlaps(k, r) for r in redacts)}


def rescan(redacted: Redacted, documents: Iterable[Document],
           detect: Callable[[Document], list]) -> None:
    """Second verification step: run detection over the output's extracted
    documents and refuse if any finding overlaps a masked position.

    `documents` is the extraction of `redacted.data`; `detect` is the pipeline's
    scan_document (no fingerprinter needed). Findings elsewhere are expected:
    they are values the reviewer chose to keep. Partial masks keep a few
    characters by design; their rule is the positional check (only the masked
    form remains), so they are not re-tested here (eng D15 style rules).
    """
    masked: dict[str, list[tuple[int, int]]] = {}
    for locus, start, end, style in redacted.placed:
        if style != "partial":
            masked.setdefault(locus, []).append((start, end))
    for document in documents:
        for finding in detect(document):
            locus, start, end = canonical_position(finding.anchor.path, finding.start,
                                                   finding.end)
            locus = _canonical_text_locus(locus)
            if any(start < m_end and m_start < end for m_start, m_end in masked.get(locus, ())):
                raise RedactionError("residual_detection")
