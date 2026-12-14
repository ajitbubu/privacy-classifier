"""More document formats, and a file's type read from its content (web W18; PRD U2, U3).

- check_signature: a file's first bytes must be what its extension says. A binary format
  must carry its own signature (a PDF's %PDF-, a PNG's, an Office file's zip or OLE header);
  a text format must not carry a binary one (a PDF renamed .txt). A mismatch is refused with
  a reason; the other files of a scan carry on.
- PowerPoint (.pptx): the text of every slide, in the presentation's order, and its speaker
  notes: one segment per paragraph (tables and grouped shapes included); then the masters' text
  (web W128: slide masters, layouts, notes and handout masters; their prompt placeholders left out). Read from the zip with
  defusedxml, under the same zip limits as DOCX and XLSX; embedded objects (a chart's
  workbook) are listed as not scanned instead of refusing the deck.
- HTML: the text a reader sees, plus the alt, title, placeholder and value attributes
  (personal data hides there too); scripts, styles and comments are not text.
- RTF: a small parser of the format's groups and control words: \\par and \\line are lines,
  \\'hh and \\uN characters are decoded (the document's code page), and destinations that
  are not text (fonts, colours, styles, pictures, field instructions, metadata) are skipped.
- Excel 97-2003 (.xls): every sheet's cells through xlrd (BSD), as an .xlsx file's are.
- SVG (web W123): the drawing's words (text and its tspans, title, desc, metadata, foreignObject,
  aria-label) through defusedxml with no DTD; scripts and styles are not text, and embedded
  pictures are counted as not scanned. Scan only.
"""

import codecs
import io
import posixpath
import re
import zipfile
from collections.abc import Iterator
from html.parser import HTMLParser
from typing import Any

from defusedxml import ElementTree

from ..schema import ScanError

# --- the type, from the content (PRD U3) -------------------------------------------------

_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP = b"PK\x03\x04"


# web W108: the ISO base media file's major brand of a HEIF image (HEVC-coded: iPhone photos)
HEIF_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"hevm", b"hevs", b"mif1",
               b"msf1"}


def _family(head: bytes) -> str | None:
    """The binary family the first bytes say, or None (text, or unknown)."""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return "tiff"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    # web W108: a box size (big-endian, so it starts with zero bytes), "ftyp", the brand
    if head[:2] == b"\0\0" and head[4:8] == b"ftyp" and head[8:12] in HEIF_BRANDS:
        return "heif"
    if head.startswith((_ZIP, b"PK\x05\x06")):
        return "zip"
    if head.startswith(_OLE):
        return "ole"
    if head.startswith(b"%PDF-"):
        return "pdf"
    return None


# What each extension must start with; None: a text format (no binary signature allowed).
EXPECTED: dict[str, str | None] = {
    ".pdf": "pdf", ".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".tif": "tiff",
    ".tiff": "tiff", ".gif": "gif", ".bmp": "bmp", ".webp": "webp", ".heic": "heif", ".heif": "heif",
    ".docx": "zip", ".xlsx": "zip", ".pptx": "zip", ".xls": "ole", ".msg": "ole",
    ".rtf": "rtf", ".parquet": "parquet", ".avro": "avro", ".zip": "zip",
    ".txt": None, ".md": None, ".log": None, ".csv": None, ".json": None, ".jsonl": None,
    ".xml": None, ".yaml": None, ".yml": None, ".eml": None, ".html": None, ".htm": None,
    ".svg": None,  # web W123: XML text
    ".dcm": "dicom",  # web W125: "DICM" after the 128-byte preamble
    ".ppt": "ole",  # web W127: PowerPoint 97-2003
    ".doc": "ole",  # web W126: Word 97-2003 (or RTF Word saved with the .doc name, see check_signature)
}
IMAGES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".bmp", ".webp", ".heic", ".heif"}


def is_rtf(head: bytes) -> bool:
    return head.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"{\\rtf")


