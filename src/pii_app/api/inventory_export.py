"""The Data Inventory as the spreadsheet a privacy officer hands over (web W62): CSV of the level
on screen, or XLSX with a Systems sheet, an Objects sheet and an About sheet. Same rows, filters
and rules as the page; data types and counts only, never a value.

- The file carries its own caveats (the About sheet, or leading "#" lines in a CSV): the scan
  range, the filters, that candidate regulations are not legal advice, and that "None found"
  never means a source holds no personal data.
- CSV cells go through the shared guard (transform/spreadsheet.csv_cell); every XLSX cell is
  typed text, so nothing in it can run as a formula and no apostrophe shows.
- Objects are written system by system in the systems list's order, worst first within each,
  one system's rows in memory at a time.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

from ..audit.keys import KeyRing
from ..policy.catalog import type_name
from ..store.store import Store
from ..transform.spreadsheet import csv_cell
from .inventory import Filters, inventory, system_objects

RISK_WORDS = {"RESTRICTED": "High", "CONFIDENTIAL": "Medium",
              "column_names_only": "Column names only", "none_found": "None found"}
COVERAGE_WORDS = {"complete": "Read in full", "sampled": "Sampled", "metadata_only": "Column names only",
                  "failed": "Failed", "partial": "Partly read",
                  "none_listed": "Nothing listed"}  # web W65
STATE_WORDS = {"scanned": "Scanned", "not_scanned_yet": "Not scanned yet",
               "no_longer_scanned": "No longer scanned"}
NOTES = (
    "Candidate regulations are candidates without legal review, not legal advice.",
    "None found means nothing was detected in what was read, not that the data holds no "
    "personal data.",
    "Needs action counts findings of the latest read nobody has marked not sensitive.",
    "Data types marked 'not seen in the latest read' were found by an earlier, complete-enough "
    "read; an incomplete latest read could not check them again.",
)
SYSTEM_COLUMNS = ["system", "kind", "state", "no_longer_scanned_since", "scanning", "risk",
                  "data_types", "not_seen_in_latest_read", "from_column_names", "needs_action",
                  "owner", "owner_set_by", "application", "organization", "department", "hosting",
                  "residency", "coverage", "objects", "newest_read", "oldest_read",
                  "candidate_regulations"]
OBJECT_COLUMNS = ["system", "object", "object_type", "shape", "risk", "data_types",
                  "not_seen_in_latest_read", "from_column_names", "needs_action", "coverage",
                  "messages", "newest_read", "oldest_read", "candidate_regulations"]


def _when(ms: int | None) -> str:
    return "" if ms is None else datetime.fromtimestamp(ms / 1000, UTC).strftime("%Y-%m-%d %H:%M UTC")


def _types(row: dict[str, Any], flag: str | None) -> str:
    chosen = [t["name"] for t in row["types"]
              if (flag is None and not t["unverified"] and not t["from_column_names"])
              or (flag is not None and t[flag])]
    return "; ".join(chosen)


def _coverage(view: dict[str, Any] | None) -> str:
    if view is None:
        return ""
    worst = view["worst"]
    if worst == "sampled" and view["sample"]:
        return f"Sampled · {view['sample']['read']} of {view['sample']['total']} rows"
    counts = view["counts"]
    total = sum(counts.values())
    if worst in ("failed", "partial") and total > 1:
        return (f"{counts['failed']} failed, {counts['partial']} partly read of {total}")
    return COVERAGE_WORDS[worst]


HOSTING_WORDS = {"on_prem": "On-premises", "cloud": "Cloud / SaaS", "this_computer": "This computer"}


def _system_row(row: dict[str, Any]) -> list[Any]:
    owner = row["owner"] or {}
    app = row.get("application") or {}  # web W119
    hosting = HOSTING_WORDS.get(row.get("hosting") or "", "")
    return [row["name"], row["kind"], STATE_WORDS[row["state"]], _when(row["deleted_ms"]),
            "yes" if row["run_state"] == "scanning" else "", RISK_WORDS.get(row["risk"], ""),
            _types(row, None), _types(row, "unverified"), _types(row, "from_column_names"),
            row["needs_action"], owner.get("owner", ""), owner.get("set_by", ""),
            app.get("name") or "", app.get("organization") or "", app.get("department") or "",
            f"{hosting} (from its connector)" if hosting and row.get("hosting_derived") else hosting,
            row.get("residency") or "",
            _coverage(row["coverage"]), row["objects"], _when(row["newest_ms"]),
            _when(row["oldest_ms"]), "; ".join(row["regulations"])]


def _object_row(system: str, row: dict[str, Any]) -> list[Any]:
    return [system, row["name"], row["object_type"], row["shape"], RISK_WORDS[row["risk"]],
            _types(row, None), _types(row, "unverified"), _types(row, "from_column_names"),
            row["needs_action"], _coverage(row["coverage"]),
            "" if row["messages"] is None else row["messages"], _when(row["newest_ms"]),
            _when(row["oldest_ms"]), "; ".join(row["regulations"])]


def _about(view: dict[str, Any], filters: Filters, system: str | None) -> list[list[str]]:
    applied = []
    if filters.types:
        applied.append("data type: " + " or ".join(type_name(t) for t in filters.types))
    for label, value in (("kind", filters.kind), ("shape", filters.shape),
                         ("object type", filters.object_type),
                         ("candidate regulation", filters.regulation)):
        if value:
            applied.append(f"{label}: {value}")
    if filters.q:
        applied.append(f"name contains: {filters.q}")
    if filters.high_risk:
        applied.append("high risk only")
    if filters.not_fully_read:
        applied.append("not fully read only")
    rng = view["range"]
    return [["Data Inventory", ""],
            ["Newest scan", _when(rng["newest_ms"])], ["Oldest scan", _when(rng["oldest_ms"])],
            ["System", system or "all matching systems"],
            ["Filters", "; ".join(applied) or "none"],
            *(["Note", note] for note in NOTES)]


def _objects(store: Store, systems: list[dict[str, Any]], filters: Filters, is_admin: bool,
             keyring: KeyRing | None) -> Iterator[list[Any]]:
    object_filters = Filters(types=filters.types, shape=filters.shape,
                             object_type=filters.object_type, regulation=filters.regulation)
    for system in systems:
        view = system_objects(store, system["name"], object_filters, limit=None,
                              is_admin=is_admin, keyring=keyring)
        for row in (view or {}).get("objects", []):
            yield _object_row(system["name"], row)


def _scope(store: Store, filters: Filters, system: str | None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    view = inventory(store, filters)
    systems = view["systems"]
    if system is not None:
        systems = [s for s in inventory(store, Filters())["systems"] if s["name"] == system]
    return view, systems


def export_csv(store: Store, filters: Filters, level: str, system: str | None = None, *,
               is_admin: bool = False, keyring: KeyRing | None = None) -> Iterator[str]:
    """CSV of one level, caveats first as "#" lines; written as it goes."""
    view, systems = _scope(store, filters, system)
    buffer = io.StringIO()
    writer = csv.writer(buffer)

    def flush() -> str:
        text = buffer.getvalue()
        buffer.seek(0)
        buffer.truncate()
        return text

    for label, value in _about(view, filters, system):
        buffer.write(f"# {label}: {value}\n" if value else f"# {label}\n")
    if level == "systems":
        writer.writerow(SYSTEM_COLUMNS)
        for row in systems:
            writer.writerow([csv_cell(v) for v in _system_row(row)])
        yield flush()
        return
    writer.writerow(OBJECT_COLUMNS)
    yield flush()
    for values in _objects(store, systems, filters, is_admin, keyring):
        writer.writerow([csv_cell(v) for v in values])
        if buffer.tell() > 64_000:
            yield flush()
    yield flush()


def export_xlsx(store: Store, filters: Filters, system: str | None = None, *,
                is_admin: bool = False, keyring: KeyRing | None = None) -> bytes:
    """XLSX with Systems, Objects and About sheets; every cell typed text."""
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell

    view, systems = _scope(store, filters, system)
    book = Workbook(write_only=True)

    def sheet(title: str, header: list[str], rows: Any) -> None:
        ws = book.create_sheet(title)

        def text_row(values: list[Any]) -> list[WriteOnlyCell]:
            cells = []
            for value in values:
                cell = WriteOnlyCell(ws, value="" if value is None else str(value))
                cell.data_type = "s"  # never a formula, no apostrophe
                cells.append(cell)
            return cells

        if header:
            ws.append(text_row(header))
        for values in rows:
            ws.append(text_row(values))

    sheet("Systems", SYSTEM_COLUMNS, (_system_row(r) for r in systems))
    sheet("Objects", OBJECT_COLUMNS, _objects(store, systems, filters, is_admin, keyring))
    sheet("About", [], _about(view, filters, system))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
