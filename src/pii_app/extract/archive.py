"""ZIP archives (web W19; PRD U7; decision K4): each file inside is scanned as an upload of it
would be, in the isolated child, one document per member.

- Limits, from the central directory before anything is read: at most MAX_MEMBERS files and
  MAX_EXPANDED bytes unpacked, or the archive is refused with its reason; a member over the
  extraction limit, over MAX_RATIO times its packed size, or encrypted is skipped with its
  reason; an archive inside one is read to MAX_DEPTH levels, deeper ones are skipped. A member
  is read to its declared size and no further (a header that lies is refused, not followed).
- Never silently: every member is a row (scanned, skipped or failed, with its code) and a
  member not scanned also makes the archive Partly Scanned (a structural skip at its locus).
- Locations are indices, never names: a member's segments are at zip/<n>/<its own path>
  (zip/<n>/zip/<m>/... when nested), so finding paths never carry a file name. The name is
  kept only on the member's row.
- Not documents, so not members: directories, and macOS and Windows folder metadata
  (__MACOSX/, .DS_Store, Thumbs.db, desktop.ini); a note says so.
- The archive may be read from bytes or a seekable file (a large upload is never held whole).
"""

import zipfile
from collections.abc import Callable, Iterator
from pathlib import PurePosixPath
from typing import Any

from ..schema import ArchiveMember, Document, ScanError, Skip

MAX_MEMBERS = 5000
MAX_EXPANDED = 2 * 1024 ** 3
MAX_RATIO = 250
MAX_DEPTH = 2
_METADATA = {".ds_store", "thumbs.db", "desktop.ini"}
NOTE = ("ZIP: each file inside is scanned as its own type; directories and folder metadata "
        "(__MACOSX, .DS_Store, Thumbs.db) are not documents and are left out.")


def _is_metadata(name: str) -> bool:
    parts = PurePosixPath(name).parts
    return bool(parts) and (parts[0] == "__MACOSX" or parts[-1].lower() in _METADATA)


def _clean(name: str) -> str:
    """A member's name for its row: printable, at most 255 characters."""
    return "".join(c if c.isprintable() else "?" for c in name)[:255]


def zip_documents(source: Any, *, read_member: Callable[[bytes, str], Iterator[Document]],
                  max_bytes: int, prefix: str = "zip", depth: int = 1,
                  name_prefix: str = "") -> Iterator[Document]:
    """Documents for every member of the archive in `source` (bytes or a seekable file).
    read_member(data, filename) extracts one member as its own type."""
    import io

    try:
        archive = zipfile.ZipFile(io.BytesIO(source) if isinstance(source, bytes) else source)
    except (zipfile.BadZipFile, OSError):
        raise ScanError("invalid_zip") from None
    with archive:
        infos = [i for i in archive.infolist() if not i.is_dir() and not _is_metadata(i.filename)]
        if len(infos) > MAX_MEMBERS:
            raise ScanError("archive_member_limit")
        if sum(i.file_size for i in infos) > MAX_EXPANDED:
            raise ScanError("archive_expanded_size_limit")
        for index, info in enumerate(infos, start=1):
            yield from _member(archive, info, index, read_member=read_member, max_bytes=max_bytes,
                               prefix=prefix, depth=depth, name_prefix=name_prefix)


def _member(archive: zipfile.ZipFile, info: zipfile.ZipInfo, index: int, *,
            read_member: Callable[[bytes, str], Iterator[Document]], max_bytes: int,
            prefix: str, depth: int, name_prefix: str) -> Iterator[Document]:
    from .core import validate_filename

    locus = f"{prefix}/{index}"
    base = PurePosixPath(info.filename).name
    suffix = PurePosixPath(base).suffix.lower()
    row: dict[str, Any] = dict(locus=locus, name=_clean(name_prefix + info.filename),
                               extension=suffix, size=int(info.file_size))

    def not_read(code: str, status: str = "skipped") -> Document:
        return Document(segments=[], member=ArchiveMember(**row, status=status, code=code),
                        skipped=[Skip(code="archive_member_not_scanned", locus=locus, detail=code)])

    if info.flag_bits & 1:
        yield not_read("encrypted_member_not_supported")
        return
    if info.file_size > max_bytes:
        yield not_read("file_size_limit")
        return
    if info.file_size > max(1, info.compress_size) * MAX_RATIO:
        yield not_read("archive_compression_ratio_limit")
        return
    try:
        validate_filename(base)
    except ScanError as exc:
        yield not_read("member_type_not_scanned" if exc.code == "unsupported_file_type" else exc.code)
        return
    if suffix == ".zip" and depth >= MAX_DEPTH:
        yield not_read("archive_depth_limit")
        return
    try:
        with archive.open(info) as handle:
            data = handle.read(info.file_size + 1)
    except (zipfile.BadZipFile, OSError, RuntimeError, EOFError, NotImplementedError):
        yield not_read("archive_member_corrupt", "failed")  # a bad CRC, or a method not supported
        return
    if len(data) != info.file_size:
        yield not_read("archive_member_corrupt", "failed")  # its header lied about its size
        return

    if suffix == ".zip":
        inner: Iterator[Document] = zip_documents(
            data, read_member=read_member, max_bytes=max_bytes, prefix=f"{locus}/zip",
            depth=depth + 1, name_prefix=f"{name_prefix}{info.filename}/")
    else:
        inner = read_member(data, base)
    try:
        documents = list(inner)
    except ScanError as exc:
        yield not_read(exc.code, "failed")
        return
    if suffix == ".zip":  # the nested archive's own members carry their rows
        yield Document(segments=[], member=ArchiveMember(**row, status="scanned"))
        yield from documents
        return
    for position, document in enumerate(documents):
        yield _placed(document, locus, index,
                      ArchiveMember(**row, status="scanned") if position == 0 else None)


def _placed(document: Document, locus: str, index: int, member: ArchiveMember | None) -> Document:
    """A member's document with its places under the archive's: zip/<n>/..., unique ids."""
    from .core import _join_structure

    segments = []
    for segment in document.segments:
        segments.append(segment.model_copy(update={
            "id": f"{index}.{segment.id}",
            "anchor": segment.anchor.model_copy(update={"path": f"{locus}/{segment.anchor.path}"}),
            "structure": _join_structure(locus, segment.structure),  # as email attachments
        }))
    skipped = [Skip(code=s.code, locus=f"{locus}/{s.locus}", detail=s.detail) for s in document.skipped]
    return Document(segments=segments, warnings=document.warnings, skipped=skipped, member=member)
