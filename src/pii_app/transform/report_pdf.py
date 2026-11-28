"""The upload scan's summary report as PDF (web W17; PRD R8): the numbers of Scan Results and of
the CSV report (jobs/report.write_scan_report), laid out to read and print.

Counts, the scan's and its files' (masked) names, data-type names and fixed codes only; never a
value, masked or not. The report always says that zero findings, or everything redacted, does
not make the files compliant, anonymous or safe to share (CLAUDE.md).

Written here, with no PDF library (decided 2026-11-23): PDF 1.4, the standard Helvetica fonts
(not embedded) in WinAnsi encoding, one compressed content stream per A4 page. Characters
outside that encoding (Hindi or Chinese file names, say) are printed as "?"; the CSV report
keeps every name exactly. A long name or code is cut with "..." to fit its column.
"""

import zlib
from datetime import UTC, datetime
from typing import Any

from ..policy.catalog import DATA_TYPES, PACK_LABELS

PAGE_W, PAGE_H, MARGIN = 595.0, 842.0, 50.0
# Helvetica's widths (thousandths of the font size) for ASCII 32-126, from its AFM metrics
_WIDTHS = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
           *[556] * 10, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778,
           722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667,
           667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556, 556, 222,
           222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500,
           334, 260, 334, 584]
BOLD_FACTOR = 1.08  # Helvetica-Bold is a little wider; measured on the safe side

REASONS = {  # the not-redacted reason codes a reader meets most, in words (web copy/reasons.ts)
    "kept_needs_review": "Kept: needs review, and nobody chose Redact",
    "kept_by_reviewer": "Kept by reviewer", "dismissed": "Dismissed by a reviewer",
    "report_only": "Report only: its data type is reported, not redacted",
    "format_not_supported": "Redaction for this file type isn't available yet",
    "file_not_fully_scanned": "Part of the file wasn't scanned",
    "residual_detection": "A value was still detected after masking",
    "approved_value_left": "A value approved for redaction was still in the copy",
    # web W55: the failures a receipt can show (redaction_service)
    "verification_failed": "The copy could not be verified", "redaction_failed": "The copy could not be written",
    "redaction_memory_limit": "The file needed more memory than redaction is allowed",
    "source_map_mismatch": "The file read differently from when it was scanned",
    "vault_unavailable": "The token vault could not be reached",
    "vault_token_conflict": "The token vault changed while the copy was written",
    "vault_value_erased": "A value was erased from the token vault meanwhile",
}
COVERAGE = {"scanned": "Scanned", "partial": "Partly scanned", "not_scanned": "Not scanned",
            "failed": "Couldn't be read", None: "Not scanned"}
OUTCOME = {"awaiting": "Awaiting approval", "queued": "Queued", "running": "Redacting",
           "verified": "Redacted and verified", "not_redacted": "Not redacted", "failed": "Failed"}
NOTE = ("Detection can miss values, and a file that was only partly scanned may hold more. These "
        "counts do not make the files compliant, anonymous or safe to share. Values are never "
        "shown in this report.")


def _text(value: object) -> str:
    """WinAnsi text: what the encoding lacks becomes "?"."""
    return ("" if value is None else str(value)).encode("cp1252", "replace").decode("cp1252")


def width(text: str, size: float, bold: bool = False) -> float:
    units = sum(_WIDTHS[ord(c) - 32] if 32 <= ord(c) <= 126 else 600 for c in text)
    return units * size / 1000 * (BOLD_FACTOR if bold else 1)


def fit(text: str, room: float, size: float, bold: bool = False) -> str:
    text = _text(text)
    if width(text, size, bold) <= room:
        return text
    while text and width(text + "...", size, bold) > room:
        text = text[:-1]
    return text + "..."


def wrap(text: str, room: float, size: float) -> list[str]:
    lines, line = [], ""
    for word in _text(text).split():
        trial = f"{line} {word}".strip()
        if line and width(trial, size) > room:
            lines.append(line)
            line = word
        else:
            line = trial
    return [*lines, line] if line else lines


def _escape(text: str) -> bytes:
    return (text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            .encode("cp1252", "replace"))


