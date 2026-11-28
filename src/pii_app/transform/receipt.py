"""A redacted copy's verification receipt (web W55, redesign E2): what was approved, what was
written, what the re-scan of the copy found, who approved it and when, and the versions that
did the detection and the verification. Counts, data types, places and codes only; never a value.

Built from rows that Delete Scan Files Now keeps (store.redaction_receipt), so a receipt reads the
same after the files are gone, the file then named "File N" as everywhere else.

One receipt per real status of the file's row (redaction_service):
  verified       counts written; the re-scan found no approved value left and no new detection
  not_redacted   not written: leftovers by kind, data type, place and count, or the refusal's
                 reason; counts are "approved", not "written"
  failed         nothing written; the reason; counts "approved"
  queued/running in progress
Zero findings never read as safe (CLAUDE.md): the verified wording says what the re-scan found,
not that the file is clean.
"""

from typing import Any

from .report_pdf import MARGIN, PAGE_W, REASONS, _document, _Pages, _type, _when, fit

STATEMENTS = {
    "verified": "The re-scan of the copy found no approved value left and no new detection.",
    "not_redacted": "Not written: the copy was not kept.",
    "failed": "Nothing was written.",
    "queued": "In progress.",
    "running": "In progress.",
}
LEFTOVERS = {**{code: REASONS[code] for code in ("residual_detection", "approved_value_left")},
             "residuals_not_listed": "More places, not listed"}


def _name(entity: str | None) -> str | None:
    return None if entity is None else _type(entity)


def build_receipt(row: dict[str, Any]) -> dict[str, Any]:
    run, file = row["run"], row["file"]
    status = file["status"]
    counts = file.get("counts")
    residuals = file.get("residuals") or []
    statement = STATEMENTS.get(status, status)
    if status == "not_redacted" and residuals:
        statement = "Not written: the re-scan found values left."
    elif status == "not_redacted" and file.get("reason_code"):
        statement = f"Not written: {REASONS.get(file['reason_code'], file['reason_code'])}."
    return {
        "scan_name": row["scan_name"],
        "files_deleted": row["files_deleted"],
        "file": {"id": file["scan_file_id"], "name": file["display_name"], "ordinal": file["ordinal"]},
        "run": {"id": run["id"], "state": run["state"], "approved_by": run["approved_by"],
                "approved_ms": run["approved_ms"], "started_ms": run["started_ms"],
                "finished_ms": file.get("finished_ms") or run["finished_ms"]},
        "status": status,
        "statement": statement,
        "reason_code": file.get("reason_code"),
        "reason": REASONS.get(file["reason_code"], file["reason_code"]) if file.get("reason_code") else None,
        # None: recorded before migration 0032, or still in progress
        "counts_kind": None if counts is None else ("written" if status == "verified" else "approved"),
        "counts": None if counts is None else [
            {"entity": entity, "name": _name(entity), "count": count}
            for entity, count in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))],
        "leftovers": [{"code": r["code"], "label": LEFTOVERS.get(r["code"], r["code"]),
                       "entity": r.get("entity"), "name": _name(r.get("entity")),
                       "place": r.get("locus"), "count": r["count"]} for r in residuals],
        "versions": {"detection": row["detection_versions"], "verification": run.get("versions")},
    }


def receipt_pdf(receipt: dict[str, Any], now_ms: int) -> bytes:
    """The receipt as a PDF (the W17 writer: standard fonts, so a character outside WinAnsi
    prints as "?"; the JSON is exact)."""
    out = _Pages()
    out.line("Verification Receipt", 18, bold=True)
    out.line(f"{receipt['file']['name']} - {receipt['scan_name']}", 12, gap=6)
    out.line(f"Generated {_when(now_ms)}", 9)
    out.y -= 6
    out.rule()
    run = receipt["run"]
    versions = receipt["versions"]
    facts = [
        ("Status", receipt["statement"]),
        ("Approved", f"by {run['approved_by']} on {_when(run['approved_ms'])}"),
        ("Finished", _when(run["finished_ms"])),
        ("Detection", _versions(versions["detection"])),
        ("Verification", _versions(versions["verification"])),
    ]
    if receipt["reason"]:
        facts.insert(1, ("Reason", receipt["reason"]))
    if receipt["files_deleted"]:
        facts.append(("Files", "Deleted; this receipt was kept"))
    for label, value in facts:
        out.need(15)
        out.y -= 15
        out.text(MARGIN, label, 10, bold=True)
        out.text(MARGIN + 95, fit(value, PAGE_W - 2 * MARGIN - 95, 10), 10)
    title = "Written, by data type" if receipt["counts_kind"] == "written" else "Approved for redaction, by data type"
    out.table(title, [("Data type", 395, False), ("Values", 100, True)],
              [[c["name"], c["count"]] for c in receipt["counts"]] if receipt["counts"]
              else [["Counts not recorded" if receipt["counts"] is None else "None", "-"]])
    if receipt["leftovers"]:
        out.table("Left after verification", [("What", 190, False), ("Data type", 110, False),
                                              ("Place", 135, False), ("Times", 60, True)],
                  [[r["label"], r["name"] or "-", r["place"] or "more places", r["count"]]
                   for r in receipt["leftovers"]])
    out.y -= 4
    out.paragraph("Values are never shown on a receipt. A re-scan can miss values, as detection can; "
                  "this receipt does not make the copy compliant, anonymous or safe to share.")
    return _document(out.pages)


def _versions(versions: dict[str, Any] | None) -> str:
    if not versions:
        return "Not recorded"
    keys = ("policy_version", "model_reference", "normalization_version", "extraction_version")
    return ", ".join(f"{k.split('_')[0]} {versions[k]}" for k in keys if versions.get(k) is not None) or "Not recorded"
