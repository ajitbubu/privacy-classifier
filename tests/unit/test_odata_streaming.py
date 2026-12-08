"""Large synthetic OData stream qualification: bounded page lookahead, no entity-sized list."""

import tracemalloc
from urllib.parse import parse_qs, parse_qsl, urlsplit

import pytest

from pii_app.connectors import odata
from pii_app.connectors.base import AssetReadError
from pii_app.connectors.http import Http, HttpStatus
from pii_app.connectors.odata import ODataParts, ODataService


def test_odata_v4_service_document_and_opaque_continuation(monkeypatch):
    http = Http({})
    service = ODataService("https://sap.example/odata", http=http,
                           authorization=lambda _renew: "Bearer token", version="v4",
                           query={"sap-client": "100"})
    requests = []

    def response(url):
        requests.append(url)
        path = urlsplit(url).path
        query = parse_qs(urlsplit(url).query)
        if "$skiptoken" in query:
            return {"value": [{"ID": 2}]}
        if path.rstrip("/").endswith("/odata"):
            if "$top" not in query:
                return {"@odata.context": "../$metadata", "value": [
                    {"name": "People", "kind": "EntitySet", "url": "People"},
                    {"name": "PeopleView", "kind": "Singleton", "url": "PeopleView"},
                ]}
        return {"value": [{"ID": 1}],
                "@odata.nextLink": "https://sap.example/odata/People?%24skiptoken=opaque&sap-client=100"}

    monkeypatch.setattr(service, "get_json", response)
    assert service.entity_sets() == ["People"]
    pages = list(service.page_stream("People", None, 1, order_by=["ID"]))
    assert [page[0][0]["ID"] for page in pages] == [1, 2]
    query = parse_qs(urlsplit(requests[1]).query)
    assert "$format" not in query
    assert query["$orderby"] == ["ID"]
    # A V4 nextLink is opaque and is used exactly as the service supplied it.
    resumed = requests[-1]
    assert resumed == "https://sap.example/odata/People?%24skiptoken=opaque&sap-client=100"
    assert parse_qs(urlsplit(resumed).query)["$skiptoken"] == ["opaque"]
    assert parse_qs(urlsplit(resumed).query)["sap-client"] == ["100"]


def test_odata_v4_request_sends_protocol_version_headers(monkeypatch):
    http = Http({})
    service = ODataService("https://sap.example/odata", http=http,
                           authorization=lambda _renew: "Bearer token", version="v4")
    captured = {}

    def send(request):
        captured.update(request.header_items())
        return b"{}"

    monkeypatch.setattr(http, "send", send)
    assert service._send("https://sap.example/odata/People", "application/json") == b"{}"
    assert captured["Odata-version"] == "4.0"
    assert captured["Odata-maxversion"] == "4.0"


def test_odata_v4_rejects_cross_origin_continuations(monkeypatch):
    service = ODataService("https://sap.example/odata", http=Http({}),
                           authorization=lambda _renew: "Bearer token", version="v4")
    monkeypatch.setattr(service, "get_json", lambda _url: {
        "value": [{"ID": 1}], "@odata.nextLink": "https://attacker.example/steal"})
    with pytest.raises(AssetReadError, match="next_link_unexpected"):
        list(service.pages("People", None, 1, order_by=["ID"]))


