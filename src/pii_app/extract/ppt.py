"""PowerPoint 97-2003 decks (.ppt; PRD U2, web W127), read for their text: scan only.

The binary format ([MS-PPT]) is a run of records in the "PowerPoint Document" stream, edited
by appending: the "Current User" stream points to the latest edit (a UserEditAtom), each edit
to the one before it and to its persist directory (object id -> offset), the newest entry for
an id winning. So text is read from the live objects only, never from a slide's older copy
still in the file. An edit pointing back into the chain (seen in real decks) is repaired from
the edit just before the earliest record placed, only if one is there, as Apache POI does. A
deck saved as PowerPoint 95 & 97-2003 is read from its 97 form (the PP97_DUALSTORAGE storage).
The document's slide list gives the slides in deck order; each slide's text is its outline text
(in the slide list) and the text in its drawing (text boxes, tables), the outline placed where
the drawing refers to it; then its comments (in its ___PPT10 binary tag); its notes
come from the notes slide its SlideAtom names. Footers and headers set for one slide are
that slide's text; set for the whole deck, their own place. 8-bit text atoms hold Latin-1
(the low byte of each character), the others UTF-16.

Each paragraph is a segment: ppt/slide/<n>/para/<k>, notes/para/<k> and comments/para/<k>
under it, ppt/footers/para/<k>; then the masters' own text (web W128), once each: ppt/master/<n>,
ppt/notes_master, ppt/handout_master, their prompt placeholders and a lone field ("*") left out, one that
doesn't hold together counted, not read. Pictures (the Pictures stream) are counted, not read, so the
deck is Partly Scanned. A deck older than PowerPoint 97, an encrypted deck or records that
don't hold together are refused with their own code. Through olefile (the `ppt` extra).
"""

import struct
from collections.abc import Iterator
from typing import Any

from ..schema import ScanError

DOCUMENT, SLIDE, SLIDE_ATOM, NOTES = 0x03E8, 0x03EE, 0x03EF, 0x03F0
PERSIST_ATOM, SLIDE_LIST = 0x03F3, 0x0FF0
TEXT_CHARS, TEXT_BYTES, OUTLINE_REF = 0x0FA0, 0x0FA8, 0x0F9E
HEADERS_FOOTERS, CSTRING, COMMENT = 0x0FD9, 0x0FBA, 0x2EE0
PROG_BINARY_TAG, BINARY_TAG_DATA = 0x138A, 0x138B
DOCUMENT_ATOM, MAIN_MASTER, HANDOUT = 0x03E9, 0x03F8, 0x0FC9
SHAPE, CLIENT_DATA, PLACEHOLDER = 0xF004, 0xF011, 0x0BC3
# web W128: on a master only these placeholders' text is the deck's own (PlaceholderEnum: date,
# slide number, footer, header); the others (title, body, subtitle, object, picture, ...) hold
# the "Click to edit Master..." prompt, which no slide shows
MASTER_KEEPS = {0x07, 0x08, 0x09, 0x0A}
USER_EDIT, PERSIST_DIRECTORY, CURRENT_USER = 0x0FF5, 0x1772, 0x0FF6
PLAIN, ENCRYPTED = 0xE391C05F, 0xF3D1C4DF  # CurrentUserAtom.headerToken
MAX_DEPTH = 32
MAX_EDITS = 10_000


class _Record:
    __slots__ = ("type", "instance", "container", "start", "end")

    def __init__(self, stream: bytes, at: int) -> None:
        if at < 0 or at + 8 > len(stream):
            raise ScanError("ppt_invalid")
        version_instance, self.type, length = struct.unpack_from("<HHI", stream, at)
        self.instance = version_instance >> 4
        self.container = (version_instance & 0x0F) == 0x0F
        self.start, self.end = at + 8, at + 8 + length
        if self.end > len(stream):
            raise ScanError("ppt_invalid")


def _children(stream: bytes, record: _Record) -> Iterator[_Record]:
    at = record.start
    while at < record.end:
        child = _Record(stream, at)
        if child.end > record.end:
            raise ScanError("ppt_invalid")
        yield child
        at = child.end


def _u32(stream: bytes, at: int) -> int:
    try:
        return int(struct.unpack_from("<I", stream, at)[0])
    except struct.error:
        raise ScanError("ppt_invalid") from None


def _text(stream: bytes, record: _Record) -> str:
    raw = stream[record.start:record.end]
    return raw.decode("latin-1") if record.type == TEXT_BYTES else raw.decode("utf-16-le", errors="replace")


