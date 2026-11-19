"""Redacted copies of a folder's files in a target directory (gap T45; engine plan R-POL-6,
R-API-1):

    privacy-scan redact --source DIR --target DIR [--policy FILE] [--jurisdiction GDPR]

Each file goes through the steps of an uploaded file, in this process: extraction, the scan
pipeline, the policy file's action for each finding (policy/engine.py, source type `file`;
without a policy file every finding gets its default, the Label style), the format's writer
(which checks each mask's position) and a re-scan of the written bytes (redact.Masked). A file
that fails any step is not written.

Rules:
- The source is never written: there is no in-place mode. The target must not be inside the
  source or hold it, and must be empty or not exist; it is created owner-only.
- Files are read through the folder connector (connectors/fs.py): no symlinks, nothing
  outside the source.
- A file whose type has no writer (redact.WRITERS) is not copied, and is counted.
- Each copy is a new file, owner-only (0600), at the same relative path.
- Images and PDFs get black boxes whatever the action (their copy is a picture), as uploads do.
- tokenize needs the vault (PII_VAULT_*); hash and pseudonymize the pseudonym key. Both are
  checked against what the policy can reach before any file is read.
- Files up to the extraction limit (MAX_BYTES); a larger one is refused (file_size_limit).
- Only counts and fixed codes are printed or raised, never values, file names or paths.
"""

import os
from collections import Counter
from pathlib import Path
from typing import Any

from ..audit.keys import load_pseudonym_key
from ..connectors.base import AssetReadError, SourceError
from ..connectors.fs import FsConnector
from ..extract.core import extract_documents
from ..pipeline import Pipeline
from ..policy.engine import Policy
from ..schema import ScanError
from ..settings import Settings
from ..store.store import canonical_position
from .redact import (
    BOXED,
    KEYED_STYLES,
    VAULT_STYLES,
    WRITERS,
    Masked,
    RedactionError,
    Span,
    merge_spans,
)
from .redact_image import IMAGE_FORMATS
from .vault import Vault

ACTOR = "cli:redact"  # the vault audit's actor for tokens made here


class FolderRedactionError(Exception):
    """A fixed code; never a value, a name or a path."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _check_target(source: Path, target: Path) -> Path:
    try:
        source = source.resolve(strict=True)
    except OSError:
        raise FolderRedactionError("source_root_missing") from None
    if not source.is_dir():
        raise FolderRedactionError("source_root_missing")
    resolved = target.resolve()
    if resolved == source or source in resolved.parents or resolved in source.parents:
        raise FolderRedactionError("target_overlaps_source")
    if resolved.exists():
        if not resolved.is_dir():
            raise FolderRedactionError("target_not_a_directory")
        if any(resolved.iterdir()):
            raise FolderRedactionError("target_not_empty")
    else:
        resolved.mkdir(parents=True, mode=0o700)
    return resolved


def _with_tokens(spans: list[Span], data: bytes, extension: str,
                 vault: Vault | None) -> list[Span]:
    """Each tokenize span's vault token, from the source text at its position (gap T26c)."""
    from .preview import _Mapped, source_texts
    from .vault import VaultError

    if extension in BOXED or not any(span.style in VAULT_STYLES for span in spans):
        return spans
    texts = source_texts(data, extension)
    if texts is None:
        raise RedactionError("vault_value_unavailable")
    values = _Mapped(texts)
    out = []
    try:
        for span in spans:
            if span.style in VAULT_STYLES:
                value = values.value(span.locus, span.start, span.end)
                if value is None or vault is None:
                    raise RedactionError("vault_value_unavailable")
                span = span._replace(token=vault.tokenize(span.entity, value, ACTOR))
            out.append(span)
    except VaultError:
        raise RedactionError("vault_unavailable") from None
    return out


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "wb") as out:
        out.write(data)


