"""SAP SuccessFactors employee data through the OData v2 API (gap T103). Standard library and
the `cryptography` package only.

The API host must be one of SAP's SuccessFactors hosts (*.successfactors.com, *.successfactors.eu,
*.sapsf.com, *.sapsf.eu, *.sapsf.cn); the OData root is <api_url>/odata/v2.

- One asset per entity. The default entities hold most personal data: User, PerPerson,
  PerPersonal, PerEmail, PerPhone, PerAddressDEFLT, PerNationalId, PerEmergencyContacts,
  EmpEmployment and EmpJob. Listing reads one record of each: an entity the API user may not
  read (400, 403 or 404) is not listed, and counted; none readable fails the source
  (successfactors_forbidden). Effective-dated entities give their current records only.
- Each entity is read as a table (connectors/odata.py, sql.rows_result): sampled, full or
  metadata_only.
- Sign-in, one of two:
  - OAuth 2.0 SAML bearer: a SAML 2.0 assertion for the API user, built and signed here
    (RSA-SHA256, enveloped signature, exclusive XML canonicalization; the canonical bytes are
    produced directly, so the digest and the signature are over exactly what is sent), then
    exchanged at <api_url>/oauth/token with the company ID and the API key. The private key is
    never sent; SAP's /oauth/idp (which would take it) is never used.
  - Basic: username@company_id and a password. SAP is retiring Basic for the API.
- The token or the password goes to <api_url>/odata/v2 only; redirects are never followed
  (connectors/http.py). Errors carry fixed codes (successfactors_*), never a value or a key.
"""

import base64
import hashlib
import json
import re
import secrets
import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime
from typing import Any

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from ..schema import Document
from .base import AssetReadError, AssetRef, SourceError, read_secret
from .http import LOCAL_HOSTS, Http, HttpStatus, check_endpoint
from .odata import NAME, ODataParts, ODataService, read_error, scan_set, source_error
from .sap_contract import SUCCESSFACTORS_ODATA

HOSTS = (".successfactors.com", ".successfactors.eu", ".sapsf.com", ".sapsf.eu", ".sapsf.cn")
DEFAULT_ENTITIES = ["User", "PerPerson", "PerPersonal", "PerEmail", "PerPhone", "PerAddressDEFLT",
                    "PerNationalId", "PerEmergencyContacts", "EmpEmployment", "EmpJob"]
COMPANY_ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
USER = re.compile(r"^[^:\s]{1,256}$")
GRANT = "urn:ietf:params:oauth:grant-type:saml2-bearer"
ISSUER = AUDIENCE = "www.successfactors.com"
LIFETIME_SECONDS = 600

SAML = "urn:oasis:names:tc:SAML:2.0:assertion"
DSIG = "http://www.w3.org/2000/09/xmldsig#"
EXC_C14N = "http://www.w3.org/2001/10/xml-exc-c14n#"
RSA_SHA256 = "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"
SHA256 = "http://www.w3.org/2001/04/xmlenc#sha256"
ENVELOPED = "http://www.w3.org/2000/09/xmldsig#enveloped-signature"
_PEM_KEY = re.compile(r"-----BEGIN (RSA )?PRIVATE KEY-----.+?-----END (RSA )?PRIVATE KEY-----", re.S)


def check_api_url(api_url: str) -> str:
    """The API URL without a trailing slash: https on a SuccessFactors API host (plain http
    only on this machine, for tests), with no path, port, user, query or fragment."""
    url = check_endpoint(api_url, "successfactors_endpoint_not_https")
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if host in LOCAL_HOSTS:
        return url
    if (not host.endswith(HOSTS) or parts.path or parts.query or parts.fragment
            or parts.username or parts.port):
        raise SourceError("successfactors_host_unexpected")
    return url


def effective_date_query(as_of_date: str | None, from_date: str | None,
                         to_date: str | None, filter_parent_date: bool = False) -> dict[str, str]:
    """SAP's effective-dating OData parameters; history must have a bounded date range."""
    def checked(value: str | None) -> str | None:
        if value is None:
            return None
        try:
            parsed = date.fromisoformat(value)
        except ValueError:
            raise SourceError("successfactors_effective_date_invalid") from None
        if parsed.isoformat() != value:
            raise SourceError("successfactors_effective_date_invalid")
        return value

    as_of = checked(as_of_date)
    start, end = checked(from_date), checked(to_date)
    if (as_of is not None and (start is not None or end is not None)) \
            or ((start is None) != (end is None)):
        raise SourceError("successfactors_effective_date_invalid")
    if start is not None and end is not None and start > end:
        raise SourceError("successfactors_effective_date_invalid")
    query: dict[str, str] = {}
    if as_of is not None:
        query["asOfDate"] = as_of
    elif start is not None and end is not None:
        query.update(fromDate=start, toDate=end)
    if filter_parent_date:
        query["filterParentDate"] = "true"
    return query


