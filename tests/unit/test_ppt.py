"""PowerPoint 97-2003 decks (.ppt; PRD U2, web W127): every live slide's text, comments and
notes, in deck order, through the edits' persist directories; scan only. Decks from the builder
below, and two PowerPoint wrote (tests/fixtures/ppt97, Apache POI's test data). The reader was
also run on all 147 of POI's .ppt test decks against POI's own expectations."""

import builtins
import struct
from email.message import EmailMessage
from pathlib import Path

import pytest
from test_columnar_msg import compound_file

from pii_app.extract import ppt
from pii_app.extract.core import extract
from pii_app.schema import ScanError
from pii_app.transform.preview import place_of
from pii_app.transform.redact import WRITERS

FIXTURES = Path(__file__).parents[1] / "fixtures" / "ppt97"
PP95_USER = struct.pack("<I", 8) + b"Asha Rao"  # PowerPoint 95's Current User: a name, its length first


def rec(kind: int, data: bytes = b"", instance: int = 0) -> bytes:
    return struct.pack("<HHI", instance << 4, kind, len(data)) + data


def box(kind: int, *children: bytes, instance: int = 0) -> bytes:
    data = b"".join(children)
    return struct.pack("<HHI", (instance << 4) | 0x0F, kind, len(data)) + data


def chars(text: str) -> bytes:
    return rec(ppt.TEXT_CHARS, text.encode("utf-16-le"))


def latin(text: str) -> bytes:
    return rec(ppt.TEXT_BYTES, text.encode("latin-1"))


def cstring(text: str, instance: int) -> bytes:
    return rec(ppt.CSTRING, text.encode("utf-16-le"), instance)


def persist(ref: int, ident: int) -> bytes:
    return rec(ppt.PERSIST_ATOM, struct.pack("<IIiII", ref, 0, 0, ident, 0))


def shape(content: bytes, placeholder: int | None = None) -> bytes:
    """A SpContainer with a ClientTextbox; a placeholder (ClientData > OEPlaceholderAtom) of that kind."""
    data = [] if placeholder is None else [box(0xF011, rec(0x0BC3, struct.pack("<iBBH", 0, placeholder, 0, 0)))]
    return box(0xF004, *data, box(0xF00D, rec(0x0F9F, struct.pack("<I", 4)), content))


def drawing(*text_boxes: bytes, shapes: tuple[bytes, ...] = ()) -> bytes:
    """PPDrawing > DgContainer > SpgrContainer > a SpContainer > ClientTextbox for each."""
    return box(0x040C, box(0xF002, box(0xF003, *(shape(content) for content in text_boxes), *shapes)))


def slide(notes_id: int, *parts: bytes) -> bytes:
    atom = rec(ppt.SLIDE_ATOM, struct.pack("<I8sIIHH", 0, bytes(8), 0, notes_id, 0, 0))
    return box(ppt.SLIDE, atom, *parts)


def binary_tag(name: str, data: bytes) -> bytes:
    """A ProgBinaryTag: its name, then its data blob (an atom; PowerPoint's own ___PPT10 holds records)."""
    return box(0x138A, cstring(name, 0), rec(0x138B, data))


