"""The release gate (gap T66): regressions against the last recorded release fail; a fixed limit
blocks once it has passed (or from the enforcement date); --accept records a wanted trade-off
with its reason; --check fails when what the measures depend on changed since the record.
The model's measurement is faked here: a real run needs the model."""

from datetime import date

import pytest

from pii_app.eval import release_gate
from pii_app.eval.release_gate import blocking_limits, check, fingerprint, regressions

TODAY = date(2026, 11, 28)


def measured(recall=0.97, precision=0.90, flag_rate=1.0, gap=0.06, false_positives=40):
    """A measurement shaped as release_gate.measure returns it."""
    gates = {"recall_high_risk_min": (recall, 0.95, "min"), "precision_all_min": (precision, 0.85, "min"),
             "benign_doc_flag_rate_max": (flag_rate, 0.10, "max"), "per_source_f1_max_gap": (gap, 0.05, "max")}
    return {"model_reference": "gliner2/test@unpinned",
            "gates": {name: {"value": value, "limit": limit,
                             "passed": value is not None and (value >= limit if kind == "min" else value <= limit)}
                      for name, (value, limit, kind) in gates.items()},
            "benign_false_positives": false_positives, "benign_documents_flagged": 30,
            "documents": {"model": 55, "benign": 30}}


@pytest.fixture
def checkout(tmp_path):
    """A checkout with one file of each fingerprinted kind, and one that is not."""
    for relative, text in {"src/pii_app/detectors/detect.py": "rules = 1\n",
                           "src/pii_app/pipeline.py": "loop = 1\n",
                           "config/eval_gates.yaml": "recall_high_risk_min: 0.95\n",
                           "data/benign/corpus/a.txt": "nothing personal\n",
                           "data/gold/model/corpus/b.txt": "Alex Morgan\n",
                           "src/pii_app/extract/core.py": "not fingerprinted\n"}.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return tmp_path


def test_the_fingerprint_follows_detection_scoring_and_corpora_only(checkout):
    first = fingerprint(checkout)
    assert fingerprint(checkout) == first
    (checkout / "src/pii_app/extract/core.py").write_text("changed\n")  # extraction: not in it
    (checkout / "src/pii_app/detectors/__pycache__").mkdir()
    (checkout / "src/pii_app/detectors/__pycache__/x.py").write_text("cache\n")
    assert fingerprint(checkout) == first
    (checkout / "src/pii_app/detectors/detect.py").write_text("rules = 2\n")
    assert fingerprint(checkout) != first
    second = fingerprint(checkout)
    (checkout / "data/benign/corpus/new.txt").write_text("another clean document\n")
    assert fingerprint(checkout) != second


def test_regressions_beyond_the_tolerance_and_any_new_false_positive():
    before = measured()
    assert regressions(measured(), None, 0.01) == []  # the first release
    assert regressions(measured(recall=0.965), before, 0.01) == []  # within the tolerance
    assert regressions(measured(recall=0.95, gap=0.08), before, 0.01) == [
        "recall_high_risk_min: 0.97 -> 0.95", "per_source_f1_max_gap: 0.06 -> 0.08"]
    assert regressions(measured(flag_rate=0.9, false_positives=41), before, 0.01) == [
        "benign false positives: 40 -> 41"]  # a count: no tolerance; a lower rate is better
    assert regressions(measured(precision=None), before, 0.01) == [
        "precision_all_min: was 0.90, now not measured"]


def test_a_fixed_limit_blocks_once_it_has_passed_or_from_the_date():
    failing = measured(recall=0.90)  # recall below its limit; the benign limits fail as always
    assert blocking_limits(failing, None, None, TODAY) == []  # known gaps, not blocking
    before = {"limits_passed": ["recall_high_risk_min", "precision_all_min"]}
    assert blocking_limits(failing, before, None, TODAY) == ["recall_high_risk_min"]
    assert blocking_limits(failing, before, date(2026, 12, 1), TODAY) == ["recall_high_risk_min"]
    assert blocking_limits(failing, before, date(2026, 11, 28), TODAY) == [
        "recall_high_risk_min", "benign_doc_flag_rate_max", "per_source_f1_max_gap"]


