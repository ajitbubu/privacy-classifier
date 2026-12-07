"""MongoDB connector (gap T56) against a fake client shaped like pymongo's: listing, the
three modes, BSON values as text, binary values left out, the size limit, fixed error codes
and a whole run. tests/integration/test_mongodb_connector.py runs against a real server.
Invented values only."""

import json
import secrets
import sys
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID

import pytest

from pii_app.audit.keys import load_keyring
from pii_app.connectors import mongodb
from pii_app.connectors.base import AssetReadError, SourceError
from pii_app.connectors.mongodb import MongoConnector
from pii_app.jobs.jobs import Job, RunnerConfig, build_connector, run_job
from pii_app.pipeline import Pipeline
from pii_app.schema import ScanError
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

URL = "mongodb://scanner:pw-not-real@db.internal:27017/?authSource=admin"


class ServerSelectionTimeoutError(Exception):  # pymongo's errors are told apart by name
    pass


class OperationFailure(Exception):
    def __init__(self, code):
        super().__init__("not authorized on crm to execute command")
        self.code = code


class ObjectIdLike:
    def __str__(self):
        return "6745a1b2c3d4e5f601234567"


class FakeCollection:
    def __init__(self, documents, kind="collection"):
        self.documents, self.kind, self.calls, self.fail = documents, kind, [], None

    def estimated_document_count(self):
        if self.fail:
            raise self.fail
        return len(self.documents)

    def find(self, query, batch_size=None):
        self.calls.append(("find", query))
        return iter(self.documents)

    def aggregate(self, pipeline):
        self.calls.append(("aggregate", pipeline))
        return iter(self.documents[:pipeline[0]["$sample"]["size"]])

    def find_one(self, query):
        if self.fail:
            raise self.fail
        return self.documents[0] if self.documents else None


class FakeDatabase(dict):
    def list_collection_names(self, filter):
        return [name for name, c in self.items() if c.kind == filter["type"]]


class FakeClient:
    def __init__(self, databases):
        self.databases, self.closed, self.fail = databases, False, None

    def list_database_names(self):
        if self.fail:
            raise self.fail
        return list(self.databases)

    def __getitem__(self, name):
        return self.databases[name]

    def close(self):
        self.closed = True


def _customer(n, **extra):
    return {"_id": ObjectIdLike(), "name": f"Person {n}",
            "contact": {"email": f"person{n}@example.com", "phone": None},
            "orders": [{"card": "4111 1111 1111 1111", "total": Decimal("10.50")}],
            "since": datetime(2020, 1, n, tzinfo=UTC), **extra}


@pytest.fixture
def server(tmp_path):
    secret = tmp_path / "mongo.url"
    secret.write_text(URL + "\n")
    client = FakeClient({
        "crm": FakeDatabase(customers=FakeCollection([_customer(n) for n in range(1, 6)]),
                            notes=FakeCollection([{"text": "call ravi@example.org",
                                                   "scan": b"\x89PNG", "ref": UUID(int=7)}]),
                            active=FakeCollection([], kind="view")),
        "admin": FakeDatabase(users=FakeCollection([{"user": "root"}])),
        "local": FakeDatabase(oplog=FakeCollection([])),
        "config": FakeDatabase(), "hr": FakeDatabase(**{
            "staff": FakeCollection([{"email": "sam.lee@example.net"}]),
            "system.profile": FakeCollection([{"op": "query"}])}),
    })
    seen = []

    def factory(url):
        seen.append(url)
        return client

    return {"secret": str(secret), "client": client, "factory": factory, "urls": seen}


def connector(server, **kw):
    return MongoConnector(server["secret"], client_factory=server["factory"], **kw)


def text(documents):
    return "\n".join(segment.text for document in documents for segment in document.segments)


# gap T56: one asset per collection; the system databases, system.* and views never listed.
def test_lists_collections_but_not_system_ones_or_views(server):
    c = connector(server)
    refs = list(c.list_assets())
    assert [r.locator for r in refs] == ["crm.customers", "crm.notes", "hr.staff"]
    assert refs[0].metadata == {"kind": "collection", "database": "crm"}
    assert refs[0].digest == "mongodb:sampled" and c.resample is True
    assert server["urls"] == [URL]  # read from the secret file, trimmed
    picked = connector(server, databases=["crm"], include=["crm.*"], exclude=["notes"])
    assert [r.locator for r in picked.list_assets()] == ["crm.customers"]
    c.close()
    assert server["client"].closed


# gap T56: a sample is MongoDB's $sample; each document is a JSON line, BSON values as text.
def test_a_sample_reads_documents_as_json_lines(server):
    c = connector(server, sample_rows=2)
    customers = next(r for r in c.list_assets() if r.locator == "crm.customers")
    documents, coverage, extra = c.scan(customers)
    assert coverage == "sampled:2/~5" and extra["documents_read"] == 2
    assert server["client"]["crm"]["customers"].calls == [("aggregate", [{"$sample": {"size": 2}}])]
    read = text(documents)
    assert "person1@example.com" in read and "person3@example.com" not in read
    assert "6745a1b2c3d4e5f601234567" in read and "2020-01-01T00:00:00+00:00" in read
    assert "10.50" in read


# gap T56: a collection no larger than the sample, or mode full, is read whole with find();
# a binary value is left out and makes the collection partial.
def test_a_whole_read_leaves_binary_values_out(server):
    c = connector(server)
    refs = {r.locator: r for r in c.list_assets()}
    documents, coverage, extra = c.scan(refs["crm.notes"])
    assert coverage == "partial:binary_fields_skipped" and extra["binary_fields_skipped"] == 1
    read = text(documents)
    assert "ravi@example.org" in read and "PNG" not in read and str(UUID(int=7)) in read
    assert c.scan(refs["crm.customers"])[1] == "full"
    full = connector(server, mode="full", sample_rows=1)
    assert full.scan(refs["crm.customers"])[2]["documents_read"] == 5
    assert ("find", {}) in server["client"]["crm"]["customers"].calls