def auth_method(client_id: str | None, user_id: str | None, private_key_secret: str | None,
                username: str | None, password_secret: str | None) -> str:
    """"saml_bearer" or "basic": exactly one sign-in, complete; else
    successfactors_auth_method_invalid."""
    saml = (client_id, user_id, private_key_secret)
    basic = (username, password_secret)
    if all(v is not None for v in saml) and all(v is None for v in basic):
        if not USER.match(str(user_id)):
            raise SourceError("successfactors_auth_method_invalid")
        return "saml_bearer"
    if all(v is not None for v in basic) and all(v is None for v in saml):
        if not USER.match(str(username)):
            raise SourceError("successfactors_auth_method_invalid")
        return "basic"
    raise SourceError("successfactors_auth_method_invalid")


# --- the SAML assertion -----------------------------------------------------------------
# Written directly in exclusive canonical form (xml-exc-c14n, without comments): no XML
# declaration and no whitespace between elements; each namespace declared once, on the element
# that first uses it; attributes in order (none here has a prefix); every element closed with an
# end tag; text and attribute values escaped as canonical XML escapes them. Removing the
# Signature element (the enveloped-signature transform) leaves exactly the bytes digested.

def _text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\r", "&#xD;")


def _attribute(value: str) -> str:
    return (value.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
            .replace("\t", "&#x9;").replace("\n", "&#xA;").replace("\r", "&#xD;"))


def _element(tag: str, attributes: dict[str, str], *content: str, xmlns: str = "") -> str:
    """One element: its namespace declaration first, then its attributes sorted by name."""
    attrs = "".join(f' {name}="{_attribute(value)}"' for name, value in sorted(attributes.items()))
    return f"<{tag}{xmlns}{attrs}>{''.join(content)}</{tag}>"


