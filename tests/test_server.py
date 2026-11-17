"""The production entry point (serve S1, D2, D3): the API and the built UI on one origin.
Invented values only."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_session import CSRF, KEY, make_client

import pii_app.api as api
from pii_app.server import (
    Server,
    ServerConfigError,
    api_path,
    check_ui_request,
    create_app,
    ui_hosts,
    ui_root,
)

HOSTS = frozenset({"testserver", "scan.example.com:8443"})
ORIGIN = {"Origin": "https://testserver"}
CASES = json.loads((Path(__file__).resolve().parents[1] / "web" / "src"
                    / "proxyGuard.cases.json").read_text())


@pytest.mark.parametrize("case", CASES["requests"], ids=lambda c: c["name"])
def test_the_browser_checks_match_the_vite_proxy(case):
    """serve S2: the cases proxyGuard.test.ts runs against the Vite proxy's guard."""
    hosts = frozenset(CASES["hosts"])
    assert check_ui_request(case["method"], case["headers"], hosts, CASES["scheme"]) == case["expect"]


@pytest.mark.parametrize("case", CASES["paths"], ids=lambda c: c["path"])
def test_api_paths_match_the_vite_proxy(case):
    """serve S2: which paths are the API, as apiPath in proxyGuard.ts."""
    assert api_path(case["path"]) == case["expect"]


@pytest.fixture
def dist(tmp_path):
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<!doctype html><div id=root></div>")
    (root / "assets" / "app-1a2b.js").write_text("console.log(1)")
    (root / "favicon.svg").write_text("<svg/>")
    (root / ".env").write_text("hidden")
    (tmp_path / "outside.txt").write_text("outside")
    return root


@pytest.fixture
def ui(dist):
    return TestClient(Server(api.app, dist.resolve(), HOSTS))


def test_pages_get_index_and_assets_are_cached_for_good(ui):
    for path in ("/", "/scans/abc", "/scans/abc/results"):
        response = ui.get(path)
        assert response.status_code == 200 and "id=root" in response.text
        assert response.headers["cache-control"] == "no-cache"
    asset = ui.get("/assets/app-1a2b.js")
    assert asset.status_code == 200
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert ui.get("/favicon.svg").headers["cache-control"] == "no-cache"


def test_a_missing_file_is_404_not_the_app(ui):
    assert ui.get("/assets/gone.js").status_code == 404
    assert ui.get("/assets").status_code == 404  # a folder is not a page


def test_nothing_outside_the_ui_folder_or_hidden_is_served(ui, dist):
    (dist / "link.txt").symlink_to(dist.parent / "outside.txt")
    (dist / "linked").symlink_to(dist.parent)
    for path in ("/.env", "/../outside.txt", "/%2e%2e/outside.txt", "/assets/..%2f..%2foutside.txt",
                 "/link.txt", "/linked/outside.txt", "/linked/dist/index.html"):
        response = ui.get(path)
        assert response.status_code == 404, path
        assert "outside" not in response.text and "hidden" not in response.text


def test_raw_paths_never_leave_the_ui_folder(dist):
    """The same rules on paths as the server receives them, with no client normalising."""
    server = Server(api.app, dist.resolve(), HOSTS)
    (dist / "linked").symlink_to(dist.parent)
    for path in ("/../outside.txt", "/assets/../../outside.txt", "/./index.html", "/.env",
                 "/assets\\..\\..\\outside.txt", "/index.html\x00.js", "/linked/outside.txt"):
        assert server.file(path) is None, path
    assert server.file("/assets/app-1a2b.js") == dist.resolve() / "assets" / "app-1a2b.js"
    assert server.file("//scans//abc") == dist.resolve() / "index.html"


def test_ui_files_are_read_only(ui):
    assert ui.post("/", headers=CSRF).status_code == 405
    assert ui.put("/assets/app-1a2b.js").status_code == 405


def test_api_paths_reach_the_api_and_lookalikes_do_not(ui):
    assert ui.get("/api/health").json()["status"] == "ok"
    assert ui.get("/health").json()["status"] == "ok"
    for path in ("/api", "/apiv1/health", "/api.json", "/docs", "/openapi.json"):
        response = ui.get(path)
        assert "status" not in response.text, path
    assert ui.get("/api").status_code == 404
    assert ui.get("/apiv1/health").json() == {"detail": "not_found"}


