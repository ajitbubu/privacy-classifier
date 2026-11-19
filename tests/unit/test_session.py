"""Browser sign-in (TODOS.md "Real browser login"): a session cookie instead of
one person's key added by a proxy. Invented values only."""

import hashlib
import json
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from test_store import asset, finding, start

import pii_app.api.routes as api
from pii_app.store import store as store_mod

KEY, OTHER = "k" * 40, "o" * 40
CSRF = {"X-PII-CSRF": "1"}


@contextmanager
def make_client(monkeypatch, tmp_path, named=True, store=True):
    url = f"sqlite:///{tmp_path / 'store.db'}"
    store_mod.migrate(url)
    keys_file = tmp_path / "api-keys.json"
    keys_file.write_text(json.dumps({hashlib.sha256(KEY.encode()).hexdigest(): "asha",
                                     hashlib.sha256(OTHER.encode()).hexdigest(): "ravi"}))
    monkeypatch.setenv("PII_NER_PROVIDER", "none")
    for name, value, wanted in (("PII_STORE_URL", url, store),
                                ("PII_API_KEYS_FILE", str(keys_file), named),
                                ("PII_API_KEY", KEY, not named)):
        if wanted:
            monkeypatch.setenv(name, value)
        else:
            monkeypatch.delenv(name, raising=False)
    for name in ("PII_DATA_DIR", "PII_HMAC_KEYRING"):
        monkeypatch.delenv(name, raising=False)
    with TestClient(api.app) as test_client:
        yield test_client


@pytest.fixture
def client(monkeypatch, tmp_path):
    with make_client(monkeypatch, tmp_path) as test_client:
        yield test_client


def sign_in(client, key=KEY):
    response = client.post("/v1/session", json={"api_key": key}, headers=CSRF)
    assert response.status_code == 200, response.text
    return response


def writes(client, csrf):
    return {**CSRF, "X-PII-Session-CSRF": csrf}


def seed():
    store = api.app.state.store
    _, lease = start(store, store.ensure_source("share", "fs"))
    return store.record_asset(lease, asset(), [finding()])["new_finding_ids"][0]


def test_sign_in_sets_a_cookie_scripts_cannot_read_and_names_the_person(client):
    response = sign_in(client)
    body = response.json()
    assert (body["actor"], body["signed_in_with"]) == ("asha", "session")
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("pii_session=")
    lowered = cookie.lower()
    assert "httponly" in lowered and "samesite=strict" in lowered and "path=/" in lowered
    assert "secure" not in lowered  # plain http here; set over https (next test)
    assert KEY not in response.text and KEY not in cookie

    # No key header from here on: the cookie alone identifies the person.
    assert client.get("/v1/catalog").status_code == 200
    again = client.get("/v1/session").json()
    assert (again["actor"], again["csrf"], again["expires_ms"]) == (
        "asha", body["csrf"], body["expires_ms"])


def test_cookie_is_marked_secure_over_https(monkeypatch, tmp_path):
    with make_client(monkeypatch, tmp_path):
        with TestClient(api.app, base_url="https://testserver") as https:
            cookie = sign_in(https).headers["set-cookie"].lower()
    assert "secure" in cookie


def test_wrong_key_signs_nobody_in(client):
    response = client.post("/v1/session", json={"api_key": "x" * 40}, headers=CSRF)
    assert (response.status_code, response.json()["detail"]) == (401, "unauthorized")
    assert "set-cookie" not in response.headers
    assert client.get("/v1/session").status_code == 401
    assert client.post("/v1/session", json={"api_key": ""}, headers=CSRF).status_code == 422


def test_sign_in_itself_needs_the_csrf_header(client):
    response = client.post("/v1/session", json={"api_key": KEY})
    assert (response.status_code, response.json()["detail"]) == (403, "csrf_header_required")


def test_a_write_with_the_cookie_needs_the_sessions_csrf_value(client):
    csrf = sign_in(client).json()["csrf"]
    path = f"/v1/findings/{seed()}/suppression"
    for headers in (CSRF, writes(client, "wrong"), writes(client, "")):
        response = client.put(path, json={"reason": "test data"}, headers=headers)
        assert (response.status_code, response.json()["detail"]) == (403, "session_csrf_required")
    done = client.put(path, json={"reason": "test data"}, headers=writes(client, csrf))
    assert (done.status_code, done.json()["suppressed_by"]) == (200, "asha")  # an audited action


def test_each_person_has_their_own_session(client, monkeypatch, tmp_path):
    first = sign_in(client).json()
    with TestClient(api.app) as second_browser:
        second = sign_in(second_browser, OTHER).json()
        assert second_browser.get("/v1/session").json()["actor"] == "ravi"
    assert client.get("/v1/session").json()["actor"] == "asha"
    assert first["csrf"] != second["csrf"]


