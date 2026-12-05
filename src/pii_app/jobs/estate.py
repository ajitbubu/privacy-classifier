"""Where a source's data is, from its listing alone (gap T111; the scale plan's S1,
docs/plans/2026-12-05-scale-code-plan.md).

`privacy-scan sources estate --job a.yaml [--job b.yaml ...]` lists each job's source the way a
scan would and counts what the listing says: objects by shape (file, table, collection, message,
channel-month), files by extension, and the bytes the listing reports. No content is read, no
finding is made, nothing is stored or sent. Counts, fixed shapes and extensions only, never a
name or a path.

A listing gives sizes for files and objects, not for tables, collections or messages: those are
counted, and the bytes reported are only those the listing gave ("sized" of "objects"). The
total adds bytes of one kind only, listing bytes; it is a floor, never the estate's size.
Some connectors' listings make API calls of their own to find what can be read (the table-shaped
SaaS connectors check each object type's access; Firebase looks at a few documents' ids to find
nested collections); that is what a scan's listing does too, and nothing it returns is kept.
"""

import re
import time
from collections import Counter
from typing import Any

from ..connectors.base import SourceError

SHAPES = {"file", "table", "collection", "messages", "message"}
DEFAULT_SHAPE = {"m365mail": "message"}  # a mailbox's assets are messages
EXTENSION = re.compile(r"\.([a-z0-9]{1,10})$")
TOP_EXTENSIONS = 20
TB = 10**12  # decimal, as the scale plan counts


def measure(connector: Any, kind: str) -> dict[str, Any]:
    """One source's listing counted. A listing that fails part way says so with its code and
    what it counted before ("complete": False); it never reads as an empty source."""
    started = time.monotonic()
    objects = sized = size = 0
    shapes: Counter[str] = Counter()
    extensions: Counter[str] = Counter()
    error = None
    try:
        for ref in connector.list_assets():
            objects += 1
            meta = ref.metadata or {}
            shape = meta.get("kind") or DEFAULT_SHAPE.get(kind, "file")
            shape = shape if shape in SHAPES else "other"
            shapes[shape] += 1
            if shape == "file":
                found = EXTENSION.search(ref.filename.lower())
                extensions[found.group(1) if found else "none"] += 1
            bytes_ = meta.get("size_bytes")
            if isinstance(bytes_, int) and not isinstance(bytes_, bool) and bytes_ >= 0:
                sized += 1
                size += bytes_
    except SourceError as exc:
        error = exc.code
    top = extensions.most_common(TOP_EXTENSIONS)
    rest = sum(extensions.values()) - sum(n for _, n in top)
    return {
        "complete": error is None, "error": error,
        "objects": objects, "shapes": dict(sorted(shapes.items())),
        "extensions": dict(top) | ({"other": rest} if rest else {}),
        "sized": sized, "size_bytes": size,
        "listing_seconds": round(time.monotonic() - started, 1),
    }


def total(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The sources added up. Listing bytes only, so a floor: tables, collections and messages
    carry no size in a listing."""
    size = sum(r["size_bytes"] for r in rows)
    return {
        "sources": len(rows), "complete": all(r["complete"] for r in rows),
        "objects": sum(r["objects"] for r in rows), "sized": sum(r["sized"] for r in rows),
        "size_bytes": size, "size_tb": round(size / TB, 3),
        "unsized": sum(r["objects"] - r["sized"] for r in rows),
    }