def run(monkeypatch, tmp_path, checkout, result, **kw):
    monkeypatch.setattr(release_gate, "measure", lambda pipeline, settings: result)
    return release_gate.gate(None, today=TODAY, record=tmp_path / "release.json", root=checkout, **kw)


def test_a_first_release_records_what_passes_and_later_runs_compare_with_it(monkeypatch, tmp_path, checkout, capsys):
    import json

    record = tmp_path / "release.json"
    assert run(monkeypatch, tmp_path, checkout, measured()) is True
    held = json.loads(record.read_text())
    assert held["limits_passed"] == ["precision_all_min", "recall_high_risk_min"]
    assert held["fingerprint"] == fingerprint(checkout) and held["accepted"] is None
    assert held["recorded"] == "2026-11-28" and held["model_reference"] == "gliner2/test@unpinned"
    out = capsys.readouterr().out
    assert "fail, known gap" in out and "PASS" in out

    assert run(monkeypatch, tmp_path, checkout, measured(false_positives=45)) is False
    assert json.loads(record.read_text()) == held  # a failing run records nothing
    out = capsys.readouterr().out
    assert "REGRESSION  benign false positives: 40 -> 45" in out and "FAIL" in out

    assert run(monkeypatch, tmp_path, checkout, measured(recall=0.94, false_positives=30)) is False
    assert "FAIL, blocking" in capsys.readouterr().out  # the ratchet: recall passed before

    better = measured(flag_rate=0.08, false_positives=3)  # the benign limit passes: it joins
    assert run(monkeypatch, tmp_path, checkout, better) is True
    assert "benign_doc_flag_rate_max" in json.loads(record.read_text())["limits_passed"]


def test_accept_records_a_failing_run_with_its_reason(monkeypatch, tmp_path, checkout):
    import json

    run(monkeypatch, tmp_path, checkout, measured())
    assert run(monkeypatch, tmp_path, checkout, measured(precision=0.86),
               accept="dropping a noisy label costs a little precision") is True
    held = json.loads((tmp_path / "release.json").read_text())
    assert held["accepted"] == {"reason": "dropping a noisy label costs a little precision",
                                "regressions": ["precision_all_min: 0.90 -> 0.86"], "blocking": []}


def test_check_needs_a_record_matching_the_checkout(monkeypatch, tmp_path, checkout):
    record = tmp_path / "release.json"
    ok, message = check(checkout, record)
    assert not ok and "no release recorded" in message
    run(monkeypatch, tmp_path, checkout, measured())
    ok, message = check(checkout, record)
    assert ok and "2026-11-28" in message
    (checkout / "data/gold/model/corpus/b.txt").write_text("Sam Lee\n")
    ok, message = check(checkout, record)
    assert not ok and "changed since the last release" in message


def test_the_gate_refuses_to_run_without_a_model(monkeypatch):
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    monkeypatch.setattr("sys.argv", ["release_gate"])
    with pytest.raises(SystemExit, match="rules-only numbers are never recorded"):
        release_gate.main()
    monkeypatch.setattr("sys.argv", ["release_gate", "--accept"])
    with pytest.raises(SystemExit, match="--accept needs a reason"):
        release_gate.main()


# gap T67: a candidate model (an adapter) is compared with the release without replacing it
def test_a_dry_run_compares_and_records_nothing(monkeypatch, tmp_path, checkout, capsys):
    record = tmp_path / "release.json"
    run(monkeypatch, tmp_path, checkout, measured())
    held = record.read_text()
    assert run(monkeypatch, tmp_path, checkout, measured(flag_rate=0.33, false_positives=12), dry_run=True)
    assert record.read_text() == held and "would PASS (dry run" in capsys.readouterr().out
    assert not run(monkeypatch, tmp_path, checkout, measured(recall=0.9), dry_run=True)
    assert record.read_text() == held and "would FAIL" in capsys.readouterr().out