def test_sign_out_ends_the_session(client):
    csrf = sign_in(client).json()["csrf"]
    token = client.cookies["pii_session"]
    refused = client.delete("/v1/session", headers=CSRF)  # a forged sign-out lacks the value
    assert refused.status_code == 403
    assert client.delete("/v1/session", headers=writes(client, csrf)).status_code == 204
    assert client.get("/v1/session").status_code == 401

    client.cookies.set("pii_session", token)  # replaying the old cookie does nothing
    assert client.get("/v1/session").status_code == 401


def test_a_session_expires(client):
    sign_in(client)
    store = api.app.state.store
    real = store.clock
    store.clock = lambda: real() + api.SESSION_TTL_MS + 1
    try:
        assert client.get("/v1/session").status_code == 401
    finally:
        store.clock = real


def test_the_token_is_not_stored(client):
    sign_in(client)
    token = client.cookies["pii_session"]
    with api.app.state.store.engine.connect() as conn:
        stored = str(conn.exec_driver_sql("SELECT * FROM sessions").all())
    assert token not in stored and KEY not in stored
    assert hashlib.sha256(token.encode()).hexdigest() in stored


def test_a_session_ends_when_the_persons_key_is_removed(client, monkeypatch):
    sign_in(client)
    monkeypatch.setattr(api.app.state, "api_keys",
                        {hashlib.sha256(OTHER.encode()).hexdigest(): "ravi"})
    assert client.get("/v1/session").status_code == 401


def test_an_api_key_header_still_works_and_wins_over_a_cookie(client):
    sign_in(client)  # cookie: asha
    seen = client.get("/v1/session", headers={"X-API-Key": OTHER}).json()
    assert (seen["actor"], seen["signed_in_with"], seen["csrf"]) == ("ravi", "api_key", None)
    bad = client.get("/v1/session", headers={"X-API-Key": "x" * 40})
    assert bad.status_code == 401  # a wrong key is not rescued by the cookie


def test_shared_key_sign_in_cannot_do_audited_actions(monkeypatch, tmp_path):
    with make_client(monkeypatch, tmp_path, named=False) as client:
        body = sign_in(client).json()
        assert body["actor"] == "shared-key"
        response = client.put(f"/v1/findings/{seed()}/suppression", json={"reason": "r"},
                              headers=writes(client, body["csrf"]))
        assert (response.status_code, response.json()["detail"]) == (403, "named_actor_required")


def test_sign_in_needs_a_store(monkeypatch, tmp_path):
    with make_client(monkeypatch, tmp_path, store=False) as client:
        response = client.post("/v1/session", json={"api_key": KEY}, headers=CSRF)
        assert (response.status_code, response.json()["detail"]) == (503, "store_not_configured")
        assert client.get("/v1/catalog", headers={"X-API-Key": KEY}).status_code == 200


def test_too_many_wrong_keys_pause_sign_in_for_everyone(client, monkeypatch):
    """Guessing a key is slowed to 10 tries a minute, whoever is trying."""
    clock = [1000.0]
    monkeypatch.setattr(api.time, "monotonic", lambda: clock[0])
    for _attempt in range(api.SIGN_IN_FAILURES):
        wrong = client.post("/v1/session", json={"api_key": "x" * 40}, headers=CSRF)
        assert wrong.status_code == 401
    paused = client.post("/v1/session", json={"api_key": KEY}, headers=CSRF)  # even the right key
    assert (paused.status_code, paused.json()["detail"]) == (429, "too_many_sign_in_attempts")
    assert int(paused.headers["retry-after"]) >= 1
    assert "set-cookie" not in paused.headers
    # The key header still works: only sign-in is paused.
    assert client.get("/v1/catalog", headers={"X-API-Key": KEY}).status_code == 200

    clock[0] += api.SIGN_IN_WINDOW_S + 1
    assert sign_in(client).json()["actor"] == "asha"


def test_right_keys_do_not_count_towards_the_pause(client):
    for _attempt in range(api.SIGN_IN_FAILURES + 5):
        sign_in(client)


# Regression (2026-11-16 /review of PR #2): a non-ASCII session CSRF header made
# compare_digest raise, a 500 instead of a 403.
def test_non_ascii_session_csrf_value_is_refused_not_an_error(client):
    sign_in(client)
    path = f"/v1/findings/{seed()}/suppression"
    headers = {**CSRF, "X-PII-Session-CSRF": b"\xe9t\xe9"}  # latin-1 bytes on the wire
    response = client.put(path, json={"reason": "test data"}, headers=headers)
    assert (response.status_code, response.json()["detail"]) == (403, "session_csrf_required")


# Regressions (2026-11-16 /review of PR #2).

