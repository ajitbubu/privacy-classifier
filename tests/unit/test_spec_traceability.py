"""Spec traceability (docs/specs/README.md): every spec citation in code resolves to its
document, none is left without a prefix, every PRD requirement marked Built or Partial is
cited by code and by a test, and every task the gap plan marks done is cited by a test."""

from __future__ import annotations

import re
from collections import defaultdict
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = {
    "PRD": ROOT / "docs/specs/prd-upload-scan-redaction.md",
    "gap": ROOT / "docs/plans/2026-11-11-requirements-gap-plan.md",
    "ui": ROOT / "docs/plans/2026-11-14-upload-ui-eng-review.md",
    "serve": ROOT / "docs/plans/2026-11-17-tls-ui-serving-plan.md",
    "web": ROOT / "docs/plans/2026-11-21-web-design-completion-plan.md",  # web W1
    "infra": ROOT / "docs/specs/recommendation-infra.md",
    "sap": ROOT / "docs/specs/sap-connector-spec.md",
}
SCANNED = ("src", "tests", "web/src", "web/e2e", "deploy")
SUFFIXES = {".py", ".ts", ".tsx"}
THIS_FILE = Path(__file__).resolve()

_ID = r"(?:eng D\d{1,2}|design \d[A-D]|outside #\d{1,2}|[A-Z]{1,2}\d{1,3}[a-d]?|\d[A-D])"
_SEP = r"(?:, | and | ?/ ?| ?\+ ?|-|–)"
GROUP = re.compile(rf"\b(PRD|gap|ui|serve|web|infra|sap) ({_ID}(?:{_SEP}{_ID})*)\b")
_TOKEN = re.compile(rf"({_ID})|([-–])")
# Citation shapes from before the prefixes; none may remain once groups are removed.
LEGACY = re.compile(
    r"\b[Ee]ng (?:review )?D\d"
    r"|\bdesign \d[A-D]\b"
    r"|\b[Pp]lan [A-Z]{1,2}\d"
    r"|\boutside #\d"
    r"|\b(?:ET|DT|RG)\d{1,2}\b"
    r"|(?:[(;,:]|^\s*(?:#|\*|//|\"\"\")) ?[TDOC]\d{1,3}[a-d]?\b",
    re.MULTILINE,
)
PRD_ROW = re.compile(
    r"^\| ([UCPSVRX]\d{1,2}) \|.*\| (?:Must|Should|Could) \| (Built|Partial|Not built) \|",
    re.MULTILINE,
)
GAP_DONE = re.compile(r"^\s*- \[x\] (?:\*\*)?(T\d{1,3}[a-d]?)\b", re.MULTILINE)
DOC_ONLY_TASKS = {"T20"}  # updates CLAUDE.md; no behaviour to test


def _code_files():
    for top in SCANNED:
        for path in sorted((ROOT / top).rglob("*")):
            if (
                path.suffix in SUFFIXES
                and "node_modules" not in path.parts
                and path.resolve() != THIS_FILE
                and not path.name.endswith(".d.ts")
            ):
                yield path


def _is_test(path: Path) -> bool:
    rel = path.relative_to(ROOT).as_posix()
    # deploy/*-check.py are checks CI runs (Helm chart against the manifests).
    return (rel.startswith(("tests/", "web/e2e/")) or ".test." in path.name
            or (rel.startswith("deploy/") and path.name.endswith("-check.py")))


def _expand(body: str) -> list[str]:
    """IDs in one citation group; `D24-D26` becomes D24, D25, D26."""
    ids: list[str] = []
    dash = False
    for match in _TOKEN.finditer(body):
        if match.group(2):
            dash = True
            continue
        token = match.group(1)
        if dash and ids:
            start, end = re.fullmatch(r"(.*?)(\d+)", ids[-1]), re.fullmatch(r"(.*?)(\d+)", token)
            if start and end and start.group(1).split()[-1:] == end.group(1).split()[-1:]:
                stem = token[: end.start(2)]
                ids.extend(f"{stem}{n}" for n in range(int(start.group(2)) + 1, int(end.group(2))))
        ids.append(token)
        dash = False
    return ids


@cache
def _citations() -> tuple[dict[str, list[tuple[str, int]]], dict[str, list[tuple[str, int]]]]:
    """(citations by "PREFIX ID" -> [(file, line)], legacy leftovers by file)."""
    cited: dict[str, list[tuple[str, int]]] = defaultdict(list)
    legacy: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for path in _code_files():
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(ROOT).as_posix()
        for match in GROUP.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            for ident in _expand(match.group(2)):
                cited[f"{match.group(1)} {ident}"].append((rel, line))
        rest = GROUP.sub(lambda m: " " * len(m.group(0)), text)
        for match in LEGACY.finditer(rest):
            legacy[rel].append((match.group(0).strip(), rest.count("\n", 0, match.start()) + 1))
    return dict(cited), dict(legacy)