def _time(seconds: float) -> str:
    return datetime.fromtimestamp(int(seconds), tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _assertion(*, assertion_id: str, user_id: str, api_key: str, recipient: str, now: float,
               signature: str) -> str:
    s = "saml2:"
    return _element(
        f"{s}Assertion", {"ID": assertion_id, "IssueInstant": _time(now), "Version": "2.0"},
        _element(f"{s}Issuer", {}, _text(ISSUER)),
        signature,
        _element(f"{s}Subject", {},
                 _element(f"{s}NameID", {"Format": "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified"},
                          _text(user_id)),
                 _element(f"{s}SubjectConfirmation", {"Method": "urn:oasis:names:tc:SAML:2.0:cm:bearer"},
                          _element(f"{s}SubjectConfirmationData",
                                   {"NotOnOrAfter": _time(now + LIFETIME_SECONDS),
                                    "Recipient": recipient}))),
        _element(f"{s}Conditions", {"NotBefore": _time(now - 60),
                                    "NotOnOrAfter": _time(now + LIFETIME_SECONDS)},
                 _element(f"{s}AudienceRestriction", {}, _element(f"{s}Audience", {}, _text(AUDIENCE)))),
        _element(f"{s}AuthnStatement", {"AuthnInstant": _time(now), "SessionIndex": assertion_id},
                 _element(f"{s}AuthnContext", {}, _element(
                     f"{s}AuthnContextClassRef", {},
                     "urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport"))),
        _element(f"{s}AttributeStatement", {},
                 _element(f"{s}Attribute", {"Name": "api_key"},
                          _element(f"{s}AttributeValue", {}, _text(api_key)))),
        xmlns=f' xmlns:saml2="{SAML}"')


def _signed_info(assertion_id: str, digest: str, *, apex: bool) -> str:
    """SignedInfo; as the apex of its own canonical form (what is signed) it declares the ds
    namespace itself, inside Signature it inherits it."""
    d = "ds:"
    return _element(
        f"{d}SignedInfo", {},
        _element(f"{d}CanonicalizationMethod", {"Algorithm": EXC_C14N}),
        _element(f"{d}SignatureMethod", {"Algorithm": RSA_SHA256}),
        _element(f"{d}Reference", {"URI": f"#{assertion_id}"},
                 _element(f"{d}Transforms", {},
                          _element(f"{d}Transform", {"Algorithm": ENVELOPED}),
                          _element(f"{d}Transform", {"Algorithm": EXC_C14N})),
                 _element(f"{d}DigestMethod", {"Algorithm": SHA256}),
                 _element(f"{d}DigestValue", {}, digest)),
        xmlns=f' xmlns:ds="{DSIG}"' if apex else "")


def private_key(text: str) -> rsa.RSAPrivateKey:
    """The RSA private key from PEM (a file may also hold the certificate), or from bare
    base64 DER as SuccessFactors shows it; else successfactors_key_invalid."""
    try:
        match = _PEM_KEY.search(text)
        if match:
            key: Any = serialization.load_pem_private_key(match.group(0).encode(), None)
        else:
            key = serialization.load_der_private_key(
                base64.b64decode("".join(text.split()), validate=True), None)
    except (ValueError, TypeError, UnsupportedAlgorithm):
        raise SourceError("successfactors_key_invalid") from None
    if not isinstance(key, rsa.RSAPrivateKey):
        raise SourceError("successfactors_key_invalid")
    return key


def saml_assertion(key: rsa.RSAPrivateKey, *, user_id: str, api_key: str, recipient: str,
                   now: float) -> bytes:
    """A signed SAML 2.0 bearer assertion for the API user, as UTF-8 bytes."""
    assertion_id = "_" + secrets.token_hex(16)

    def build(signature: str) -> str:  # the same assertion, with or without its signature
        return _assertion(assertion_id=assertion_id, user_id=user_id, api_key=api_key,
                          recipient=recipient, now=now, signature=signature)

    unsigned = build("").encode()
    digest = base64.b64encode(hashlib.sha256(unsigned).digest()).decode()
    signed = key.sign(_signed_info(assertion_id, digest, apex=True).encode(),
                      padding.PKCS1v15(), hashes.SHA256())
    signature = _element("ds:Signature", {},
                         _signed_info(assertion_id, digest, apex=False),
                         _element("ds:SignatureValue", {}, base64.b64encode(signed).decode()),
                         xmlns=f' xmlns:ds="{DSIG}"')
    return build(signature).encode()


# --- the connector ----------------------------------------------------------------------

class SuccessFactorsConnector:
    kind = "successfactors"
    sap_capabilities = SUCCESSFACTORS_ODATA
    resample = True  # records change in place: never skipped as unchanged (gap O1)

    def __init__(self, *, api_url: str, company_id: str, entities: list[str] | None = None,
                 mode: str = "sampled", sample_rows: int = 1000, client_id: str | None = None,
                 as_of_date: str | None = None, from_date: str | None = None,
                 to_date: str | None = None, filter_parent_date: bool = False,
                 user_id: str | None = None, private_key_secret: str | None = None,
                 username: str | None = None, password_secret: str | None = None,
                 mask: Callable[[str], str] = lambda name: name,
                 sleep: Callable[[float], None] | None = None):
        self.api_url = check_api_url(api_url)
        if not COMPANY_ID.match(company_id):
            raise SourceError("successfactors_company_invalid")
        self.company_id = company_id
        self.method = auth_method(client_id, user_id, private_key_secret, username, password_secret)
        self.client_id, self.user_id, self.private_key_secret = client_id, user_id, private_key_secret
        self.username, self.password_secret = username, password_secret
        self.entities = list(dict.fromkeys(entities if entities is not None else DEFAULT_ENTITIES))
        if not all(NAME.match(name) for name in self.entities):
            raise SourceError("successfactors_entity_invalid")
        self.effective_query = effective_date_query(as_of_date, from_date, to_date,
                                                    filter_parent_date)
        if as_of_date is not None:
            self.effective_dating = {"mode": "as_of", "as_of_date": as_of_date,
                                     "filter_parent_date": filter_parent_date}
        elif from_date is not None:
            self.effective_dating = {"mode": "date_range", "from_date": from_date,
                                     "to_date": to_date,
                                     "filter_parent_date": filter_parent_date}
        else:
            self.effective_dating = {"mode": "provider_default_today",
                                     "filter_parent_date": filter_parent_date}
        self.mode, self.sample_rows = mode, sample_rows
        self.mask = mask
        self.retention_rules: list[Any] = []  # set by the runner (gap O3)
        self.now_ms = 0
        self.stats = {"entities": 0, "entities_not_permitted": 0, "throttled_retries": 0}
        self._http = Http(self.stats, sleep)
        self._basic: str | None = None
        self._token: str | None = None
        self._service = ODataService(f"{self.api_url}/odata/v2", http=self._http,
                                     authorization=self._authorization,
                                     query=self.effective_query)

    # --- signing in ---------------------------------------------------------------------
    def _authorization(self, renew: bool) -> str | None:
        if self.method == "basic":
            if renew:
                return None  # a refused password is not tried again
            if self._basic is None:
                password = read_secret(str(self.password_secret), "successfactors_secret_unreadable")
                user = f"{self.username}@{self.company_id}:{password}"
                self._basic = base64.b64encode(user.encode()).decode()
            return f"Basic {self._basic}"
        if renew or self._token is None:
            self._token = self._fetch_token()
        return f"Bearer {self._token}"

    def _fetch_token(self) -> str:
        """A SAML assertion signed here, exchanged at <api_url>/oauth/token."""
        key = private_key(read_secret(str(self.private_key_secret), "successfactors_secret_unreadable"))
        token_url = f"{self.api_url}/oauth/token"
        assertion = saml_assertion(key, user_id=str(self.user_id), api_key=str(self.client_id),
                                   recipient=token_url, now=time.time())
        body = urllib.parse.urlencode({
            "company_id": self.company_id, "client_id": self.client_id, "grant_type": GRANT,
            "assertion": base64.b64encode(assertion).decode()}).encode()
        request = urllib.request.Request(token_url, data=body, headers={
            "Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded"},
            method="POST")
        try:
            token = json.loads(self._http.send(request))["access_token"]
        except HttpStatus as exc:
            raise SourceError("successfactors_unreachable" if exc.status == 0
                              else "successfactors_auth_failed") from None
        except (ValueError, KeyError, TypeError):
            raise SourceError("successfactors_auth_failed") from None
        if not isinstance(token, str) or not token:
            raise SourceError("successfactors_auth_failed")
        return token

    # --- listing ------------------------------------------------------------------------
    def list_assets(self) -> Iterator[AssetRef]:
        names, refused = [], 0
        for name in self.entities:
            try:
                self._service.records(name, 1)
            except HttpStatus as exc:
                if exc.status not in (400, 403, 404):
                    raise source_error("successfactors", exc) from None
                refused += 1  # not readable by the API user, or not in this instance
                continue
            names.append(name)
        self.stats["entities_not_permitted"] = refused
        if not names:
            raise SourceError("successfactors_forbidden")
        for name in names:
            self.stats["entities"] += 1
            yield AssetRef(locator=name, filename=f"{name}.sqltable",
                           digest=("successfactors:" + self.mode + ":" + hashlib.sha256(
                               json.dumps(self.effective_dating, sort_keys=True,
                                          separators=(",", ":")).encode()).hexdigest()),
                           metadata={"kind": "table",
                                     "effective_dating": self.effective_dating})

    def refs_for(self, locators: list[str]) -> list[AssetRef]:  # no change watch for records
        raise SourceError("watch_not_supported")

    # --- reading ------------------------------------------------------------------------
    def _entity(self, ref: AssetRef) -> str:
        if ref.locator not in self.entities:
            raise AssetReadError("sql_table_unreadable")
        return ref.locator

    def probe(self, ref: AssetRef) -> None:
        """Read one record (for `sources test`)."""
        try:
            self._service.records(self._entity(ref), 1)
        except HttpStatus as exc:
            raise read_error("successfactors", exc) from None

    def read(self, ref: AssetRef) -> bytes:
        raise AssetReadError("sql_tables_are_read_as_rows")

    def scan(self, ref: AssetRef, *, checkpoint: str | None = None,
             checkpoint_key: Any = None, checkpoint_context: str | None = None,
             start_part: int = 0, record_fingerprinter: Any = None
             ) -> tuple[list[Document] | ODataParts, str, dict[str, Any]]:
        """(documents, coverage, extra metadata) for one entity, as SqlConnector.scan."""
        name = self._entity(ref)
        try:
            return scan_set(self._service, name, mode=self.mode, sample_rows=self.sample_rows,
                            mask=self.mask, retention_rules=self.retention_rules,
                            now_ms=self.now_ms, checkpoint=checkpoint,
                            checkpoint_key=checkpoint_key,
                            checkpoint_context=checkpoint_context, start_part=start_part,
                            read_prefix="successfactors",
                            record_fingerprinter=record_fingerprinter)
        except HttpStatus as exc:
            raise read_error("successfactors", exc) from None