# gap T56: field paths only, as the JSONL extraction names them; no value is kept.
def test_metadata_only_keeps_field_paths_and_no_value(server):
    c = connector(server, mode="metadata_only", sample_rows=3)
    ref = next(r for r in c.list_assets() if r.locator == "crm.customers")
    documents, coverage, extra = c.scan(ref)
    assert (documents, coverage) == ([], "metadata_only")
    assert {"_id", "name", "contact/email", "orders/*/card", "since"} <= set(extra["field_names"])
    assert {"column": "contact/email", "entity": "EMAIL"} in extra["name_based_candidates"]
    assert "example.com" not in json.dumps(extra)


def test_a_sample_over_the_limit_is_refused_not_cut(server, monkeypatch):
    # gap T115: a full read past the limit is read in _id ranges instead
    # (tests/integration/test_mongodb_parts.py); a sample is still refused, never cut
    monkeypatch.setattr(mongodb, "MAX_BYTES", 200)
    c = connector(server, mode="sampled")
    ref = next(r for r in c.list_assets() if r.locator == "crm.customers")
    with pytest.raises(ScanError) as error:
        c.scan(ref)
    assert error.value.code == "collection_too_large"


@pytest.mark.parametrize("failure, code", [
    (ServerSelectionTimeoutError("db.internal:27017: timed out"), "mongodb_unreachable"),
    (OperationFailure(18), "mongodb_auth_failed"),
    (OperationFailure(13), "mongodb_forbidden"),
    (RuntimeError("anything else"), "mongodb_list_failed"),
])
def test_listing_failures_have_fixed_codes(server, failure, code):
    server["client"].fail = failure
    with pytest.raises(SourceError) as error:
        list(connector(server).list_assets())
    assert error.value.code == code and "db.internal" not in str(error.value)


@pytest.mark.parametrize("failure, kind, code", [
    (OperationFailure(13), AssetReadError, "permission_denied"),
    (RuntimeError("cursor killed"), AssetReadError, "collection_read_failed"),
    (ServerSelectionTimeoutError("gone"), SourceError, "mongodb_unreachable"),
])
def test_one_collections_failure_is_that_assets(server, failure, kind, code):
    c = connector(server)
    ref = next(r for r in c.list_assets() if r.locator == "hr.staff")
    server["client"]["hr"]["staff"].fail = failure
    for read in (c.scan, c.probe):
        with pytest.raises(kind) as error:
            read(ref)
        assert error.value.code == code
    with pytest.raises(AssetReadError):
        c.read(ref)


def test_url_and_driver_failures_never_show_the_url(server, monkeypatch):
    missing = MongoConnector(server["secret"] + ".missing", client_factory=server["factory"])
    with pytest.raises(SourceError) as error:
        list(missing.list_assets())
    assert error.value.code == "mongodb_url_secret_unreadable"

    def refuse(url):
        raise ValueError(f"bad URI {url}")

    with pytest.raises(SourceError) as error:
        list(MongoConnector(server["secret"], client_factory=refuse).list_assets())
    assert error.value.code == "mongodb_url_invalid" and "pw-not-real" not in str(error.value)
    monkeypatch.setitem(sys.modules, "pymongo", None)  # the `mongodb` extra not installed
    with pytest.raises(SourceError) as error:
        list(MongoConnector(server["secret"]).list_assets())
    assert error.value.code == "mongodb_driver_missing"


@pytest.mark.parametrize("field, value", [
    ("databases", ["a.b"]), ("databases", ["a b"]), ("databases", ["x/y"]),
    ("mode", "everything"), ("sample_rows", 0), ("url", "mongodb://x"),
])
def test_bad_job_fields_are_refused(field, value):
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "mongo", "source": {
            "kind": "mongodb", "url_secret": "/run/secrets/mongo.url", field: value}})


# gap T56: a whole run: findings under field paths (never a document id), each collection read
# again on the next run.
def test_a_mongodb_job_runs(server, tmp_path):
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    store_url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(store_url)
    store = Store(store_url)
    keyring = load_keyring(str(ring))
    job = Job.model_validate({"version": 1, "name": "crm-mongo", "source": {
        "kind": "mongodb", "url_secret": server["secret"], "databases": ["crm", "hr"]}})
    assert isinstance(build_connector(job, keyring), MongoConnector)
    kwargs = dict(store=store, pipeline=Pipeline(), keyring=keyring,
                  settings=Settings(provider="none", ocr=False),
                  config=RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120,
                                      claim_ttl_seconds=300))
    try:
        outcome = run_job(job, connector=connector(server, databases=["crm", "hr"]), **kwargs)
        assert outcome.status == "completed", outcome.summary
        source_id = store.ensure_source(job.name, "mongodb")
        assets = {a.locator: a for a in store.assets_for_source(source_id)}
        assert assets["crm.notes"].coverage == "partial:binary_fields_skipped"
        findings = store.findings_for_source(source_id)
        emails = {f.structural_path for f in findings if f.entity == "EMAIL"}
        assert emails and all("6745a1b2" not in path for path in emails)
        assert any(path.endswith("contact/email") for path in emails), emails
        again = run_job(job, connector=connector(server, databases=["crm", "hr"]), **kwargs)
        assert again.summary["assets"].get("skipped_unchanged", 0) == 0  # read again
    finally:
        store.close()
