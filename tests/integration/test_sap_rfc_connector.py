"""SAP RFC connector (gap T105) against a local fake of SAP's SOAP-RFC service
(/sap/bc/soap/rfc): DDIF_FIELDINFO_GET and RFC_READ_TABLE in their SOAP shapes (a table
parameter answered only when sent, rows of at most 512 characters, no delimiter, OFFSET and
LENGTH per field, faults with the RFC exception's name), over invented tables. Synthetic data
only."""

import base64
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit
from xml.sax.saxutils import escape

import pytest
import sqlalchemy as sa
from defusedxml import ElementTree

from pii_app.audit.keys import load_keyring
from pii_app.connectors import sap_rfc
from pii_app.connectors.base import AssetReadError, AssetRef, SourceError
from pii_app.connectors.sap_rfc import SapRfcConnector
from pii_app.jobs import saved
from pii_app.jobs.jobs import Job, RunnerConfig, build_connector, probe_source, run_job
from pii_app.pipeline import Pipeline
from pii_app.schema import ScanError
from pii_app.settings import Settings
from pii_app.store import store as store_mod
from pii_app.store.store import Store

USER, PASSWORD = "SCANNER", "Pw-" + "x" * 12
NS = "urn:sap-com:document:sap:rfc:functions"
FAULT_TEXT = "Secret fault text from the system"


def _field(name, leng, *, key=False, datatype="CHAR", inttype="C", text="", outputlen=None):
    return {"FIELDNAME": name, "KEYFLAG": "X" if key else "", "LENG": f"{leng:06d}",
            "OUTPUTLEN": f"{(outputlen or leng):06d}", "DATATYPE": datatype, "INTTYPE": inttype,
            "FIELDTEXT": text}


def _kna1():
    fields = [_field("MANDT", 3, key=True, datatype="CLNT", text="Client"),
              _field("KUNNR", 10, key=True, text="Customer Number"),
              {"FIELDNAME": ".INCLUDE", "KEYFLAG": "", "LENG": "000000", "OUTPUTLEN": "000000",
               "DATATYPE": "", "INTTYPE": "", "FIELDTEXT": ""},
              _field("NAME1", 35, text="Name 1"),
              _field("STRAS", 35, text="Street and House Number"),
              _field("TELF1", 16, text="First telephone number"),
              _field("PARTNER_GUID", 16, datatype="RAW", inttype="X", text="Partner GUID"),
              _field("NOTES", 0, datatype="STRG", inttype="g", text="Notes"),
              *[_field(f"ZZTEXT{n}", 132, text="Comment") for n in range(1, 5)],
              _field("ORT01", 35, text="City")]
    rows = [{"MANDT": "100", "KUNNR": f"{n:010d}", "NAME1": f"Person{n} Example",
             "STRAS": f"{n} Example Street", "TELF1": f"+1 555 010 {n:04d}",
             "ORT01": f"City{n}", "ZZTEXT1": f"first comment {n}", "ZZTEXT4": f"last comment {n}"}
            for n in range(1, 6)]
    return fields, rows


def _adr6():
    fields = [_field("CLIENT", 3, key=True, datatype="CLNT"),
              _field("ADDRNUMBER", 10, key=True), _field("PERSNUMBER", 10, key=True),
              _field("CONSNUMBER", 3, key=True, datatype="NUMC", inttype="N"),
              _field("SMTP_ADDR", 241, text="E-Mail Address"),
              _field("REMARK", 40, text="Remark")]
    rows = [{"CLIENT": "100", "ADDRNUMBER": f"{n:010d}", "PERSNUMBER": "", "CONSNUMBER": "001",
             "SMTP_ADDR": f"x.person{n}@example.com", "REMARK": f"a|b <&> {n}"} for n in range(1, 5)]
    return fields, rows


