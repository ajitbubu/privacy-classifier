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
  source or hold it (compared by file identity too), must be empty or not exist, and an
  existing one must be the caller's and not writable by others; a new one is owner-only.
- A copy that still holds a value the policy redacts, outside every mask, is refused
  (approved_value_left).
- Files are read through the folder connector (connectors/fs.py): no symlinks, nothing
  outside the source.
- A file whose type has no writer (redact.WRITERS) is not copied, and is counted.
- Each copy is a new file, owner-only (0600), at the same relative path. That path is
  scanned too: a file whose path (its folders or its name) holds a value the policy redacts
  is not copied (path_holds_value), since names are copied, never masked (/review of PR #8).
- Images and PDFs get black boxes whatever the action (their copy is a picture), as uploads do.
- tokenize needs the vault (PII_VAULT_*); hash and pseudonymize the pseudonym key. Both are
  checked against what the policy can reach before any file is read. A copy's tokens reach the
  vault only once its re-scan has passed, just before it is written (vault.TokenBatch): a
  refused file leaves no vault rows. If the vault no longer agrees with its tokens (another
  run saved a value first), the file is redone once, then refused (vault_token_conflict); a
  file holding a value erased since it began is refused (vault_value_erased). A write that
  fails after the tokens are saved leaves rows, which expire.
- A file with a part extraction did not read is refused (file_not_fully_scanned), unless the
  writer leaves that part out (an email attachment it has no writer for), as for uploads.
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
from ..schema import Anchor, Document, ScanError, Segment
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
    _canonical_text_locus,
    merge_spans,
    unscanned_kept,
)
from .redact_image import IMAGE_FORMATS, copy_name
from .vault import TokenBatch, VaultError

ACTOR = "cli:redact"  # the vault audit's actor for tokens made here