def test_an_unknown_host_is_refused_everywhere(ui):
    for path in ("/", "/assets/app-1a2b.js", "/api/health", "/v1/catalog"):
        response = ui.get(path, headers={"Host": "attacker.example"})
        assert response.status_code == 403, path
        assert response.json() == {"detail": "host_not_allowed"}
    assert ui.get("/", headers={"Host": "SCAN.example.com:8443"}).status_code == 200
    assert ui.get("/", headers={"Host": "scan.example.com"}).status_code == 403  # port differs


def test_signing_in_through_the_ui_path_runs_the_api_with_its_startup(monkeypatch, tmp_path, dist):
    """The API's lifespan runs behind the server: the store and keys are loaded."""
    with make_client(monkeypatch, tmp_path):  # sets the environment, migrates the store
        pass
    with TestClient(Server(api.app, dist.resolve(), HOSTS)) as client:
        signed = client.post("/api/v1/session", json={"api_key": KEY}, headers={**CSRF, **ORIGIN})
        assert signed.status_code == 200, signed.text
        assert client.get("/api/v1/session").json()["actor"] == "asha"
        assert client.get("/v1/session").json()["actor"] == "asha"


def test_settings_are_required_and_checked(monkeypatch, tmp_path, dist):
    with pytest.raises(ServerConfigError, match="ui_dir_missing"):
        ui_root(None)
    with pytest.raises(ServerConfigError, match="ui_dir_without_index"):
        ui_root(str(tmp_path))
    (tmp_path / "linked-index").mkdir()
    (tmp_path / "linked-index" / "index.html").symlink_to(dist / "index.html")
    with pytest.raises(ServerConfigError, match="ui_dir_without_index"):
        ui_root(str(tmp_path / "linked-index"))
    for empty in (None, "", " , "):
        with pytest.raises(ServerConfigError, match="ui_hosts_missing"):
            ui_hosts(empty)
    assert ui_hosts("Scan.Example.com, scan.example.com:8443") == {
        "scan.example.com", "scan.example.com:8443"}

    monkeypatch.setenv("PII_UI_DIR", str(dist))
    monkeypatch.setenv("PII_UI_HOSTS", "scan.example.com")
    monkeypatch.delenv("PII_UI_API_KEY", raising=False)
    assert isinstance(create_app(), Server)
    monkeypatch.delenv("PII_UI_HOSTS")
    with pytest.raises(ServerConfigError, match="ui_hosts_missing"):
        create_app()


def test_the_single_user_key_mode_is_refused(monkeypatch, dist):
    """serve D3: PII_UI_API_KEY is a Vite dev-server mode only."""
    monkeypatch.setenv("PII_UI_DIR", str(dist))
    monkeypatch.setenv("PII_UI_HOSTS", "scan.example.com")
    monkeypatch.setenv("PII_UI_API_KEY", "u" * 40)
    with pytest.raises(ServerConfigError, match="ui_api_key_not_allowed"):
        create_app()


def test_browser_writes_to_the_api_need_our_https_origin_and_header(ui):
    """serve S2: the checks run on /api in front of the API, with this server's scheme."""
    body = {"api_key": KEY}
    assert ui.post("/api/v1/session", json=body, headers=CSRF).json() == {"detail": "origin_required"}
    for origin in ("http://testserver", "https://evil.example", "null"):
        refused = ui.post("/api/v1/session", json=body, headers={**CSRF, "Origin": origin})
        assert refused.json() == {"detail": "origin_not_allowed"}, origin
    assert ui.post("/api/v1/session", json=body, headers=ORIGIN).json() == {
        "detail": "csrf_header_required"}
    cross = ui.get("/api/health", headers={"Sec-Fetch-Site": "cross-site"})
    assert cross.status_code == 403 and cross.json() == {"detail": "cross_site_request"}


def test_a_browser_cannot_use_an_api_key_through_the_ui_path(monkeypatch, tmp_path, dist):
    """serve S2: on /api a browser is known by its session; X-API-Key is dropped, as the
    Vite proxy drops it. API-key clients use /v1."""
    with make_client(monkeypatch, tmp_path):
        pass
    with TestClient(Server(api.app, dist.resolve(), HOSTS)) as client:
        assert client.get("/api/v1/catalog", headers={"X-API-Key": KEY}).status_code == 401
        assert client.get("/v1/catalog", headers={"X-API-Key": KEY}).status_code == 200
