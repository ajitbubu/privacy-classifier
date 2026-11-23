"""Fixes from the automated review of web W43 and gap T62-T64 (PRs #37-#44): a stored secret is
never sent to a new destination by a sign-in, a legacy SFTP password source keeps its method,
a chosen method's secrets are all required, a wholly named source keeps no stored secret, and a
sign-in is pending until its exchange is over. Synthetic values only."""

import threading

import pytest
from test_folder_sources import _client, as_  # noqa: F401
from test_saved_sources import _fake, _source_client  # noqa: F401

from pii_app.jobs import oauth, saved
from pii_app.jobs.oauth import SignInError, SignIns

CALLBACK = "http://127.0.0.1:5199/oauth/callback"
ORG = "https://acme.my.salesforce.com"
SECRET = "s3cret-not-real"


def _signed_in_grant(client, login_url, secret):
    started = client.post("/v1/oauth/sign-ins", headers=as_("admin"), json={
        "kind": "salesforce", "credentials": {"client_secret": secret}, "redirect_uri": CALLBACK,
        "settings": {"login_url": login_url, "client_id": "3MVG-key", "auth_method": "web_server"}})
    assert started.status_code == 200, started.text
    state = started.json()["state"]
    client.post(f"/v1/oauth/sign-ins/{state}/finish", headers=as_("admin"), json={"code": "c"})
    return state


# A new sign-in from another login URL, with a dummy secret, must not carry the saved source's
# stored client secret to that URL: the merged secret is not one the caller typed.
def test_a_new_sign_in_never_takes_a_stored_secret_somewhere_new(monkeypatch, tmp_path):
    _fake(monkeypatch)
    monkeypatch.setattr(oauth.SignIns, "_exchange", lambda self, item, code: ("rt-1", "a@acme.example"))
    settings = {"login_url": ORG, "client_id": "3MVG-key", "auth_method": "web_server"}
    with _source_client(monkeypatch, tmp_path) as client:
        state = _signed_in_grant(client, ORG, SECRET)
        created = client.post("/v1/saved-sources", headers=as_("admin"), json={
            "name": "sf", "kind": "salesforce", "interval_minutes": 1440, "settings": settings,
            "credentials": {"client_secret": SECRET, "refresh_token": f"grant:{state}"}})
        assert created.status_code == 201, created.text
        elsewhere = {**settings, "login_url": "https://attacker.example"}
        grant = _signed_in_grant(client, "https://attacker.example", "dummy")
        changed = client.put("/v1/saved-sources/sf", headers=as_("admin"), json={
            "settings": elsewhere, "credentials": {"refresh_token": f"grant:{grant}"}})
        assert changed.status_code == 422 and changed.json()["detail"] == "source_credentials_required"
        grant = _signed_in_grant(client, "https://attacker.example", "dummy")
        tested = client.post("/v1/saved-sources/sf/test", headers=as_("admin"), json={
            "settings": elsewhere, "credentials": {"refresh_token": f"grant:{grant}"}})
        assert tested.json() == {"ok": False, "code": "source_credentials_required"}
        # signing in again where it already connects still reuses the stored secret
        grant = _signed_in_grant(client, ORG, SECRET)
        again = client.put("/v1/saved-sources/sf", headers=as_("admin"), json={
            "settings": settings, "credentials": {"refresh_token": f"grant:{grant}"}})
        assert again.status_code == 200, again.text