class System:
    """The fake SAP system: tables, the RFC user's password, and failure switches."""

    def __init__(self):
        self.tables = {"KNA1": _kna1(), "ADR6": _adr6()}
        self.calls: list[tuple[str, dict, list[str]]] = []  # (function, params, fields)
        self.status = None  # an HTTP status answered to every call
        self.fault: dict[str, tuple[str, str]] = {}  # function -> (exception name, text)
        self.rfc_authority = False  # the user lacks S_RFC
        self.dtd = False
        self.html_500 = False
        self.redirect_to = None
        self.reverse_with = "ZZTEXT4"  # a chunk asking for this field gets the rows backwards
        self.drop_in_chunk_with: tuple[str, str] | None = None  # (field, key value) left out
        self.duplicate_in_chunk_with: str | None = None  # (field): that chunk repeats a row
        self.request_bodies: list[bytes] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code, body, headers=None):
                data = body.encode() if isinstance(body, str) else body
                self.send_response(code)
                for key, value in (headers or {}).items():
                    self.send_header(key, value)
                self.send_header("Content-Type", "text/xml; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                parts = urlsplit(self.path)
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.request_bodies.append(body)
                expected = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
                if (self.headers.get("Authorization") != expected
                        or parse_qs(parts.query) != {"sap-client": ["100"]}):
                    return self._send(401, "<html>Logon failed</html>")
                if outer.redirect_to:
                    return self._send(302, "", {"Location": outer.redirect_to})
                if outer.status:
                    return self._send(outer.status, "<html>error</html>")
                if outer.html_500:
                    return self._send(500, "<html><body>Internal Server Error</body></html>")
                assert parts.path == "/sap/bc/soap/rfc"
                assert self.headers.get("Content-Type") == "text/xml; charset=utf-8"
                root = ElementTree.fromstring(body)
                call = root[0][0]
                function = call.tag.rsplit("}", 1)[-1]
                assert call.tag == f"{{{NS}}}{function}"
                assert self.headers.get("SOAPAction") == f"{NS}:{function}"
                code, answer = outer.answer(function, call)
                if outer.dtd:
                    answer = answer.replace(
                        "<SOAP-ENV:Envelope",
                        '<!DOCTYPE x [<!ENTITY a "aaaa">]><SOAP-ENV:Envelope', 1)
                self._send(code, answer)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @staticmethod
    def _wrap(inner):
        return ('<?xml version="1.0" encoding="utf-8"?><SOAP-ENV:Envelope '
                'xmlns:SOAP-ENV="http://schemas.xmlsoap.org/soap/envelope/"><SOAP-ENV:Body>'
                f"{inner}</SOAP-ENV:Body></SOAP-ENV:Envelope>")

    def _fault(self, function, name, text):
        detail = (f'<rfc:{function}.Exception xmlns:rfc="{NS}"><Name>{name}</Name>'
                  f"<Text>{escape(text)}</Text></rfc:{function}.Exception>") if name else ""
        return 500, self._wrap(f"<SOAP-ENV:Fault><faultcode>SOAP-ENV:Server</faultcode>"
                               f"<faultstring>{escape(name or text)}</faultstring>"
                               f"<detail>{detail}</detail></SOAP-ENV:Fault>")

    @staticmethod
    def _table_xml(name, rows):
        items = "".join("<item>" + "".join(f"<{k}>{escape(v)}</{k}>" for k, v in row.items())
                        + "</item>" for row in rows)
        return f"<{name}>{items}</{name}>"

    def answer(self, function, call):
        params = {c.tag: (c.text or "") for c in call if len(c) == 0}
        fields = [i.findtext("FIELDNAME") for i in call.findall("FIELDS/item")]
        self.calls.append((function, params, fields))
        if self.rfc_authority:
            return self._fault(function, "", f"No RFC authorization for function module {function}")
        if function in self.fault:
            return self._fault(function, *self.fault[function])
        if function == "DDIF_FIELDINFO_GET":
            assert params.get("ALL_TYPES") == "X" and call.find("DFIES_TAB") is not None
            if params["TABNAME"] not in self.tables:
                return self._fault(function, "NOT_FOUND", FAULT_TEXT)
            dfies, _ = self.tables[params["TABNAME"]]
            return 200, self._wrap(f'<rfc:{function}.Response xmlns:rfc="{NS}">'
                                   f'{self._table_xml("DFIES_TAB", dfies)}</rfc:{function}.Response>')
        assert function == "RFC_READ_TABLE"
        assert call.find("DATA") is not None and call.find("OPTIONS") is not None
        assert "DELIMITER" not in params  # no delimiter: fields sliced by OFFSET and LENGTH
        table = params["QUERY_TABLE"]
        if table not in self.tables:
            return self._fault(function, "TABLE_NOT_AVAILABLE", FAULT_TEXT)
        dfies, rows = self.tables[table]
        by_name = {f["FIELDNAME"]: f for f in dfies}
        layout, offset = [], 0
        for name in fields:
            if name not in by_name:
                return self._fault(function, "FIELD_NOT_VALID", FAULT_TEXT)
            if by_name[name]["INTTYPE"] in ("X", "g"):
                return self._fault(function, "DATA_BUFFER_EXCEEDED", FAULT_TEXT)  # not readable
            length = int(by_name[name]["LENG"])
            layout.append({"FIELDNAME": name, "OFFSET": f"{offset:06d}", "LENGTH": f"{length:06d}",
                           "TYPE": by_name[name]["INTTYPE"], "FIELDTEXT": ""})
            offset += length
        if offset > 512:
            return self._fault(function, "DATA_BUFFER_EXCEEDED", FAULT_TEXT)
        chosen = list(rows)
        if self.reverse_with in fields:
            chosen.reverse()
        if self.drop_in_chunk_with and self.drop_in_chunk_with[0] in fields:
            chosen = [r for r in chosen if self.drop_in_chunk_with[1] not in r.values()]
        if self.duplicate_in_chunk_with in fields:
            chosen = chosen[:1] + chosen
        skip, count = int(params.get("ROWSKIPS") or 0), int(params.get("ROWCOUNT") or 0)
        chosen = chosen[skip:skip + count] if count else chosen[skip:]
        # each value padded to its length, the row's trailing spaces lost as in the SOAP answer
        data = [{"WA": "".join(r.get(n, "").ljust(int(by_name[n]["LENG"])) for n in fields).rstrip()}
                for r in chosen]
        return 200, self._wrap(f'<rfc:{function}.Response xmlns:rfc="{NS}">'
                               f'{self._table_xml("DATA", data)}{self._table_xml("FIELDS", layout)}'
                               f"<OPTIONS/></rfc:{function}.Response>")

    def reads(self):
        return [c for c in self.calls if c[0] == "RFC_READ_TABLE"]

    def close(self):
        self.server.shutdown()


@pytest.fixture
def sap(tmp_path):
    fake = System()
    secret = tmp_path / "sap.password"
    secret.write_text(PASSWORD + "\n")
    fake.secret = str(secret)
    yield fake
    fake.close()


def source(sap, **kw):
    return {"base_url": f"http://127.0.0.1:{sap.port}", "sap_client": "100", "user": USER,
            "password_secret": sap.secret, "tables": ["KNA1", "ADR6"], **kw}


def connector(sap, **kw):
    return SapRfcConnector(**source(sap, **kw), sleep=lambda s: None)


def refs(c):
    return {r.locator: r for r in c.list_assets()}


@pytest.fixture
def captured(monkeypatch):
    """The rows each scan hands to rows_result, by table."""
    rows = []
    real = sap_rfc.rows_result

    def spy(columns, table_rows, *args, **kw):
        rows.append(([name for name, _ in columns], table_rows))
        return real(columns, table_rows, *args, **kw)

    monkeypatch.setattr(sap_rfc, "rows_result", spy)
    return rows


# gap T105: the tables named are listed, after one call that checks the system answers and the
# user signs in; the defaults are common customer and contact tables, never HR tables.
def test_lists_the_tables_named(sap):
    c = connector(sap)
    listed = list(c.list_assets())
    assert [r.locator for r in listed] == ["KNA1", "ADR6"]
    assert listed[0].filename == "KNA1.sqltable" and listed[0].metadata == {"kind": "table"}
    assert [call[0] for call in sap.calls] == ["DDIF_FIELDINFO_GET"]
    assert SapRfcConnector(**{**source(sap), "tables": None}).tables == sap_rfc.DEFAULT_TABLES
    assert not any(table.startswith("PA") for table in sap_rfc.DEFAULT_TABLES)
    with pytest.raises(SourceError, match="sap_rfc_hr_approval_required"):
        connector(sap, tables=["PA0002"])
    # a missing first table is that table's problem, not the source's
    assert len(list(connector(sap, tables=["ZNONE", "KNA1"]).list_assets())) == 2


# gap T105: a table wider than 512 characters is read in chunks that each carry the key and
# fit in the row; chunks come back in different orders and are joined by key, never position.
def test_a_wide_table_is_read_in_chunks_joined_by_key(sap, captured):
    c = connector(sap, mode="full")
    documents, coverage, extra = c.scan(refs(c)["KNA1"])
    chunks = [fields for _, _, fields in sap.reads()]
    assert len(chunks) >= 2
    widths = {f["FIELDNAME"]: int(f["LENG"]) for f in sap.tables["KNA1"][0]}
    for fields in chunks:
        assert fields[:2] == ["MANDT", "KUNNR"]
        assert sum(widths[f] for f in fields) <= 512
    assert any("ZZTEXT4" in f for f in chunks) and any("ZZTEXT4" not in f for f in chunks)
    [(columns, rows)] = captured
    assert columns == ["MANDT", "KUNNR", "NAME1", "STRAS", "TELF1", "ZZTEXT1", "ZZTEXT2",
                       "ZZTEXT3", "ZZTEXT4", "ORT01"]
    by_key = {row[1]: dict(zip(columns, row)) for row in rows}
    for n in range(1, 6):
        row = by_key[f"{n:010d}"]
        assert (row["NAME1"], row["STRAS"], row["ORT01"], row["ZZTEXT4"]) == (
            f"Person{n} Example", f"{n} Example Street", f"City{n}", f"last comment {n}")
        assert row["ZZTEXT2"] is None  # blank: ABAP has no NULL
    assert [row[1] for row in rows] == [f"{n:010d}" for n in range(1, 6)]  # the first chunk's order
    assert extra["rows_read"] == 5 and extra["rows_dropped"] == 0


# gap T105: raw fields are never asked for (the fake refuses them) and are counted, as SQL's
# binary columns; strings cannot be read by RFC_READ_TABLE and are skipped and counted.
def test_raw_and_string_fields_are_skipped_and_counted(sap):
    c = connector(sap, mode="full")
    _, coverage, extra = c.scan(refs(c)["KNA1"])
    asked = {f for _, _, fields in sap.reads() for f in fields}
    assert "PARTNER_GUID" not in asked and "NOTES" not in asked and ".INCLUDE" not in asked
    assert extra["binary_columns_skipped"] == ["PARTNER_GUID"]
    assert extra["fields_skipped"] == ["NOTES"]
    assert coverage == "partial:fields_skipped"
    assert c.stats["binary_columns_skipped"] == 1 and c.stats["fields_skipped"] == 1
    assert "PARTNER_GUID" in extra["column_names"] and extra["columns"] == 12


# gap T105: a value may hold any character, the old delimiter "|" and XML's specials included:
# fields are sliced by OFFSET and LENGTH, and the answer's escaping is undone by the parser.
def test_values_with_any_character_are_sliced_by_offset(sap, captured):
    c = connector(sap, mode="full")
    _, coverage, _ = c.scan(refs(c)["ADR6"])
    [(columns, rows)] = captured
    assert coverage == "full"
    assert [dict(zip(columns, row))["REMARK"] for row in rows] == [f"a|b <&> {n}" for n in range(1, 5)]
    assert [dict(zip(columns, row))["PERSNUMBER"] for row in rows] == [None] * 4


# gap T105: a sample is the first sample_rows rows (ROWCOUNT, one more asked for to tell whether
# more exist); no count is cheap, so the coverage says more may exist.
def test_a_sample_is_the_first_rows(sap, captured):
    c = connector(sap, sample_rows=2)
    documents, coverage, extra = c.scan(refs(c)["ADR6"])
    assert coverage == "sampled:2/2+" and extra["rows_total"] is None and extra["rows_read"] == 2
    assert {params["ROWCOUNT"] for _, params, _ in sap.reads()} == {"3"}
    assert len(captured[0][1]) == 2
    _, coverage, extra = connector(sap, sample_rows=10).scan(refs(c)["ADR6"])
    assert coverage == "full" and extra["rows_total"] == 4


# gap T105: a full read follows ROWSKIPS pages until a short page.
def test_a_full_read_follows_the_pages(sap, captured, monkeypatch):
    monkeypatch.setattr(sap_rfc, "PAGE_ROWS", 2)
    c = connector(sap, mode="full")
    _, coverage, extra = c.scan(refs(c)["ADR6"])
    assert [(p["ROWSKIPS"], p["ROWCOUNT"]) for _, p, _ in sap.reads()] == [("0", "2"), ("2", "2"), ("4", "2")]
    assert coverage == "full" and extra["rows_read"] == 4


def test_rfc_key_fields_become_value_free_record_identities(sap, monkeypatch):
    from pii_app.schema import RecordIdentity

    monkeypatch.setattr(sap_rfc, "PAGE_ROWS", 2)
    c = connector(sap, mode="full")
    sap.reverse_with = None  # keep key order stable across the synthetic ROWSKIPS pages
    seen = []

    def fingerprint(values):
        seen.append(values)
        return RecordIdentity(key_id="test-key", digest=f"opaque-{len(seen):x}")

    parts = c.scan_parts(refs(c)["KNA1"], record_fingerprinter=fingerprint)
    batches = list(parts)
    identities = [segment.record_identity for part in batches for document in part.documents
                  for segment in document.segments if segment.record_identity is not None]
    assert len(seen) == 5 and len({identity.digest for identity in identities}) == 5
    assert seen[0] == [("MANDT", "100"), ("KUNNR", "0000000001")]
    assert "0000000001" not in repr(identities)
    assert parts.metadata()["record_identity_available"] is True
    assert all(part.extra["records_without_identity"] == 0 for part in batches)

    sampled = connector(sap, sample_rows=2)
    sample_seen = []

    def sample_fingerprint(values):
        sample_seen.append(values)
        return RecordIdentity(key_id="test-key", digest=f"sample-{len(sample_seen):x}")

    documents, _, extra = sampled.scan(refs(sampled)["KNA1"],
                                       record_fingerprinter=sample_fingerprint)
    assert len(sample_seen) == 2 and extra["records_without_identity"] == 0
    assert any(segment.record_identity for document in documents for segment in document.segments)


def test_a_full_read_stops_at_its_configured_row_cap(sap, monkeypatch):
    monkeypatch.setattr(sap_rfc, "PAGE_ROWS", 2)
    c = connector(sap, mode="full", max_rows=3)
    parts = c.scan_parts(refs(c)["ADR6"])
    scanned = list(parts)
    assert [part.extra["rows_read"] for part in scanned] == [2, 1]
    assert scanned[-1].last
    assert parts.coverage() == "partial:rfc_row_cap_reached"
    assert parts.metadata()["row_limit_reached"] is True
    assert [(p["ROWSKIPS"], p["ROWCOUNT"]) for _, p, _ in sap.reads()[-2:]] == [
        ("0", "2"), ("2", "1")]


# sap R14 (user decision 2026-12-07): the cell limit ends a full read in parts like max_rows:
# the pages read are kept and the table ends partial, with a coded reason, never
# sql_table_too_large after parts were committed.
def test_a_full_read_in_parts_stops_at_the_cell_limit_as_partial(sap, monkeypatch):
    c = connector(sap, mode="full")
    parts = c.scan_parts(refs(c)["ADR6"])
    monkeypatch.setattr(sap_rfc, "MAX_CELLS", 3 * len(parts.readable))  # room for 3 of 4 rows
    scanned = list(parts)
    assert [part.extra["rows_read"] for part in scanned] == [2, 1] and scanned[-1].last
    assert parts.coverage() == "partial:rfc_cell_cap_reached"
    meta = parts.metadata()
    assert meta["cell_limit_reached"] is True and meta["row_limit_reached"] is False
    assert meta["rows_total"] is None  # more rows exist: no total is claimed


def test_a_job_over_the_cell_limit_keeps_its_parts_and_ends_partial(sap, tmp_path, monkeypatch):
    job = Job.model_validate({"version": 1, "name": "erp-cap", "source": {
        "kind": "sap_rfc", **source(sap, tables=["ADR6"]), "mode": "full"}})
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    readable = len(build_connector(job, None).scan_parts(
        refs(build_connector(job, None))["ADR6"]).readable)
    monkeypatch.setattr(sap_rfc, "MAX_CELLS", 3 * readable)
    try:
        outcome = run_job(job, store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                          settings=Settings(provider="none", ocr=False),
                          config=RunnerConfig(60, 120, 300))
        assert "sql_table_too_large" not in outcome.summary.get("failures", {})
        asset = store.assets_for_source(store.ensure_source(job.name, "sap_rfc"))[0]
        assert asset.coverage == "partial:rfc_cell_cap_reached"
        assert asset.asset_metadata["cell_limit_reached"] is True
        assert asset.asset_metadata["read_in_parts"] == 2
    finally:
        store.close()


def _capped_runs(sap, tmp_path, monkeypatch, limit, name, **job):
    """sap R14: a whole read, then the same table read again past a limit (cell or row): the
    asset after each run."""
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    keyring = load_keyring(str(ring))

    def run(**source_kw):
        spec = Job.model_validate({"version": 1, "name": name, **job, "source": {
            "kind": "sap_rfc", **source(sap, tables=["ADR6"], **source_kw), "mode": "full"}})
        run_job(spec, store=store, pipeline=Pipeline(), keyring=keyring,
                settings=Settings(provider="none", ocr=False), config=RunnerConfig(60, 120, 300))
        return store.assets_for_source(store.ensure_source(name, "sap_rfc"))[0]

    try:
        whole = run()
        if limit == "cells":
            c = connector(sap, mode="full")
            monkeypatch.setattr(sap_rfc, "MAX_CELLS", 3 * len(c.scan_parts(refs(c)["ADR6"]).readable))
            capped = run()
        else:
            capped = run(max_rows=3)
        return whole, capped
    finally:
        store.close()


# sap R14 (review B1): a read ended by the cell or row limit is not a whole read: the table's
# earlier tier and data types stay, never lowered by rows it did not read.
@pytest.mark.parametrize("limit", ["cells", "rows"])
def test_a_capped_read_holds_the_earlier_tier(sap, tmp_path, monkeypatch, limit):
    sap.tables["ADR6"][1][-1]["REMARK"] = "SSN 123-45-6789"  # synthetic; only in the last row
    whole, capped = _capped_runs(sap, tmp_path, monkeypatch, limit, "erp-tier")
    assert whole.coverage == "full" and whole.tier == "RESTRICTED"
    assert capped.coverage == f"partial:rfc_{'cell' if limit == 'cells' else 'row'}_cap_reached"
    assert capped.asset_metadata["rows_read"] == 3
    assert capped.tier == "RESTRICTED"  # the unread last row's SSN still counts


# sap R14 (review B1): retention on a capped read is not_verified: the rows not read may be old.
@pytest.mark.parametrize("limit", ["cells", "rows"])
def test_a_capped_read_never_says_retention_is_within(sap, tmp_path, monkeypatch, limit):
    fields, rows = sap.tables["ADR6"]
    fields.append(_field("CREDAT", 10, text="Created on"))
    for n, row in enumerate(rows):
        row["CREDAT"] = "2026-06-01" if n < len(rows) - 1 else "1990-01-01"  # the last is old
    rules = tmp_path / "rules.yaml"
    rules.write_text("version: 1\nrules:\n  - name: ten-years\n    keep_days: 3650\n"
                     "    clock: column:CREDAT\n")
    whole, capped = _capped_runs(sap, tmp_path, monkeypatch, limit, "erp-ret",
                                 retention_rules_ref=str(rules))
    assert [(r["rule"], r["status"]) for r in whole.asset_metadata["retention"]] == [
        ("ten-years", "exceeds")]
    assert capped.coverage.startswith("partial:rfc_")
    assert [(r["rule"], r["status"]) for r in capped.asset_metadata["retention"]] == [
        ("ten-years", "not_verified")]


# sap R6: the runner's column sample is the read's first page, so page 0 is asked for once.
def test_a_full_read_in_parts_asks_for_page_zero_once(sap, tmp_path, monkeypatch):
    monkeypatch.setattr(sap_rfc, "PAGE_ROWS", 2)
    job = Job.model_validate({"version": 1, "name": "erp-once", "source": {
        "kind": "sap_rfc", **source(sap, tables=["ADR6"]), "mode": "full"}})
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    try:
        run_job(job, store=store, pipeline=Pipeline(), keyring=load_keyring(str(ring)),
                settings=Settings(provider="none", ocr=False), config=RunnerConfig(60, 120, 300))
    finally:
        store.close()
    assert [p["ROWSKIPS"] for _, p, _ in sap.reads()] == ["0", "2", "4"]


# gap T105: metadata_only reads the field definitions only: names (masked) and the entities
# their names and dictionary texts suggest; no row is read.
def test_metadata_only_reads_no_row(sap):
    c = connector(sap, mode="metadata_only")
    documents, coverage, extra = c.scan(refs(c)["KNA1"])
    assert documents == [] and coverage == "metadata_only" and sap.reads() == []
    found = {(x["column"], x["entity"]) for x in extra["name_based_candidates"]}
    assert {("STRAS", "ADDRESS"), ("TELF1", "PHONE")} <= found  # from the dictionary texts
    assert ("SMTP_ADDR", "EMAIL") in {(x["column"], x["entity"]) for x in
                                      c.scan(refs(c)["ADR6"])[2]["name_based_candidates"]}


# gap T105: a row whose key is missing from a chunk, or appears twice in one (rows changing
# between calls), is dropped and counted, never joined to another row.
def test_rows_changing_between_calls_are_dropped_and_counted(sap, captured):
    c = connector(sap, mode="full")
    sap.drop_in_chunk_with = ("ZZTEXT2", "0000000003")
    _, coverage, extra = c.scan(refs(c)["KNA1"])
    assert coverage == "partial:rows_changed_during_read" and extra["rows_dropped"] == 1
    assert [row[1] for row in captured[-1][1]] == ["0000000001", "0000000002", "0000000004", "0000000005"]
    sap.drop_in_chunk_with, sap.duplicate_in_chunk_with = None, "ZZTEXT2"
    _, _, extra = c.scan(refs(c)["KNA1"])
    assert extra["rows_dropped"] == 1 and len(captured[-1][1]) == 4
    assert c.stats["rows_dropped"] == 2


# gap T105: an answer over the extraction limit, or rows past the cell limit, refuse the table.
def test_size_limits_refuse_the_table(sap, monkeypatch):
    c = connector(sap, mode="full")
    ref = refs(c)["ADR6"]
    monkeypatch.setattr(sap_rfc, "MAX_BYTES", 500)
    with pytest.raises(AssetReadError, match="sap_rfc_response_too_large"):
        c.scan(ref)
    monkeypatch.setattr(sap_rfc, "MAX_BYTES", 10 * 1024 * 1024)
    monkeypatch.setattr(sap_rfc, "MAX_CELLS", 5)
    with pytest.raises(ScanError, match="sql_table_too_large"):
        c.scan(ref)


# gap T105: SOAP faults map to fixed codes by the RFC exception's name; the fault's text is
# never in the error.
@pytest.mark.parametrize("function, name, code", [
    ("DDIF_FIELDINFO_GET", "NOT_FOUND", "sap_rfc_table_not_found"),
    ("RFC_READ_TABLE", "TABLE_NOT_AVAILABLE", "sap_rfc_table_not_found"),
    ("RFC_READ_TABLE", "NOT_AUTHORIZED", "sap_rfc_table_not_authorized"),
    ("RFC_READ_TABLE", "TABLE_WITHOUT_DATA", "sap_rfc_not_a_table"),
    ("RFC_READ_TABLE", "DATA_BUFFER_EXCEEDED", "sap_rfc_row_too_wide"),
    ("RFC_READ_TABLE", "SOMETHING_ELSE", "sap_rfc_read_failed"),
])
def test_faults_have_fixed_codes(sap, function, name, code):
    c = connector(sap)
    ref = refs(c)["ADR6"]
    sap.fault = {function: (name, FAULT_TEXT)}
    with pytest.raises(AssetReadError) as error:
        c.scan(ref)
    assert error.value.code == code and FAULT_TEXT not in str(error.value)


# gap T105: a user without S_RFC for the function modules fails the source, at listing and
# at reading; so do a wrong password, an unreachable system, a refused service, an answer
# that is not SOAP, and a redirect (never followed: the credentials stay on base_url).
def test_source_failures_have_fixed_codes(sap, tmp_path):
    sap.rfc_authority = True
    with pytest.raises(SourceError, match="sap_rfc_function_not_authorized"):
        list(connector(sap).list_assets())
    with pytest.raises(SourceError, match="sap_rfc_function_not_authorized"):
        connector(sap).scan(AssetRef("KNA1", "KNA1.sqltable", "d", {"kind": "table"}))
    sap.rfc_authority = False
    wrong = tmp_path / "wrong.password"
    wrong.write_text("nope")
    with pytest.raises(SourceError, match="sap_rfc_auth_failed"):
        list(connector(sap, password_secret=str(wrong)).list_assets())
    with pytest.raises(SourceError, match="sap_rfc_auth_failed"):
        list(connector(sap, sap_client="200").list_assets())
    with pytest.raises(SourceError, match="sap_rfc_unreachable"):
        list(connector(sap, base_url="http://127.0.0.1:9").list_assets())
    with pytest.raises(SourceError, match="sap_rfc_secret_unreadable"):
        list(connector(sap, password_secret=str(tmp_path / "none")).list_assets())
    for status, code in ((403, "sap_rfc_forbidden"), (404, "sap_rfc_service_not_found")):
        sap.status = status
        with pytest.raises(SourceError, match=code):
            list(connector(sap).list_assets())
    sap.status, sap.html_500 = None, True
    with pytest.raises(SourceError, match="sap_rfc_bad_response"):
        list(connector(sap).list_assets())
    sap.html_500 = False
    other = System()
    try:
        sap.redirect_to = f"http://127.0.0.1:{other.port}/sap/bc/soap/rfc?sap-client=100"
        with pytest.raises(SourceError, match="sap_rfc_call_failed"):
            list(connector(sap).list_assets())
        assert other.request_bodies == []
    finally:
        other.close()
    sap.redirect_to = None
    c = connector(sap)
    ref = refs(c)["ADR6"]
    sap.status = 401
    with pytest.raises(SourceError, match="sap_rfc_auth_failed"):
        c.scan(ref)


# gap T105: an answer with a DTD (and its entities) is refused, never expanded.
def test_a_dtd_in_an_answer_is_refused(sap):
    sap.dtd = True
    with pytest.raises(SourceError, match="sap_rfc_bad_response"):
        list(connector(sap).list_assets())
    with pytest.raises(AssetReadError, match="sap_rfc_bad_response"):
        sap_rfc.parse_answer(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>'
                             b"<x>&e;</x>", "RFC_READ_TABLE")


# gap T105: every value put into a request is XML-escaped; table names are checked before.
def test_request_values_are_xml_escaped(sap):
    body = sap_rfc.envelope("RFC_READ_TABLE", {"QUERY_TABLE": "A&B<C>\"'"},
                            {"FIELDS": [{"FIELDNAME": "<X>"}], "DATA": []})
    assert b"A&amp;B&lt;C&gt;" in body and b"&lt;X&gt;" in body
    call = ElementTree.fromstring(body)[0][0]
    assert call.findtext("QUERY_TABLE") == "A&B<C>\"'"
    assert call.findtext("FIELDS/item/FIELDNAME") == "<X>"
    assert call.find("DATA") is not None  # sent empty, so it is answered
    sap.tables["/BIC/AZ&1"] = sap.tables["ADR6"]  # a name the job schema would refuse anyway
    c = connector(sap)
    c.tables = ["/BIC/AZ&1"]
    with pytest.raises(AssetReadError, match="sql_table_unreadable"):
        c.scan(AssetRef("/BIC/AZ&1", "x.sqltable", "d", {"kind": "table"}))
    with pytest.raises(SourceError, match="sap_rfc_table_name_invalid"):
        connector(sap, tables=["KNA1</TABNAME>"])


# gap T105: a key wider than the row, or a table too wide to chunk without a key, is refused.
def test_tables_that_cannot_be_chunked_are_refused(sap):
    c = connector(sap, mode="full")
    sap.tables["ZWIDE"] = ([_field("K", 600, key=True)], [])
    sap.tables["ZNOKEY"] = ([_field("A", 300), _field("B", 300)], [])
    for table, code in (("ZWIDE", "sap_rfc_key_too_wide"), ("ZNOKEY", "sap_rfc_no_key")):
        with pytest.raises(AssetReadError, match=code):
            c.scan(AssetRef(table, f"{table}.sqltable", "d", {"kind": "table"}))


@pytest.mark.parametrize("field, value", [
    ("base_url", "http://sap.example.com"), ("base_url", "https://sap.example.com/sap/bc"),
    ("base_url", "https://user:pw@sap.example.com"), ("base_url", "https://sap.example.com?x=1"),
    ("sap_client", "10"), ("sap_client", "abc"), ("sap_client", 100), ("tables", ["kna1"]),
    ("tables", ["KNA1<x>"]), ("tables", []), ("mode", "everything"), ("sample_rows", 0),
    ("password_secret", None), ("user", ""), ("max_rows", 0),
])
def test_bad_job_fields_are_refused(sap, field, value):
    with pytest.raises(ValueError):
        Job.model_validate({"version": 1, "name": "erp", "source": {
            "kind": "sap_rfc", **source(sap), field: value}})


def test_hr_table_selection_requires_explicit_approval(sap):
    config = {"version": 1, "name": "erp", "source": {
        "kind": "sap_rfc", **source(sap), "tables": ["PA0002"]}}
    with pytest.raises(ValueError, match="sap_rfc_hr_approval_required"):
        Job.model_validate(config)
    approved = Job.model_validate({**config, "source": {
        **config["source"], "hr_approved": True}})
    assert approved.source.kind == "sap_rfc" and approved.source.hr_approved


def test_the_connector_refuses_plain_http_and_paths(sap):
    for url, code in (("http://sap.example.com", "sap_rfc_endpoint_not_https"),
                      ("https://sap.example.com/x", "sap_rfc_endpoint_invalid")):
        with pytest.raises(SourceError, match=code):
            connector(sap, base_url=url)
    with pytest.raises(SourceError, match="sap_rfc_client_invalid"):
        connector(sap, sap_client="1")


# gap T105: the saved form: the system's address, client and user say where the password goes.
def test_the_saved_form_is_the_system_and_an_rfc_user():
    fields = {"base_url": "https://sap.example.com:44300", "sap_client": "100", "user": USER,
              "tables": ["KNA1"], "mode": "full", "max_rows": 200_000}
    form, credentials = saved.parse("sap_rfc", fields, {"password": PASSWORD})
    source_fields, secret_fields = saved._source("sap_rfc", form, credentials)
    assert source_fields == {"kind": "sap_rfc", "base_url": "https://sap.example.com:44300",
                             "sap_client": "100", "user": USER, "tables": ["KNA1"],
                             "max_rows": 200_000, "hr_approved": False,
                             "mode": "full", "sample_rows": 1000}
    assert secret_fields == {"password_secret": PASSWORD}
    assert saved.bound_fields("sap_rfc") == {"base_url", "sap_client", "user"}
    assert saved.hosts_of("sap_rfc", form) == ["sap.example.com"]
    default, _ = saved.parse("sap_rfc", {k: v for k, v in fields.items() if k != "tables"},
                             {"password": PASSWORD})
    assert default["tables"] == sap_rfc.DEFAULT_TABLES
    assert not any(table.startswith("PA") for table in default["tables"])
    hr_fields = {**fields, "tables": ["PA0002"]}
    with pytest.raises(saved.SavedSourceError, match="source_settings_invalid"):
        saved.parse("sap_rfc", hr_fields, {"password": PASSWORD})
    approved_hr, _ = saved.parse("sap_rfc", {**hr_fields, "hr_approved": True},
                                 {"password": PASSWORD})
    assert approved_hr["hr_approved"] is True
    for bad in ({"base_url": "http://sap.example.com"}, {"base_url": "https://sap.example.com/sap"},
                {"sap_client": "1000"}, {"tables": ["adrc"]}):
        with pytest.raises(saved.SavedSourceError):
            saved.parse("sap_rfc", {**fields, **bad}, {"password": PASSWORD})


# gap T105: Test Connection, then a run: findings at the field's path, the column classifier,
# rows read again on the next run; no value, key or the password is stored.
def test_a_sap_rfc_job(sap, tmp_path, monkeypatch):
    monkeypatch.setattr(sap_rfc, "PAGE_ROWS", 2)
    sap.reverse_with = None  # stable order for the end-to-end identity persistence check
    job = Job.model_validate({"version": 1, "name": "erp", "source": {
        "kind": "sap_rfc", **source(sap), "mode": "full"}})
    assert probe_source(build_connector(job, None)) == {
        "status": "ok", "assets": 2, "more": False, "first_asset_read": "ok"}
    ring = tmp_path / "ring.json"
    ring.write_text(json.dumps({"active": "k1", "keys": {"k1": secrets.token_hex(32)}}))
    keyring = load_keyring(str(ring))
    assert isinstance(build_connector(job, keyring), SapRfcConnector)
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    store = Store(url)
    config = RunnerConfig(heartbeat_seconds=60, stale_after_seconds=120, claim_ttl_seconds=300)
    run = lambda: run_job(job, store=store, pipeline=Pipeline(), keyring=keyring,  # noqa: E731
                          settings=Settings(provider="none", ocr=False), config=config)
    original_iter = sap_rfc.RfcParts.__iter__
    interrupted = False

    def interrupt_after_first_page(parts):
        nonlocal interrupted
        for index, part in enumerate(original_iter(parts)):
            yield part
            if index == 0 and not interrupted:
                interrupted = True
                raise AssetReadError("sap_rfc_unreachable")

    monkeypatch.setattr(sap_rfc.RfcParts, "__iter__", interrupt_after_first_page)
    try:
        first = run()
        assert first.status == "partial"
        source_id = store.ensure_source(job.name, "sap_rfc")
        partial = next(a for a in store.assets_for_source(source_id) if a.locator == "KNA1")
        assert partial.coverage == "failed:sap_rfc_unreachable"
        before_restart = len(sap.reads())
        monkeypatch.setattr(sap_rfc.RfcParts, "__iter__", original_iter)
        second = run()
        assert second.status == "completed", second.summary
        restarted_calls = [params for _, params, _ in sap.reads()[before_restart:]
                           if params.get("QUERY_TABLE") == "KNA1"]
        assert restarted_calls and restarted_calls[0]["ROWSKIPS"] == "0"
        assets = {a.locator: a for a in store.assets_for_source(source_id)}
        assert assets["ADR6"].coverage == "partial:rfc_rowskips_no_snapshot"
        customer_findings = [finding for finding in store.findings_for_source(source_id)
                             if finding.asset_id == assets["KNA1"].id]
        assert customer_findings
        assert all(finding.record_identity_key_id and finding.record_identity_digest
                   for finding in customer_findings)
        assert len({finding.record_identity_digest for finding in customer_findings}) == 5
        assert assets["ADR6"].asset_metadata["read_in_parts"] == 3
        assert assets["ADR6"].asset_metadata["read_pages"] == 3
        assert assets["ADR6"].asset_metadata["rows_total"] == 4
        assert assets["ADR6"].asset_metadata["consistency"] == "best_effort"
        assert assets["KNA1"].coverage in {
            "partial:rfc_rowskips_no_snapshot_and_skipped_columns",
            "partial:rows_changed_during_read",
        }
        assert assets["KNA1"].asset_metadata["fields_skipped"]
        findings = store.findings_for_source(source_id)
        assert {f.structural_path for f in findings if f.entity == "EMAIL"} == {"sql/SMTP_ADDR"}
        assert assets["ADR6"].asset_metadata["column_labels"]["SMTP_ADDR"] == ["EMAIL"]
        third = run()
        assert third.summary["assets"].get("scanned") == 2  # rows are read every run
        with store.engine.connect() as conn:
            stored = repr([conn.execute(sa.select(t)).all() for t in store_mod.metadata.sorted_tables])
        for kept_out in ("x.person1@example.com", "Person1 Example", "1 Example Street",
                         "0000000001", PASSWORD):
            assert kept_out not in stored
    finally:
        store.close()
