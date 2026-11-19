"""Fixed-width EBCDIC records with a COBOL copybook (gap T19d). Synthetic data only."""

import json
import secrets

import pytest

from pii_app.audit.keys import load_keyring
from pii_app.extract.mainframe import CopybookError, Item, decode_field, parse_copybook
from pii_app.jobs.jobs import Job, JobConfigError, RunnerConfig, build_connector, run_job
from pii_app.pipeline import Pipeline
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

COPYBOOK = """\
000100 01  CUSTOMER-REC.
000200     05  CUST-ID            PIC 9(6).
000300     05  CUST-NAME          PIC X(20).
000400*    the contact address
000500     05  CUST-EMAIL         PIC X(30).
000600     05  BALANCE            PIC S9(5)V99 COMP-3.
000700     05  PHONES OCCURS 2 TIMES.
000800         10  PHONE-NO       PIC X(12).
000900     05  FILLER             PIC X(4).
001000     05  YEARS              PIC S9(3).
001100         88  SENIOR         VALUE 60 THRU 999.
"""
RECORD_LENGTH = 6 + 20 + 30 + 4 + 24 + 4 + 3


def text(value: str, size: int) -> bytes:
    return value.ljust(size).encode("cp037")


def packed(value: int, digits: int) -> bytes:
    nibbles = [int(d) for d in str(abs(value)).rjust(digits, "0")] + [0x0D if value < 0 else 0x0C]
    if len(nibbles) % 2:
        nibbles.insert(0, 0)
    return bytes(nibbles[i] << 4 | nibbles[i + 1] for i in range(0, len(nibbles), 2))


def zoned(value: int, digits: int) -> bytes:
    raw = bytearray(0xF0 | int(d) for d in str(abs(value)).rjust(digits, "0"))
    raw[-1] = (0xD0 if value < 0 else 0xC0) | (raw[-1] & 0x0F)
    return bytes(raw)


def record(n: int, email: str, balance: int) -> bytes:
    data = (zoned(n, 6)[:-1] + bytes([0xF0 | n % 10]) + text(f"Customer {n}", 20)
            + text(email, 30) + packed(balance, 7) + text("555-123-4567", 12) + text("", 12)
            + b"\x40\x40\x40\x40" + zoned(-42, 3))
    assert len(data) == RECORD_LENGTH
    return data


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "share"
    root.mkdir()
    (root / "CUSTMAST.dat").write_bytes(record(1, "asha@example.com", -12345)
                                         + record(2, "ravi@example.com", 500))
    (root / "OTHER.dat").write_bytes(b"\x00" * 10)
    copybook = tmp_path / "CUSTREC.cpy"
    copybook.write_text(COPYBOOK)
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    job = Job.model_validate({"version": 1, "name": "mf", "full_rescan_every": 1000, "source": {
        "kind": "fs", "root": str(root),
        "copybooks": [{"include": "CUST*.dat", "copybook": str(copybook)}]}})
    yield {"root": root, "store": store, "job": job, "copybook": copybook, "tmp": tmp_path,
           "keyring": load_keyring(str(ring))}
    store.close()


def run(env, job=None):
    return run_job(job or env["job"], store=env["store"], pipeline=Pipeline(),
                   keyring=env["keyring"], settings=Settings(provider="none", ocr=False),
                   config=RunnerConfig(60, 120, 300))


def test_layout_sizes_and_paths():
    root = parse_copybook(COPYBOOK)
    names = [c.name for c in root.children]
    assert names == ["CUST-ID", "CUST-NAME", "CUST-EMAIL", "BALANCE", "PHONES", "FILLER", "YEARS"]
    from pii_app.extract.mainframe import record_length

    assert record_length(root) == RECORD_LENGTH


def test_records_are_decoded_and_scanned_with_index_free_paths(env):
    outcome = run(env)
    assert outcome.status == "completed"
    assert outcome.summary["connector"]["skipped_unsupported"] == 1  # OTHER.dat: no copybook
    source_id = env["store"].ensure_source("mf", "fs")
    findings = env["store"].findings_for_source(source_id)
    assert {(f.entity, f.structural_path) for f in findings} >= {
        ("EMAIL", "cobol/CUST-EMAIL"), ("PHONE", "cobol/PHONES/*/PHONE-NO")}


def test_decoded_text_holds_numbers_not_filler(env):
    connector = build_connector(env["job"])
    ref = next(r for r in connector.list_assets() if r.locator == "CUSTMAST.dat")
    [document] = connector.layouts[0].documents(connector.read(ref))
    first = document.segments[0].text
    assert "BALANCE: -123.45" in first and "YEARS: -42" in first and "CUST-ID: 000001" in first
    assert "FILLER" not in first


def test_record_length_mismatch_fails_the_asset(env):
    (env["root"] / "CUSTBAD.dat").write_bytes(record(3, "x@example.com", 1)[:-5])
    outcome = run(env)
    assert outcome.status == "partial"
    assert outcome.summary["failures"] == {"record_length_mismatch": 1}


