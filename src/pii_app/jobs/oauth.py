"""Signing in to a source in the browser (web W43c): OAuth 2.0 authorization code with PKCE,
for a confidential client (the admin's own app registration and its secret).

The flow, for a source not yet saved or one being edited:
1. start: the admin gives the app's ID and secret (typed or named, web W43b) and the callback
   URL; the server keeps a pending sign-in under a random state and answers the provider's
   sign-in URL. The browser opens it in a window of its own.
2. The provider sends the browser back to the app's page /oauth/callback, not to /api: the
   proxy guard refuses every cross-site request to the API, and that page then posts the code
   and state from this origin, with the CSRF header, to finish.
3. finish: the state must be one this admin started, unused and under ten minutes old; the
   code is exchanged (with the PKCE verifier and the client secret, neither ever in the
   browser) for a refresh token, held here, and the signed-in user's name is asked for.
4. The panel learns the outcome by asking (status). On Test or Save it sends "grant:<state>"
   as the refresh token; the server swaps in the real one (take), so the token never reaches
   the browser. Saving uses it up; it is gone after thirty minutes either way.

Held in this process's memory only: one API process (a restart loses pending sign-ins, which
are then simply started again). The code, the verifier and the tokens are never logged or
returned. Errors are fixed codes.

Providers: Salesforce (its org's My Domain) and Microsoft (the tenant's sign-in at
login.microsoftonline.com, for SharePoint Online and OneDrive; delegated Graph permissions, the
signed-in user's name from Graph's /me, which User.Read allows), Google, and Outreach (gap T98:
api.outreach.io; the name from the API root's meta.user, when it gives one).
"""

import base64
import dataclasses
import hashlib
import json
import secrets
import threading
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from ..connectors.base import SourceError
from ..connectors.http import LOCAL_HOSTS, Http, HttpStatus, check_endpoint

CALLBACK_PATH = "/oauth/callback"
PENDING_SECONDS = 600   # from start to finish
GRANT_SECONDS = 1800    # from finish to the save that uses it
MAX_PENDING = 64