@cache
def _prd_status() -> dict[str, str]:
    return dict(PRD_ROW.findall(DOCS["PRD"].read_text(encoding="utf-8")))


def _resolves(prefix: str, ident: str) -> bool:
    if prefix == "PRD":
        return ident in _prd_status()
    text = DOCS[prefix].read_text(encoding="utf-8")
    if ident.startswith("eng ") and prefix == "gap":
        needle = ident  # the gap plan has CEO D1-D29 and a separate eng D1-D11
    elif ident.startswith(("eng ", "design ")):
        needle = ident.split(" ", 1)[1]
    elif ident.startswith("outside #"):
        return re.search(rf"(?i)outside #{ident[9:]}\b", text) is not None
    else:
        needle = ident
    return re.search(rf"(?<![\w-]){re.escape(needle)}\b", text) is not None


def test_spec_documents_exist():
    for path in DOCS.values():
        assert path.is_file(), path


def test_prd_has_every_requirement_with_a_status():
    status = _prd_status()
    expected = {f"{k}{n}" for k, top in zip("UCPSVRX", (9, 10, 10, 9, 7, 10, 10)) for n in range(1, top + 1)}
    assert set(status) == expected


def test_every_citation_resolves_to_its_document():
    cited, _ = _citations()
    unknown = {
        key: places[:3]
        for key, places in cited.items()
        if not _resolves(*key.split(" ", 1))
    }
    assert not unknown, f"citations whose ID is not in the cited document: {unknown}"


def test_no_citation_is_left_without_a_prefix():
    _, legacy = _citations()
    assert not legacy, (
        "cite spec IDs with PRD/gap/ui (docs/specs/README.md); unprefixed: "
        + "; ".join(f"{f}:{line} {tok!r}" for f, hits in legacy.items() for tok, line in hits)
    )


def test_built_prd_requirements_are_cited_by_code_and_tests():
    cited, _ = _citations()
    missing = []
    for ident, status in _prd_status().items():
        places = cited.get(f"PRD {ident}", [])
        in_code = any(not _is_test(ROOT / f) for f, _ in places)
        in_test = any(_is_test(ROOT / f) for f, _ in places)
        if status == "Not built" and places:
            missing.append(f"{ident} is Not built but cited at {places[0]}")
        elif status != "Not built" and not (in_code and in_test):
            missing.append(f"{ident} ({status}): code={in_code} test={in_test}")
    assert not missing, missing


def test_done_gap_tasks_are_cited_by_a_test():
    cited, _ = _citations()
    done = set(GAP_DONE.findall(DOCS["gap"].read_text(encoding="utf-8"))) - DOC_ONLY_TASKS
    tested = {
        key.split(" ", 1)[1]
        for key, places in cited.items()
        if key.startswith("gap ") and any(_is_test(ROOT / f) for f, _ in places)
    }
    # T19 counts as tested when its parts (T19a-d) are.
    untested = sorted(t for t in done if not any(re.fullmatch(rf"{t}[a-d]?", x) for x in tested))
    assert not untested, f"gap tasks marked done with no test citing them: {untested}"


def test_expand_handles_lists_and_ranges():
    assert _expand("eng D4, D13, D17") == ["eng D4", "D13", "D17"]
    assert _expand("design 1A, 1C and eng D24-D26") == ["design 1A", "1C", "eng D24", "D25", "D26"]
    assert _expand("T19a/T19b") == ["T19a", "T19b"]


def test_the_check_rejects_unknown_and_unprefixed_citations():
    assert not _resolves("PRD", "X11")
    assert not _resolves("gap", "T9999")
    assert not _resolves("ui", "design 9A")
    assert _resolves("gap", "eng D7") and _resolves("ui", "design 3B") and _resolves("PRD", "S4")
    assert LEGACY.search("# (eng D7) re-read") and LEGACY.search('"""T5 (writers)')
    assert LEGACY.search("design 3B") and LEGACY.search("plan T10")
    # web W1: the design completion plan's decisions and tasks resolve; unknown ones do not.
    assert _resolves("web", "K1") and _resolves("web", "W30") and not _resolves("web", "W9999")
    # Three-digit IDs are cited and checked too, never skipped (web W127, gap T110).
    assert [m.group(0) for m in GROUP.finditer("# web W127 and gap T110")] == ["web W127", "gap T110"]
    assert _resolves("web", "W127") and not _resolves("web", "W999")
    assert LEGACY.search("# (T110) unprefixed")
    assert not LEGACY.search('sheet["D4"] = "x"') and not LEGACY.search("an S3 bucket")
    assert not LEGACY.search(GROUP.sub(" ", "# ui eng D4, D13 and design 1A / gap RG1"))
