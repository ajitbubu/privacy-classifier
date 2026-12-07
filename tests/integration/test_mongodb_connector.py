"""MongoDB connector (gap T56) against a real server: set PII_TEST_MONGODB_URL to an admin
URL of a disposable server (e.g. docker run -p 27018:27017 -e MONGO_INITDB_ROOT_USERNAME=root
-e MONGO_INITDB_ROOT_PASSWORD=pw mongo:7; mongodb://root:pw@127.0.0.1:27018/?authSource=admin).
Each test uses databases of its own and drops them. Skipped otherwise. Invented values only."""

import os
import uuid
from datetime import UTC, datetime
from urllib.parse import urlsplit, urlunsplit

import pytest

pymongo = pytest.importorskip("pymongo")
from bson import Binary, Decimal128, ObjectId  # noqa: E402

from pii_app.connectors.base import SourceError  # noqa: E402
from pii_app.connectors.mongodb import MongoConnector  # noqa: E402

ADMIN_URL = os.getenv("PII_TEST_MONGODB_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="PII_TEST_MONGODB_URL not set")


def _url_for(user: str, password: str, database: str) -> str:
    parts = urlsplit(ADMIN_URL or "")
    host = parts.netloc.rsplit("@", 1)[-1]
    return urlunsplit(("mongodb", f"{user}:{password}@{host}", "/", f"authSource={database}", ""))


@pytest.fixture
def server(tmp_path):
    admin = pymongo.MongoClient(ADMIN_URL, serverSelectionTimeoutMS=5000)
    name = f"pii_{uuid.uuid4().hex[:8]}"
    other = f"{name}_other"
    db = admin[name]
    db.customers.insert_many([
        {"_id": ObjectId(), "name": f"Person {n}", "contact": {"email": f"person{n}@example.com"},
         "total": Decimal128("10.50"), "since": datetime(2020, 1, 1, tzinfo=UTC),
         "photo": Binary(b"\x89PNG-not-a-photo")} for n in range(30)])
    db.notes.insert_one({"text": "call ravi@example.org"})
    db.command("create", "active_customers", viewOn="customers", pipeline=[])
    admin[other].secrets.insert_one({"email": "sam.lee@example.net"})
    password = uuid.uuid4().hex
    db.command("createUser", "scanner", pwd=password, roles=[{"role": "read", "db": name}])

    def make(url, **kw):
        secret = tmp_path / f"url-{uuid.uuid4().hex[:6]}"
        secret.write_text(url)
        return MongoConnector(str(secret), **kw)

    yield {"name": name, "other": other, "make": make,
           "read_url": _url_for("scanner", password, name),
           "bad_url": _url_for("scanner", "wrong-password", name)}
    db.command("dropUser", "scanner")
    admin.drop_database(name)
    admin.drop_database(other)
    admin.close()


def text(documents):
    return "\n".join(segment.text for document in documents for segment in document.segments)


# gap T56: a read-only user sees its database's collections; views and system ones are not
# listed; a sample is $sample; BSON values become text and binary values are left out.
def test_a_read_only_user_samples_and_reads_whole_collections(server):
    c = server["make"](server["read_url"], sample_rows=10)
    try:
        refs = {r.locator: r for r in c.list_assets()}
        assert set(refs) == {f"{server['name']}.customers", f"{server['name']}.notes"}
        documents, coverage, extra = c.scan(refs[f"{server['name']}.customers"])
        assert coverage == "sampled:10/~30" and extra["documents_read"] == 10
        read = text(documents)
        assert "@example.com" in read and "10.50" in read and "PNG" not in read
        documents, coverage, extra = c.scan(refs[f"{server['name']}.notes"])
        assert coverage == "full" and "ravi@example.org" in text(documents)
        c.probe(refs[f"{server['name']}.notes"])
    finally:
        c.close()
    full = server["make"](server["read_url"], mode="full")
    try:
        ref = next(r for r in full.list_assets() if r.locator.endswith(".customers"))
        _, coverage, extra = full.scan(ref)
        assert coverage == "partial:binary_fields_skipped" and extra["binary_fields_skipped"] == 30
    finally:
        full.close()


def test_metadata_only_reads_field_paths(server):
    c = server["make"](server["read_url"], mode="metadata_only", sample_rows=5)
    try:
        ref = next(r for r in c.list_assets() if r.locator.endswith(".customers"))
        documents, coverage, extra = c.scan(ref)
        assert (documents, coverage) == ([], "metadata_only")
        assert {"contact/email", "name", "total", "since"} <= set(extra["field_names"])
    finally:
        c.close()


# gap T56: a wrong password and a database the user may not read have their fixed codes.
def test_auth_and_authorization_failures(server):
    with pytest.raises(SourceError) as error:
        list(server["make"](server["bad_url"]).list_assets())
    assert error.value.code == "mongodb_auth_failed"
    with pytest.raises(SourceError) as error:
        list(server["make"](server["read_url"], databases=[server["other"]]).list_assets())
    assert error.value.code == "mongodb_forbidden"


# gap T139: a collection's statistics for `sources estate`, read by the read-only user with no
# document read: its estimated count and the documents' bytes.
def test_the_catalogue_gives_each_collections_estimate_and_bytes(server, monkeypatch):
    from pii_app.jobs import estate

    def never(*_args, **_kwargs):
        raise AssertionError("estate must not read documents")

    c = server["make"](server["read_url"])
    monkeypatch.setattr(pymongo.collection.Collection, "find", never)
    monkeypatch.setattr(pymongo.collection.Collection, "find_one", never)
    try:
        refs = {r.locator: r for r in c.list_assets()}
        customers = c.catalogue(refs[f"{server['name']}.customers"])
        assert customers["rows"] == 30 and customers["bytes"] > 30 * 60  # 30 documents' BSON
        row = estate.measure(c, "mongodb")
        figures = row["catalogue"]
        assert (figures["asked"], figures["with_rows"], figures["rows"]) == (2, 2, 31)
        assert figures["with_bytes"] == 2 and figures["bytes"] > customers["bytes"]
        assert figures["unreadable"] == 0 and row["size_bytes"] == 0
    finally:
        c.close()