class FolderRedactionError(Exception):
    """A fixed code; never a value, a name or a path."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _overlaps(source: Path, target: Path) -> bool:
    """The target is the source, inside it, or holds it. Compared by file identity as well
    as by path, so a case-insensitive filesystem (SRC is src) or a hard-linked folder
    cannot hide the overlap (/review of PR #8)."""
    if target == source or source in target.parents or target in source.parents:
        return True
    if any(_same(ancestor, source) for ancestor in (target, *target.parents) if ancestor.exists()):
        return True
    return target.exists() and any(_same(ancestor, target)
                                   for ancestor in (source, *source.parents))


def _check_target(source: Path, target: Path) -> Path:
    try:
        source = source.resolve(strict=True)
    except OSError:
        raise FolderRedactionError("source_root_missing") from None
    if not source.is_dir():
        raise FolderRedactionError("source_root_missing")
    resolved = target.resolve()
    if _overlaps(source, resolved):
        raise FolderRedactionError("target_overlaps_source")
    if resolved.exists():
        if not resolved.is_dir():
            raise FolderRedactionError("target_not_a_directory")
        info = resolved.stat()
        # Someone else's folder, or one others can write to, could be changed under us
        # (a subfolder swapped for a link) while the copies are written.
        if info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise FolderRedactionError("target_not_private")
        if any(resolved.iterdir()):
            raise FolderRedactionError("target_not_empty")
    else:
        resolved.mkdir(parents=True, mode=0o700)
    if _overlaps(source, resolved):  # again, now that it exists
        raise FolderRedactionError("target_overlaps_source")
    return resolved


def _with_tokens(spans: list[Span], data: bytes, extension: str,
                 batch: TokenBatch | None) -> list[Span]:
    """Each tokenize span's vault token, from the source text at its position (gap T26c).
    Chosen in the batch, not yet written to the vault."""
    from .preview import _Mapped, source_texts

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
                if value is None or batch is None:
                    raise RedactionError("vault_value_unavailable")
                span = span._replace(token=batch.token(span.entity, value))
            out.append(span)
    except VaultError:
        raise RedactionError("vault_unavailable") from None
    return out


def _write(root: Path, relative: str, data: bytes) -> None:
    """A new owner-only file at root/relative. Folders are made one at a time and never
    followed through a link; the file is never written through one or over another. A write
    that fails partway (a full disk) removes the file it made, never leaving part of a copy
    (/review of PR #10)."""
    folder = root
    *parents, name = Path(relative).parts
    for part in parents:
        folder = folder / part
        try:
            os.mkdir(folder, 0o700)
        except FileExistsError:
            pass
        if folder.is_symlink() or not folder.is_dir():
            raise FolderRedactionError("target_path_not_a_folder")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    handle = os.open(folder / name, flags, 0o600)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
    except BaseException:
        os.unlink(folder / name)  # ours: made above with O_EXCL
        raise


def path_holds_value(relative: str, pipeline: Pipeline, policy: Policy,
                     jurisdiction: str | None) -> bool:
    """A finding the policy redacts in a file's relative path."""
    segment = Segment(id="path", text=relative, method="path", anchor=Anchor(path="path"))
    return any(policy.resolve(finding.entity, "file", jurisdiction).style is not None
               for finding in pipeline.scan_document_split(Document(segments=[segment])))


def redact_file(data: bytes, filename: str, pipeline: Pipeline, settings: Settings,
                policy: Policy, jurisdiction: str | None, key: bytes,
                batch: TokenBatch | None) -> tuple[bytes, Counter[str], int]:
    """(redacted bytes, entities transformed, findings the policy allowed) for one file, or
    a ScanError / RedactionError code. The output has been re-scanned. Its tokens are in the
    batch, for the caller to commit once the copy is written."""
    extension = Path(filename).suffix.lower()
    ocr = {"ocr": settings.ocr, "force_pdf_ocr": settings.force_pdf_ocr,
           "ocr_lang": settings.ocr_lang, "ocr_engine": pipeline.ocr_engine}
    items: list[dict[str, Any]] = []
    entities: Counter[str] = Counter()
    allowed = 0
    unscanned: list[str] = []
    for document in extract_documents(data, filename, **ocr):
        unscanned += [skip.locus for skip in document.skipped]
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
    # A part that was not scanned is refused unless the writer leaves it out, as for uploads
    # (ui eng D15; /review of PR #8). Checked before any value goes to the vault.
    if unscanned_kept(extension, data, unscanned):
        raise RedactionError("file_not_fully_scanned")
    spans = _with_tokens(merge_spans(items, key), data, extension, batch)
    redacted = WRITERS[extension](data, spans)
    masked = Masked(redacted.placed)
    # Every finding the policy does not allow is redacted, so one in the copy outside every
    # reported mask is a value the writer left (or one the first read missed): refused, as
    # approved_value_left refuses it for uploads (gap T52a; /review of PR #8).
    left: list[str] = []

    def detect(document: Document) -> list[Any]:
        found = pipeline.scan_document_split(document)
        for finding in found:
            locus, start, end = canonical_position(finding.anchor.path, finding.start,
                                                   finding.end)
            if (not masked.hit(_canonical_text_locus(locus), start, end)
                    and policy.resolve(finding.entity, "file", jurisdiction).style is not None):
                left.append(finding.entity)
        return found

    # A copy that is a picture is read as the scan reads one: with OCR.
    check = {**ocr, "ocr": ocr["ocr"] or extension in IMAGE_FORMATS}
    try:
        # web W110: the copy is read as the type it is written as
        masked.check(extract_documents(redacted.data, copy_name(filename), **check), detect)
    except ScanError as exc:
        if not (extension in BOXED and exc.code == "no_text_extracted"):
            raise  # everything readable covered is fine for a picture; nothing else is
    if left:
        raise RedactionError("approved_value_left")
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
                if path_holds_value(ref.locator, pipeline, policy, jurisdiction):
                    refused["path_holds_value"] += 1
                    continue
                for attempt in (1, 2):
                    batch = vault.batch() if vault is not None else None
                    data, entities, allowed = redact_file(connector.read(ref), ref.filename,
                                                          pipeline, settings, policy,
                                                          jurisdiction, key or b"", batch)
                    try:
                        # Before the copy exists (/review of PR #10): a write that fails or is
                        # interrupted leaves rows that expire, never a copy whose tokens were
                        # never stored. A batch without tokens does not touch the vault.
                        if batch is not None:
                            batch.commit(ACTOR)
                    except VaultError as exc:
                        if exc.code == "vault_token_conflict" and attempt == 1:
                            continue  # another run saved a value first: redo with its token
                        raise
                    break
                _write(root, copy_name(ref.locator), data)  # web W110: IMG_1.heic -> IMG_1.jpg
            except VaultError as exc:
                refused[exc.code] += 1
                continue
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
