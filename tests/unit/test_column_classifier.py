"""The column classifier (gap T46; engine plan R-DET-8) and its use as a prior in resolution
(R-DET-7 step 1): a column is labelled from its name, declared type and the rows read; a
review-band model finding in a column labelled with its type is settled by the column, before
the verifier is asked. A fake model stands in; invented values only."""

import json
import re
import secrets

import sqlalchemy as sa

from pii_app.audit.keys import load_keyring
from pii_app.extract.core import _batched, table_segments
from pii_app.jobs.jobs import Job, RunnerConfig, run_job
from pii_app.pipeline import Pipeline
from pii_app.resolution.columns import (
    COLUMN_HIT_RATIO,
    classify_column_counts,
    classify_columns,
    merge_column_profiles,
)
from pii_app.resolution.resolve import BY_COLUMN, RESOLUTION_VERSION, REVIEW
from pii_app.schema import Anchor, Detection, Fingerprint, StoredFinding
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

NAMES = [f"Person{n} Example" for n in range(10)]


class FakeModel:
    """PERSON for every value of a `name`, `nickname` or `flag` cell; review band for those
    listed in `review`."""

    name = "fake-model/1"

    def __init__(self, review: set[str]):
        self.review = review

    def detect(self, segment):
        found = []
        for match in re.finditer(r"(?m)^(?:name|nickname|flag): (.+)$", segment.text):
            value = match.group(1)
            unsure = value in self.review
            found.append(Detection(segment_id=segment.id, start=match.start(1), end=match.end(1),
                                   entity="PERSON", detector=self.name, score=0.4 if unsure else 0.9,
                                   validation=REVIEW if unsure else "model_candidate"))
        return found


class RejectingVerifier:
    name = "rejecting/1"

    def __init__(self):
        self.asked = 0

    def score(self, text, start, end, entity):
        self.asked += 1
        return 0.0


def _table(rows, header=("name",)):
    return list(_batched(table_segments([list(header), *[list(r) for r in rows]], "sql"), "sql", []))


def _profile(**columns):
    return {name: {"type": "VARCHAR", "non_null": 10, "name_entities": [], **about}
            for name, about in columns.items()}


def _outcome(findings):
    return sorted(f.validation for f in findings)


def _column_finding(segment_id, entity="PERSON", validation="rule_match"):
    return StoredFinding(
        segment_id=segment_id, start=0, end=1, entity=entity, detector="rules", id=segment_id,
        anchor=Anchor(path="sql/row/1"), internal_label="CONFIDENTIAL", mappings=[],
        structural_path="sql/name",
        fingerprint=Fingerprint(key_id="k1", normalization_version="1", digest="a" * 64),
        validation=validation,
    )


def test_partition_profiles_sum_denominators_and_match_single_table_reduction():
    partition_profiles = [
        {"name": {"type": "VARCHAR", "non_null": 10, "name_entities": []}},
        {"name": {"type": "VARCHAR", "non_null": 10, "name_entities": []}},
    ]
    profile = merge_column_profiles(partition_profiles)
    assert profile == {"name": {"type": "VARCHAR", "non_null": 20, "name_entities": []}}
    findings = [_column_finding(f"part-{part}/segment-{i}")
                for part in (1, 2) for i in range(3)]
    labels = classify_columns(findings, profile, lambda validation: validation == "rule_match")
    assert labels == {"name": ["PERSON"]}  # 6/20 reaches the same 0.3 ratio
    assert classify_column_counts({("name", "PERSON"): 6}, profile) == labels


def test_merged_column_profiles_keep_name_priors_and_never_label_boolean():
    profile = merge_column_profiles([
        {"email": {"type": "VARCHAR", "non_null": 10, "name_entities": ["EMAIL"]},
         "flag": {"type": "BOOLEAN", "non_null": 8, "name_entities": []}},
        {"email": {"type": "VARCHAR", "non_null": 10, "name_entities": []}},
    ])
    assert classify_column_counts({("email", "EMAIL"): 1, ("flag", "PERSON"): 8},
                                  profile) == {"email": ["EMAIL"]}


# gap T46
def test_a_column_labelled_by_its_values_settles_the_review_band():
    assert COLUMN_HIT_RATIO == 0.3 and RESOLUTION_VERSION == 2
    verifier = RejectingVerifier()
    pipeline = Pipeline(model_detector=FakeModel(set(NAMES[3:])), model_revision="t",
                        verifier=verifier)
    findings, labels = pipeline.scan_table(_table([[n] for n in NAMES]), None,
                                           _profile(name={}))
    assert labels == {"name": ["PERSON"]}  # 3 of 10 settled: 0.3
    assert _outcome(findings) == ["model_candidate"] * 3 + [BY_COLUMN] * 7
    assert verifier.asked == 0  # the column settles them before the verifier


