"""A value's shape: what the UI may show in place of a value (web K1, K8).

Every character becomes "X" except whitespace (shown as one space each) and a few ASCII
separators, so a reader sees the format and length and nothing of the value itself:
"+91 98765 43210" -> "+XX XXXXX XXXXX", "a.b@example.com" -> "X.X@XXXXXXX.XXX".

What is kept is decided by an allowlist of separators, never by "is it a letter or a digit":
combining marks (Devanagari vowel signs, accents written separately), symbols and digits
of any script are all masked. Secrets show a fixed mask, so even their length is hidden.
Long values are cut at SHAPE_MAX characters and end with "…".

The shape is computed where the value is fingerprinted and stored with the occurrence; it
never enters the public scan result, logs or the results snapshot.
"""

SEPARATORS = frozenset("-./:@_,+()#'")
SHAPE_MAX = 64
SECRET_SHAPE = "•" * 8
# Every character a shape may contain (tests/unit/test_shape.py checks this for any input).
SHAPE_ALPHABET = frozenset("X …•") | SEPARATORS


def shape(value: str, entity: str) -> str:
    if entity == "SECRET":
        return SECRET_SHAPE
    out = "".join(
        " " if ch.isspace() else ch if ch in SEPARATORS else "X"
        for ch in value[:SHAPE_MAX]
    )
    return out + "…" if len(value) > SHAPE_MAX else out


def shape_text(text: str) -> str:
    """web W33: a whole extracted text as its shape, for the detection viewer when the
    original is not asked for. One character for one, so detection offsets still line
    up; line breaks are kept so the layout reads, every other whitespace is a space."""
    return "".join(
        ch if ch == "\n" else " " if ch.isspace() else ch if ch in SEPARATORS else "X"
        for ch in text
    )