def _streams(data: bytes) -> tuple[bytes, bytes, bytes]:
    """(PowerPoint Document, Current User, Pictures or b"")."""
    try:
        import olefile
    except ImportError:
        raise ScanError("format_extra_missing") from None
    if not olefile.isOleFile(data):
        raise ScanError("ppt_invalid")
    try:
        ole = olefile.OleFileIO(data)
    except Exception:
        raise ScanError("ppt_invalid") from None
    def read(name: str) -> bytes:
        if ole.get_type(name) != olefile.STGTY_STREAM:
            raise ScanError("ppt_invalid")  # a storage where a stream belongs
        return bytes(ole.openstream(name).read())

    try:
        # A deck saved as "PowerPoint 95 & 97-2003" keeps its 97 form in this storage, a
        # PowerPoint 95 one at the top
        top = "PP97_DUALSTORAGE/" if ole.exists("PP97_DUALSTORAGE/PowerPoint Document") else ""
        if not ole.exists(top + "PowerPoint Document") or not ole.exists(top + "Current User"):
            # PowerPoint 4 and 95 wrote another layout
            raise ScanError("ppt_version_not_supported" if ole.exists("PP40") else "ppt_invalid")
        pictures = read(top + "Pictures") if ole.exists(top + "Pictures") else b""
        return read(top + "PowerPoint Document"), read(top + "Current User"), pictures
    finally:
        ole.close()


def _persist_directory(stream: bytes, current: bytes) -> tuple[dict[int, int], int]:
    """(object id -> offset, the newest edit wins; the document's id)."""
    if len(current) >= 4 and _u32(current, 0) + 4 == len(current):
        raise ScanError("ppt_version_not_supported")  # PowerPoint 95: a user name, no CurrentUserAtom
    atom = _Record(current, 0)
    if atom.type != CURRENT_USER or atom.end - atom.start < 20:
        raise ScanError("ppt_invalid")
    token, edit_at = _u32(current, atom.start + 4), _u32(current, atom.start + 8)
    file_version, major = struct.unpack_from("<HB", current, atom.start + 14)
    if token == ENCRYPTED:
        raise ScanError("encrypted_ppt_not_supported")
    if token != PLAIN:
        raise ScanError("ppt_invalid")
    if file_version != 0x03F4 or major != 3:
        raise ScanError("ppt_version_not_supported")
    offsets: dict[int, int] = {}
    known: set[int] = set()  # every record the chain placed: edits, directories, objects
    document = None
    seen: set[int] = set()
    while True:
        if edit_at in seen or len(seen) >= MAX_EDITS:
            raise ScanError("ppt_invalid")  # a loop of edits
        seen.add(edit_at)
        edit = _Record(stream, edit_at)
        if edit.type != USER_EDIT or edit.end - edit.start < 28:
            raise ScanError("ppt_invalid")
        if edit.end - edit.start >= 32 and _u32(stream, edit.start + 28):
            raise ScanError("encrypted_ppt_not_supported")  # encryptSessionPersistIdRef
        if document is None:
            document = _u32(stream, edit.start + 16)  # docPersistIdRef of the newest edit
        directory = _Record(stream, _u32(stream, edit.start + 12))
        if directory.type != PERSIST_DIRECTORY:
            raise ScanError("ppt_invalid")
        known |= {edit_at, directory.start - 8}
        at = directory.start
        while at < directory.end:
            entry = _u32(stream, at)
            first, count = entry & 0xFFFFF, entry >> 20
            if at + 4 + 4 * count > directory.end:
                raise ScanError("ppt_invalid")
            for index in range(count):
                offset = _u32(stream, at + 4 + 4 * index)
                offsets.setdefault(first + index, offset)
                known.add(offset)
            at += 4 + 4 * count
        edit_at = _u32(stream, edit.start + 8)  # offsetLastEdit
        if edit_at in seen:
            # An edit pointing back into the chain, seen in real decks: each save's edit is
            # written just before the next save's first record, so the one before is there,
            # taken only if it is an edit (as Apache POI repairs it). An older edit can only
            # add objects, never replace a newer one's.
            edit_at = min(known) - 36
            if edit_at in seen or not _is_edit(stream, edit_at):
                raise ScanError("ppt_invalid")
        if edit_at == 0:
            return offsets, document


