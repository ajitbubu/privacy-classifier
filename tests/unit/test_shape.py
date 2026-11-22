"""A value's shape (web K1, K8; PRD R5): the only form of a value the UI may show. Every
character is masked except whitespace and a few ASCII separators; the shape is stored with
each occurrence and never enters the public scan result. Invented values only."""

import json

import sqlalchemy as sa
from test_preview import client, scanned  # noqa: F401 (client is a fixture)

from pii_app.audit.shape import SECRET_SHAPE, SEPARATORS, SHAPE_ALPHABET, SHAPE_MAX, shape
from pii_app.pipeline import Pipeline
from pii_app.policy.catalog import CUSTOM_EXAMPLE, DATA_TYPES
from pii_app.schema import Anchor, Document, Fingerprint, Segment
from pii_app.store import store as store_mod

# Values chosen to break a "keep what is not a letter or digit" rule: combining marks,
# digits of other scripts, symbols, emoji, accents written as separate marks, control characters.
AWKWARD = [
    "Alex Morgan", "alex.morgan@example.com", "+91 98765 43210", "1234 5678 9012",
    "राहुल शर्मा", "९८७६५ ४३२१०", "Ｊｏｓé", "José", "₹ 4,500.00", "Ünïcödé ✓ 😀",
    "O'Brien-Smith (Jr.)", "line one\nline two\tend", "a​b", "ﷺ", "x" * 200, "",
]


# web K8: value-free by construction, whatever the input.
def test_a_shape_holds_no_character_of_the_value():
    for value in AWKWARD:
        out = shape(value, "PERSON")
        assert set(out) <= SHAPE_ALPHABET, (value, out)
        kept = {ch for ch in value if ch in SEPARATORS or ch.isspace()}
        leaked = {ch for ch in out if ch not in kept} - {"X", " ", "…"}
        assert not leaked, (value, out)


def test_a_shape_keeps_the_format_and_hides_secrets_and_long_values():
    assert shape("+91 98765 43210", "PHONE") == "+XX XXXXX XXXXX"
    assert shape("alex.morgan@example.com", "EMAIL") == "XXXX.XXXXXX@XXXXXXX.XXX"
    assert shape("राहुल", "PERSON") == "X" * len("राहुल")  # vowel signs are masked too
    assert shape("a\nb", "ADDRESS") == "X X"
    assert shape("hunter2", "SECRET") == shape("a much longer secret value", "SECRET") == SECRET_SHAPE
    long = shape("y" * 500, "COMMUNICATION_CONTENT")
    assert long == "X" * SHAPE_MAX + "…"


# web K1: the Configure examples are shapes too (they were partial reveals under ui eng D4).
def test_every_catalog_example_is_a_shape():
    for entity, (_cat, _name, _description, example) in DATA_TYPES.items():
        assert shape(example, entity) == example and set(example) <= SHAPE_ALPHABET, (entity, example)
    assert set(CUSTOM_EXAMPLE) <= SHAPE_ALPHABET


# web K8: the shape is internal; the public result of a scan never carries it.
def test_the_public_scan_result_has_no_shape():
    text = "Email: alex.morgan@example.com"
    document = Document(filename="t.txt", extension=".txt",
                        segments=[Segment(id="s1", text=text, method="test", anchor=Anchor(path="t"))])

    def fingerprinter(entity: str, value: str) -> Fingerprint:
        return Fingerprint(key_id="k1", normalization_version="1", digest="0" * 64)

    stored = Pipeline().scan_document_split(document, fingerprinter)
    assert [f.shape for f in stored if f.entity == "EMAIL"] == ["XXXX.XXXXXX@XXXXXXX.XXX"]
    public = Pipeline().scan(text.encode(), "t.txt", ocr=False)
    assert public.finding_count
    assert "shape" not in json.dumps(public.model_dump())


# web K8, PRD R5: an upload scan stores each occurrence's shape, and only the shape.
def test_an_upload_scan_stores_the_shape_of_each_occurrence(client):  # noqa: F811
    scanned(client)
    with client.app.state.store.engine.connect() as conn:
        rows = conn.execute(sa.select(store_mod.occurrences.c.entity, store_mod.occurrences.c.shape)).all()
    shapes = dict(rows)
    assert shapes["EMAIL"] == "XXXX.XXXXXX@XXXXXXX.XXX" and shapes["PHONE"] == "+XX XXXXX XXXXX"
    assert all(set(s) <= SHAPE_ALPHABET for s in shapes.values())