class SignInError(Exception):
    """A fixed code, never a value."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclasses.dataclass(frozen=True)
class Provider:
    # each a path on the source's own sign-in host (sign_in_base), or a whole URL (Google's
    # sign-in and token hosts differ; Microsoft's user is on Graph)
    authorize: str
    token: str
    userinfo: str
    user_keys: tuple[str, ...]  # where the user's name is in userinfo's answer ("a.b": nested)
    prompt: str
    scope_on_token: bool  # the code exchange names the scopes again (Microsoft v2.0)
    extra: tuple[tuple[str, str], ...] = ()  # on the sign-in page's URL (Google: offline)

    def url(self, base: str, where: str) -> str:
        return where if where.startswith("https://") else f"{base}{where}"


PROVIDERS = {
    "salesforce": Provider("/services/oauth2/authorize", "/services/oauth2/token",
                           "/services/oauth2/userinfo", ("preferred_username", "email"),
                           "login consent", False),
    "microsoft": Provider("/oauth2/v2.0/authorize", "/oauth2/v2.0/token",
                          "https://graph.microsoft.com/v1.0/me?$select=userPrincipalName",
                          ("userPrincipalName",), "select_account", True),
    # a refresh token only with access_type=offline, and again only when consent is asked
    "google": Provider("https://accounts.google.com/o/oauth2/v2/auth",
                       "https://oauth2.googleapis.com/token",
                       "https://openidconnect.googleapis.com/v1/userinfo", ("email",),
                       "consent select_account", False, (("access_type", "offline"),)),
    # gap T98: no prompt parameter; the user's email is nested in the API root's meta
    "outreach": Provider("/oauth/authorize", "/oauth/token", "/api/v2",
                         ("meta.user.email",), "", False),
}
KIND_PROVIDER = {"salesforce": "salesforce", "sharepoint": "microsoft", "onedrive": "microsoft",
                 "m365mail": "microsoft",  # web W44
                 "gdrive": "google", "outreach": "outreach"}
GOOGLE_SIGN_IN = "https://accounts.google.com"
OUTREACH_API = "https://api.outreach.io"  # gap T98: sign-in and API on one host
MICROSOFT_AUTHORITY = "https://login.microsoftonline.com"


def sign_in_base(kind: str, form: dict[str, Any]) -> str:
    """Where a source of this kind signs in: Salesforce's My Domain, or the Microsoft tenant's
    own sign-in."""
    if KIND_PROVIDER.get(kind) == "microsoft":
        return f"{MICROSOFT_AUTHORITY}/{urllib.parse.quote(str(form.get('tenant_id', '')), safe='')}"
    if KIND_PROVIDER.get(kind) == "google":
        return GOOGLE_SIGN_IN
    if KIND_PROVIDER.get(kind) == "outreach":
        return OUTREACH_API
    return str(form.get("login_url", ""))


@dataclasses.dataclass
class _Pending:
    kind: str
    actor: str
    base_url: str
    client_id: str
    client_secret: str
    redirect_uri: str
    verifier: str
    scopes: tuple[str, ...]
    started: float
    exchanging: bool = False  # the code is being exchanged: finished only once that is over
    finished: float | None = None
    refresh_token: str | None = None
    username: str | None = None
    error: str | None = None


def check_redirect(uri: str) -> str:
    """The callback URL: this app's /oauth/callback page, https (or plain http on this
    machine), nothing else in it. The provider only sends a code to a URL registered with the
    app, so this is a check of shape, not the guard."""
    parts = urllib.parse.urlsplit(uri)
    local = parts.scheme == "http" and parts.hostname in (*LOCAL_HOSTS, "::1")
    if (not (parts.scheme == "https" or local) or not parts.hostname or parts.username
            or parts.password or parts.path != CALLBACK_PATH or parts.query or parts.fragment):
        raise SignInError("oauth_redirect_invalid")
    return uri


def _lookup(info: Any, key: str) -> Any:
    """A value in a userinfo answer by its key, "a.b" for a nested one; None when absent."""
    for part in key.split("."):
        info = info.get(part) if isinstance(info, dict) else None
    return info


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


class SignIns:
    """The pending and finished sign-ins of this API process."""

    def __init__(self, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] | None = None):
        self._clock, self._sleep = clock, sleep
        self._lock = threading.Lock()
        self._pending: dict[str, _Pending] = {}

    def _prune(self) -> None:
        now = self._clock()
        for state, item in list(self._pending.items()):
            if item.exchanging:
                continue  # its outcome is about to be published
            ends = (item.finished + GRANT_SECONDS if item.finished is not None
                    else item.started + PENDING_SECONDS)
            if now > ends:
                del self._pending[state]

    def start(self, *, kind: str, actor: str, base_url: str, client_id: str,
              client_secret: str, redirect_uri: str, scopes: tuple[str, ...]) -> dict[str, str]:
        """{"state", "authorize_url"}: the provider's sign-in page for this attempt."""
        provider = PROVIDERS.get(KIND_PROVIDER.get(kind, ""))
        if provider is None:
            raise SignInError("oauth_not_supported")
        try:
            base = check_endpoint(base_url, "oauth_endpoint_not_https")
        except SourceError as exc:
            raise SignInError(exc.code) from None
        check_redirect(redirect_uri)
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        with self._lock:
            self._prune()
            if len(self._pending) >= MAX_PENDING:
                raise SignInError("oauth_too_many_pending")
            self._pending[state] = _Pending(kind, actor, base, client_id, client_secret,
                                            redirect_uri, verifier, scopes, self._clock())
        query = urllib.parse.urlencode({
            "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri,
            "scope": " ".join(scopes), "state": state, "code_challenge": _challenge(verifier),
            "code_challenge_method": "S256", **({"prompt": provider.prompt} if provider.prompt else {}),
            **dict(provider.extra)})
        return {"state": state, "authorize_url": f"{provider.url(base, provider.authorize)}?{query}"}

    def _mine(self, state: str, actor: str) -> _Pending:
        self._prune()
        item = self._pending.get(state)
        if item is None or not secrets.compare_digest(item.actor, actor):
            raise SignInError("oauth_state_unknown")  # gone, expired, or another person's
        return item

    def finish(self, *, state: str, actor: str, code: str | None,
               error: str | None = None) -> dict[str, Any]:
        """Exchange the code; {"ok", "username"} or {"ok": False, "code"}. Once per state."""
        with self._lock:
            item = self._mine(state, actor)
            if item.finished is not None or item.exchanging:
                raise SignInError("oauth_already_finished")
            item.exchanging = True  # once per state, and still pending while it runs (review)
        token, username, failed = None, None, None
        if error is not None or not code:
            failed = "oauth_denied"  # the person declined, or the provider refused
        else:
            try:
                token, username = self._exchange(item, code)
            except SignInError as exc:
                failed = exc.code
        with self._lock:  # published together: a poll sees all of it or none
            item.refresh_token, item.username, item.error = token, username, failed
            item.exchanging, item.finished = False, self._clock()
        return self.status(state, actor)

    def status(self, state: str, actor: str) -> dict[str, Any]:
        with self._lock:
            item = self._mine(state, actor)
            if item.finished is None:  # not back yet, or its code still being exchanged
                return {"done": False}
            if item.error is not None:
                return {"done": True, "ok": False, "code": item.error}
            return {"done": True, "ok": True, "username": item.username}

    def take(self, state: str, *, actor: str, kind: str, base_url: str, client_id: str,
             use_up: bool) -> tuple[str, str | None]:
        """The refresh token of a finished sign-in, for the same person, kind, host and app:
        (token, username). Saving uses it up; a test does not."""
        with self._lock:
            item = self._mine(state, actor)
            if (item.refresh_token is None or item.kind != kind or item.client_id != client_id
                    or item.base_url != base_url.rstrip("/")):
                raise SignInError("oauth_grant_unusable")
            if use_up:
                del self._pending[state]
            return item.refresh_token, item.username

    def rotate(self, state: str, *, actor: str, token: str) -> None:
        """web W43d: a finished sign-in's refresh token, replaced by the provider when Test
        Connection used it (Salesforce revokes the old one when rotation is on)."""
        with self._lock:
            item = self._mine(state, actor)
            if item.refresh_token is not None and token:
                item.refresh_token = token

    def _exchange(self, item: _Pending, code: str) -> tuple[str, str | None]:
        provider = PROVIDERS[KIND_PROVIDER[item.kind]]
        http = Http({}, self._sleep)
        form = {"grant_type": "authorization_code", "code": code, "client_id": item.client_id,
                "client_secret": item.client_secret, "redirect_uri": item.redirect_uri,
                "code_verifier": item.verifier}
        if provider.scope_on_token:
            form["scope"] = " ".join(item.scopes)
        body = urllib.parse.urlencode(form).encode()
        request = urllib.request.Request(provider.url(item.base_url, provider.token), data=body,
                                         headers={"Accept": "application/json"}, method="POST")
        try:
            data = json.loads(http.send(request))
            access, refresh = data.get("access_token"), data.get("refresh_token")
        except HttpStatus as exc:
            raise SignInError("oauth_unreachable" if exc.status == 0
                              else "oauth_exchange_failed") from None
        except (ValueError, AttributeError):
            raise SignInError("oauth_exchange_failed") from None
        if not isinstance(refresh, str) or not refresh:
            raise SignInError("oauth_no_refresh_token")  # the refresh_token scope is missing
        username = None
        if isinstance(access, str) and access:
            # who signed in: from the sign-in host (Salesforce), or the API the token is for
            # (Microsoft Graph); the access token goes nowhere else
            where = provider.url(item.base_url, provider.userinfo)
            ask = urllib.request.Request(where, headers={
                "Authorization": f"Bearer {access}", "Accept": "application/json"})
            try:
                info = json.loads(http.send(ask))
                name = next((v for v in (_lookup(info, k) for k in provider.user_keys) if v), None)
                username = str(name)[:320] if name else None
            except (HttpStatus, ValueError, AttributeError):
                username = None  # signed in; only the name is unknown
        return refresh, username