def redact_file(data: bytes, filename: str, pipeline: Pipeline, settings: Settings,
                policy: Policy, jurisdiction: str | None, key: bytes,
                vault: Vault | None) -> tuple[bytes, Counter[str], int]:
    """(redacted bytes, entities transformed, findings the policy allowed) for one file, or
    a ScanError / RedactionError code. The output has been re-scanned."""
    extension = Path(filename).suffix.lower()
    ocr = {"ocr": settings.ocr, "force_pdf_ocr": settings.force_pdf_ocr,
           "ocr_lang": settings.ocr_lang, "ocr_engine": pipeline.ocr_engine}
    items: list[dict[str, Any]] = []
    entities: Counter[str] = Counter()
    allowed = 0
    for document in extract_documents(data, filename, **ocr):
        for finding in pipeline.scan_document_split(document):
            action = policy.resolve(finding.entity, "file", jurisdiction)
            if action.style is None:  # gap T44: allow keeps the value
                allowed += 1
                continue
            locus, start, end = canonical_position(finding.anchor.path, finding.start,
                                                   finding.end)
            items.append({"locus": locus, "locus_start": start, "locus_end": end,
                          "entity": finding.entity, "decision": "redact",
                          "style": action.style, "options": action.options})
            entities[finding.entity] += 1
    spans = _with_tokens(merge_spans(items, key), data, extension, vault)
    redacted = WRITERS[extension](data, spans)
    masked = Masked(redacted.placed)
    # A copy that is a picture is read as the scan reads one: with OCR.
    check = {**ocr, "ocr": ocr["ocr"] or extension in IMAGE_FORMATS}
    try:
        masked.check(extract_documents(redacted.data, filename, **check),
                     pipeline.scan_document_split)
    except ScanError as exc:
        if not (extension in BOXED and exc.code == "no_text_extracted"):
            raise  # everything readable covered is fine for a picture; nothing else is
    return redacted.data, entities, allowed


def redact_folder(source: Path, target: Path, pipeline: Pipeline, settings: Settings,
                  policy: Policy, jurisdiction: str | None = None,
                  include: list[str] | None = None,
                  exclude: list[str] | None = None) -> dict[str, Any]:
    """Write a redacted copy of every selected file; returns counts only."""
    reachable = policy.reachable("file", jurisdiction)
    key = load_pseudonym_key(settings.pseudonym_key_file)
    if not key and reachable & set(KEYED_STYLES):
        raise FolderRedactionError("pseudonym_key_not_configured")
    vault = None
    if reachable & set(VAULT_STYLES):
        from .vault import build_vault

        vault = build_vault(settings)
        if vault is None:
            raise FolderRedactionError("vault_not_configured")
    root = _check_target(source, target)
    connector = FsConnector(str(source), include=include, exclude=exclude)
    counts: Counter[str] = Counter()  # files_written, files_without_writer, ...
    refused: Counter[str] = Counter()
    transformed: Counter[str] = Counter()
    try:
        for ref in connector.list_assets():
            extension = Path(ref.filename).suffix.lower()
            if extension not in WRITERS:
                counts["files_without_writer"] += 1
                continue
            try:
                data, entities, allowed = redact_file(connector.read(ref), ref.filename,
                                                      pipeline, settings, policy, jurisdiction,
                                                      key or b"", vault)
                _write(root / ref.locator, data)
            except (ScanError, RedactionError, AssetReadError, FolderRedactionError) as exc:
                refused[exc.code] += 1
                continue
            except OSError:
                refused["target_write_failed"] += 1
                continue
            except Exception:  # never a message: it can hold values
                refused["redaction_failed"] += 1
                continue
            counts["files_written"] += 1
            counts["files_boxed"] += extension in BOXED and bool(entities)
            transformed.update(entities)
            counts["findings_allowed"] += allowed
    except SourceError as exc:
        raise FolderRedactionError(exc.code) from None
    finally:
        if vault is not None:
            vault.close()
    return {**{name: counts[name] for name in ("files_written", "files_without_writer",
                                                "files_boxed", "findings_allowed")},
            "files_refused": dict(refused), "findings_transformed": dict(transformed),
            "files_skipped": dict(connector.stats)}
