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
    # gap T52b (/review of PR #8, TODOS: "ISBN:" label): the skip is only for exactly 13
    # digits starting 978 or 979, a length and range no card scheme issues (13-digit cards
    # are Visa, starting 4). A labelled number of any card's shape stays a card candidate.
    ("ISBN: 9792 0000 0000 0003", True),        # 16 digits from 979 (Troy cards are 9792...)
    ("ISBN 9780 0000 0000 0007", True),         # 16 digits from 978
    ("ISBN-13: 9790000000000000007", True),     # 19 digits
    ("ISBN: 4000000000006", True),              # a 13-digit Visa shape
])
def test_a_labelled_isbn_is_not_a_card(text, card):
    assert ("PAYMENT_CARD" in _entities(text)) is card


def test_isbn13():
    assert isbn13(LUHN_ISBN) and isbn13("9781551328348")
    assert not isbn13("978-2-522-14218-4")      # check digit
    assert not isbn13("4111111111111")          # not 978/979
    assert not isbn13("978255214218")           # 12 digits


# gap T50b: typing results() surfaced an unknown scan id failing on None.
def test_results_refuse_an_unknown_scan(tmp_path):
    from pii_app.store import store as store_mod
    from pii_app.store.store import Store, StoreError
    from pii_app.transform.results import results, summarize

    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    try:
        for call in (results, summarize):
            with pytest.raises(StoreError, match="scan_not_found"):
                call(store, "no-such-scan")
        from pii_app.store.storage import EncryptedStorage
        from pii_app.transform.preview import build_preview

        storage = EncryptedStorage(tmp_path / "data", bytes(range(32)))
        with pytest.raises(StoreError, match="scan_not_found"):
            build_preview(store, storage, "no-such-scan", 1, "label")
    finally:
        store.close()


# gap T50b: a scan deleted between an action and the read of its view is a 404, not a 500.
def test_a_scan_gone_before_its_view_is_not_found():
    from fastapi import HTTPException

    from pii_app.api.routes import _scan_view

    with pytest.raises(HTTPException) as gone:
        _scan_view(None)
    assert (gone.value.status_code, gone.value.detail) == (404, "scan_not_found")


# gap T50b: a scan deleted between being taken and being read gives its lease back.
def test_a_claimed_scan_that_is_gone_gives_its_lease_back(tmp_path, monkeypatch):
    from test_worker import make_scan

    from pii_app.store import store as store_mod
    from pii_app.store.storage import EncryptedStorage
    from pii_app.store.store import Store

    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    try:
        storage = EncryptedStorage(tmp_path / "data", bytes(range(32)))
        scan_id = make_scan(store, storage, [b"Contact alex.morgan@example.com\n"])
        monkeypatch.setattr(store, "get_scan", lambda _id: None)
        assert store.claim_next_scan({}, 60_000) is None
        monkeypatch.undo()
        claimed = store.claim_next_scan({}, 60_000)  # the lease was given back
        assert claimed is not None and claimed[0]["id"] == scan_id
    finally:
        store.close()
