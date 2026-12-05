"""`privacy-scan sources estate` (gap T111): a source's listing counted by shape, extension and
listed bytes, with no content read and no name or path printed; a listing that fails part way
says so and never reads as an empty source. Invented names only."""

import json
import sys

import sqlalchemy as sa
import yaml

from pii_app.connectors.base import AssetRef, SourceError
from pii_app.jobs import estate
from pii_app.jobs.jobs import EXIT_PARTIAL, Job, build_connector


def folder(tmp_path):
    root = tmp_path / "share"
    (root / "hr" / "asha-rao").mkdir(parents=True)
    (root / "hr" / "asha-rao" / "contract.pdf").write_bytes(b"%PDF" + b"x" * 96)
    (root / "hr" / "payroll.csv").write_text("name,salary\n" * 10)
    (root / "notes.txt").write_text("hello")
    return root


def fs_job(root, name="share"):
    return Job.model_validate({"version": 1, "name": name, "source": {"kind": "fs", "root": str(root)}})


def test_a_folder_is_counted_by_extension_and_listed_bytes(tmp_path, monkeypatch):
    root = folder(tmp_path)
    connector = build_connector(fs_job(root))
    monkeypatch.setattr(type(connector), "read", lambda *_: (_ for _ in ()).throw(
        AssertionError("estate must not read content")))
    row = estate.measure(connector, "fs")
    assert row["complete"] and row["error"] is None
    assert row["objects"] == 3 and row["shapes"] == {"file": 3}
    assert row["extensions"] == {"pdf": 1, "csv": 1, "txt": 1}
    assert row["sized"] == 3 and row["size_bytes"] == 100 + 120 + 5


def test_tables_are_counted_but_carry_no_listed_size(tmp_path):
    db = tmp_path / "crm.db"
    engine = sa.create_engine(f"sqlite:///{db}")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT)"))
        conn.execute(sa.text("CREATE TABLE orders (id INTEGER PRIMARY KEY, total REAL)"))
    secret = tmp_path / "url"
    secret.write_text(f"sqlite:///{db}")
    job = Job.model_validate({"version": 1, "name": "crm",
                              "source": {"kind": "sql", "url_secret": str(secret)}})
    row = estate.measure(build_connector(job), "sql")
    assert row["objects"] == 2 and row["shapes"] == {"table": 2}
    assert row["extensions"] == {} and row["sized"] == 0 and row["size_bytes"] == 0
    assert estate.total([row])["unsized"] == 2  # a floor: tables have no listed size


class Failing:
    """Lists two objects, then the source fails."""

    def list_assets(self):
        yield AssetRef("a/b.pdf", "b.pdf", "d", {"size_bytes": 10})
        yield AssetRef("a/c.eml", "c.eml", "d", {"kind": "message"})
        raise SourceError("source_auth_failed")


def test_a_listing_that_fails_part_way_says_so():
    row = estate.measure(Failing(), "s3")
    assert not row["complete"] and row["error"] == "source_auth_failed"
    assert row["objects"] == 2 and row["shapes"] == {"file": 1, "message": 1}
    assert not estate.total([row])["complete"]


def test_unknown_shapes_and_extensions_are_bounded():
    class Many:
        def list_assets(self):
            for i in range(30):
                yield AssetRef(f"f{i}.x{i}", f"f{i}.x{i}", "d", {})
            yield AssetRef("weird", "weird", "d", {"kind": "a private label"})
    row = estate.measure(Many(), "s3")
    assert row["shapes"] == {"file": 30, "other": 1}  # a metadata kind is never echoed
    assert len(row["extensions"]) == estate.TOP_EXTENSIONS + 1 and row["extensions"]["other"] == 10


def test_the_total_adds_listed_bytes_in_decimal_terabytes():
    rows = [{"complete": True, "objects": 4, "sized": 4, "size_bytes": 1_500_000_000_000},
            {"complete": True, "objects": 2, "sized": 1, "size_bytes": 500_000_000_000}]
    assert estate.total(rows) == {"sources": 2, "complete": True, "objects": 6, "sized": 5,
                                  "size_bytes": 2_000_000_000_000, "size_tb": 2.0, "unsized": 1}


def run_cli(monkeypatch, capsys, *args):
    from pii_app.cli import main

    monkeypatch.setattr(sys, "argv", ["privacy-scan", *args])
    try:
        main()
        code = 0
    except SystemExit as exit_info:
        code = exit_info.code or 0
    return code, capsys.readouterr().out


def test_the_cli_prints_a_line_per_job_and_a_total_without_names(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("PII_STORE_URL", raising=False)  # no store is needed
    root = folder(tmp_path)
    paths = []
    for name in ("share", "notes"):
        path = tmp_path / f"{name}.yaml"
        path.write_text(yaml.safe_dump(fs_job(root, name).model_dump(mode="json", exclude_none=True)))
        paths += ["--job", str(path)]
    code, out = run_cli(monkeypatch, capsys, "sources", "estate", *paths)
    lines = [json.loads(line) for line in out.splitlines()]
    assert code == 0 and [line.get("job") for line in lines[:2]] == ["share", "notes"]
    assert lines[2]["total"]["objects"] == 6 and lines[2]["total"]["complete"]
    for secret in ("asha-rao", "contract", "payroll", "notes.txt", str(root)):
        assert secret not in out


def test_the_cli_exits_partial_when_a_listing_fails(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("PII_STORE_URL", raising=False)
    path = tmp_path / "gone.yaml"
    path.write_text(yaml.safe_dump(fs_job(tmp_path / "missing", "gone").model_dump(mode="json", exclude_none=True)))
    code, out = run_cli(monkeypatch, capsys, "sources", "estate", "--job", str(path))
    first = json.loads(out.splitlines()[0])
    assert code == EXIT_PARTIAL and not first["complete"] and first["error"]


def test_a_mailbox_listing_counts_messages():
    class Mail:
        def list_assets(self):
            yield AssetRef("box/1", "1.eml", "d", {"message_id": "m1"})
    row = estate.measure(Mail(), "m365mail")
    assert row["shapes"] == {"message": 1} and row["extensions"] == {}