class _Pages:
    """Lines placed top to bottom; a new page when the next does not fit."""

    def __init__(self) -> None:
        self.pages: list[list[bytes]] = [[]]
        self.y = PAGE_H - MARGIN

    def need(self, height: float) -> None:
        if self.y - height < MARGIN + 20:  # room for the footer
            self.pages.append([])
            self.y = PAGE_H - MARGIN

    def text(self, x: float, text: str, size: float = 10, bold: bool = False) -> None:
        font = b"/F2" if bold else b"/F1"
        self.pages[-1].append(b"BT " + font + b" %.1f Tf %.2f %.2f Td (" % (size, x, self.y)
                              + _escape(text) + b") Tj ET")

    def rule(self) -> None:
        self.pages[-1].append(b"0.8 G 0.5 w %.2f %.2f m %.2f %.2f l S 0 G"
                              % (MARGIN, self.y, PAGE_W - MARGIN, self.y))

    def line(self, text: str, size: float = 10, bold: bool = False, gap: float = 4) -> None:
        self.need(size + gap)
        self.y -= size + gap
        self.text(MARGIN, fit(text, PAGE_W - 2 * MARGIN, size, bold), size, bold)

    def paragraph(self, text: str, size: float = 9) -> None:
        for part in wrap(text, PAGE_W - 2 * MARGIN, size):
            self.line(part, size, gap=3)

    def table(self, title: str, columns: list[tuple[str, float, bool]], rows: list[list[Any]]) -> None:
        """columns: (heading, width in points, numbers right-aligned)."""
        self.need(40)
        self.y -= 12
        self.line(title, 12, bold=True, gap=6)
        self._row([c[0] for c in columns], columns, bold=True)
        self.y -= 3  # the line clears the headings' descenders
        self.rule()
        for row in rows:
            self._row(row, columns)
        self.y -= 4

    def _row(self, cells: list[Any], columns: list[tuple[str, float, bool]], bold: bool = False) -> None:
        size = 9
        self.need(size + 5)
        self.y -= size + 5
        x = MARGIN
        for value, (_, room, numeric) in zip(cells, columns, strict=True):
            text = fit(f"{value:,}" if isinstance(value, int) else str(value or "-"), room - 6, size, bold)
            left = x + room - 6 - width(text, size, bold) if numeric else x
            self.text(left, text, size, bold)
            x += room


def _when(ms: int | None) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%d %H:%M UTC") if ms else "-"


def _type(entity: str) -> str:
    return DATA_TYPES[entity][1] if entity in DATA_TYPES else entity.removeprefix("CUSTOM_").replace("_", " ").title()


def _masked(counts: dict[str, Any]) -> str:
    return f"{counts['redacted'] * 100 // counts['detected']}%" if counts["detected"] else "-"