def test_bad_packed_digits_are_counted_not_guessed():
    item = Item(level=5, name="AMT", pic="S9(3)", usage="comp-3")
    from pii_app.extract.mainframe import _picture, _Undecodable

    _picture(item)
    assert decode_field(item, bytes([0x12, 0x3C]), "cp037") == "123"
    with pytest.raises(_Undecodable):
        decode_field(item, bytes([0x1A, 0x3C]), "cp037")


@pytest.mark.parametrize("line,code", [
    ("    05  ALT REDEFINES CUST-ID PIC X(6).", "copybook_redefines_not_supported"),
    ("    05  ITEMS OCCURS 1 TO 9 TIMES DEPENDING ON CUST-ID PIC X(2).",
     "copybook_occurs_depending_not_supported"),
    ("    05  AMT PIC S9(3) SIGN LEADING SEPARATE.", "copybook_sign_separate_not_supported"),
    ("    05  SCALED PIC 99PP.", "copybook_picture_not_supported"),
    ("    05  RATE COMP-2.", "copybook_float_not_supported"),
])
def test_unsupported_clauses_are_refused(line, code):
    with pytest.raises(CopybookError) as error:
        parse_copybook("01  REC.\n    05  CUST-ID PIC X(6).\n" + line + "\n")
    assert error.value.code == code


def test_bad_copybook_stops_the_job_before_it_runs(env):
    env["copybook"].write_text("01  REC.\n    05  X REDEFINES Y PIC X.\n")
    with pytest.raises(JobConfigError) as error:
        run(env)
    assert error.value.code == "copybook_redefines_not_supported"


def test_changed_copybook_forces_a_rescan(env):
    run(env)
    assert run(env).summary["assets"] == {"skipped_unchanged": 1}
    env["copybook"].write_text(COPYBOOK + "      * reviewed\n")
    assert run(env).summary["assets"] == {"scanned": 1}


# --- review fixes (2026-11-16 /review of PR #2) ------------------------------------------


def test_oversize_file_fails_instead_of_being_cut_at_the_limit(env, monkeypatch):
    # A file over MAX_BYTES whose record length divides the read cap used to be
    # decoded truncated and stored as fully scanned.
    import pii_app.extract.core as extract_mod
    import pii_app.extract.mainframe as mf

    monkeypatch.setattr(extract_mod, "MAX_BYTES", RECORD_LENGTH * 2 - 1)  # cap = 2 records
    layout = mf.load_layout(str(env["copybook"]))
    from pii_app.schema import ScanError

    with pytest.raises(ScanError) as error:
        layout.documents(record(1, "a@example.com", 1) * 2)
    assert error.value.code == "file_size_limit"


def test_undecodable_field_fails_the_file(env):
    from pii_app.extract.mainframe import load_layout
    from pii_app.schema import ScanError

    bad = bytearray(record(1, "a@example.com", 1))
    bad[56:60] = b"\xff\xff\xff\xff"  # BALANCE: not packed decimal
    with pytest.raises(ScanError) as error:
        load_layout(str(env["copybook"])).documents(bytes(bad))
    assert error.value.code == "copybook_fields_undecodable"


@pytest.mark.parametrize("text,code", [
    ("01  REC PIC X(20).\n", "copybook_invalid"),  # an 01 with no fields
    ("01  REC.\n    05  A PIC X(2)\n    05  B PIC 9(4).\n", "copybook_invalid"),  # missing period
    ("01  REC.\n    05  N PIC S9(4) COMP SYNC.\n", "copybook_sync_not_supported"),
    ("01  REC.\n    05  A PIC X(2).\n66  B RENAMES A.\n", "copybook_renames_not_supported"),
    ("01  REC.\n    05  A PIC X(2).\n01  REC2.\n    05  B PIC X.\n", "copybook_one_record_only"),
    ("REC PIC X.\n", "copybook_invalid"),
    ("01  REC.\n    05  GRP PIC X.\n        10  C PIC X.\n", "copybook_invalid"),
])
def test_malformed_copybooks_are_refused(text, code):
    with pytest.raises(CopybookError) as error:
        parse_copybook(text)
    assert error.value.code == code


def test_load_layout_refusals(tmp_path):
    from pii_app.extract.mainframe import load_layout

    with pytest.raises(CopybookError) as error:
        load_layout(str(tmp_path / "missing.cpy"))
    assert error.value.code == "copybook_unreadable"
    with pytest.raises(CopybookError) as error:
        load_layout(str(tmp_path / "missing.cpy"), encoding="utf-8")
    assert error.value.code == "copybook_encoding_not_supported"


@pytest.mark.parametrize("text", [
    "01  REC.\n    05  GRP 10 A PIC X(3).\n",          # a group with its child's entry merged in
    "01  REC.\n    05  A PIC X(5) 05 B.\n",             # an entry without PIC merged in
])
def test_a_level_number_inside_an_entry_is_refused(text):
    with pytest.raises(CopybookError) as error:
        parse_copybook(text)
    assert error.value.code == "copybook_invalid"


