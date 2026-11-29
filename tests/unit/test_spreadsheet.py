"""One spreadsheet guard for every CSV export (web W60): a cell starting with = + - @, a tab or a
carriage return gets a leading apostrophe so a spreadsheet does not run it; anything else is
unchanged; None is an empty cell."""

import pytest

from pii_app.transform.spreadsheet import FORMULA_PREFIXES, csv_cell


@pytest.mark.parametrize("text", ["=cmd|' /C calc'!A0", "+44 20 7946 0000", "-2+3", "@SUM(A1)",
                                  "\tleading tab", "\rleading return"])
def test_a_formula_start_is_prefixed(text):
    assert csv_cell(text) == "'" + text


@pytest.mark.parametrize("value, expected", [
    ("report.pdf", "report.pdf"), ("a=b", "a=b"), ("", ""), (None, ""), (42, "42"),
    ("'already quoted", "'already quoted"),
])
def test_anything_else_is_unchanged(value, expected):
    assert csv_cell(value) == expected


def test_the_prefixes_are_the_six_the_exports_agreed():
    assert FORMULA_PREFIXES == ("=", "+", "-", "@", "\t", "\r")
