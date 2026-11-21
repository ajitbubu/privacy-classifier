"""Span-level evaluation against gold JSONL (gap T47; engine plan R-EVL-1, §6.3, R-API-1):
exact and partial-overlap precision, recall and F1 per label, per source type and overall,
checked against hand-computed figures; the gold loader's refusals; the committed gold file;
the `privacy-scan eval` command."""

import json
import sys
from types import SimpleNamespace

import pytest

from pii_app.eval.spans import (
    GOLD_SPANS,
    GoldError,
    build_span_gold,
    load_gold,
    markdown,
    score,
)

TEXT = "a" * 60


class FakePipeline:
    """Reports fixed (start, end, entity) findings for each text."""

    model_reference = None

    def __init__(self, found: dict[str, list[tuple[int, int, str]]]):
        self.found = found

    def scan_document(self, document):
        text = document.segments[0].text
        return [SimpleNamespace(start=s, end=e, entity=entity) for s, e, entity in self.found[text]]


def _doc(doc_id, spans, source_type="email", text=TEXT):
    return {"doc_id": doc_id, "source_type": source_type, "text": text,
            "spans": [{"start": s, "end": e, "label": label} for s, e, label in spans]}


# gap T47: hand-computed.
def test_exact_and_partial_metrics_by_hand():
    gold = [_doc("d1", [(0, 5, "EMAIL"), (10, 15, "PHONE"), (20, 30, "PERSON")])]
    pipeline = FakePipeline({TEXT: [(0, 5, "EMAIL"),      # exact
                                    (10, 14, "PHONE"),    # partial only
                                    (40, 45, "EMAIL")]})  # false positive; PERSON missed
    report = score(pipeline, gold)
    overall = report["overall"]
    assert (overall["gold_spans"], overall["predicted_spans"]) == (3, 3)
    assert overall["exact"] == {"precision": 0.3333, "recall": 0.3333, "f1": 0.3333,
                                "true_positives": 1, "false_positives": 2, "false_negatives": 2}
    assert overall["partial"] == {"precision": 0.6667, "recall": 0.6667, "f1": 0.6667}
    labels = report["by_label"]
    assert labels["EMAIL"]["exact"]["precision"] == 0.5 and labels["EMAIL"]["exact"]["recall"] == 1.0
    assert labels["EMAIL"]["exact"]["f1"] == 0.6667
    assert labels["PHONE"]["exact"]["f1"] == 0.0 and labels["PHONE"]["partial"]["f1"] == 1.0
    assert labels["PERSON"]["exact"] == {"precision": 0.0, "recall": 0.0, "f1": 0.0,
                                         "true_positives": 0, "false_positives": 0,
                                         "false_negatives": 1}
    assert report["by_source_type"]["email"] == overall


# gap T47: classes, parts of a whole and category mentions, as evaluate.py counts them;
# a label partly overlapping a gold span of another label is no partial hit.
def test_classes_parts_mentions_and_labels():
    second = "b" * 60
    gold = [_doc("d1", [(0, 10, "DATE_OF_BIRTH"), (20, 35, "PERSON")], "letter"),
            _doc("d2", [(0, 8, "MEDICAL_CONDITION")], "health", text=second)]
    pipeline = FakePipeline({
        TEXT: [(0, 10, "PRIVATE_DATE"),     # same class as DATE_OF_BIRTH: exact
               (20, 24, "FIRST_NAME"),      # a part of the PERSON: not counted
               (30, 40, "EMAIL")],          # overlaps the PERSON, another label: wrong
        second: [(0, 8, "MEDICAL_CONDITION"), (12, 20, "HEALTH_DATA")]})  # mention: not counted
    report = score(pipeline, gold)
    assert report["overall"]["predicted_spans"] == 3
    assert report["overall"]["exact"]["true_positives"] == 2
    assert report["overall"]["partial"]["precision"] == 0.6667
    assert report["by_label"]["DATE"]["exact"]["f1"] == 1.0
    assert set(report["by_source_type"]) == {"letter", "health"}
    assert report["by_source_type"]["health"]["exact"]["f1"] == 1.0
    page = markdown(report)
    assert "| DATE |" in page and "## By source type" in page and "rules_only" in page


@pytest.mark.parametrize("lines, code, line", [
    (["{"], "gold_line_not_json", 1),
    (['{"doc_id": "a", "text": "x", "spans": []}'], "gold_line_invalid", 1),  # no source_type
    ([json.dumps(_doc("a", [])), json.dumps(_doc("a", []))], "gold_doc_id_repeated", 2),
    ([json.dumps(_doc("a", [(5, 99, "EMAIL")]))], "gold_span_out_of_range", 1),
    ([json.dumps(_doc("a", [(5, 4, "EMAIL")]))], "gold_span_out_of_range", 1),
    ([json.dumps(_doc("a", [(0, 4, "person_name")]))], "gold_label_unknown", 1),
    ([json.dumps({**_doc("a", []), "spans": [{"start": True, "end": 2, "label": "EMAIL"}]})],
     "gold_span_invalid", 1),
    (["", "  "], "gold_empty", 0),
])
def test_the_loader_refuses_bad_gold(tmp_path, lines, code, line):
    path = tmp_path / "gold.jsonl"
    path.write_text("\n".join(lines) + "\n")
    with pytest.raises(GoldError) as error:
        load_gold(path)
    assert (error.value.code, error.value.line) == (code, line)
    with pytest.raises(GoldError, match="gold_unreadable"):
        load_gold(tmp_path / "missing.jsonl")


# gap T47: the committed gold file is what the corpora give, and loads.
def test_the_committed_gold_file_matches_the_corpora():
    built = build_span_gold()
    lines = GOLD_SPANS.read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == built
    documents = load_gold(GOLD_SPANS)
    assert len(documents) >= 80 and sum(len(d["spans"]) for d in documents) >= 500
    for document in documents:
        for span in document["spans"]:
            assert document["text"][span["start"]:span["end"]].strip()


# gap T47 (R-API-1): the command prints scores, never text or values.
def test_the_command(tmp_path, monkeypatch, capsys):
    from pii_app import cli

    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    text = "Write to asha.rao@example.org today."
    gold = tmp_path / "gold.jsonl"
    gold.write_text(json.dumps(_doc("g-1", [(9, 29, "EMAIL")], "email", text)) + "\n")
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "eval", "--gold", str(gold)])
    cli.main()
    printed = capsys.readouterr().out
    report = json.loads(printed)
    assert report["overall"]["exact"]["f1"] == 1.0 and report["detection_mode"] == "rules_only"
    assert "asha" not in printed and "g-1" not in printed
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "eval", "--gold", str(gold),
                                      "--format", "markdown"])
    cli.main()
    assert capsys.readouterr().out.startswith("# Span evaluation")
    gold.write_text("{\n")
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "eval", "--gold", str(gold)])
    with pytest.raises(SystemExit) as done:
        cli.main()
    assert done.value.code == 2 and "gold_line_not_json line 1" in capsys.readouterr().err