def _has(head: bytes, family: str) -> bool:
    if family == "pdf":
        return b"%PDF-" in head[:1024]  # the format allows bytes before its header
    if family == "bmp":
        return head.startswith(b"BM")
    if family == "dicom":
        return head[128:132] == b"DICM"
    if family == "rtf":
        return is_rtf(head)
    if family == "parquet":
        return head.startswith(b"PAR1")
    if family == "avro":
        return head.startswith(b"Obj\x01")
    return _family(head) == family


# The codes these formats were refused with before (kept: reports and copy name them)
_KEPT_CODES = {".pdf": "invalid_pdf_signature", ".msg": "msg_invalid"}


def check_signature(suffix: str, head: bytes) -> None:
    """ScanError when the content is not what the extension says (PRD U3): an image keeps
    its image_signature_mismatch, an Office file its invalid_<kind>, the rest
    file_type_mismatch."""
    family = EXPECTED.get(suffix)
    if family is None:
        if suffix in EXPECTED and _family(head) is not None:
            raise ScanError("file_type_mismatch")  # a binary file named as text
        return
    if _has(head, family) or (suffix == ".doc" and is_rtf(head)):  # web W126: Word's RTF as .doc
        return
    if suffix in IMAGES:
        raise ScanError("image_signature_mismatch")
    if suffix in (".docx", ".xlsx", ".pptx"):
        raise ScanError(f"invalid_{suffix[1:]}")
    raise ScanError(_KEPT_CODES.get(suffix, "file_type_mismatch"))


# --- PowerPoint (.pptx) --------------------------------------------------------------------

_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_REL = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_NOTES = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
_LAYOUT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout"
# web W128: on a master or layout only these placeholders' text is the deck's own; the others
# (title, body, object, picture, ...; one without a type is an object) hold the "Click to edit
# Master..." prompt, which no slide shows
_MASTER_KEEPS = {"hdr", "ftr", "dt", "sldNum"}


def _xml(archive: zipfile.ZipFile, name: str) -> Any:
    try:
        return ElementTree.fromstring(archive.read(name))
    except KeyError:
        raise ScanError("invalid_pptx") from None
    except (ElementTree.ParseError, zipfile.BadZipFile):  # a part that fails its CRC too
        raise ScanError("invalid_pptx") from None


def _rels(archive: zipfile.ZipFile, part: str) -> dict[str, tuple[str, str]]:
    """A part's relationships: {id: (type, target part name)}."""
    folder, name = posixpath.split(part)
    rels = posixpath.join(folder, "_rels", name + ".rels")
    if rels not in archive.namelist():
        return {}
    out = {}
    for rel in _xml(archive, rels).iter(f"{_REL}Relationship"):
        target = rel.get("Target", "")
        if rel.get("TargetMode") == "External":
            continue
        resolved = posixpath.normpath(posixpath.join(folder, target)).lstrip("/")
        out[rel.get("Id", "")] = (rel.get("Type", ""), resolved)
    return out


def _paragraphs(root: Any) -> Iterator[str]:
    for paragraph in root.iter(f"{_A}p"):
        parts = []
        for node in paragraph.iter():
            if node.tag == f"{_A}t" and node.text:
                parts.append(node.text)
            elif node.tag == f"{_A}br":
                parts.append("\n")
        text = "".join(parts).strip()
        if text:
            yield text


def _master_paragraphs(root: Any) -> Iterator[str]:
    """A master's or layout's own text (web W128): its prompt placeholders and its fields (the
    date and slide number PowerPoint fills in, cached) left out."""
    for parent in root.iter():
        for child in list(parent):
            placeholder = child.find(f"{_P}nvSpPr/{_P}nvPr/{_P}ph") if child.tag == f"{_P}sp" else None
            if child.tag == f"{_A}fld" or (placeholder is not None
                                           and placeholder.get("type", "obj") not in _MASTER_KEEPS):
                parent.remove(child)
    yield from _paragraphs(root)


