"""Follow-ups recorded in finished tasks (gap T52). Invented values only."""

import pytest

from pii_app.detectors.detect import isbn13
from pii_app.extract.core import extract
from pii_app.pipeline import Pipeline

LUHN_ISBN = "978-2-522-14218-5"  # passes Luhn and the ISBN-13 check


def _entities(text: str) -> list[str]:
    return [f.entity for f in Pipeline().scan_document(extract(text.encode(), "a.txt", ocr=False))]


# gap T52b (from T31): a labelled ISBN-13 is not a payment card.
@pytest.mark.parametrize("text, card", [
    (f"the handbook (ISBN {LUHN_ISBN}).", False),
    (f"ISBN-13: {LUHN_ISBN}", False),
    (f"isbn {LUHN_ISBN.replace('-', '')}", False),
    (f"Reference {LUHN_ISBN}", True),           # no label: still a card candidate
    ("ISBN 4111 1111 1111 1111", True),         # a label, but not an ISBN-13
    ("Card 4111 1111 1111 1111", True),
])
def test_a_labelled_isbn_is_not_a_card(text, card):
    assert ("PAYMENT_CARD" in _entities(text)) is card


def test_isbn13():
    assert isbn13(LUHN_ISBN) and isbn13("9781551328348")
    assert not isbn13("978-2-522-14218-4")      # check digit
    assert not isbn13("4111111111111")          # not 978/979
    assert not isbn13("978255214218")           # 12 digits