def deck(*, token: int = ppt.PLAIN, file_version: int = 0x03F4, encrypt_ref: int = 0, loop: str = "",
         current_user: bool = True, pp40: bool = False, missing_slide: bool = False, layout: str = "97",
         master_ref: int = 5) -> bytes:
    """Two slides and a notes slide, written in two edits: the second replaces slide 2, so its
    first version (with stale text) stays in the file, as PowerPoint leaves it. loop: the second
    edit points to itself, "repairable" with the first edit right before its records (as in a
    real damaged deck), "broken" with bytes between. layout "95": PowerPoint 95's Current User;
    "dual": a deck saved as PowerPoint 95 & 97-2003, the 97 form in PP97_DUALSTORAGE. A main
    master (id `master_ref`; the directory places 5) and a notes master (id 6), each with prompt
    placeholders and text of their own (web W128)."""
    stream = b""

    def place(record: bytes) -> int:
        nonlocal stream
        at = len(stream)
        stream += record
        return at

    document = box(ppt.DOCUMENT, rec(ppt.DOCUMENT_ATOM, struct.pack("<24xII8x", 6, 0)),  # notes master 6
                   box(ppt.SLIDE_LIST, persist(master_ref, 0x80000000), instance=1),
                   box(ppt.SLIDE_LIST, persist(2, 256), rec(0x0F9F, struct.pack("<I", 0)),
                       chars("Onboarding for Ravi Kumar"), rec(0x0F9F, struct.pack("<I", 1)),
                       latin("Email: asha.rao@example.com\rcafé\x0bfloor 2"),
                       persist(3, 257), chars("Team"), instance=0),
                   box(ppt.SLIDE_LIST, persist(4, 0x100), instance=2),
                   box(ppt.HEADERS_FOOTERS, rec(0x0FDA, bytes(4)), cstring("Acme HR · Asha Rao", 2), instance=3))
    first = slide(0x100,
                  drawing(rec(ppt.OUTLINE_REF, struct.pack("<I", 0)), rec(ppt.OUTLINE_REF, struct.pack("<I", 1)),
                          chars("PAN ABCDE1234F · ₹500")),
                  box(ppt.HEADERS_FOOTERS, rec(0x0FDA, bytes(4)), cstring("Prepared by Meera Iyer", 2)),
                  box(0x1388, binary_tag("___PPT10", box(ppt.COMMENT, cstring("Priya N.", 0),
                                                         cstring("Check the PAN", 1), cstring("PN", 2))),
                      binary_tag("Acme.Addin", b"\xff\x0f\x00\x00 not records")))
    old_second = slide(0, drawing(chars("Old badge 1111")))
    notes = box(ppt.NOTES, rec(0x03F1, bytes(8)), drawing(chars("Call +91 98450 12345")))
    main_master = box(ppt.MAIN_MASTER, rec(ppt.SLIDE_ATOM, bytes(24)), drawing(shapes=(
        shape(chars("Click to edit Master title style"), 0x01), shape(chars("*"), 0x07),
        shape(chars("Acme HR · confidential"), 0x09), shape(chars("Owner: asha.rao@example.com")))))
    notes_master = box(ppt.NOTES, rec(0x03F1, bytes(8)), drawing(shapes=(
        shape(chars("Click to edit Master text styles"), 0x06), shape(chars("HR notes"), 0x0A))))
    offsets = [place(document), place(first), place(old_second), place(notes), place(main_master),
               place(notes_master)]
    if missing_slide:
        offsets = offsets[:2]
    directory_1 = place(rec(ppt.PERSIST_DIRECTORY, struct.pack("<I", (len(offsets) << 20) | 1)
                            + struct.pack(f"<{len(offsets)}I", *offsets)))
    edit_1 = place(rec(ppt.USER_EDIT, struct.pack("<IHBBIIIIHH", 256, 0, 0, 3, 0, directory_1, 1, 4, 1, 0)))
    if loop == "broken":
        place(bytes(4))
    new_second = place(slide(0, drawing(chars("Badge 4471 for Meera Iyer"))))
    directory_2 = place(rec(ppt.PERSIST_DIRECTORY, struct.pack("<II", (1 << 20) | 3, new_second)))
    tail = struct.pack("<I", encrypt_ref) if encrypt_ref else b""
    edit_2_at = len(stream)
    edit_2 = place(rec(ppt.USER_EDIT, struct.pack("<IHBBIIIIHH", 257, 0, 0, 3, edit_2_at if loop else edit_1,
                                                  directory_2, 1, 4, 1, 0) + tail))
    user = rec(ppt.CURRENT_USER, struct.pack("<IIIHHBBH", 0x14, token, edit_2, 0, file_version, 3, 0, 0))
    tree = {"PowerPoint Document": stream, "Pictures": rec(0xF01E, bytes(17) + b"\x89PNG")}
    if current_user:
        tree["Current User"] = user
    if pp40:
        tree["PP40"] = bytes(64)
    if layout == "95":
        tree["Current User"] = PP95_USER
    elif layout == "dual":
        tree = {"Current User": PP95_USER, "PowerPoint Document": bytes(64), "PP97_DUALSTORAGE": tree}
    return compound_file(tree)