def pptx_paragraphs(data: bytes) -> tuple[list[tuple[str, int | None, str]], int, int]:
    """([(path, slide number or None, text)], embedded objects not scanned, masters not read),
    slides in the presentation's order; each slide's notes after its own text; then the masters'
    text (web W128): slide masters, their layouts, the notes master, the handout master. A master
    that can't be read is counted, so the deck's slides still are (Partly Scanned)."""
    not_read = 0
    out: list[tuple[str, int | None, str]] = []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        embedded = sum(1 for n in archive.namelist() if n.startswith("ppt/embeddings/"))
        presentation = _xml(archive, "ppt/presentation.xml")
        relations = _rels(archive, "ppt/presentation.xml")
        slides = [relations[s.get(f"{_R}id", "")][1]
                  for s in presentation.iter(f"{_P}sldId") if s.get(f"{_R}id", "") in relations]
        for number, slide in enumerate(slides, start=1):
            if slide not in archive.namelist():
                continue
            for index, text in enumerate(_paragraphs(_xml(archive, slide)), start=1):
                out.append((f"pptx/slide/{number}/para/{index}", number, text))
            notes = [t for kind, t in _rels(archive, slide).values() if kind == _NOTES]
            for part in notes[:1]:
                if part in archive.namelist():
                    for index, text in enumerate(_paragraphs(_xml(archive, part)), start=1):
                        out.append((f"pptx/slide/{number}/notes/para/{index}", number, text))

        def listed(tag: str) -> list[str]:
            return [relations[m.get(f"{_R}id", "")][1] for m in presentation.iter(f"{_P}{tag}")
                    if m.get(f"{_R}id", "") in relations]

        masters = listed("sldMasterId")
        layouts = []
        for master in masters:
            if master in archive.namelist():
                try:
                    own = _rels(archive, master)
                    ids = [m.get(f"{_R}id", "") for m in _xml(archive, master).iter(f"{_P}sldLayoutId")]
                except ScanError:
                    continue  # counted below, when its text is read
                layouts += [own[i][1] for i in ids if own.get(i, ("", ""))[0] == _LAYOUT]
        parts = [*((f"pptx/master/{n}", part) for n, part in enumerate(masters, start=1)),
                 *((f"pptx/layout/{n}", part) for n, part in enumerate(layouts, start=1)),
                 *(("pptx/notes_master", part) for part in listed("notesMasterId")[:1]),
                 *(("pptx/handout_master", part) for part in listed("handoutMasterId")[:1])]
        for prefix, part in parts:
            if part in archive.namelist():
                try:
                    texts = list(_master_paragraphs(_xml(archive, part)))
                except ScanError:
                    not_read += 1
                    continue
                out += [(f"{prefix}/para/{index}", None, text) for index, text in enumerate(texts, start=1)]
    return out, embedded, not_read


# --- HTML ------------------------------------------------------------------------------------

_BLOCK = {"p", "div", "br", "li", "tr", "td", "th", "h1", "h2", "h3", "h4", "h5", "h6",
          "section", "article", "header", "footer", "table", "ul", "ol", "dd", "dt", "pre",
          "blockquote", "address", "title", "option", "label", "caption", "form", "main", "nav"}
_HIDDEN = {"script", "style", "template"}
_ATTRIBUTES = ("alt", "title", "placeholder", "value")
_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?([A-Za-z0-9_.:-]{1,40})""", re.IGNORECASE)


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _HIDDEN:
            self.hidden += 1
            return
        if tag in _BLOCK:
            self.parts.append("\n")
        for name, value in attrs:
            if name in _ATTRIBUTES and value and value.strip() and not self.hidden:
                self.parts.append(f" {value.strip()} ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag in _HIDDEN:
            self.hidden -= 1

    def handle_endtag(self, tag: str) -> None:
        if tag in _HIDDEN:
            self.hidden = max(0, self.hidden - 1)
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def html_text(data: bytes) -> str:
    """The page's text: UTF-8, else the charset its <meta> declares; never guessed."""
    if b"\x00" in data:
        raise ScanError("binary_text_not_supported")
    try:
        decoded = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        declared = _CHARSET.search(data[:4096])
        try:
            codec = codecs.lookup(declared.group(1).decode("ascii")) if declared else None
        except LookupError:
            codec = None
        if codec is None:
            raise ScanError("text_must_be_utf8") from None
        try:
            decoded = data.decode(codec.name)
        except UnicodeDecodeError:
            raise ScanError("text_must_be_utf8") from None
    parser = _Text()
    parser.feed(decoded)
    parser.close()
    lines = (re.sub(r"[ \t\r\f\v\xa0]+", " ", line).strip() for line in "".join(parser.parts).split("\n"))
    return "\n".join(line for line in lines if line)


