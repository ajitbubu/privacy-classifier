"""Word 97-2003 documents (.doc; PRD U2, web W126), read for their text: scan only.

The binary format ([MS-DOC]) keeps a document's characters in its WordDocument stream and
where each run of them lives in the piece table (the CLX, in the 0Table or 1Table stream the
FIB names): each piece is 8-bit text (Windows-1252) or UTF-16. The text is a run of stories
in character-position order: the body, footnotes, headers and footers, comments, endnotes,
text boxes and header text boxes, their lengths in the FIB. Each story is split into its
paragraphs (a paragraph mark, or a table cell's end), one segment each, doc/<story>/<n>.

Field codes (a link's address) are scanned with their results. Pictures and drawn objects
(their anchors in the text) are not read: counted, so the file is Partly Scanned. A file
Word 6 or 95 wrote, an encrypted file, or a piece table that does not cover the text is
refused with its own code, never read as fewer words. Through olefile (the `doc` extra).
"""

import struct

from ..schema import ScanError

STORIES = ("body", "footnotes", "headers", "comments", "endnotes", "textboxes", "header_textboxes")
_CCP = (3, 4, 5, 7, 8, 9, 10)  # FibRgLw97: ccpText, ccpFtn, ccpHdd, ccpAtn, ccpEdn, ccpTxbx, ccpHdrTxbx
_CLX = 33  # FibRgFcLcb97: fcClx, lcbClx
_WORD97 = 0xC1  # nFib of Word 97 and later (Word 6 and 95 wrote another layout)
_PICTURES = ("\x01", "\x08")  # an inline picture's anchor, a drawn object's anchor
# Word's control characters: line, page and column breaks, field marks, a non-breaking hyphen;
# anchors (pictures, note and comment references, separators) and an optional hyphen dropped
_CONTROL = {0x0B: "\n", 0x0C: "\n", 0x0E: "\n", 0x13: " ", 0x14: " ", 0x15: " ", 0x1E: "-",
            **dict.fromkeys((0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x08, 0x1F))}


def _cp1252(raw: bytes) -> str:
    """8-bit text as Word stores it: Windows-1252, the five bytes it leaves unassigned as
    Latin-1, so every byte stays one character."""
    return "".join(chr(b) if b in (0x81, 0x8D, 0x8F, 0x90, 0x9D) else bytes((b,)).decode("cp1252")
                   for b in raw) if any(0x80 <= b <= 0x9F for b in raw) else raw.decode("latin-1")


def _streams(data: bytes) -> tuple[bytes, bytes, int]:
    """(WordDocument, the table stream, the FIB's flags)."""
    try:
        import olefile
    except ImportError:
        raise ScanError("format_extra_missing") from None
    if not olefile.isOleFile(data):
        raise ScanError("doc_invalid")
    try:
        ole = olefile.OleFileIO(data)
    except Exception:
        raise ScanError("doc_invalid") from None
    def read(name: str) -> bytes:
        if ole.get_type(name) != olefile.STGTY_STREAM:
            raise ScanError("doc_invalid")  # a storage where a stream belongs
        return bytes(ole.openstream(name).read())

    try:
        if not ole.exists("WordDocument"):
            raise ScanError("doc_invalid")  # another Office file (a workbook, a message) named .doc
        word = read("WordDocument")
        if len(word) < 34:
            raise ScanError("doc_invalid")
        ident, version = struct.unpack_from("<HH", word, 0)
        (flags,) = struct.unpack_from("<H", word, 0x0A)
        if ident != 0xA5EC:
            raise ScanError("doc_invalid")
        if version < _WORD97:
            raise ScanError("doc_version_not_supported")
        if flags & 0x0100:  # fEncrypted (XOR or RC4)
            raise ScanError("encrypted_doc_not_supported")
        name = "1Table" if flags & 0x0200 else "0Table"  # fWhichTblStm
        if not ole.exists(name):
            raise ScanError("doc_invalid")
        return word, read(name), flags
    finally:
        ole.close()