def rows(data: bytes, name: str = "deck.ppt"):
    document = extract(data, name, ocr=False)
    return [(s.anchor.path, s.anchor.page, s.text) for s in document.segments], document.skipped


def test_live_slides_are_read_in_deck_order_with_notes_comments_and_footers():
    found, skipped = rows(deck())
    assert found == [
        ("ppt/slide/1/para/1", 1, "Onboarding for Ravi Kumar"),
        ("ppt/slide/1/para/2", 1, "Email: asha.rao@example.com"),
        ("ppt/slide/1/para/3", 1, "café\nfloor 2"),
        ("ppt/slide/1/para/4", 1, "PAN ABCDE1234F · ₹500"),
        ("ppt/slide/1/para/5", 1, "Prepared by Meera Iyer"),
        ("ppt/slide/1/notes/para/1", 1, "Call +91 98450 12345"),
        ("ppt/slide/1/comments/para/1", 1, "Priya N."),
        ("ppt/slide/1/comments/para/2", 1, "Check the PAN"),
        ("ppt/slide/2/para/1", 2, "Badge 4471 for Meera Iyer"),  # the newest edit's slide 2
        ("ppt/slide/2/para/2", 2, "Team"),  # outline text no shape refers to: still read
        ("ppt/footers/para/1", None, "Acme HR · Asha Rao"),
        ("ppt/master/1/para/1", None, "Acme HR · confidential"),  # web W128: a footer placeholder, read
        ("ppt/master/1/para/2", None, "Owner: asha.rao@example.com"),
        ("ppt/notes_master/para/1", None, "HR notes"),  # its prompt and the master's "*" field left out
    ]
    assert "Old badge 1111" not in {text for _, _, text in found}
    assert [(s.code, s.locus, s.detail) for s in skipped] == [("ppt_pictures_not_read", "ppt/pictures", "1")]


def test_decks_powerpoint_wrote_are_read_with_notes_and_comments():
    found, skipped = rows((FIXTURES / "basic_test_ppt_file.ppt").read_bytes())
    assert found == [
        ("ppt/slide/1/para/1", 1, "This is a test title"), ("ppt/slide/1/para/2", 1, "This is a test subtitle"),
        ("ppt/slide/1/para/3", 1, "This is on page 1"),
        ("ppt/slide/1/notes/para/1", 1, "These are the notes for page 1"),
        ("ppt/slide/2/para/1", 2, "This is the title on page 2"), ("ppt/slide/2/para/2", 2, "This is page two"),
        ("ppt/slide/2/para/3", 2, "It has several blocks of text"),
        ("ppt/slide/2/para/4", 2, "None of them have formatting"),
        ("ppt/slide/2/notes/para/1", 2, "These are the notes on page two, again lacking formatting")]
    assert skipped == []
    found, _ = rows((FIXTURES / "WithComments.ppt").read_bytes())
    assert found[2:] == [("ppt/slide/1/comments/para/1", 1, "Administrator"),
                         ("ppt/slide/1/comments/para/2", 1, "This is a test comment"),
                         ("ppt/slide/1/comments/para/3", 1, "It is on the first, only slide")]


def test_an_edit_pointing_back_into_the_chain_is_repaired_from_the_edit_before_its_records():
    assert rows(deck(loop="repairable")) == rows(deck())  # as PowerPoint and Apache POI open such decks


