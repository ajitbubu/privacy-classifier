"""Masked previews for Redaction Preview (eng D4, D13, D24; design 3C).

Computed on request, never stored. The page's findings are grouped by file;
each file is decrypted and mapped once (D13); only masked strings leave this
module. Values come from the same TXT/CSV source maps the redaction writers use
(no full extraction of an untrusted file inside the API process); other types
return masked=None with a reason, and the UI shows the type label.

Preview mask (D4: a small, deliberate partial reveal, as in the catalog
examples "R**** S*****" and "XXXX XXXX 4821"):
  - dates, ages, card codes and expiries, coordinates, money, message
    contents: every letter and digit masked;
  - secrets: a fixed "••••••••", so even the length is hidden;
  - mostly-digit values with 8+ letters/digits: the last 4 kept;
  - everything else: the first letter of each word kept.
Separators (spaces, dots, @, dashes) are kept so the shape is recognisable.
"""

import csv
import io
import logging

from .catalog import DATA_TYPES
from .extract import _decode_text, csv_dialect, table_segments
from .redact import PARTIAL_MIN, STYLES, _canonical_text_locus, mask, partly_redacted
from .schema import ScanError
from .storage import EncryptedStorage, StorageError
from .store import Store

log = logging.getLogger(__name__)

PAGE_SIZE = 25
SECRET_MASK = "•" * 8
NO_REVEAL = {
    "DATE_OF_BIRTH", "PRIVATE_DATE", "DATE_OF_ADMISSION", "DATE_OF_DISCHARGE", "AGE",
    "CHILD_AGE", "CARD_SECURITY_CODE", "CARD_EXPIRY", "PRECISE_GEOLOCATION",
    "FINANCIAL_DETAILS", "COMMUNICATION_CONTENT",
}


def preview_mask(value: str, entity: str) -> str:
    if entity == "SECRET":
        return SECRET_MASK
    if entity in NO_REVEAL:
        return "".join("*" if ch.isalnum() else ch for ch in value)
    digits = sum(ch.isdigit() for ch in value)
    letters = sum(ch.isalpha() for ch in value)
    if digits >= letters and digits + letters >= PARTIAL_MIN:
        return mask(value, entity, "partial")  # last 4 letters/digits kept
    out, word_start = [], True
    for ch in value:
        if ch.isalpha():
            out.append(ch if word_start else "*")
            word_start = False
        elif ch.isdigit():
            out.append("*")
            word_start = False
        else:
            out.append(ch)
            word_start = True
    return "".join(out)


def source_texts(data: bytes, extension: str) -> dict[str, str] | None:
    """Locus -> text, matching the scan's segments, for formats with a source
    map. None for formats without one."""
    if extension == ".txt":
        return {"text": _decode_text(data)}
    if extension == ".log":
        return {"log": _decode_text(data)}
    if extension == ".eml":
        return _eml_texts(data)
    if extension in (".xlsx", ".docx"):
        from .redact import RedactionError, _docx_segments, _xlsx_segments

        try:
            return (_xlsx_segments if extension == ".xlsx" else _docx_segments)(data)
        except RedactionError:
            return None
    if extension == ".json":
        from .structured import StructureError, json_segments

        try:
            return {spec["path"]: spec["text"] for spec in json_segments(_decode_text(data))}
        except StructureError:
            return None
    if extension == ".csv":
        text = _decode_text(data)
        rows = csv.reader(io.StringIO(text, newline=""), csv_dialect(text))
        return {spec["path"]: spec["text"] for spec in table_segments(rows, "csv")}
    return None


def _eml_texts(data: bytes) -> dict[str, str] | None:
    """Email loci: eml/headers, eml/body/<n>, eml/attachment/<n>/<inner locus>."""
    from .redact import _eml_attachment_ext, _eml_headers_text
    from .structured import StructureError, eml_header_lines, eml_message, eml_walk

    try:
        message = eml_message(data)
    except StructureError:
        return None
    texts = {"eml/headers": _eml_headers_text(eml_header_lines(message))[0]}
    body = attachment = 0
    for kind, _part, value in eml_walk(message):
        if kind in ("text", "html"):
            body += 1
            texts[f"eml/body/{body}"] = value
        elif kind == "attachment":
            attachment += 1
            ext = _eml_attachment_ext(value[0])
            inner = None
            if ext != ".eml" and value[1]:
                try:
                    inner = source_texts(value[1], ext)
                except ScanError:
                    inner = None
            for locus, text in (inner or {}).items():
                texts[f"eml/attachment/{attachment}/{locus}"] = text
    return texts


