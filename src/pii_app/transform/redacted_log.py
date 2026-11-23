"""The Redacted Log (web W13; PRD R5, R9, X10): one row per redacted value.

Each row is a current finding that the scan's current redaction run redacted (approved
Redact, in a file whose redacted copy was verified): its data type, the masked output the
copy holds, the value's shape (web K1, K8), its file and place, the style, when the file
was verified and who approved.

Never a value. The masked output is worked out from the shape, not the value, and only for
styles whose output says nothing about the value beyond its shape: blackout and asterisks
(the shape's length; a shape is capped, audit/shape.py) and label. For every other style
(hash, pseudonymize, tokenize, generalize, partial) the output is derived from the value,
so the row names the style and leaves the output out.

PRD X9, X10: an image or PDF copy is a picture, so every value in it is drawn as a black box
whatever the style ("boxes"), and a PDF's form fields are not in the copy at all
("removed"); such a row says so and has no output. Everywhere else the copy writes the
style's output ("text").

The log is a reviewer's (shapes and places of every redacted value) and each view of it, or
download, is on the scan's timeline (routes.py).
"""

import csv
import io
from typing import Any

from ..store.store import Store
from .preview import section_output
from .redact import RedactionError, mask, style_options
from .redact_image import IMAGE_FORMATS

FROM_SHAPE = ("blackout", "asterisks", "label")
CSV_COLUMNS = ["data_type", "masked_output", "shape", "file", "location", "style", "drawn",
               "redacted_ms", "approved_by"]


def drawn_as(extension: str | None, locus: str) -> str:
    """How the copy holds a value at this place: "text", "boxes" or "removed"."""
    if extension in IMAGE_FORMATS:
        return "boxes"
    return section_output(extension or "", locus)


def masked_output(shape: str | None, entity: str, style: str | None, options: Any,
                  number: int | None) -> str | None:
    """What the copy holds in place of the value, when that is known without the value."""
    if style not in FROM_SHAPE or (shape is None and style != "label"):
        return None
    return mask(shape or "", entity, style, options, number)


def redacted_log(store: Store, scan_id: str, *, entity: str | None = None,
                 file_id: str | None = None, style: str | None = None, offset: int = 0,
                 limit: int | None = None) -> dict[str, Any]:
    """One page of the log, with the total that matches the filters. Empty before a run,
    and once the scan's files (and with them its findings) are deleted."""
    scan = store.get_scan(scan_id)
    run = store.current_run(scan_id)
    empty: dict[str, Any] = {"rows": [], "total": 0, "offset": offset, "run": None,
                             "files_state": scan["files_state"] if scan else None}
    if run is None:
        return empty
    try:
        options = style_options(run["style_options"])
    except RedactionError:  # options saved by an older version: no output, never a guess
        options = None
    rows, total = store.redacted_values(scan_id, run["id"], run["approval_id"], entity=entity,
                                        scan_file_id=file_id, style=style, offset=offset,
                                        limit=limit)
    out = []
    for r in rows:
        drawn = drawn_as(r["extension"], r["locus"])
        out.append({
            "id": r["id"], "entity": r["entity"], "shape": r["shape"],
            "masked_output": (masked_output(r["shape"], r["entity"], r["style"], options,
                                            r["label_number"])
                              if options is not None and drawn == "text" else None),
            "file_id": r["scan_file_id"], "file": r["display_name"], "locus": r["locus"],
            "style": r["style"], "drawn": drawn, "redacted_ms": r["finished_ms"],
            "approved_by": run["approved_by"],
        })
    return {**empty, "total": total, "rows": out,
            "run": {"id": run["id"], "approved_by": run["approved_by"],
                    "approved_ms": run["approved_ms"]}}


def _cell(value: Any) -> str:
    """A leading = + - @ (a shape can start with +) is prefixed with ' so a spreadsheet does
    not run it as a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def log_csv(store: Store, scan_id: str, **filters: Any) -> str:
    """Every row that matches the filters, as CSV."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    for r in redacted_log(store, scan_id, **filters)["rows"]:
        writer.writerow([_cell(r[k]) for k in ("entity", "masked_output", "shape", "file", "locus",
                                               "style", "drawn", "redacted_ms", "approved_by")])
    return out.getvalue()