# --- RTF -------------------------------------------------------------------------------------

# Destinations that hold no document text (or only metadata): skipped with their group.
_SKIP = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "themedata",
         "colorschememapping", "datastore", "latentstyles", "listtable", "listoverridetable",
         "rsidtbl", "xmlnstbl", "generator", "mmathPr", "fldinst", "bkmkstart", "bkmkend",
         "filetbl", "revtbl", "pgdsctbl", "pn", "listtext", "nonshppict", "shppict", "blipuid",
         "wgrffmtfilter", "passwordhash", "protusertbl", "userprops", "docvar", "ftnsep",
         "ftnsepc", "aftnsep", "aftnsepc", "falt", "panose", "fname"}
_NEWLINE = {"par", "line", "sect", "page", "row"}
_TAB = {"tab", "cell"}
_SYMBOL = {"~": "\xa0", "_": "-", "-": "", "emdash": "—", "endash": "–",
           "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”",
           "bullet": "•"}
_WORD = re.compile(r"([a-zA-Z]{1,32})(-?\d{1,10})? ?")


def rtf_text(data: bytes) -> str:
    """An RTF document's text. Code page from \\ansicpg (Windows-1252 when absent)."""
    if not data.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"{\\rtf"):
        raise ScanError("file_type_mismatch")
    text = data.decode("latin-1")  # RTF is 7-bit; \'hh escapes carry the bytes
    out: list[str] = []
    pending = bytearray()  # \'hh bytes, decoded together (double-byte code pages)
    codepage = "cp1252"
    stack: list[tuple[bool, int]] = []
    skip, uc, to_skip = False, 1, 0  # to_skip: fallback characters after \uN
    group_start = False

    def flush() -> None:
        if pending:
            out.append(bytes(pending).decode(codepage, errors="replace"))
            pending.clear()

    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "{":
            flush()
            stack.append((skip, uc))
            group_start = True
            i += 1
            continue
        if ch == "}":
            flush()
            if not stack:
                break
            skip, uc = stack.pop()
            group_start = False
            i += 1
            continue
        if ch == "\\":
            nxt = text[i + 1] if i + 1 < n else ""
            if nxt == "'":
                hexa = text[i + 2:i + 4]
                i += 4
                if to_skip:
                    to_skip -= 1
                    continue
                if not skip and re.fullmatch(r"[0-9a-fA-F]{2}", hexa):
                    pending.append(int(hexa, 16))
                continue
            flush()
            if nxt in "\\{}":
                if to_skip:
                    to_skip -= 1
                elif not skip:
                    out.append(nxt)
                i += 2
                continue
            if nxt == "*":
                if group_start:
                    skip = True  # an ignorable destination this reader does not know
                i += 2
                continue
            if nxt in "\r\n":
                if not skip:
                    out.append("\n")
                i += 2
                continue
            if nxt in "~_-":
                if not skip:
                    out.append(_SYMBOL[nxt])
                i += 2
                continue
            match = _WORD.match(text, i + 1)
            if not match:
                i += 2
                continue
            word, param = match.group(1), match.group(2)
            i = match.end()
            first = group_start
            group_start = False
            if word in _SKIP and first:
                skip = True
            elif word == "ansicpg" and param:
                try:
                    codepage = codecs.lookup(f"cp{int(param)}").name
                except LookupError:
                    codepage = "cp1252"
            elif word == "uc" and param:
                uc = max(0, int(param))
            elif word == "u" and param:
                value = int(param)
                if not skip:
                    out.append(chr(value + 65536 if value < 0 else value))
                to_skip = uc
            elif word == "bin" and param:
                i += max(0, int(param))  # raw bytes: never text
            elif not skip:
                if word in _NEWLINE:
                    out.append("\n")
                elif word in _TAB:
                    out.append("\t")
                elif word in _SYMBOL:
                    out.append(_SYMBOL[word])
            continue
        group_start = False
        if ch in "\r\n":
            i += 1
            continue
        if to_skip:
            to_skip -= 1
        elif not skip:
            flush()
            out.append(ch)
        i += 1
    flush()
    lines = (line.rstrip() for line in "".join(out).split("\n"))
    return "\n".join(lines).strip()