def test_a_deck_saved_as_powerpoint_95_and_97_is_read_from_its_97_form():
    assert rows(deck(layout="dual")) == rows(deck())


def test_a_master_that_does_not_hold_together_is_counted_and_the_slides_still_read():  # web W128
    found, skipped = rows(deck(master_ref=99))  # a master the directory doesn't place
    assert found == [row for row in rows(deck())[0] if not row[0].startswith("ppt/master/")]
    assert [(s.code, s.locus, s.detail) for s in skipped] == [
        ("ppt_pictures_not_read", "ppt/pictures", "1"), ("masters_not_read", "ppt/masters", "1")]


def test_places_read_as_slides_notes_comments_and_footers():
    assert [place_of(path).where for path in ("ppt/slide/1/para/2", "ppt/slide/1/notes/para/1",
                                               "ppt/slide/1/comments/para/1", "ppt/footers/para/1")] == [
        "Slide 1", "Slide 1 · notes", "Slide 1 · comments", "Footers"]
    assert place_of("ppt/footers/para/1").order > place_of("ppt/slide/99/para/1").order


@pytest.mark.parametrize("data, code", [
    (deck(token=ppt.ENCRYPTED), "encrypted_ppt_not_supported"),
    (deck(encrypt_ref=9), "encrypted_ppt_not_supported"),
    (deck(file_version=0x03F3), "ppt_version_not_supported"),
    (deck(current_user=False, pp40=True), "ppt_version_not_supported"),  # PowerPoint 95
    (deck(current_user=False), "ppt_invalid"),
    (deck(loop="broken"), "ppt_invalid"),  # an edit pointing back to itself, no edit where the one before goes
    (deck(layout="95"), "ppt_version_not_supported"),  # PowerPoint 95's Current User
    (compound_file({"PowerPoint Document": {"Slide": b"x"}, "Current User": bytes(32)}), "ppt_invalid"),
    (deck(missing_slide=True), "ppt_invalid"),  # a slide the directory doesn't place
    (compound_file({"Workbook": bytes(4096)}), "ppt_invalid"),  # a workbook named .ppt
])
def test_decks_that_cannot_be_read_fail_with_their_own_code_never_fewer_words(data, code):
    with pytest.raises(ScanError) as error:
        extract(data, "deck.ppt", ocr=False)
    assert error.value.code == code


def test_a_record_running_past_its_stream_is_refused():
    with pytest.raises(ScanError) as error:
        ppt._Record(struct.pack("<HHI", 0, ppt.TEXT_CHARS, 400) + b"ab", 0)
    assert error.value.code == "ppt_invalid"


def test_a_file_that_is_not_a_deck_is_refused_by_its_content():
    with pytest.raises(ScanError) as error:
        extract(b"plain words, not PowerPoint", "deck.ppt", ocr=False)
    assert error.value.code == "file_type_mismatch"


def test_without_olefile_the_scan_fails_explicitly(monkeypatch):
    real = builtins.__import__

    def blocked(name, *args, **kwargs):
        if name == "olefile":
            raise ImportError(name)
        return real(name, *args, **kwargs)

    data = deck()
    monkeypatch.setattr(builtins, "__import__", blocked)
    with pytest.raises(ScanError) as error:
        extract(data, "deck.ppt", ocr=False)
    assert error.value.code == "format_extra_missing"


def test_a_ppt_attached_to_an_email_is_scanned():
    message = EmailMessage()
    message["From"] = "hr@example.com"
    message["Subject"] = "Deck"
    message.set_content("See the deck.")
    message.add_attachment(deck(), maintype="application", subtype="vnd.ms-powerpoint", filename="deck.ppt")
    found, _ = rows(message.as_bytes(), "mail.eml")
    assert ("eml/attachment/1/ppt/slide/2/para/1", 2, "Badge 4471 for Meera Iyer") in found


def test_a_ppt_is_scan_only():
    assert ".ppt" not in WRITERS
