"""Reviewer decisions as verifier training examples (gap T28d2; engine plan R-TRN-5).

    privacy-scan export-reviews --out data/reviews/reviews.jsonl [--uploads] [--job job.yaml ...]

Only findings the model was unsure of (validation REVIEW, resolve.py) are exported, and
only decisions that say whether the value is personal data (user decision 2026-11-18):

- upload scans: a reviewer's Redact on that one finding: a real value (label 1);
- scheduled sources: a reviewer's false-positive mark (suppression): not a value (label 0).

A Keep says nothing either way (people keep real values for business reasons) and is not
exported; nor are decisions made for a whole data type.

No value is stored in the findings store, so each example is built from the source at
export time: an upload's stored file is parsed in the same isolated child as Preview
(files over the in-memory size are skipped), and a scheduled source is listed and read
again, its findings matched by their keyed value hash. A finding that cannot be found
again is counted, never guessed.

The file holds real values and their context. It is created new (never overwritten), readable
by its owner only, and never under an evaluation directory. Only counts are printed.
"""

import json
import os
from collections import Counter
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any, TextIO

from ..resolution.resolve import REVIEW
from ..resolution.verifier import verifier_input
from .datagen import in_gold_directory

SCAN_LIMIT = 100_000  # upload scans looked at, newest first


class ExportError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _open_new(path: Path) -> TextIO:
    if in_gold_directory(path):
        raise ExportError("never_written_under_an_evaluation_directory")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ExportError("output_file_exists") from None
    return os.fdopen(descriptor, "w", encoding="utf-8")


def upload_examples(store: Any, storage: Any, limits: Any,
                    counts: Counter[str]) -> Iterator[dict[str, Any]]:
    """Label-1 examples from per-finding Redact decisions on review-band findings."""
    from ..transform.preview import _locus, _Mapped, _sources

    for scan in store.list_scans(SCAN_LIMIT):
        files = {f["id"]: f for f in store.list_scan_files(scan["id"])}
        rows = [r for file_id in files for r in store.list_occurrences(file_id)
                if r["validation"] == REVIEW and r["decision"] == "redact" and r["decided_by"]]
        if not rows:
            continue
        with ExitStack() as stack:
            sources = _sources(storage, scan, files, rows, stack, limits)
            for row in rows:
                source = sources[row["scan_file_id"]]
                if isinstance(source, str):
                    counts[f"skipped_{source}"] += 1
                    continue
                if not isinstance(source, _Mapped):  # a large file: read through an index
                    counts["skipped_file_too_large"] += 1
                    continue
                text = source.texts.get(_locus(row["locus"]))
                if text is None or row["locus_end"] > len(text):
                    counts["skipped_source_unavailable"] += 1
                    continue
                counts["upload_redact"] += 1
                yield {"text": verifier_input(text, row["locus_start"], row["locus_end"],
                                              row["entity"]),
                       "label": 1, "entity": row["entity"], "origin": "upload_redact"}


def source_examples(job: Any, store: Any, pipeline: Any, keyring: Any, settings: Any,
                    counts: Counter[str]) -> Iterator[dict[str, Any]]:
    """Label-0 examples from false-positive marks on review-band findings of one job."""
    from ..connectors.base import Part, Parts, mask_locator
    from ..jobs.jobs import asset_documents, build_connector

    source_id = store.source_id(job.name)
    wanted = store.suppressed_findings(source_id, REVIEW) if source_id else []
    if not wanted:
        return
    by_asset: dict[str, list[dict[str, Any]]] = {}
    for row in wanted:
        by_asset.setdefault(row["locator"], []).append(row)
    scanning = pipeline.with_detectors([])  # a copy; the verifier must not drop what we look for
    scanning.verifier = None
    connector = build_connector(job, keyring)
    try:
        for ref in connector.list_assets():
            locator = mask_locator(ref.locator, keyring.fingerprint)
            rows = by_asset.pop(locator, None)
            if rows is None:
                continue
            try:
                documents, _coverage, _extra = asset_documents(connector, ref, settings, scanning)
                if not isinstance(documents, Parts):
                    documents = list(documents)  # a record file is read lazily; fail here, not later
            except Exception:  # never a message: it can hold values
                counts["skipped_asset_unreadable"] += len(rows)
                continue
            left = {(r["structural_path"], r["entity"], r["key_id"], r["value_digest"]): r
                    for r in rows}
            # gap T138: an object too large for one read (gap T115, gap T116) a part at a time, as a
            # run reads it; a part that fails counts what is left, the examples found stay.
            parts = iter(documents if isinstance(documents, Parts)
                         else [Part(1, documents, {}, True)])
            while True:
                try:
                    part = next(parts, None)
                except Exception:  # never a message: it can hold values
                    counts["skipped_asset_unreadable"] += len(left)
                    left = {}
                    break
                if part is None:
                    break
                yield from _matched(part.documents, scanning, keyring, left, counts)
            counts["skipped_not_found_in_source"] += len(left)
        counts["skipped_asset_not_listed"] += sum(len(rows) for rows in by_asset.values())
    finally:
        if hasattr(connector, "close"):
            connector.close()


def _matched(documents: list[Any], scanning: Any, keyring: Any, left: dict[Any, Any],
             counts: Counter[str]) -> Iterator[dict[str, Any]]:
    """Label-0 examples of the marks in `left` found in these documents (taken out of `left`)."""
    for document in documents:
        texts = {segment.id: segment.text for segment in document.segments}
        for found in scanning.scan_document_split(document, keyring.fingerprint):
            fp = found.fingerprint
            digests = {fp.key_id: fp.digest, **fp.retired}
            for key_id, digest in digests.items():
                match = left.pop((found.structural_path, found.entity, key_id, digest), None)
                if match is None:
                    continue
                counts["source_suppression"] += 1
                yield {"text": verifier_input(texts[found.segment_id], found.start,
                                              found.end, found.entity),
                       "label": 0, "entity": found.entity,
                       "origin": "source_suppression"}


def export_reviews(out: Path, *, store: Any, pipeline: Any, keyring: Any, settings: Any,
                   storage: Any = None, limits: Any = None,
                   jobs: Any = ()) -> dict[str, Any]:
    """Write the examples; returns counts only."""
    counts: Counter[str] = Counter()
    with _open_new(out) as handle:
        if storage is not None:
            for example in upload_examples(store, storage, limits, counts):
                handle.write(json.dumps(example, ensure_ascii=False) + "\n")
        for job in jobs:
            for example in source_examples(job, store, pipeline, keyring, settings, counts):
                handle.write(json.dumps(example, ensure_ascii=False) + "\n")
    return {"examples": counts["upload_redact"] + counts["source_suppression"],
            **dict(sorted(counts.items()))}
