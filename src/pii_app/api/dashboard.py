"""The Overview's estate cards (web W111): connected sources by family, objects by shape, and how
far they were read. Counts only, from what scans already record: no value, name or locator.

- A source's family comes from its connector kind (FAMILIES), one table here; a family with no
  connected source is left out (the user's choice: no 0 for a system the app cannot connect to).
- An object is what the Data Inventory lists: a table, collection, file, record file, or a
  mailbox (its messages in one row); an upload's file is an object too. Shapes are the
  inventory's (inventory.derive and SHAPES), never derived a second way.
- Discovery counts objects by how their latest read went: read in full, sampled, partly read
  (column names only included) or not read (failed, or an upload file not scanned). Sampled is
  never "in full". Upload items and source values are not counted here (web K15).
- web W117 (08a's Data Objects grouped by type): objects by the inventory's object type too
  (table, collection, file, record file, mailbox), an upload's file a file.
- web W129 (the user's choice 2026-12-05, 08a's Data Elements Scanned): a data element is a
  column (W121), so elements are counted in tables only: columns listed and read
  (inventory.columns_of). Collections, files and mailboxes are counted as objects, never as
  elements; upload files are never elements.
"""

from collections import Counter
from typing import Any

from ..store.store import Store
from . import inventory

# web W111: connector kind -> family, in the order the card lists a tie
FAMILIES: dict[str, str] = {
    "sql": "relational",
    "mongodb": "non_relational", "firebase": "non_relational",
    "fs": "file_storage", "sftp": "file_storage", "s3": "file_storage", "logs": "file_storage",
    "sharepoint": "file_storage", "onedrive": "file_storage", "spserver": "file_storage",
    "gdrive": "file_storage", "highspot": "file_storage",
    "salesforce": "enterprise_apps", "hubspot": "enterprise_apps", "outreach": "enterprise_apps",
    "s4hana": "enterprise_apps", "successfactors": "enterprise_apps", "sap_rfc": "enterprise_apps",
    "m365mail": "email_chat", "slack": "email_chat",
    "db2i": "mainframe_legacy",
}
# web W119: hosting that the connector alone makes certain (a SaaS API is cloud; SharePoint Server
# is on-premises). Every other kind (a database, a folder, S3-compatible stores, SAP) can be
# either, so it stays "Not set" until an admin says.
DERIVED_HOSTING: dict[str, str] = {
    **{k: "cloud" for k in ("sharepoint", "onedrive", "m365mail", "gdrive", "salesforce", "hubspot",
                            "outreach", "slack", "highspot", "firebase", "successfactors")},
    "spserver": "on_prem",
}
FAMILY_ORDER = ("relational", "file_storage", "enterprise_apps", "email_chat", "non_relational",
                "mainframe_legacy", "other")
SHAPE_ORDER = ("structured", "semi_structured", "unstructured", "mixed", "unknown")
# a source object's coverage class, and an upload file's coverage -> how far it was read
READ = {"complete": "read_in_full", "sampled": "sampled", "partial": "partly_read",
        "metadata_only": "partly_read", "failed": "not_read",
        "scanned": "read_in_full", "not_scanned": "not_read"}
READ_ORDER = ("read_in_full", "sampled", "partly_read", "not_read")


def shape_of_file(name: str) -> str:
    """An upload file's shape by its extension, as the inventory shapes a source's file."""
    lowered = name.lower()
    extension = lowered[lowered.rfind("."):] if "." in lowered else ""
    return inventory.SHAPES.get(extension, "unknown")


def estate(store: Store, sources: list[dict[str, Any]], upload_shapes: Counter[str],
           upload_reads: Counter[str]) -> dict[str, Any]:
    """sources: store.scheduled_sources(); upload_shapes and upload_reads: the counted upload
    scans' files by shape and by results coverage (scanned, partial, not_scanned, failed)."""
    families = Counter(FAMILIES.get(s["kind"], "other") for s in sources)
    shapes: Counter[str] = Counter()
    types: Counter[str] = Counter()
    reads: Counter[str] = Counter()
    runs = store.latest_finished_runs()
    source_objects = 0
    elements: Counter[str] = Counter()
    for source in sources:
        summary = inventory.summary_of(store, source["id"], source["kind"], runs.get(source["id"]))
        elements.update(summary["elements"])
        shapes.update(summary["shape"])
        types.update(summary["object_type"])
        source_objects += sum(summary["shape"].values())
        for klass, count in summary["coverage"].items():
            reads[READ[klass]] += count
    shapes.update(upload_shapes)
    for coverage, count in upload_reads.items():
        reads[READ.get(coverage, "partly_read")] += count
    upload_files = sum(upload_shapes.values())
    if upload_files:
        types["file"] += upload_files
    return {
        "source_families": [{"id": f, "count": families[f]}
                            for f in sorted(families, key=lambda f: (-families[f], FAMILY_ORDER.index(f)))],
        "objects": {"total": source_objects + upload_files, "from_sources": source_objects,
                    "upload_files": upload_files,
                    "shapes": [{"id": s, "count": shapes[s]} for s in SHAPE_ORDER if shapes[s]],
                    "types": [{"id": t, "count": types[t]} for t in sorted(types, key=lambda t: (-types[t], t))]},
        "discovery": {"total": sum(reads.values()), **{r: reads[r] for r in READ_ORDER}},
        # web W129: the connected sources' tables' columns (data elements), listed and read
        "elements": {k: elements[k] for k in ("tables", "listed", "read")},
    }
