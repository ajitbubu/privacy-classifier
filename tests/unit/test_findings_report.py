"""The findings report in JSONL and the summary (gap T48; engine plan R-OUT-1, R-OUT-3): one
line per finding with locator, label, detector, score, status, action and the value's keyed
hash; counts by label, source, detector and action. Never a value. A fake model gives scores."""

import io
import json
import re
import secrets
import sys

import pytest

from pii_app.audit.keys import load_keyring
from pii_app.jobs.jobs import Job, RunnerConfig, run_job
from pii_app.jobs.report import summary, write_jsonl
from pii_app.pipeline import Pipeline
from pii_app.schema import Detection
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store


class ScoringModel:
    """PERSON for each "Name: X" line, scored by the number in the line ("0.71")."""

    name = "fake-model/1"

    def detect(self, segment):
        return [Detection(segment_id=segment.id, start=m.start(1), end=m.end(1), entity="PERSON",
                          detector=self.name, score=float(m.group(2)), score_kind="model",
                          validation="model_candidate")
                for m in re.finditer(r"Name: (\w+ \w+) \((0\.\d+)\)", segment.text)]


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "share"
    root.mkdir()
    (root / "a.txt").write_text("Name: Asha Rao (0.71)\nName: Asha Rao (0.93)\n"
                                "Mail asha.rao@example.org\n")
    (root / "empty.txt").write_text("nothing here\n")
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    job_file = tmp_path / "job.yaml"
    job_file.write_text(f"version: 1\nname: share\nsource:\n  kind: fs\n  root: {root}\n")
    job = Job.model_validate({"version": 1, "name": "share",
                              "source": {"kind": "fs", "root": str(root)}})
    keyring = load_keyring(str(ring))
    run_job(job, store=store, keyring=keyring, settings=Settings(provider="none", ocr=False),
            pipeline=Pipeline(model_detector=ScoringModel(), model_revision="t"),
            config=RunnerConfig(60, 120, 300))
    monkeypatch.setenv("PII_STORE_URL", url)
    yield {"store": store, "keyring": keyring, "job_file": job_file,
           "source_id": store.ensure_source("share", "fs")}
    store.close()


def _records(env) -> list[dict]:
    out = io.StringIO()
    write_jsonl(env["store"], "share", env["source_id"], out)
    return [json.loads(line) for line in out.getvalue().splitlines()]


# gap T48 (R-OUT-1)
def test_one_line_per_finding_with_its_fields_and_no_value(env):
    records = _records(env)
    by_label = {r["label"]: r for r in records}
    assert set(by_label) == {"PERSON", "EMAIL"}
    person, email = by_label["PERSON"], by_label["EMAIL"]
    assert person["score"] == 0.93  # the highest of the value's occurrences
    assert email["score"] is None   # the rules give no score
    assert person["detectors"] == ["fake-model/1"] and person["action"] == "reported"
    assert person["status"] == "current" and person["locator"] == "a.txt"
    assert (person["resolved_by"], email["resolved_by"]) == ("threshold", "rule")  # gap T51a
    assert set(person) == {"source", "locator", "coverage", "structural_path", "label",
                           "internal_label", "detectors", "score", "validation", "resolved_by",
                           "status",
                           "action", "value_hash", "finding_id", "first_seen_run_id",
                           "last_seen_run_id"}
    expected = env["keyring"].fingerprint("EMAIL", "asha.rao@example.org")
    assert email["value_hash"] == {"algorithm": "hmac-sha256", "key_id": expected.key_id,
                                   "digest": expected.digest,
                                   "normalization_version": expected.normalization_version}
    text = json.dumps(records)
    assert "asha" not in text.lower() and "Rao" not in text


# gap T48: a reviewer's false-positive mark is the action; the finding stays.
def test_a_suppressed_finding_says_so(env):
    email = next(r for r in _records(env) if r["label"] == "EMAIL")
    env["store"].suppress_finding(email["finding_id"], "test data", "alex")
    email = next(r for r in _records(env) if r["label"] == "EMAIL")
    assert email["action"] == "suppressed" and email["resolved_by"] == "human"


# gap T48 (R-OUT-3)
def test_the_summary_counts(env):
    counts = summary(env["store"], "share", env["source_id"])
    found = counts.pop("coverage")  # gap T140: tests/unit/test_report_coverage.py
    assert found["objects"]["listed"] == found["objects"]["complete"] == 2
    assert counts == {"findings": 2, "by_source": {"share": 2},
                      "by_label": {"EMAIL": 1, "PERSON": 1},
                      "by_detector": {"fake-model/1": 1, "rules/0.6.0": 1},
                      "by_action": {"reported": 2}, "by_status": {"current": 2}, "assets": 2,
                      "assets_by_coverage": {"full": 2}}


# gap T48: the report command's two new formats.
def test_the_command(env, monkeypatch, capsys, tmp_path):
    from pii_app import cli

    monkeypatch.setattr(sys, "argv", ["privacy-scan", "report", "--job", str(env["job_file"]),
                                      "--format", "jsonl"])
    cli.main()
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 and {json.loads(line)["label"] for line in lines} == {"EMAIL", "PERSON"}
    out = tmp_path / "summary.json"
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "report", "--job", str(env["job_file"]),
                                      "--format", "summary", "--out", str(out)])
    cli.main()
    assert json.loads(capsys.readouterr().out) == {"rows": 1}
    assert json.loads(out.read_text())["by_label"] == {"EMAIL": 1, "PERSON": 1}


def _rerun(env, text: str) -> None:
    import os
    import time as _time

    from pii_app.audit.keys import load_keyring  # noqa: F401  (env holds the ring)

    path = env["job_file"].parent / "share" / "a.txt"
    path.write_text(text)
    later = _time.time() + 60
    os.utime(path, (later, later))  # changed: read again
    job = Job.model_validate({"version": 1, "name": "share",
                              "source": {"kind": "fs", "root": str(path.parent)}})
    run_job(job, store=env["store"], keyring=env["keyring"],
            settings=Settings(provider="none", ocr=False),
            pipeline=Pipeline(model_detector=ScoringModel(), model_revision="t"),
            config=RunnerConfig(60, 120, 300))


# Regression (/review of PR #8): scheduled scans kept the LAST occurrence's score, not the
# highest; a rescan writes the new read's highest score.
def test_the_score_is_the_highest_whatever_the_order_and_a_rescan_updates_it(env):
    _rerun(env, "Name: Asha Rao (0.93)\nName: Asha Rao (0.71)\n")  # highest first
    assert {r["label"]: r for r in _records(env)}["PERSON"]["score"] == 0.93
    _rerun(env, "Name: Asha Rao (0.62)\n")
    assert {r["label"]: r for r in _records(env)}["PERSON"]["score"] == 0.62


# Regression (/review of PR #8): the report file held keyed value digests with the default
# permissions; it is owner-only, also when it replaces a file others could read.
def test_the_report_file_is_owner_only(env, monkeypatch, capsys, tmp_path):
    from pii_app import cli

    out = tmp_path / "findings.jsonl"
    out.write_text("old\n")
    out.chmod(0o644)
    monkeypatch.setattr(sys, "argv", ["privacy-scan", "report", "--job", str(env["job_file"]),
                                      "--format", "jsonl", "--out", str(out)])
    cli.main()
    capsys.readouterr()
    assert out.stat().st_mode & 0o777 == 0o600
    assert len(out.read_text().splitlines()) == 2
