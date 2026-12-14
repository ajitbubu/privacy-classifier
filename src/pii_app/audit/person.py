"""Person lookup (web W112, the person's "person basis flow"): one data subject, found by several of
their identifiers at once (an e-mail, a phone number, a national ID...), answered by place.

Each identifier is matched exactly as the one-value lookup matches it (lookup.py: fingerprinted in
memory under the active and retired keys, never stored, logged or returned). The answer groups the
matches by where they are: a source's object (table, file, message) or an upload's file, with the
identifier types found there and the other data types that place holds.

What it does not claim:
- The other data types in a place are the place's, not proven to be this person's: a table holds
  many people. They are listed apart and labelled so.
- No match is not absence (unread, undetected, or fingerprinted under older rules: named apart).
- Identifiers are never joined into a profile: nothing is stored but the audit record of each
  identifier's type and match count, as for one lookup.
"""

from typing import Any

from ..jobs.diff import finding_status
from ..store.store import Store
from .keys import KeyRing
from .lookup import sources_awaiting_rescan, uploads_awaiting_rescan

MAX_IDENTIFIERS = 10
STATUS_ORDER = ("current", "unverified", "not_detected", "asset_not_listed")


def person_lookup(store: Store, keyring: KeyRing,
                  identifiers: list[tuple[str, str]]) -> tuple[dict[str, Any], list[tuple[str, int]]]:
    """identifiers: (data type, value) pairs. Returns the answer and, per identifier in order,
    (data type, matches) for the audit trail. ScanError for a data type with no rule."""
    sources: dict[tuple[str, str], dict[str, Any]] = {}
    uploads: dict[str, dict[str, Any]] = {}
    audit: list[tuple[str, int]] = []
    unlisted: dict[str, set[str]] = {}
    for entity, value in identifiers:
        fingerprint = keyring.fingerprint(entity, value)
        digests = {fingerprint.key_id: fingerprint.digest, **fingerprint.retired}
        rows = store.findings_by_digest(entity, fingerprint.normalization_version, digests)
        files = store.upload_matches(entity, fingerprint.normalization_version, digests)
        audit.append((entity, len(rows) + len(files)))
        for row in rows:
            if row.source_id not in unlisted:
                unlisted[row.source_id] = store.unlisted_asset_ids(row.source_id)
            place = sources.setdefault((row.source, row.id), {
                "kind": "source", "source": row.source, "asset_id": row.id, "locator": row.locator,
                "coverage": row.coverage, "matched": set(), "finding_ids": [],
                "statuses": set(), "suppressed": []})
            place["matched"].add(entity)
            place["finding_ids"].append(row.finding_id)
            place["statuses"].add(finding_status(row, row, unlisted[row.source_id]))
            place["suppressed"].append(row.suppressed_by is not None)
        for f in files:
            place = uploads.setdefault(f.file_id, {
                "kind": "upload", "scan_id": f.scan_id, "scan": f.scan, "file_id": f.file_id,
                "file": f.file, "matched": set(), "places": 0})
            place["matched"].add(entity)
            place["places"] += f.places
    held_by_asset = store.assets_entities([p["asset_id"] for p in sources.values()])
    held_by_file = store.file_entities(list(uploads))
    entities = [e for e, _ in identifiers]
    out: list[dict[str, Any]] = []
    for p in sources.values():
        status = min(p.pop("statuses"), key=STATUS_ORDER.index)
        suppressed = p.pop("suppressed")
        out.append({**p, "matched": sorted(p["matched"]), "status": status,
                    "suppressed": all(suppressed),
                    "also_found": sorted(held_by_asset[p["asset_id"]] - p["matched"])})
    for p in uploads.values():
        out.append({**p, "matched": sorted(p["matched"]),
                    "also_found": sorted(held_by_file[p["file_id"]] - p["matched"])})
    held = [p for p in out if p["kind"] == "upload" or (p["status"] == "current" and not p["suppressed"])]
    answer = {
        "identifiers": [{"entity": e,
                         "sources": sum(1 for p in out if p["kind"] == "source" and e in p["matched"]),
                         "upload_files": sum(1 for p in out if p["kind"] == "upload" and e in p["matched"])}
                        for e in entities],
        "places": out,
        "summary": {
            "sources": len({p["source"] for p in held if p["kind"] == "source"}),
            "source_places": sum(1 for p in held if p["kind"] == "source"),
            "upload_scans": len({p["scan_id"] for p in held if p["kind"] == "upload"}),
            "upload_files": sum(1 for p in held if p["kind"] == "upload"),
            "data_types": sorted({e for p in held for e in p["matched"] + p["also_found"]}),
        },
        "awaiting_rescan": sorted({name for e in set(entities) for name in sources_awaiting_rescan(store, e)}),
        "uploads_awaiting_rescan": [{"scan_id": i, "scan": n} for i, n in sorted(
            {(s["scan_id"], s["scan"]) for e in set(entities) for s in uploads_awaiting_rescan(store, e)})],
    }
    return answer, audit