def test_numbers_that_clauses_take_are_not_levels():
    root = parse_copybook("01  REC.\n    05  T OCCURS 10 TIMES PIC X(2).\n"
                          "    05  N PIC 9(2).\n        88  OK VALUE 10 THRU 20.\n")
    assert [c.name for c in root.children] == ["T", "N"]


# --- variable-length records (TODOS "Mainframe files beyond one fixed layout") ----------


def rdw(data: bytes, segment: int = 0) -> bytes:
    return (len(data) + 4).to_bytes(2, "big") + bytes([segment, 0]) + data


def variable_job(env, record_format):
    return Job.model_validate({"version": 1, "name": "mf", "full_rescan_every": 1000, "source": {
        "kind": "fs", "root": str(env["root"]),
        "copybooks": [{"include": "CUST*.dat", "copybook": str(env["copybook"]),
                       "record_format": record_format}]}})


@pytest.mark.parametrize("record_format", ["rdw", "bdw"])
def test_variable_length_files_are_decoded_record_by_record(env, record_format):
    import pii_app.extract.mainframe as mf

    records = rdw(record(1, "asha@example.com", -12345)) + rdw(record(2, "ravi@example.com", 500))
    data = records if record_format == "rdw" else rdw(records)  # one block holding both
    layout = mf.load_layout(str(env["copybook"]), record_format=record_format)
    [document] = layout.documents(data)
    assert [s.anchor.path for s in document.segments] == ["cobol/record/1", "cobol/record/2"]
    assert "ravi@example.com" in document.segments[1].text

    (env["root"] / "CUSTMAST.dat").write_bytes(data)
    outcome = run(env, variable_job(env, record_format))
    assert outcome.status == "completed"
    source_id = env["store"].ensure_source("mf", "fs")
    assert ("EMAIL", "cobol/CUST-EMAIL") in {
        (f.entity, f.structural_path) for f in env["store"].findings_for_source(source_id)}


def test_several_blocks_each_with_several_records():
    import pii_app.extract.mainframe as mf

    layout = mf.Layout(parse_copybook(COPYBOOK), record_format="bdw")
    one = rdw(rdw(record(1, "a@example.com", 1)) + rdw(record(2, "b@example.com", 2)))
    two = rdw(rdw(record(3, "c@example.com", 3)))
    assert len(layout._records(one + two)) == 3


@pytest.mark.parametrize("data, code", [
    (rdw(record(1, "a@example.com", 1)[:-3]), "record_length_mismatch"),  # short: not padded
    (rdw(record(1, "a@example.com", 1) + b"\x40"), "record_length_mismatch"),  # long: not cut
    (rdw(record(1, "a@example.com", 1))[:-1], "record_descriptor_invalid"),  # runs past the end
    (rdw(record(1, "a@example.com", 1), segment=1), "record_descriptor_invalid"),  # spanned
    (b"\x00\x02\x00\x00", "record_descriptor_invalid"),  # shorter than its own descriptor
    (b"\x00\x05", "record_descriptor_invalid"),  # a cut descriptor
    (b"", "record_length_mismatch"),  # an empty file is not a scanned file
])
def test_bad_variable_records_are_refused(data, code):
    import pii_app.extract.mainframe as mf
    from pii_app.schema import ScanError

    layout = mf.Layout(parse_copybook(COPYBOOK), record_format="rdw")
    with pytest.raises(ScanError) as error:
        layout.documents(data)
    assert error.value.code == code


def test_bad_blocks_are_refused():
    import pii_app.extract.mainframe as mf
    from pii_app.schema import ScanError

    layout = mf.Layout(parse_copybook(COPYBOOK), record_format="bdw")
    good = rdw(record(1, "a@example.com", 1))
    extended = (0x8000 | (len(good) + 8)).to_bytes(2, "big") + b"\0\0" + b"\0\0\0\0" + good
    for data in (extended, rdw(good)[:-2] + b"\x40\x40" + b"\x40"):
        with pytest.raises(ScanError) as error:
            layout.documents(data)
        assert error.value.code == "record_descriptor_invalid"


def test_record_format_is_part_of_the_fingerprint_and_checked(env):
    import pii_app.extract.mainframe as mf

    fixed = mf.load_layout(str(env["copybook"])).fingerprint
    assert fixed == mf.load_layout(str(env["copybook"]), record_format="fixed").fingerprint
    assert fixed != mf.load_layout(str(env["copybook"]), record_format="rdw").fingerprint
    with pytest.raises(CopybookError) as error:
        mf.load_layout(str(env["copybook"]), record_format="vbs")
    assert error.value.code == "copybook_record_format_not_supported"
    from pydantic import ValidationError

    with pytest.raises(ValidationError):  # refused in the job file too
        variable_job(env, "vbs")