# --- Excel 97-2003 (.xls) ------------------------------------------------------------------

def xls_sheets(data: bytes) -> Iterator[list[list[Any]]]:
    """Every sheet's rows of cell values (dates as datetimes), in order."""
    try:
        import xlrd
    except ImportError:
        raise ScanError("xls_reader_missing") from None
    try:
        book = xlrd.open_workbook(file_contents=data, on_demand=True)
    except xlrd.biffh.XLRDError as exc:
        raise ScanError("encrypted_xls_not_supported" if "encrypt" in str(exc).lower()
                        else "invalid_xls") from None
    except Exception:
        raise ScanError("invalid_xls") from None
    try:
        for index in range(book.nsheets):
            sheet = book.sheet_by_index(index)
            rows = []
            for r in range(sheet.nrows):
                row = []
                for c in range(sheet.ncols):
                    cell = sheet.cell(r, c)
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        try:
                            row.append(xlrd.xldate.xldate_as_datetime(cell.value, book.datemode))
                        except (ValueError, OverflowError, xlrd.xldate.XLDateError):
                            row.append(cell.value)
                    elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        row.append(bool(cell.value))
                    else:
                        row.append(cell.value)
                rows.append(row)
            yield rows
            book.unload_sheet(index)
    finally:
        book.release_resources()


# --- SVG drawings (web W123) -------------------------------------------------------------------

# Elements whose words a person reads, or a screen reader says: each is one line, its tspans and
# textPaths included. metadata and foreignObject hold text too (an author, an HTML label).
_SVG_TEXT = {"text", "title", "desc", "metadata", "foreignObject"}
_SVG_HIDDEN = {"script", "style"}


def svg_text(data: bytes) -> tuple[str, int]:
    """A drawing's words, one line per text element in document order, with its aria-label
    attributes; and how many pictures it embeds (<image>: not read). Parsed with defusedxml (no
    DTD, no entities, nothing fetched); scripts and styles are not text."""
    from defusedxml.common import DefusedXmlException

    try:
        root = ElementTree.fromstring(data, forbid_dtd=True)
    except DefusedXmlException:
        raise ScanError("xml_unsafe_construct") from None
    except ElementTree.ParseError:
        raise ScanError("svg_invalid") from None
    if _svg_local(root.tag) != "svg":
        raise ScanError("svg_invalid")
    lines: list[str] = []
    images = 0
    stack = [root]
    while stack:
        node = stack.pop()
        name = _svg_local(node.tag)
        if name in _SVG_HIDDEN:
            continue
        if name == "image":
            images += 1
        label = node.get("aria-label")
        if label and label.strip():
            lines.append(label)
        if name in _SVG_TEXT:
            lines.append(" ".join(_svg_words(node)))
            continue
        stack.extend(reversed(list(node)))
    cleaned = (re.sub(r"\s+", " ", line).strip() for line in lines)
    return "\n".join(line for line in cleaned if line), images


def _svg_words(node: Any) -> Iterator[str]:
    """An element's text and its children's, without any script or style inside it (an HTML
    label in a foreignObject may hold one)."""
    if node.text:
        yield node.text
    for child in node:
        if _svg_local(child.tag) not in _SVG_HIDDEN:
            yield from _svg_words(child)
        if child.tail:
            yield child.tail


def _svg_local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""