def _locus(locus: str) -> str:
    return _canonical_text_locus(locus)


def build_preview(store: Store, storage: EncryptedStorage, scan_id: str, page: int,
                  style: str) -> dict:
    if style not in STYLES:
        raise ValueError("unknown_style")
    hashes, resolved = store.preview_state(scan_id, style)
    scan = store.get_scan(scan_id)
    files = {f["id"]: f for f in store.list_scan_files(scan_id)}
    partly = set()
    for file_id in files:
        partly |= partly_redacted([r for r in resolved if r["scan_file_id"] == file_id])

    rows = resolved[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    texts: dict[str, dict[str, str] | str] = {}
    for file_id in dict.fromkeys(r["scan_file_id"] for r in rows):
        file = files[file_id]
        if scan["files_state"] != "present":
            texts[file_id] = "files_deleted"
            continue
        try:
            data = storage.read_all(file["storage_key"])
            mapped = source_texts(data, file["extension"])
            del data
        except (StorageError, ScanError):
            texts[file_id] = "source_unavailable"
            continue
        texts[file_id] = mapped if mapped is not None else "format_not_previewable"

    out_rows = []
    for r in rows:
        source = texts[r["scan_file_id"]]
        effective = None if r["decision"] == "keep" else (r["style"] or style)
        masked = after = None
        unavailable = source if isinstance(source, str) else None
        if unavailable is None:
            text = source.get(_locus(r["locus"]))
            if text is None or r["locus_end"] > len(text):
                unavailable = "source_unavailable"
            else:
                value = text[r["locus_start"]:r["locus_end"]]
                masked = preview_mask(value, r["entity"])
                if effective is not None:
                    after = mask(value, r["entity"], effective)
                del value
        out_rows.append({
            "occurrence_id": r["occurrence_id"], "file_id": r["scan_file_id"],
            "file_name": files[r["scan_file_id"]]["display_name"],
            "entity": r["entity"], "type_name": DATA_TYPES.get(r["entity"], ("", r["entity"]))[1],
            "masked": masked, "after": after, "unavailable_reason": unavailable,
            "decision": r["decision"], "style": effective, "reason": r["reason"],
            "provenance": r["provenance"],
            "partly_redacted": r["occurrence_id"] in partly,
        })

    types: dict[str, dict] = {}
    for r in resolved:
        entry = types.setdefault(r["entity"], {
            "entity": r["entity"], "type_name": DATA_TYPES.get(r["entity"], ("", r["entity"]))[1],
            "count": 0, "redact": 0, "keep": 0})
        entry["count"] += 1
        entry[r["decision"]] += 1
    rules = {d["entity"]: d for d in store.type_decisions(scan_id)}
    for entity, entry in types.items():
        rule = rules.get(entity)
        entry["rule"] = None if rule is None else {
            "decision": rule["decision"], "style": rule["style"], "reason": rule["reason"]}

    log.info("preview viewed", extra={"scan_id": scan_id, "page": page, "rows": len(out_rows)})
    return {
        "page": page, "page_size": PAGE_SIZE, "total": len(resolved), "style": style,
        "hashes": hashes,
        "totals": {"redact": sum(r["decision"] == "redact" for r in resolved),
                   "keep": sum(r["decision"] == "keep" for r in resolved)},
        "types": sorted(types.values(), key=lambda t: (-t["count"], t["entity"])),
        # What each redacted copy drops beyond the masks (eng D15, design 3B),
        # recorded at scan time; part of what the reviewer approves.
        "removals": [{"file_id": f["id"], "name": f["display_name"],
                      "items": f["removals"] or []} for f in files.values()],
        "rows": out_rows,
    }
