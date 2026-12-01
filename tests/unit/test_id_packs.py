"""Country ID rules as YAML packs (gap T85 slice; the regulatory coverage plan's idea B): the
packs reproduce the rules exactly, a broken pack fails loudly, and the packs ship in the wheel."""

import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from pii_app.detectors import identifiers

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ROOT = Path(__file__).resolve().parents[2]


def _rows(rules):
    return [{"entity": r.entity, "pattern": r.pattern, "label": r.label,
             "validate": r.validate.__name__, "has_checksum": r.has_checksum,
             "standalone": r.standalone} for r in rules]


# gap T85
def test_packs_reproduce_the_frozen_rules():
    frozen = json.loads((FIXTURES / "id_rules_t85.json").read_text(encoding="utf-8"))
    loaded = _rows(identifiers.load_packs())
    loaded = [r for r in loaded if r["entity"] in {f["entity"] for f in frozen}
              and r["pattern"] in {f["pattern"] for f in frozen}]  # later countries add rules

    def key(row):
        return (row["entity"], row["pattern"])
    # a country task may add label alternatives (gap T87: French), never drop or change one
    for got, want in zip(sorted(loaded, key=key), sorted(frozen, key=key), strict=True):
        assert got["label"].startswith(want["label"]), want["entity"]
        assert {**got, "label": ""} == {**want, "label": ""}
    for entity in {r["entity"] for r in frozen}:  # same order within an entity
        assert [r["pattern"] for r in loaded if r["entity"] == entity] == \
               [r["pattern"] for r in frozen if r["entity"] == entity]


# gap T85
def test_id_rules_are_the_packs():
    assert _rows(identifiers.ID_RULES) == _rows(identifiers.load_packs())


# gap T85
@pytest.mark.parametrize("body,message", [
    ("rules: [{entity: X, pattern: 'a', labels: [b], check: nope}]", "unknown check nope"),
    ("rules: [{entity: X, pattern: '(', labels: [b], check: any}]", "pattern does not compile"),
    ("rules: [{entity: X, pattern: 'a', labels: ['('], check: any}]", "label does not compile"),
    ("rules: [{entity: X, labels: [b], check: any}]", "missing pattern"),
    ("rules: [{entity: X, pattern: 'a', labels: [b], check: any, colour: red}]",
     "unknown key colour"),
    ("rules: [{entity: X, pattern: 'a', labels: [b], check: any, script_labels: {klingon: [c]}}]",
     "unknown script klingon"),
    # final review: each of these used to load silently
    ("rules: []", "no rules"),
    ("rules:", "no rules"),
    ("rules: [{entity: X, pattern: 'a', labels: [], check: any}]",
     "labels must be a non-empty list of non-empty strings"),
    ("rules: [{entity: X, pattern: 'a', labels: 'SIN', check: any}]",
     "labels must be a non-empty list of non-empty strings"),
    ("rules: [{entity: X, pattern: 'a', labels: [''], check: any}]",
     "labels must be a non-empty list of non-empty strings"),
    ("rules: [{entity: X, pattern: 'a', labels: [b], check: any, script_labels: {thai: []}}]",
     "script_labels thai must be a non-empty list of non-empty strings"),
    ("rules: [{entity: X, pattern: 'a', labels: [b], check: any, standalone: 'no'}]",
     "standalone must be true or false"),
    ("rules: [{entity: X, pattern: 'a', labels: [b], check: any, has_checksum: 1}]",
     "has_checksum must be true or false"),
    ("rules: [{entity: '', pattern: 'a', labels: [b], check: any}]", "bad entity"),
])
def test_a_broken_pack_fails_loudly(tmp_path, monkeypatch, body, message):
    (tmp_path / "zz.yaml").write_text(body, encoding="utf-8")
    monkeypatch.setattr(identifiers, "PACK_ORDER", ("zz",))
    with pytest.raises(identifiers.PackError, match=f"zz.yaml: .*{message}"):
        identifiers.load_packs(tmp_path)


# gap T85
def test_a_pack_file_must_be_in_the_order(tmp_path, monkeypatch):
    (tmp_path / "zz.yaml").write_text("rules: []", encoding="utf-8")
    monkeypatch.setattr(identifiers, "PACK_ORDER", ())
    with pytest.raises(identifiers.PackError, match="zz.yaml: not in PACK_ORDER"):
        identifiers.load_packs(tmp_path)


# gap T85: Thai has no spaces between words, so its labels have no edges
def test_script_labels_take_their_script_edges():
    assert identifiers.script_label("devanagari", "आधार") == \
        "|(?<![ऀ-ॿ])आधार(?![ऀ-ॿ])"
    assert identifiers.script_label("thai", "เลขประจำตัวประชาชน") == "|เลขประจำตัวประชาชน"


# gap T85
def test_packs_ship_in_the_wheel(tmp_path):
    # setuptools' own build backend: no pip in a uv venv, and no network
    subprocess.run([sys.executable, "-c",
                    "import sys, setuptools.build_meta as b; b.build_wheel(sys.argv[1])",
                    str(tmp_path)], cwd=ROOT, check=True, capture_output=True)
    names = zipfile.ZipFile(next(tmp_path.glob("*.whl"))).namelist()
    assert "pii_app/detectors/packs/in.yaml" in names


# gap T85 (final review): every pack entity is a policy entity and a catalog data type; a test,
# so detection does not import the policy
def test_every_pack_entity_is_in_the_policy_and_the_catalog():
    from pii_app.policy import catalog, policy
    entities = {rule.entity for rule in identifiers.ID_RULES}
    assert entities <= set(policy.ENTITY_TRAITS)
    assert entities <= set(catalog.DATA_TYPES)
