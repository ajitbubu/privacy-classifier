"""The production entry point (serve S1-S4, D2, D3): the API and the built UI on one origin.
Invented values only."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from test_session import CSRF, KEY, make_client

import pii_app.api as api
from pii_app.server import (
    CSP,
    Server,
    ServerConfigError,
    api_path,
    check_ui_request,
    create_app,
    ui_hosts,
    ui_root,
)

HOSTS = frozenset({"testserver", "scan.example.com:8443"})
HTTPS = "https://testserver"
ORIGIN = {"Origin": HTTPS}
CASES = json.loads((Path(__file__).resolve().parents[2] / "web" / "src"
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
    return TestClient(Server(api.app, dist.resolve(), HOSTS), base_url=HTTPS)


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
    with TestClient(Server(api.app, dist.resolve(), HOSTS), base_url=HTTPS) as client:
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
    with TestClient(Server(api.app, dist.resolve(), HOSTS), base_url=HTTPS) as client:
        assert client.get("/api/v1/catalog", headers={"X-API-Key": KEY}).status_code == 401
        assert client.get("/v1/catalog", headers={"X-API-Key": KEY}).status_code == 200


def test_plain_http_is_refused_and_https_gets_hsts(dist):
    """serve S3: nothing is served over plain http, so no session cookie ever travels
    in clear; every https response says so for a year (HSTS)."""
    plain = TestClient(Server(api.app, dist.resolve(), HOSTS))
    for path in ("/", "/assets/app-1a2b.js", "/api/health", "/health", "/v1/catalog"):
        response = plain.get(path)
        assert response.status_code == 403, path
        assert response.json() == {"detail": "https_required"}
        assert "strict-transport-security" not in response.headers
    secure = TestClient(Server(api.app, dist.resolve(), HOSTS), base_url=HTTPS)
    for path in ("/", "/assets/app-1a2b.js", "/api/health", "/health", "/nope.js", "/apiv1"):
        assert secure.get(path).headers["strict-transport-security"] == "max-age=31536000", path
    refused = secure.get("/", headers={"Host": "attacker.example"})
    assert refused.headers["strict-transport-security"] == "max-age=31536000"


def test_the_session_cookie_is_secure_over_https(monkeypatch, tmp_path, dist):
    """serve S3: the API marks the cookie Secure from the request's scheme."""
    with make_client(monkeypatch, tmp_path):
        pass
    with TestClient(Server(api.app, dist.resolve(), HOSTS), base_url=HTTPS) as client:
        signed = client.post("/api/v1/session", json={"api_key": KEY}, headers={**CSRF, **ORIGIN})
        assert signed.status_code == 200
        assert "secure" in signed.headers["set-cookie"].lower()


def test_https_from_a_trusted_proxy_only(monkeypatch, tmp_path, dist):
    """serve S3, D1: behind a TLS proxy the scheme comes from X-Forwarded-Proto, which
    uvicorn believes only from --forwarded-allow-ips."""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    with make_client(monkeypatch, tmp_path):
        pass
    app = ProxyHeadersMiddleware(Server(api.app, dist.resolve(), HOSTS), trusted_hosts="10.1.1.1")
    proto = {"X-Forwarded-Proto": "https"}
    with TestClient(app, client=("10.1.1.1", 50000)) as proxied:
        signed = proxied.post("/api/v1/session", json={"api_key": KEY},
                              headers={**CSRF, **ORIGIN, **proto})
        assert signed.status_code == 200, signed.text
        assert "secure" in signed.headers["set-cookie"].lower()
        assert proxied.get("/", headers=proto).headers["strict-transport-security"]
    with TestClient(app, client=("198.51.100.9", 50000)) as direct:
        assert direct.get("/", headers=proto).json() == {"detail": "https_required"}


def test_plain_http_only_when_asked_for(monkeypatch, tmp_path, dist):
    """serve S3: PII_UI_ALLOW_HTTP=1, for a trial on one machine: http works, the Origin
    must then be http, and the cookie is not Secure (it could not be sent back)."""
    with make_client(monkeypatch, tmp_path):
        pass
    server = Server(api.app, dist.resolve(), HOSTS, allow_http=True)
    with TestClient(server) as client:
        assert client.get("/").status_code == 200
        assert "strict-transport-security" not in client.get("/").headers
        wrong = client.post("/api/v1/session", json={"api_key": KEY}, headers={**CSRF, **ORIGIN})
        assert wrong.json() == {"detail": "origin_not_allowed"}
        signed = client.post("/api/v1/session", json={"api_key": KEY},
                             headers={**CSRF, "Origin": "http://testserver"})
        assert signed.status_code == 200
        assert "secure" not in signed.headers["set-cookie"].lower()

    monkeypatch.setenv("PII_UI_DIR", str(dist))
    monkeypatch.setenv("PII_UI_HOSTS", "scan.example.com")
    monkeypatch.delenv("PII_UI_API_KEY", raising=False)
    monkeypatch.delenv("PII_UI_ALLOW_HTTP", raising=False)
    assert create_app().allow_http is False
    monkeypatch.setenv("PII_UI_ALLOW_HTTP", "1")
    assert create_app().allow_http is True