def _is_edit(stream: bytes, at: int) -> bool:
    """A UserEditAtom's header at `at` (28 bytes, or 32 with encryptSessionPersistIdRef)."""
    if at < 0 or at + 8 > len(stream):
        return False
    version_instance, kind, length = struct.unpack_from("<HHI", stream, at)
    return version_instance == 0 and kind == USER_EDIT and length in (28, 32)


def _object(stream: bytes, offsets: dict[int, int], ref: int, *kinds: int) -> _Record:
    if ref not in offsets:
        raise ScanError("ppt_invalid")
    record = _Record(stream, offsets[ref])
    if record.type not in kinds:
        raise ScanError("ppt_invalid")
    return record


def _groups(stream: bytes, slide_list: _Record) -> list[dict[str, Any]]:
    """A SlideListWithText's entries: each object's ref and id, and its outline text after it."""
    groups: list[dict[str, Any]] = []
    for item in _children(stream, slide_list):
        if item.type == PERSIST_ATOM:
            groups.append({"ref": _u32(stream, item.start), "id": _u32(stream, item.start + 12), "texts": []})
        elif item.type in (TEXT_CHARS, TEXT_BYTES) and groups:
            groups[-1]["texts"].append(_text(stream, item))
    return groups


def _slide_lists(stream: bytes, document: _Record) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]],
                                                              list[str]]:
    """(slides in deck order, notes by notes id, the deck's footers and headers)."""
    slides: list[dict[str, Any]] = []
    notes: dict[int, dict[str, Any]] = {}
    footers: list[str] = []
    for child in _children(stream, document):
        if child.type == SLIDE_LIST and child.instance == 0:
            slides += _groups(stream, child)
        elif child.type == SLIDE_LIST and child.instance == 2:
            notes.update((group["id"], group) for group in _groups(stream, child))
        elif child.type == HEADERS_FOOTERS and child.container:
            footers += [_text(stream, c) for c in _children(stream, child)
                        if c.type == CSTRING and c.instance in (1, 2)]
    return slides, notes, footers


def _masters(stream: bytes, offsets: dict[int, int], document: _Record) -> tuple[list[tuple[str, str]], int]:
    """web W128: ([(locus, paragraph)] of the masters' own text, once each), masters not read.
    The main and title masters (the master list), then the notes and handout masters the
    DocumentAtom names (0: none). A master that doesn't hold together is counted, not read, so
    the deck's slides still are (Partly Scanned); a lone "*" (a date or number field) is left out."""
    parts: list[tuple[str, int, list[str], tuple[int, ...]]] = []
    not_read = 0
    for child in _children(stream, document):
        if child.type == SLIDE_LIST and child.instance == 1:
            try:
                groups = _groups(stream, child)
            except ScanError:
                not_read += 1  # the list of masters itself
                continue
            parts += [(f"ppt/master/{len(parts) + 1}", group["ref"], group["texts"], (MAIN_MASTER, SLIDE))
                      for group in groups]
    atom = next((c for c in _children(stream, document) if c.type == DOCUMENT_ATOM), None)
    if atom is None or atom.end - atom.start < 32:
        not_read += 1
    else:
        for prefix, at, kind in (("ppt/notes_master", 24, NOTES), ("ppt/handout_master", 28, HANDOUT)):
            if ref := _u32(stream, atom.start + at):
                parts.append((prefix, ref, [], (kind,)))
    out: list[tuple[str, str]] = []
    for prefix, ref, outline, kinds in parts:
        try:
            container = _object(stream, offsets, ref, *kinds)
            used: set[int] = set()
            texts = [t for _, t in _walk(stream, container, outline, used, master=True)]
        except ScanError:
            not_read += 1
            continue
        texts += [t for i, t in enumerate(outline) if i not in used]
        paragraphs = [p for p in _paragraphs(texts) if p != "*"]
        out += [(f"{prefix}/para/{index}", p) for index, p in enumerate(paragraphs, start=1)]
    return out, not_read


def _is_prompt(stream: bytes, shape: _Record) -> bool:
    """A master's shape whose placeholder holds only the editing prompt (web W128)."""
    for data in _children(stream, shape):
        if data.type == CLIENT_DATA and data.container:
            for atom in _children(stream, data):
                if atom.type == PLACEHOLDER and atom.end - atom.start >= 5:
                    return stream[atom.start + 4] not in MASTER_KEEPS | {0}  # placementId; 0: none
    return False