def scan_report_pdf(scan: dict[str, Any], results: dict[str, Any], now_ms: int | None = None) -> bytes:
    """The report for one upload scan, from results.results() (live, or the saved copy once its
    files are deleted)."""
    out = _Pages()
    config = scan.get("config") or {}
    totals, coverage, run = results["totals"], results["coverage"], results.get("run")
    out.line("Scan Report", 18, bold=True)
    out.line(scan["name"], 12, gap=6)
    generated = int(datetime.now(UTC).timestamp() * 1000) if now_ms is None else now_ms
    out.line(f"Generated {_when(generated)}", 9)
    out.y -= 6
    out.rule()
    pack = PACK_LABELS.get(config.get("pack", ""), config.get("pack") or "-")
    facts = [
        ("State", str(scan["state"]).replace("_", " ").capitalize()),
        ("Started", _when(scan.get("started_ms"))), ("Finished", _when(scan.get("finished_ms"))),
        ("Configuration", f"{pack} - {'Strict' if config.get('mode') == 'strict' else 'Balanced'}"),
        ("Files", f"{scan['files_total']}: {coverage['scanned']} scanned, {coverage['partial']} partly "
                  f"scanned, {coverage['not_scanned']} not scanned, {coverage['failed']} couldn't be read"),
        ("Redaction", f"Approved by {run['approved_by']} on {_when(run['approved_ms'])} ({run['state']})"
                      if run else "No redaction approved yet"),
    ]
    if results.get("from_snapshot"):
        facts.append(("Files", f"Deleted {_when(results.get('files_deleted_ms'))}; the counts were kept"))
    for label, value in facts:
        out.need(15)
        out.y -= 15
        out.text(MARGIN, label, 10, bold=True)
        out.text(MARGIN + 95, fit(value, PAGE_W - 2 * MARGIN - 95, 10), 10)
    partial = results.get("partial")
    if partial:
        out.y -= 6
        out.line(f"Partial results: the scan is {partial['reason']}; {partial['files_not_scanned']} "
                 "files not scanned. These counts cover the files it read.", 10, bold=True)

    out.y -= 10
    out.line("Totals", 12, bold=True, gap=6)
    out.line(f"{totals['detected']:,} detected = {totals['redacted']:,} redacted + "
             f"{totals['not_redacted']:,} not redacted + {totals['awaiting']:,} awaiting review. "
             f"Masked: {_masked(totals)} of occurrences.")
    unique = totals.get("unique")
    if unique:
        out.line(f"Unique values: {unique['detected']:,} detected, {unique['redacted']:,} redacted, "
                 f"{unique['not_redacted']:,} not redacted, {unique['awaiting']:,} awaiting.")
    out.y -= 4
    out.paragraph(NOTE)

    numbers = [("Detected", 62, True), ("Redacted", 62, True), ("Not redacted", 72, True),
               ("Awaiting", 62, True), ("Masked", 52, True)]
    out.table("By Data Type", [("Data type", 185, False), *numbers],
              [[_type(t["entity"]), t["detected"], t["redacted"], t["not_redacted"], t["awaiting"],
                _masked(t)] for t in results["by_type"]] or [["No findings", 0, 0, 0, 0, "-"]])
    out.table("By File", [("File", 138, False), ("Type", 34, False), ("Coverage", 74, False),
                          ("Detected", 48, True), ("Redacted", 48, True), ("Not red.", 44, True),
                          ("Redaction", 109, False)],
              [[f["name"], (f.get("extension") or "")[1:].upper(), COVERAGE.get(f["coverage"], f["coverage"]),
                f["detected"], f["redacted"], f["not_redacted"], OUTCOME.get(f["outcome"], f["outcome"])]
               for f in results["files"]])
    if results["not_redacted_reasons"]:
        out.table("Not Redacted, and Why", [("Reason", 395, False), ("Occurrences", 100, True)],
                  [[REASONS.get(r["reason"], r["reason"]), r["count"]] for r in results["not_redacted_reasons"]])
    residuals = [(f["name"], r) for f in results["files"] for r in (f.get("residuals") or [])]
    if residuals:  # web W14 (PRD R7)
        out.table("Left After Verification (copies not kept)",
                  [("File", 150, False), ("Data type", 120, False), ("Location", 165, False),
                   ("Times", 60, True)],
                  [[name, _type(r["entity"]) if r["entity"] else "-", r["locus"] or "more places",
                    r["count"]] for name, r in residuals])
    return _document(out.pages)


def _document(pages: list[list[bytes]]) -> bytes:
    """A PDF of the pages' drawing operators, with "Page n of m" at the foot of each."""
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",  # the page tree, once the pages are numbered
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>",
    ]
    kids = []
    for number, ops in enumerate(pages, start=1):
        footer = f"Page {number} of {len(pages)}"
        ops = [*ops, b"BT /F1 8 Tf %.2f %.2f Td (" % (PAGE_W - MARGIN - width(footer, 8), MARGIN - 20)
               + _escape(footer) + b") Tj ET"]
        stream = zlib.compress(b"\n".join(ops))
        objects.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(stream) + stream
                       + b"\nendstream")
        content = len(objects)
        objects.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] /Contents %d 0 R "
                       b"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>"
                       % (PAGE_W, PAGE_H, content))
        kids.append(len(objects))
    objects[1] = (b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids)
                  + b"] /Count %d >>" % len(kids))
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % index + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)