def test_rotating_a_persons_key_ends_their_sessions(client, monkeypatch):
    # Before: a session was checked by the person's name only, so a session
    # signed in with a compromised key outlived the key's replacement.
    sign_in(client)
    new_key = "n" * 40
    monkeypatch.setattr(api.app.state, "api_keys",
                        {hashlib.sha256(new_key.encode()).hexdigest(): "asha",
                         hashlib.sha256(OTHER.encode()).hexdigest(): "ravi"})
    assert client.get("/v1/session").status_code == 401
    assert sign_in(client, new_key).json()["actor"] == "asha"  # the new key signs in


def test_a_session_that_names_no_key_must_sign_in_again(client):
    # Sessions stored before sessions recorded their key (migration 0013).
    token = "legacy-token"
    api.app.state.store.create_session(api._token_hash(token), "asha", "c" * 20, 60_000)
    client.cookies.set(api.SESSION_COOKIE, token)
    assert client.get("/v1/session").status_code == 401


def test_the_cookie_can_be_marked_secure_behind_a_tls_proxy(monkeypatch, tmp_path):
    monkeypatch.setenv("PII_SESSION_COOKIE_SECURE", "1")
    with make_client(monkeypatch, tmp_path) as plain_http:
        cookie = sign_in(plain_http).headers["set-cookie"].lower()
    assert "secure" in cookie


def test_one_client_guessing_keys_does_not_lock_out_another(client, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(api.time, "monotonic", lambda: clock[0])
    for _attempt in range(api.SIGN_IN_FAILURES):
        client.post("/v1/session", json={"api_key": "x" * 40}, headers=CSRF)
    assert client.post("/v1/session", json={"api_key": KEY}, headers=CSRF).status_code == 429
    elsewhere = TestClient(api.app, client=("10.9.9.9", 50000))  # same app, other address
    assert sign_in(elsewhere).json()["actor"] == "asha"


def test_guessing_spread_over_many_clients_still_hits_a_ceiling(client, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(api.time, "monotonic", lambda: clock[0])
    for n in range(api.SIGN_IN_FAILURES_TOTAL):  # no `with`: the app is not restarted
        one = TestClient(api.app, client=(f"10.0.{n // 250}.{n % 250}", 50000))
        one.post("/v1/session", json={"api_key": "x" * 40}, headers=CSRF)
    assert client.post("/v1/session", json={"api_key": KEY}, headers=CSRF).status_code == 429


# State-machines review (TODOS "Smaller items"): signing out of a session that has
# already expired is refused as unauthenticated (the UI treats it as signed out),
# and signing in again works.
def test_signing_out_of_an_expired_session_is_refused_and_sign_in_still_works(client):
    csrf = sign_in(client).json()["csrf"]
    store = api.app.state.store
    real = store.clock
    store.clock = lambda: real() + api.SESSION_TTL_MS + 1
    try:
        assert client.delete("/v1/session", headers=writes(client, csrf)).status_code == 401
    finally:
        store.clock = real
    sign_in(client)
    assert client.get("/v1/session").status_code == 200


# TODOS "Sign-in limits behind a proxy" (decided 2026-11-17): behind a TLS terminator
# the API runs with uvicorn's --forwarded-allow-ips set to that proxy, and wrong keys
# are counted per real client (the rightmost address the proxy did not add itself).
def test_behind_a_trusted_proxy_wrong_keys_are_counted_per_forwarded_client(client, monkeypatch):
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    clock = [1000.0]
    monkeypatch.setattr(api.time, "monotonic", lambda: clock[0])
    proxied = TestClient(ProxyHeadersMiddleware(api.app, trusted_hosts="10.1.1.1"),
                         client=("10.1.1.1", 50000))

    def attempt(forwarded_for, key="x" * 40):
        return proxied.post("/v1/session", json={"api_key": key},
                            headers={**CSRF, "X-Forwarded-For": forwarded_for})

    for n in range(api.SIGN_IN_FAILURES):  # a forged left entry changes nothing
        attempt(f"192.0.2.{n}, 203.0.113.5")
    assert attempt("203.0.113.5", KEY).status_code == 429
    assert attempt("203.0.113.6", KEY).status_code == 200  # another client behind it


def test_forwarded_addresses_from_an_untrusted_peer_are_ignored(client, monkeypatch):
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    clock = [1000.0]
    monkeypatch.setattr(api.time, "monotonic", lambda: clock[0])
    direct = TestClient(ProxyHeadersMiddleware(api.app, trusted_hosts="10.1.1.1"),
                        client=("198.51.100.9", 50000))
    for n in range(api.SIGN_IN_FAILURES):  # a new made-up address for every guess
        direct.post("/v1/session", json={"api_key": "x" * 40},
                    headers={**CSRF, "X-Forwarded-For": f"192.0.2.{n}"})
    assert direct.post("/v1/session", json={"api_key": KEY}, headers=CSRF).status_code == 429