# An SFTP source saved before methods with a password keeps signing in with it: the list shows
# its method, an edit that keeps the password works, one that switches to a key needs the key.
def test_a_legacy_sftp_password_source_keeps_its_method(monkeypatch, tmp_path):
    settings = {"host": "files.internal", "port": 22, "username": "u", "root": ".",
                "host_key": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIabc", "include": ["**"], "exclude": []}
    with _source_client(monkeypatch, tmp_path) as client:
        key = client.app.state.source_key
        client.app.state.store.add_saved_source(
            "legacy", "sftp", 1440, "alex", False, settings=settings,
            credentials=saved.seal(key, "legacy", "sftp", {"password": "pw"}))
        [view] = client.get("/v1/saved-sources", headers=as_("admin")).json()["saved_sources"]
        assert view["settings"]["auth_method"] == "password"
        switched = client.put("/v1/saved-sources/legacy", headers=as_("admin"), json={
            "settings": {**settings, "auth_method": "ssh_key"}, "credentials": None, "interval_minutes": 60})
        assert switched.status_code == 422 and switched.json()["detail"] == "source_credentials_required"
        kept = client.put("/v1/saved-sources/legacy", headers=as_("admin"), json={
            "settings": {**settings, "auth_method": "password"}, "credentials": None, "interval_minutes": 60})
        assert kept.status_code == 200, kept.text
        row = client.app.state.store.saved_source("legacy")
        _, secrets = saved._source("sftp", dict(row["settings"]),
                                   saved.unseal(key, "legacy", "sftp", row["credentials"]))
        assert secrets.get("password_secret") == "pw"


# A chosen method needs every one of its secrets: an access key with no key, or one named and
# the other missing, is refused; the server's role needs none.
@pytest.mark.parametrize("settings, credentials, ok", [
    ({"auth_method": "access_key"}, None, False),
    ({"auth_method": "access_key", "secret_refs": {"secret_access_key": "env:SCANNER_S3"}}, None, False),
    ({"auth_method": "server_role"}, None, True),
])
def test_a_chosen_method_needs_all_its_secrets(monkeypatch, tmp_path, settings, credentials, ok):
    _fake(monkeypatch)
    monkeypatch.setenv("PII_SECRET_REF_PREFIX", "SCANNER_")
    with _source_client(monkeypatch, tmp_path) as client:
        body = {"kind": "s3", "settings": {"bucket": "scans-1", **settings}, "credentials": credentials}
        created = client.post("/v1/saved-sources", headers=as_("admin"),
                              json={**body, "name": "b", "interval_minutes": 1440})
        tested = client.post("/v1/source-tests", headers=as_("admin"), json=body).json()
        if ok:
            assert created.status_code == 201, created.text
        else:
            assert created.status_code == 422 and created.json()["detail"] == "source_credentials_missing"
            assert tested == {"ok": False, "code": "source_credentials_missing"}


# Switching every secret to a name on the server drops the stored one, so it can never be
# reused later where it was not bound.
def test_naming_every_secret_drops_the_stored_one(monkeypatch, tmp_path):
    monkeypatch.setenv("PII_SECRET_REF_PREFIX", "SCANNER_")
    settings = {"engine": "postgresql", "host": "db.internal", "port": 5432, "database": "crm",
                "username": "scanner", "auth_method": "password"}
    with _source_client(monkeypatch, tmp_path) as client:
        assert client.post("/v1/saved-sources", headers=as_("admin"), json={
            "name": "crm", "kind": "sql", "interval_minutes": 1440, "settings": settings,
            "credentials": {"password": "pw-not-real"}}).status_code == 201
        changed = client.put("/v1/saved-sources/crm", headers=as_("admin"), json={
            "settings": {**settings, "secret_refs": {"password": "env:SCANNER_DB"}},
            "credentials": None, "interval_minutes": 1440})
        assert changed.status_code == 200, changed.text
        assert changed.json()["credentials"]["set"] is False
        assert client.app.state.store.saved_source("crm")["credentials"] is None


# A poll while the code is being exchanged stays pending; the outcome is published at once.
def test_a_sign_in_is_pending_until_its_exchange_is_over(monkeypatch):
    release, entered = threading.Event(), threading.Event()

    def slow_exchange(self, item, code):
        entered.set()
        release.wait(5)
        raise SignInError("oauth_exchange_failed")

    monkeypatch.setattr(oauth.SignIns, "_exchange", slow_exchange)
    sign_ins = SignIns()
    started = sign_ins.start(kind="salesforce", actor="a", base_url=ORG, client_id="k",
                             client_secret=SECRET, redirect_uri=CALLBACK, scopes=("api",))
    done = []
    worker = threading.Thread(target=lambda: done.append(
        sign_ins.finish(state=started["state"], actor="a", code="c")))
    worker.start()
    assert entered.wait(5)
    assert sign_ins.status(started["state"], "a") == {"done": False}
    with pytest.raises(SignInError, match="oauth_already_finished"):
        sign_ins.finish(state=started["state"], actor="a", code="c")
    release.set()
    worker.join(5)
    assert done == [{"done": True, "ok": False, "code": "oauth_exchange_failed"}]
    assert sign_ins.status(started["state"], "a") == {"done": True, "ok": False,
                                                      "code": "oauth_exchange_failed"}