def test_large_odata_entity_streams_with_bounded_page_lookahead(monkeypatch):
    monkeypatch.setattr(odata, "PAGE", 100)
    monkeypatch.setattr(odata, "MAX_CELLS", 10_000)

    def measure(total):
        class Service:
            produced = 0

            def page_stream(self, _name, _want, _width, *, page_size, start_url=None,
                            order_by=None):
                assert page_size == 100 and start_url is None
                assert order_by == ["ID"]
                for offset in range(0, total, page_size):
                    end = min(offset + page_size, total)
                    records = [{"ID": row, "EMAIL": f"person{row}@example.test"}
                               for row in range(offset, end)]
                    self.produced += 1
                    yield records, f"cursor-{end}" if end < total else None

        service = Service()
        parts = ODataParts(
            service=service, name="People", columns=["ID", "EMAIL"], total=total,
            extra={}, mask=lambda value: value, retention_rules=[], now_ms=0,
            key_columns=["ID"],
        )
        consumed_pages = consumed_rows = max_page_lookahead = 0
        tracemalloc.start()
        for part in parts:
            consumed_pages += 1
            consumed_rows += part.extra["rows_read"]
            max_page_lookahead = max(max_page_lookahead, service.produced - consumed_pages)
            assert part.extra["rows_read"] <= 100
        peak_bytes = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        assert consumed_rows == total
        assert consumed_pages == total // 100
        # ODataParts reads one page ahead only to determine whether the current part is final.
        assert max_page_lookahead <= 1
        return peak_bytes

    small_peak = measure(2_000)
    large_peak = measure(20_000)
    # A 10x larger entity should not create an entity-sized in-memory representation. Allow
    # 512 KiB noise for allocator and interpreter variation while bounding page processing.
    assert large_peak <= small_peak * 1.5 + 512 * 1024


ROOT = "https://sap.example/sap/opu/odata/sap/API"


class _ServerPaged(ODataService):
    """Six records, two a page, by the server's own $skiptoken links; failures on request."""

    def __init__(self, fail=None):
        super().__init__(ROOT, http=Http({}), authorization=lambda _renew: "Basic x")
        self.records = [{"ID": str(i), "EMAIL": f"person{i}@example.test"} for i in range(6)]
        self.asked = []
        self.fail = fail or {}  # request number -> HTTP status

    def _page(self, url):
        self.asked.append(url)
        if len(self.asked) in self.fail:
            raise HttpStatus(self.fail[len(self.asked)])
        query = dict(parse_qsl(urlsplit(url).query))
        start = int(query.get("$skiptoken") or query.get("$skip") or 0)
        page = self.records[start:start + 2]
        following = f"{ROOT}/Set?$skiptoken={start + 2}" if start + 2 < len(self.records) else None
        return page, following


# sap R6: a cursor resumed from the server's link ($skiptoken, no $skip) stays on server paging.
# Its full last page with no link ends the read; it used to go on by $skip from 2 and read rows
# 2-5 again.
def test_a_resumed_server_cursor_never_falls_back_to_skip():
    service = _ServerPaged()
    pages = list(service.page_stream("Set", page_size=2,
                                     start_url=f"{ROOT}/Set?$skiptoken=4&$format=json"))
    assert [[r["ID"] for r in page] for page, _ in pages] == [["4", "5"]]
    assert len(service.asked) == 1


def _parts(service, checkpoint, start_part=1):
    return ODataParts(service=service, name="Set", columns=["ID", "EMAIL"], total=None,
                      extra={}, mask=lambda value: value, retention_rules=[], now_ms=0,
                      checkpoint=checkpoint, start_part=start_part, stats={})


# sap R9: only the saved cursor's own refusal (an expired cursor) restarts the entity from page
# one. A 404 on a later page of the resumed read is that read's failure, not a silent restart.
def test_a_failure_after_the_resumed_cursor_answered_is_not_a_restart():
    service = _ServerPaged(fail={2: 404})
    parts = _parts(service, f"{ROOT}/Set?$skiptoken=2&$format=json")
    with pytest.raises(AssetReadError, match="asset_vanished"):
        list(parts)
    assert not parts.restarted and parts.stats == {}
    assert len(service.asked) == 2  # the cursor's page, then the failed one; never page one


def test_a_refused_saved_cursor_restarts_from_page_one():
    service = _ServerPaged(fail={1: 410})
    parts = _parts(service, f"{ROOT}/Set?$skiptoken=2&$format=json")
    read = [row for part in parts for row in part.documents]
    assert parts.restarted and parts.stats == {"cursor_expired_restarts": 1}
    assert read and "$skiptoken" not in service.asked[1]  # page one again
    assert len(service.asked) == 4  # the refused cursor, then pages 1-3
