"""Signing in to a source in the browser (web W43c): OAuth 2.0 authorization code with PKCE,
against a local fake of Salesforce's token and userinfo endpoints. Synthetic values only."""

import base64
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
from test_folder_sources import _client, as_  # noqa: F401
from test_saved_sources import _fake, _source_client  # noqa: F401

from pii_app.jobs import saved
from pii_app.jobs.oauth import GRANT_SECONDS, PENDING_SECONDS, SignInError, SignIns, check_redirect

CALLBACK = "http://127.0.0.1:5199/oauth/callback"
SECRET = "s3cret-not-real"
REFRESH = "rt-not-real"
ACCESS = "at-not-real"


class FakeSalesforce:
    """The token endpoint (authorization_code, with PKCE) and userinfo, on 127.0.0.1."""

    def __init__(self):
        self.challenge = None  # read by the test from the authorize URL
        self.no_refresh = False
        self.posts = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _json(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                body = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                outer.posts.append(body)
                verifier = body.get("code_verifier", [""])[0]
                made = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                if (self.path != "/services/oauth2/token"
                        or body.get("grant_type") != ["authorization_code"]
                        or body.get("code") != ["good-code"]
                        or body.get("client_secret") != [SECRET]
                        or body.get("redirect_uri") != [CALLBACK]
                        or made.decode().rstrip("=") != outer.challenge):
                    return self._json(400, {"error": "invalid_grant"})
                answer = {"access_token": ACCESS, "instance_url": f"http://127.0.0.1:{outer.port}"}
                if not outer.no_refresh:
                    answer["refresh_token"] = REFRESH
                self._json(200, answer)

            def do_GET(self):
                if self.path == "/services/oauth2/userinfo" and \
                        self.headers.get("Authorization") == f"Bearer {ACCESS}":
                    return self._json(200, {"preferred_username": "integration@acme.example"})
                self._json(401, {})

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_port
        self.url = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def sf():
    fake = FakeSalesforce()
    yield fake
    fake.server.shutdown()


def _start(sign_ins, sf, actor="admin-person", **kw):
    started = sign_ins.start(kind="salesforce", actor=actor, base_url=sf.url,
                             client_id="3MVG-key", client_secret=SECRET,
                             redirect_uri=CALLBACK, scopes=("api", "refresh_token"), **kw)
    query = parse_qs(urlsplit(started["authorize_url"]).query)
    sf.challenge = query["code_challenge"][0]
    return started, query


# web W43c: the provider's page asks for the method's scopes with a PKCE challenge and a random
# state; the code is exchanged with the verifier and the secret, which never left the server.
def test_a_sign_in_runs_start_to_finish(sf):
    sign_ins = SignIns()
    started, query = _start(sign_ins, sf)
    assert started["authorize_url"].startswith(f"{sf.url}/services/oauth2/authorize?")
    assert query["scope"] == ["api refresh_token"] and query["code_challenge_method"] == ["S256"]
    assert query["redirect_uri"] == [CALLBACK] and query["state"] == [started["state"]]
    assert SECRET not in started["authorize_url"]
    assert sign_ins.status(started["state"], "admin-person") == {"done": False}
    done = sign_ins.finish(state=started["state"], actor="admin-person", code="good-code")
    assert done == {"done": True, "ok": True, "username": "integration@acme.example"}
    assert REFRESH not in json.dumps(done)
    token, user = sign_ins.take(started["state"], actor="admin-person", kind="salesforce",
                                base_url=sf.url, client_id="3MVG-key", use_up=False)
    assert (token, user) == (REFRESH, "integration@acme.example")
    sign_ins.take(started["state"], actor="admin-person", kind="salesforce", base_url=sf.url,
                  client_id="3MVG-key", use_up=True)
    with pytest.raises(SignInError, match="oauth_state_unknown"):  # used up by the save
        sign_ins.take(started["state"], actor="admin-person", kind="salesforce",
                      base_url=sf.url, client_id="3MVG-key", use_up=True)


# web W43c: a state is one person's, finished once, for one app and host, and expires.
def test_a_sign_in_is_one_persons_once_and_briefly(sf):
    now = [0.0]
    sign_ins = SignIns(clock=lambda: now[0])
    started, _ = _start(sign_ins, sf)
    with pytest.raises(SignInError, match="oauth_state_unknown"):
        sign_ins.finish(state=started["state"], actor="someone-else", code="good-code")
    sign_ins.finish(state=started["state"], actor="admin-person", code="good-code")
    with pytest.raises(SignInError, match="oauth_already_finished"):
        sign_ins.finish(state=started["state"], actor="admin-person", code="good-code")
    with pytest.raises(SignInError, match="oauth_grant_unusable"):  # another app
        sign_ins.take(started["state"], actor="admin-person", kind="salesforce",
                      base_url=sf.url, client_id="another-app", use_up=False)
    now[0] += GRANT_SECONDS + 1
    with pytest.raises(SignInError, match="oauth_state_unknown"):
        sign_ins.status(started["state"], "admin-person")
    late, _ = _start(sign_ins, sf)
    now[0] += PENDING_SECONDS + 1
    with pytest.raises(SignInError, match="oauth_state_unknown"):
        sign_ins.finish(state=late["state"], actor="admin-person", code="good-code")


@pytest.mark.parametrize("code, error, no_refresh, expect", [
    (None, "access_denied", False, "oauth_denied"),
    ("bad-code", None, False, "oauth_exchange_failed"),
    ("good-code", None, True, "oauth_no_refresh_token"),
])
def test_a_failed_sign_in_says_why_with_a_code(sf, code, error, no_refresh, expect):
    sf.no_refresh = no_refresh
    sign_ins = SignIns()
    started, _ = _start(sign_ins, sf)
    done = sign_ins.finish(state=started["state"], actor="admin-person", code=code, error=error)
    assert done == {"done": True, "ok": False, "code": expect}
    with pytest.raises(SignInError, match="oauth_grant_unusable"):
        sign_ins.take(started["state"], actor="admin-person", kind="salesforce",
                      base_url=sf.url, client_id="3MVG-key", use_up=True)


@pytest.mark.parametrize("uri", [
    "http://app.example/oauth/callback",          # plain http off this machine
    "https://app.example/oauth/other",
    "https://app.example/oauth/callback?x=1",
    "https://user@app.example/oauth/callback",
    "javascript:alert(1)",
])
def test_the_callback_must_be_this_apps_page(uri):
    with pytest.raises(SignInError, match="oauth_redirect_invalid"):
        check_redirect(uri)
    assert check_redirect("https://scanner.corp.example/oauth/callback")


# web W43c: through the API: an admin starts, the callback page finishes, the panel saves with
# the grant; the token is sealed with the source, never returned, and the grant is used up.
def test_the_api_saves_a_signed_in_source(monkeypatch, tmp_path):
    from pii_app.jobs import oauth

    org = "https://acme.my.salesforce.com"  # a saved source's login URL is https only
    exchanged = []

    def exchange(self, item, code):  # the exchange itself is tested above, against the fake
        exchanged.append((item.base_url, item.client_secret, item.redirect_uri, code))
        return REFRESH, "integration@acme.example"

    monkeypatch.setattr(oauth.SignIns, "_exchange", exchange)
    settings = {"login_url": org, "client_id": "3MVG-key", "auth_method": "web_server"}
    with _source_client(monkeypatch, tmp_path) as client:
        method = next(m for k in client.get("/v1/source-forms", headers=as_("admin")).json()["kinds"]
                      if k["kind"] == "salesforce" for m in k["methods"] if m["id"] == "web_server")
        assert method["sign_in"] == "salesforce" and method["scopes"] == ["api", "refresh_token"]
        body = {"kind": "salesforce", "settings": settings, "credentials": {"client_secret": SECRET},
                "redirect_uri": CALLBACK}
        assert client.post("/v1/oauth/sign-ins", headers=as_("reviewer"), json=body).status_code == 403
        started = client.post("/v1/oauth/sign-ins", headers=as_("admin"), json=body)
        assert started.status_code == 200, started.text
        state = started.json()["state"]
        assert started.json()["authorize_url"].startswith(f"{org}/services/oauth2/authorize?")
        no_csrf = {"X-API-Key": as_("admin")["X-API-Key"]}
        assert client.post(f"/v1/oauth/sign-ins/{state}/finish", headers=no_csrf,
                           json={"code": "good-code"}).status_code == 403
        finished = client.post(f"/v1/oauth/sign-ins/{state}/finish", headers=as_("admin"),
                               json={"code": "good-code"})
        assert finished.json() == {"done": True, "ok": True, "username": "integration@acme.example"}
        assert exchanged == [(org, SECRET, CALLBACK, "good-code")]
        assert client.get(f"/v1/oauth/sign-ins/{state}", headers=as_("admin")).json()["ok"] is True
        saved_body = {"name": "sf-org", "kind": "salesforce", "interval_minutes": 1440,
                      "settings": {**settings, "signed_in_as": "forged@example.com"},
                      "credentials": {"client_secret": SECRET, "refresh_token": f"grant:{state}"}}
        created = client.post("/v1/saved-sources", headers=as_("admin"), json=saved_body)
        assert created.status_code == 201, created.text
        view = created.json()
        assert view["settings"]["signed_in_as"] == "integration@acme.example"  # the server's
        assert view["credentials"]["set"] is True and REFRESH not in created.text
        again = client.post("/v1/saved-sources", headers=as_("admin"),
                            json={**saved_body, "name": "sf-org-2"})
        assert again.status_code == 422 and again.json()["detail"] == "oauth_state_unknown"
        row = client.app.state.store.saved_source("sf-org")
        stored = saved.unseal(client.app.state.source_key, "sf-org", "salesforce", row["credentials"])
        assert stored == {"client_secret": SECRET, "refresh_token": REFRESH}
        source, secrets = saved._source("salesforce", dict(row["settings"]), stored)
        assert secrets == {"client_secret_secret": SECRET, "refresh_token_secret": REFRESH}


# web W43c: the app-only method never sends a refresh token, even one stored earlier.
def test_client_credentials_never_send_a_stored_refresh_token():
    form = {"login_url": "https://acme.my.salesforce.com", "client_id": "k", "include": None,
            "exclude": [], "mode": "sampled", "sample_rows": 10, "auth_method": "client_credentials"}
    _, secrets = saved._source("salesforce", form, {"client_secret": SECRET, "refresh_token": REFRESH})
    assert secrets == {"client_secret_secret": SECRET}


class FakeMicrosoft:
    """The tenant's token endpoint (v2.0: the scopes named again on the exchange) and Graph's /me."""

    def __init__(self):
        self.challenge, self.posts = None, []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def _json(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                body = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                outer.posts.append(body)
                verifier = body.get("code_verifier", [""])[0]
                made = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
                if (self.path != "/contoso/oauth2/v2.0/token" or body.get("code") != ["good-code"]
                        or body.get("scope") != ["offline_access User.Read Files.Read.All"]
                        or made.decode().rstrip("=") != outer.challenge):
                    return self._json(400, {"error": "invalid_grant"})
                self._json(200, {"access_token": ACCESS, "refresh_token": REFRESH})

            def do_GET(self):
                if self.path.startswith("/v1.0/me") and \
                        self.headers.get("Authorization") == f"Bearer {ACCESS}":
                    return self._json(200, {"userPrincipalName": "alex@contoso.example"})
                self._json(401, {})

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


# web W43c: Microsoft (SharePoint Online, OneDrive): the tenant's own sign-in, the delegated
# scopes asked for and named again on the exchange, and the user's name from Graph's /me.
def test_a_microsoft_sign_in(monkeypatch):
    import dataclasses

    from pii_app.jobs import oauth

    ms = FakeMicrosoft()
    try:
        monkeypatch.setitem(oauth.PROVIDERS, "microsoft", dataclasses.replace(
            oauth.PROVIDERS["microsoft"], userinfo="https://graph.example/v1.0/me"))
        real = oauth.Http.send

        def send(self, request):  # Graph's host is https; the fake listens here
            request.full_url = request.full_url.replace("https://graph.example", ms.url)
            return real(self, request)

        monkeypatch.setattr(oauth.Http, "send", send)
        assert oauth.sign_in_base("onedrive", {"tenant_id": "contoso.onmicrosoft.com"}) == \
            "https://login.microsoftonline.com/contoso.onmicrosoft.com"
        sign_ins = SignIns()
        started = sign_ins.start(kind="onedrive", actor="admin-person", base_url=f"{ms.url}/contoso",
                                 client_id="app-1", client_secret=SECRET, redirect_uri=CALLBACK,
                                 scopes=("offline_access", "User.Read", "Files.Read.All"))
        parts = urlsplit(started["authorize_url"])
        query = parse_qs(parts.query)
        assert parts.path == "/contoso/oauth2/v2.0/authorize" and query["prompt"] == ["select_account"]
        assert query["scope"] == ["offline_access User.Read Files.Read.All"]
        ms.challenge = query["code_challenge"][0]
        done = sign_ins.finish(state=started["state"], actor="admin-person", code="good-code")
        assert done == {"done": True, "ok": True, "username": "alex@contoso.example"}
    finally:
        ms.server.shutdown()


# web W43c: a OneDrive saved with a Microsoft sign-in; its tenant's sign-in page is the one asked.
def test_the_api_saves_a_signed_in_onedrive(monkeypatch, tmp_path):
    from pii_app.jobs import oauth

    monkeypatch.setattr(oauth.SignIns, "_exchange", lambda self, item, code: (REFRESH, "alex@contoso.example"))
    settings = {"tenant_id": "contoso.onmicrosoft.com", "client_id": "app-1", "user": "alex@contoso.example",
                "auth_method": "sign_in"}
    with _source_client(monkeypatch, tmp_path) as client:
        started = client.post("/v1/oauth/sign-ins", headers=as_("admin"), json={
            "kind": "onedrive", "settings": settings, "credentials": {"client_secret": SECRET},
            "redirect_uri": CALLBACK})
        assert started.status_code == 200, started.text
        assert started.json()["authorize_url"].startswith(
            "https://login.microsoftonline.com/contoso.onmicrosoft.com/oauth2/v2.0/authorize?")
        state = started.json()["state"]
        client.post(f"/v1/oauth/sign-ins/{state}/finish", headers=as_("admin"), json={"code": "c"})
        created = client.post("/v1/saved-sources", headers=as_("admin"), json={
            "name": "alex-drive", "kind": "onedrive", "interval_minutes": 1440, "settings": settings,
            "credentials": {"client_secret": SECRET, "refresh_token": f"grant:{state}"}})
        assert created.status_code == 201, created.text
        assert created.json()["settings"]["signed_in_as"] == "alex@contoso.example"
        row = client.app.state.store.saved_source("alex-drive")
        stored = saved.unseal(client.app.state.source_key, "alex-drive", "onedrive", row["credentials"])
        _, secrets = saved._source("onedrive", dict(row["settings"]), stored)
        assert secrets == {"client_secret_secret": SECRET, "refresh_token_secret": REFRESH}


# web W44 (decided 2026-11-24): Microsoft 365 Mail signed in as a person: the scopes read that
# person's mailbox and the shared ones they may open; the job reads as them (the refresh token),
# and the app-only method is still the default for a source saved without one.
def test_the_api_saves_a_signed_in_m365_mail(monkeypatch, tmp_path):
    from urllib.parse import parse_qs, urlparse

    from pii_app.jobs import oauth

    monkeypatch.setattr(oauth.SignIns, "_exchange", lambda self, item, code: (REFRESH, "alex@contoso.example"))
    settings = {"tenant_id": "contoso.onmicrosoft.com", "client_id": "app-1", "auth_method": "sign_in",
                "mailboxes": ["alex@contoso.example", "hr@contoso.example"]}
    with _source_client(monkeypatch, tmp_path) as client:
        forms = client.get("/v1/source-forms", headers=as_("admin")).json()["kinds"]
        [mail] = [f for f in forms if f["kind"] == "m365mail"]
        assert [m["id"] for m in mail["methods"]] == ["client_secret", "sign_in"]
        started = client.post("/v1/oauth/sign-ins", headers=as_("admin"), json={
            "kind": "m365mail", "settings": settings, "credentials": {"client_secret": SECRET},
            "redirect_uri": CALLBACK})
        assert started.status_code == 200, started.text
        url = started.json()["authorize_url"]
        assert url.startswith("https://login.microsoftonline.com/contoso.onmicrosoft.com/oauth2/v2.0/authorize?")
        assert parse_qs(urlparse(url).query)["scope"] == ["offline_access User.Read Mail.Read Mail.Read.Shared"]
        state = started.json()["state"]
        client.post(f"/v1/oauth/sign-ins/{state}/finish", headers=as_("admin"), json={"code": "c"})
        created = client.post("/v1/saved-sources", headers=as_("admin"), json={
            "name": "alex-mail", "kind": "m365mail", "interval_minutes": 1440, "settings": settings,
            "credentials": {"client_secret": SECRET, "refresh_token": f"grant:{state}"}})
        assert created.status_code == 201, created.text
        assert created.json()["settings"]["signed_in_as"] == "alex@contoso.example"
        row = client.app.state.store.saved_source("alex-mail")
        stored = saved.unseal(client.app.state.source_key, "alex-mail", "m365mail", row["credentials"])
        source, secrets = saved._source("m365mail", dict(row["settings"]), stored)
        assert secrets == {"client_secret_secret": SECRET, "refresh_token_secret": REFRESH}
        assert source["mailboxes"] == ["alex@contoso.example", "hr@contoso.example"]
    app_only = {"tenant_id": "t", "client_id": "c", "mailboxes": ["a@b.example"], "since_days": None}
    assert saved._source("m365mail", app_only, {"client_secret": SECRET})[1] == {"client_secret_secret": SECRET}


# web W43c: Google: its sign-in and token hosts differ; a refresh token needs access_type=offline
# and consent asked; the user's email from OpenID Connect's userinfo.
def test_a_google_sign_in(monkeypatch):
    from pii_app.jobs import oauth

    hits = []
    real = oauth.Http.send

    def send(self, request):
        hits.append(request.full_url)
        if request.full_url == "https://oauth2.googleapis.com/token":
            body = parse_qs(request.data.decode())
            assert body["grant_type"] == ["authorization_code"] and "scope" not in body
            return json.dumps({"access_token": ACCESS, "refresh_token": REFRESH}).encode()
        if request.full_url == "https://openidconnect.googleapis.com/v1/userinfo":
            assert request.get_header("Authorization") == f"Bearer {ACCESS}"
            return json.dumps({"email": "dana@example.org"}).encode()
        return real(self, request)

    monkeypatch.setattr(oauth.Http, "send", send)
    sign_ins = SignIns()
    started = sign_ins.start(kind="gdrive", actor="admin-person",
                             base_url=oauth.sign_in_base("gdrive", {}), client_id="web-client",
                             client_secret=SECRET, redirect_uri=CALLBACK,
                             scopes=("openid", "email", "https://www.googleapis.com/auth/drive.readonly"))
    parts = urlsplit(started["authorize_url"])
    query = parse_qs(parts.query)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://accounts.google.com/o/oauth2/v2/auth"
    assert query["access_type"] == ["offline"] and query["prompt"] == ["consent select_account"]
    done = sign_ins.finish(state=started["state"], actor="admin-person", code="good-code")
    assert done == {"done": True, "ok": True, "username": "dana@example.org"}
    assert hits == ["https://oauth2.googleapis.com/token",
                    "https://openidconnect.googleapis.com/v1/userinfo"]


# web W43c: a Drive saved with a Google sign-in: the client, not a service account key.
def test_the_api_saves_a_drive_signed_in_with_google(monkeypatch, tmp_path):
    from pii_app.jobs import oauth

    monkeypatch.setattr(oauth.SignIns, "_exchange", lambda self, item, code: (REFRESH, "dana@example.org"))
    settings = {"client_id": "123-web.apps.googleusercontent.com", "folder_id": "root",
                "auth_method": "sign_in"}
    with _source_client(monkeypatch, tmp_path) as client:
        started = client.post("/v1/oauth/sign-ins", headers=as_("admin"), json={
            "kind": "gdrive", "settings": settings, "credentials": {"client_secret": SECRET},
            "redirect_uri": CALLBACK})
        assert started.status_code == 200, started.text
        state = started.json()["state"]
        client.post(f"/v1/oauth/sign-ins/{state}/finish", headers=as_("admin"), json={"code": "c"})
        created = client.post("/v1/saved-sources", headers=as_("admin"), json={
            "name": "team-drive", "kind": "gdrive", "interval_minutes": 1440, "settings": settings,
            "credentials": {"client_secret": SECRET, "refresh_token": f"grant:{state}"}})
        assert created.status_code == 201, created.text
        row = client.app.state.store.saved_source("team-drive")
        stored = saved.unseal(client.app.state.source_key, "team-drive", "gdrive", row["credentials"])
        source, secrets = saved._source("gdrive", dict(row["settings"]), stored)
        assert source["client_id"] == "123-web.apps.googleusercontent.com"
        assert secrets == {"client_secret_secret": SECRET, "refresh_token_secret": REFRESH}
        # a service account's methods still need the key, not a client
        refused = client.post("/v1/saved-sources", headers=as_("admin"), json={
            "name": "sa-drive", "kind": "gdrive", "interval_minutes": 1440,
            "settings": {"folder_id": "root", "auth_method": "service_account"},
            "credentials": {"client_secret": SECRET}})
        assert refused.status_code == 422
