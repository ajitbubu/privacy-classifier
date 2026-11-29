"""Spreadsheet-safe cells for every export (web W60).

A cell starting with = + - @, a tab or a carriage return can run as a formula when an export is
opened in a spreadsheet, and file, table and source names are chosen by whoever named them. One
rule for every CSV export: such a cell gets a leading apostrophe, which a spreadsheet hides.
"""

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def csv_cell(value: object) -> str:
    """The value as CSV text, prefixed with ' when it would start a formula."""
    text = "" if value is None else str(value)
    return "'" + text if text.startswith(FORMULA_PREFIXES) else text