def _fib(word: bytes) -> tuple[list[int], int, int]:
    """(the story lengths, fcClx, lcbClx) from the FIB's variable parts."""
    try:
        at = 32
        (csw,) = struct.unpack_from("<H", word, at)
        at += 2 + csw * 2
        (cslw,) = struct.unpack_from("<H", word, at)
        lw = struct.unpack_from(f"<{cslw}i", word, at + 2)
        at += 2 + cslw * 4
        (pairs,) = struct.unpack_from("<H", word, at)
        if cslw <= max(_CCP) or pairs <= _CLX:
            raise ScanError("doc_invalid")
        fc, lcb = struct.unpack_from("<II", word, at + 2 + _CLX * 8)
    except struct.error:
        raise ScanError("doc_invalid") from None
    lengths = [lw[i] for i in _CCP]
    if any(n < 0 for n in lengths):
        raise ScanError("doc_invalid")
    return lengths, fc, lcb


def _text(word: bytes, table: bytes, fc_clx: int, lcb_clx: int, wanted: int) -> str:
    """The document's first `wanted` characters, piece by piece."""
    clx = table[fc_clx:fc_clx + lcb_clx]
    if not lcb_clx or len(clx) != lcb_clx:
        raise ScanError("doc_invalid")
    try:
        at = 0
        while clx[at] == 0x01:  # Prc: formatting, skipped
            (size,) = struct.unpack_from("<h", clx, at + 1)
            at += 3 + size
        if clx[at] != 0x02:
            raise ScanError("doc_invalid")
        (size,) = struct.unpack_from("<I", clx, at + 1)
        plc = clx[at + 5:at + 5 + size]
    except (IndexError, struct.error):
        raise ScanError("doc_invalid") from None
    count = (size - 4) // 12
    if count < 1 or (size - 4) % 12 or len(plc) != size:
        raise ScanError("doc_invalid")
    cps = struct.unpack_from(f"<{count + 1}I", plc, 0)
    parts: list[str] = []
    done = 0
    for index in range(count):
        if done >= wanted:
            break
        start, end = cps[index], cps[index + 1]
        if start != done or end < start:
            raise ScanError("doc_invalid")  # pieces that skip or overlap text
        (raw_fc,) = struct.unpack_from("<I", plc, 4 * (count + 1) + 8 * index + 2)
        length = min(end, wanted) - start
        if raw_fc & 0x40000000:  # fCompressed: one byte a character, at fc / 2
            offset = (raw_fc & 0x3FFFFFFF) // 2
            raw = word[offset:offset + length]
            if len(raw) != length:
                raise ScanError("doc_invalid")
            parts.append(_cp1252(raw))
        else:
            offset = raw_fc & 0x3FFFFFFF
            raw = word[offset:offset + 2 * length]
            if len(raw) != 2 * length:
                raise ScanError("doc_invalid")
            parts.append(raw.decode("utf-16-le", errors="replace"))
        done += length
    if done < wanted:
        raise ScanError("doc_invalid")  # the FIB counts more text than the pieces hold
    return "".join(parts)


def read(data: bytes) -> tuple[list[tuple[str, str]], int]:
    """([(locus, paragraph text)], pictures and drawn objects not read)."""
    word, table, _flags = _streams(data)
    lengths, fc_clx, lcb_clx = _fib(word)
    text = _text(word, table, fc_clx, lcb_clx, sum(lengths))
    segments: list[tuple[str, str]] = []
    pictures = 0
    start = 0
    for story, length in zip(STORIES, lengths, strict=True):
        chunk = text[start:start + length]
        start += length
        pictures += sum(chunk.count(mark) for mark in _PICTURES)
        for index, paragraph in enumerate(chunk.replace("\x07", "\r").split("\r")):
            cleaned = paragraph.translate(_CONTROL).strip()
            if cleaned:
                segments.append((f"doc/{story}/{index}", cleaned))
    return segments, pictures