def test_every_response_runs_only_our_scripts_and_cannot_be_framed(ui):
    """serve S4: a strict CSP, no framing, nosniff and no Referer on pages, assets, API
    answers and refusals alike; each header once, with our value."""
    for path, host in (("/", None), ("/scans/abc", None), ("/assets/app-1a2b.js", None),
                       ("/api/health", None), ("/health", None), ("/nope.js", None),
                       ("/", "attacker.example")):
        response = ui.get(path, headers={"Host": host} if host else {})
        csp = response.headers.get_list("content-security-policy")
        assert csp == [CSP], path
        assert "script-src 'self';" in CSP and "frame-ancestors 'none'" in CSP
        assert "unsafe-eval" not in CSP and "script-src 'self' 'unsafe-inline'" not in CSP
        # web W40: page pictures made by our script (blob:), never data: or another host
        assert "img-src 'self' blob:;" in CSP and "data:" not in CSP
        assert response.headers.get_list("x-frame-options") == ["DENY"], path
        assert response.headers.get_list("x-content-type-options") == ["nosniff"], path
        assert response.headers.get_list("referrer-policy") == ["no-referrer"], path


def test_api_answers_are_never_cached(ui, dist):
    """serve S4: no-store on /api and /v1, even if the API set something else."""
    async def cacheable(scope, receive, send):
        await JSONResponse({"ok": True}, headers={"Cache-Control": "public, max-age=600"})(
            scope, receive, send)
    client = TestClient(Server(cacheable, dist.resolve(), HOSTS), base_url=HTTPS)
    for path in ("/api/v1/catalog", "/v1/catalog", "/health"):
        assert client.get(path).headers.get_list("cache-control") == ["no-store"], path
    assert ui.get("/api/health").headers.get_list("cache-control") == ["no-store"]
    assert client.get("/").headers["cache-control"] == "no-cache"


CHECK_BUNDLE = Path(__file__).resolve().parents[2] / "scripts" / "check-bundle.mjs"
BUNDLE_KEY = "invented-bundle-check-key-0123456789abcdef"


@pytest.mark.skipif(shutil.which("node") is None, reason="needs node")
@pytest.mark.parametrize(("page", "passes"), [
    ('<script type="module" crossorigin src="/assets/i.js"></script>', True),
    ('<script type="module">import "/assets/i.js"</script>', False),
    ('<script src="/assets/i.js">alert(1)</script>', False),
    ("<SCRIPT>alert(1)</SCRIPT>", False),
    ('<img src="/favicon.svg" onerror="alert(1)">', False),
    ('<a href="javascript:alert(1)">x</a>', False),
])
def test_the_bundle_check_refuses_inline_script(tmp_path, page, passes):
    """serve S4: npm run check:bundle fails a build the CSP would break."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text(f"<!doctype html><head>{page}</head><div id=root></div>")
    (tmp_path / "assets" / "i.js").write_text("console.log(1)")
    result = subprocess.run(["node", str(CHECK_BUNDLE), str(tmp_path)], capture_output=True,
                            text=True, env={**os.environ, "PII_UI_API_KEY": BUNDLE_KEY})
    assert (result.returncode == 0) == passes, result.stderr
    if not passes:
        assert "inline script" in result.stderr


def _self_signed(directory: Path) -> tuple[Path, Path]:
    """A throwaway certificate for 127.0.0.1, for this test only."""
    import datetime
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=1))
            .not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .sign(key, hashes.SHA256()))
    cert_file, key_file = directory / "cert.pem", directory / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                                           serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    return cert_file, key_file


def test_uvicorn_serves_it_over_tls(tmp_path, dist):
    """serve S3, D1: for a small install uvicorn ends TLS itself; the command in the
    module docstring, with a certificate, serves the UI and the API over https."""
    import os
    import socket
    import ssl
    import subprocess
    import sys
    import time

    import httpx

    cert, key = _self_signed(tmp_path)
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {**os.environ, "PII_UI_DIR": str(dist), "PII_UI_HOSTS": f"127.0.0.1:{port}",
           "PII_NER_PROVIDER": "none"}
    for name in ("PII_UI_API_KEY", "PII_UI_ALLOW_HTTP", "PII_STORE_URL", "PII_API_KEYS_FILE"):
        env.pop(name, None)
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "pii_app.server:create_app", "--factory",
         "--host", "127.0.0.1", "--port", str(port), "--no-access-log",
         "--ssl-certfile", str(cert), "--ssl-keyfile", str(key)],
        env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        with httpx.Client(base_url=f"https://127.0.0.1:{port}", verify=ssl.create_default_context(cafile=str(cert))) as client:
            for _ in range(100):
                try:
                    page = client.get("/scans/1")
                    break
                except httpx.ConnectError:
                    assert server.poll() is None, server.stderr.read().decode()[-500:]
                    time.sleep(0.1)
            assert page.status_code == 200 and "id=root" in page.text
            assert page.headers["strict-transport-security"] == "max-age=31536000"
            assert client.get("/api/health").json()["status"] == "ok"
        with pytest.raises(httpx.ConnectError):  # no certificate to trust: refused
            httpx.get(f"https://127.0.0.1:{port}/")
    finally:
        server.terminate()
        server.wait(timeout=10)
