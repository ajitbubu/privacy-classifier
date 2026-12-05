"""A data object's elements: identified, confirmed, tagged (web W121; the user's choices of
2026-12-04).

- An element is a connected source's object's standing findings grouped by structural path and
  data type: a column or field path in a structured object, a data type within a file (whose
  findings have no path). Uploads keep their own review (Preview).
- Confirmed by a check: one of its standing findings carries evidence as Strict counts it
  (merge.has_evidence: checksum, Luhn, a nearby label, a column header), a structural format
  check that passed (*_format_valid), or a model finding the resolution step accepted from
  context or the column. A format-only candidate, the verifier, the adjudicator or the
  uncertainty policy do not confirm. Confirmed by a reviewer: their Confirm. A reviewer's
  rejection (Not Sensitive) outranks a check.
- Tagged: a confirmed element's action from the policy file named by PII_POLICY_PATH, as
  policy/engine.py resolves it (data type and source type; no jurisdiction). No file: no tags,
  and the answer says so; a file that can't be read or is invalid is that error, never zero
  tags. Tags drive nothing else.

Counts, codes, data type names and structural paths (column or field names) only; never a value.
"""

import os
import threading
from typing import Any

from ..detectors.merge import has_evidence
from ..policy.catalog import type_name
from ..policy.engine import Policy, PolicyError, load_policy
from ..resolution.resolve import BY_COLUMN, BY_CONTEXT
from ..store.store import Store
from . import inventory
from .overview import category_of

# A connector kind -> the policy file's source_type; other kinds match only rules without one.
POLICY_SOURCE_TYPES = {"fs": "file", "sql": "sql", "db2i": "sql", "s3": "s3", "sftp": "sftp",
                       "sharepoint": "sharepoint"}
_ACCEPTED = {BY_CONTEXT, BY_COLUMN}


def confirms(validation: str) -> bool:
    """Whether a finding's validation code is a check that confirms its element."""
    return (has_evidence(validation) or validation in _ACCEPTED
            or (validation.endswith("_format_valid") and "failed" not in validation))


_lock = threading.Lock()
_cached: tuple[tuple[str, int, int], Policy] | None = None


def policy_state(path: str | None) -> tuple[dict[str, Any], Policy | None]:
    """The policy file's status for the answer, and the policy when it loaded. Reloaded when
    the file changes (its modification time or size)."""
    global _cached
    if path is None:
        return {"status": "not_set"}, None
    try:
        stat = os.stat(path)
    except OSError:
        return {"status": "error", "code": "policy_file_unreadable"}, None
    key = (path, stat.st_mtime_ns, stat.st_size)
    with _lock:
        if _cached is not None and _cached[0] == key:
            return {"status": "set"}, _cached[1]
    try:
        policy = load_policy(path)
    except PolicyError as exc:
        return {"status": "error", "code": exc.code}, None
    with _lock:
        _cached = (key, policy)
    return {"status": "set"}, policy


def object_elements(store: Store, name: str, key: str, policy_path: str | None
                    ) -> dict[str, Any] | None:
    """One object's elements and figures; None when the source or object is unknown."""
    found = _object(store, name, key)
    if found is None:
        return None
    system, base = found
    elements: dict[tuple[str, str], dict[str, Any]] = {}
    for row in store.element_finding_counts(system["source_id"], base.asset_ids):
        if row["suppressed"]:
            continue
        item = elements.setdefault((row["structural_path"], row["entity"]),
                                   {"values": 0, "check": False, "current": False})
        item["values"] += row["count"]
        item["check"] = item["check"] or confirms(row["validation"])
        item["current"] = item["current"] or row["current"]
    reviews = {(r["structural_path"], r["entity"]): r
               for r in store.element_reviews_of(system["source_id"], base.key)}
    for review_key, rejection in reviews.items():
        if rejection["decision"] == "rejected":  # listed even with every finding marked: Undo
            elements.setdefault(review_key, {"values": 0, "check": False, "current": False})

    state, policy = policy_state(policy_path)
    source_type = POLICY_SOURCE_TYPES.get(system["kind"], system["kind"])
    rows = []
    for (path, entity), item in elements.items():
        review = reviews.get((path, entity))
        decision = review["decision"] if review else None
        confirmed = (None if decision == "rejected" or not item["values"]
                     else "reviewer" if decision == "confirmed"
                     else "check" if item["check"] else None)
        tag = (policy.resolve(entity, source_type).action
               if confirmed and policy is not None else None)
        rows.append({
            "path": path, "entity": entity, "name": type_name(entity),
            "category": category_of(entity), "values": item["values"],
            "unverified": bool(item["values"]) and not item["current"],
            "confirmed": confirmed, "tag": tag,
            "review": ({"decision": decision, "reason": review["reason"], "by": review["actor"],
                        "at_ms": review["created_ms"]} if review else None),
            # a value found after the rejection: a new finding, never hidden
            "new_since_rejected": decision == "rejected" and item["values"] > 0,
        })
    rows.sort(key=lambda r: (r["review"] is not None and r["review"]["decision"] == "rejected"
                             and not r["values"], r["confirmed"] is None, -r["values"],
                             r["path"], r["name"]))
    standing = [r for r in rows if r["values"]]
    confirmed_rows = [r for r in standing if r["confirmed"]]
    figures = {
        "detected": sum(r["values"] for r in standing),
        "identified": len(standing),
        "confirmed": len(confirmed_rows),
        "confirmed_by_check": sum(1 for r in confirmed_rows if r["confirmed"] == "check"),
        "confirmed_by_reviewer": sum(1 for r in confirmed_rows if r["confirmed"] == "reviewer"),
        "rejected": sum(1 for r in rows if r["review"] and r["review"]["decision"] == "rejected"),
        "tagged": sum(1 for r in confirmed_rows if r["tag"]) if policy is not None else None,
    }
    return {"object": {"key": base.key, "name": base.name, "object_type": base.object_type,
                       "shape": base.shape},
            "source": {"name": name, "kind": system["kind"], "policy_source_type": source_type},
            "figures": figures, "policy": state, "elements": rows}


def element_exists(store: Store, name: str, key: str, path: str, entity: str
                   ) -> tuple[dict[str, Any], inventory.ObjectBase] | None:
    """The source and object when this element has a finding there (any status) or a review;
    None otherwise: a review is never made for an element the object doesn't have."""
    found = _object(store, name, key)
    if found is None:
        return None
    system, base = found
    has_finding = any(r["structural_path"] == path and r["entity"] == entity
                      for r in store.element_finding_counts(system["source_id"], base.asset_ids))
    has_review = any(r["structural_path"] == path and r["entity"] == entity
                     for r in store.element_reviews_of(system["source_id"], base.key))
    return (system, base) if has_finding or has_review else None


def _object(store: Store, name: str, key: str
            ) -> tuple[dict[str, Any], inventory.ObjectBase] | None:
    system = next((r for r in inventory._system_rows(store) if r["name"] == name), None)
    if system is None or system["source_id"] is None:
        return None
    bases = inventory.objects_of(store, system["source_id"], system["kind"], system["_run_id"])
    base = next((b for b in bases if b.key == key), None)
    return None if base is None else (system, base)