# gap T46: below the ratio, no label; review-band findings never label a column.
def test_below_the_ratio_or_only_unsure_values_give_no_label():
    pipeline = Pipeline(model_detector=FakeModel(set(NAMES[2:])), model_revision="t")
    findings, labels = pipeline.scan_table(_table([[n] for n in NAMES]), None, _profile(name={}))
    assert labels == {} and _outcome(findings).count(REVIEW) == 8
    pipeline = Pipeline(model_detector=FakeModel(set(NAMES)), model_revision="t")
    findings, labels = pipeline.scan_table(_table([[n] for n in NAMES]), None, _profile(name={}))
    assert labels == {} and set(_outcome(findings)) == {REVIEW}


# gap T46: the name with one settled value; never a boolean column; the label stays in its column.
def test_name_type_and_column_boundaries():
    rows = [[n, n, n] for n in NAMES]
    pipeline = Pipeline(model_detector=FakeModel(set(NAMES[1:])), model_revision="t")
    findings, labels = pipeline.scan_table(
        _table(rows, ("name", "nickname", "flag")), None,
        _profile(name={"name_entities": ["PERSON"]}, nickname={}, flag={"type": "BOOLEAN",
                                                                     "name_entities": ["PERSON"]}))
    assert labels == {"name": ["PERSON"]}  # 1 of 10 settled, but the name says PERSON
    by_column = {}
    for f in findings:
        by_column.setdefault(f.structural_path, []).append(f.validation)
    assert by_column["sql/name"].count(BY_COLUMN) == 9
    assert by_column["sql/nickname"].count(REVIEW) == 9
    assert by_column["sql/flag"].count(REVIEW) == 9


# gap T46: other files are not tables and get no prior.
def test_documents_that_are_not_tables_are_unchanged():
    pipeline = Pipeline(model_detector=FakeModel({"Omar Lee"}), model_revision="t")
    [document] = _table([["Omar Lee"]])
    assert _outcome(pipeline.scan_document_split(document)) == [REVIEW]


# gap T46: a scheduled SQL run records the labels with the asset and settles by them.
def test_a_sql_job_labels_its_columns(tmp_path):
    db = tmp_path / "source.db"
    engine = sa.create_engine(f"sqlite:///{db}")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE people (id INTEGER PRIMARY KEY, name TEXT, "
                             "flag BOOLEAN)"))
        for i, name in enumerate(NAMES):
            conn.execute(sa.text("INSERT INTO people VALUES (:i, :n, 1)"), {"i": i, "n": name})
    engine.dispose()
    secret = tmp_path / "db.url"
    secret.write_text(f"sqlite:///{db}")
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    try:
        job = Job.model_validate({"version": 1, "name": "crm",
                                  "source": {"kind": "sql", "url_secret": str(secret)}})
        run_job(job, store=store, keyring=load_keyring(str(ring)),
                pipeline=Pipeline(model_detector=FakeModel(set(NAMES[5:])), model_revision="t"),
                settings=Settings(provider="none", ocr=False), config=RunnerConfig(60, 120, 300))
        source_id = store.ensure_source("crm", "sql")
        [asset] = store.assets_for_source(source_id)
        assert asset.asset_metadata["column_labels"] == {"name": ["PERSON"]}
        assert "column_profile" not in asset.asset_metadata
        codes = [f.validation for f in store.findings_for_source(source_id)
                 if f.structural_path == "sql/name"]  # flag: a BOOLEAN column, never labelled
        assert codes.count(BY_COLUMN) == 5 and codes.count("model_candidate") == 5
    finally:
        store.close()


# Regression (/review of PR #8): a finding stored in the review band kept that validation
# after a rescan, so the column prior never reached findings already stored.
def test_a_rescan_refreshes_a_stored_findings_validation(tmp_path):
    db = tmp_path / "source.db"
    engine = sa.create_engine(f"sqlite:///{db}")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE people (id INTEGER PRIMARY KEY, name TEXT)"))
        for i, name in enumerate(NAMES):
            conn.execute(sa.text("INSERT INTO people VALUES (:i, :n)"), {"i": i, "n": name})
    engine.dispose()
    secret = tmp_path / "db.url"
    secret.write_text(f"sqlite:///{db}")
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    try:
        job = Job.model_validate({"version": 1, "name": "crm",
                                  "source": {"kind": "sql", "url_secret": str(secret)}})

        def run(review: set[str]) -> list[str]:
            run_job(job, store=store, keyring=load_keyring(str(ring)),
                    pipeline=Pipeline(model_detector=FakeModel(review), model_revision="t"),
                    settings=Settings(provider="none", ocr=False),
                    config=RunnerConfig(60, 120, 300))
            source_id = store.ensure_source("crm", "sql")
            return [f.validation for f in store.findings_for_source(source_id)
                    if f.structural_path == "sql/name"]

        assert run(set(NAMES)).count(REVIEW) == 10  # nothing settled: no label, all review
        codes = run(set(NAMES[3:]))  # three settled now: the column is labelled
        assert codes.count(BY_COLUMN) == 7 and codes.count("model_candidate") == 3
    finally:
        store.close()