def _walk(stream: bytes, record: _Record, outline: list[str], used: set[int], depth: int = 0,
          master: bool = False) -> Iterator[tuple[str, str]]:
    """("text" | "comments", text) for a slide's or notes slide's drawing, in record order; on a
    master, the prompt placeholders left out."""
    if depth > MAX_DEPTH:
        raise ScanError("ppt_invalid")
    for child in _children(stream, record):
        if master and child.type == SHAPE and child.container and _is_prompt(stream, child):
            continue
        if child.type in (TEXT_CHARS, TEXT_BYTES):
            yield "text", _text(stream, child)
        elif child.type == OUTLINE_REF and child.end - child.start >= 4:
            index = _u32(stream, child.start)
            if index < len(outline) and index not in used:
                used.add(index)
                yield "text", outline[index]
        elif child.type == HEADERS_FOOTERS and child.container:
            for item in _children(stream, child):
                if item.type == CSTRING and item.instance in (1, 2):  # header, footer
                    yield "text", _text(stream, item)
        elif child.type == PROG_BINARY_TAG and child.container:
            # The comments sit in PowerPoint's own ___PPT10 tag, in a data blob that is an atom
            # holding records; another add-in's tag may hold anything, so it is left alone
            items = list(_children(stream, child))
            name = next((_text(stream, i) for i in items if i.type == CSTRING and i.instance == 0), "")
            for blob in (i for i in items if i.type == BINARY_TAG_DATA and name == "___PPT10"):
                blob.container = True
                yield from _walk(stream, blob, outline, used, depth + 1, master)
        elif child.type == COMMENT and child.container:
            for item in _children(stream, child):
                if item.type == CSTRING and item.instance in (0, 1):  # author, comment
                    yield "comments", _text(stream, item)
        elif child.container:
            yield from _walk(stream, child, outline, used, depth + 1, master)


def _paragraphs(texts: list[str]) -> list[str]:
    out = []
    for text in texts:
        for paragraph in text.replace("\x0b", "\n").split("\r"):
            cleaned = paragraph.strip()
            if cleaned:
                out.append(cleaned)
    return out


def _pictures(stream: bytes) -> int:
    """The pictures the deck stores: the Pictures stream's records (BLIPs)."""
    count, at = 0, 0
    while at + 8 <= len(stream):
        record = _Record(stream, at)
        count += 0xF018 <= record.type <= 0xF117
        at = record.end
    return count


def read(data: bytes) -> tuple[list[tuple[str, int | None, str]], int, int]:
    """([(locus, slide number or None, paragraph)], pictures not read, masters not read)."""
    stream, current, pictures = _streams(data)
    offsets, document_ref = _persist_directory(stream, current)
    document = _object(stream, offsets, document_ref, DOCUMENT)
    slides, notes, footers = _slide_lists(stream, document)
    out: list[tuple[str, int | None, str]] = []
    for number, group in enumerate(slides, start=1):
        slide = _object(stream, offsets, group["ref"], SLIDE)
        used: set[int] = set()
        parts: dict[str, list[str]] = {"text": [], "comments": []}
        for part, text in _walk(stream, slide, group["texts"], used):
            parts[part].append(text)
        parts["text"] += [t for i, t in enumerate(group["texts"]) if i not in used]  # never referred to
        note_texts: list[str] = []
        atom = next((c for c in _children(stream, slide) if c.type == SLIDE_ATOM), None)
        notes_id = _u32(stream, atom.start + 16) if atom is not None and atom.end - atom.start >= 20 else 0
        if notes_id and notes_id in notes:
            group_notes = notes[notes_id]
            container = _object(stream, offsets, group_notes["ref"], NOTES)
            note_used: set[int] = set()
            note_texts = [t for _, t in _walk(stream, container, group_notes["texts"], note_used)]
            note_texts += [t for i, t in enumerate(group_notes["texts"]) if i not in note_used]
        for prefix, texts in (("", parts["text"]), ("notes/", note_texts), ("comments/", parts["comments"])):
            for index, paragraph in enumerate(_paragraphs(texts), start=1):
                out.append((f"ppt/slide/{number}/{prefix}para/{index}", number, paragraph))
    for index, paragraph in enumerate(_paragraphs(footers), start=1):
        out.append((f"ppt/footers/para/{index}", None, paragraph))
    masters, masters_not_read = _masters(stream, offsets, document)
    out += [(locus, None, paragraph) for locus, paragraph in masters]
    return out, _pictures(pictures), masters_not_read
