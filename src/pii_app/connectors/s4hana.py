"""SAP S/4HANA business data through its OData v2 or v4 APIs (gap T102). Standard library only.

The default service is the Business Partner API (/sap/opu/odata/sap/API_BUSINESS_PARTNER):
business partners, customers, suppliers, their addresses, email addresses, phone numbers and
bank details. `services` names others; `odata_version` selects the configured service protocol.

- One asset per entity set of each service, listed from the service document, with
  include/exclude on entity set names. A service the system does not have (404) or will not
  show the user (403) is counted; none at all fails the source (s4hana_service_missing, or
  s4hana_forbidden when one refused).
- Each entity set is read as a table (connectors/odata.py, sql.rows_result): sampled, full or
  metadata_only. Where EDMX declares key fields, paged reads request those keys in stable order;
  this does not create a source snapshot or justify full coverage for a multipage scan.
- Sign-in is either Basic (a communication or technical user and its password) or OAuth 2.0
  client credentials (token_url, client_id and a client secret): exactly one. The credentials
  go only to base_url, the client secret only to token_url; both must be https (plain http
  only on this machine, for tests). Redirects are never followed (connectors/http.py).
- An optional sap_client (three digits) is sent as sap-client= on every request to the system.
- The scanner only reads (GET). Errors carry fixed codes (s4hana_*), never a value or a secret.
"""

import base64
import fnmatch
import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from typing import Any

from ..schema import Document
from .base import AssetReadError, AssetRef, SourceError, read_secret
from .http import Http, HttpStatus, check_endpoint
from .odata import NAME, ODataParts, ODataService, read_error, scan_set, source_error
from .sap_contract import S4HANA_ODATA_V2, S4HANA_ODATA_V4

DEFAULT_SERVICES = ["/sap/opu/odata/sap/API_BUSINESS_PARTNER"]
SERVICE_PATH = re.compile(r"^(/[A-Za-z0-9_.;=~-]{1,200}){1,20}$")
SAP_CLIENT = re.compile(r"^[0-9]{3}$")
USERNAME = re.compile(r"^[^:\s]{1,256}$")


def check_base_url(url: str) -> str:
    """The system's URL without a trailing slash: https (http only on this machine), with no
    user, query or fragment."""
    url = check_endpoint(url, "s4hana_endpoint_not_https")
    parts = urllib.parse.urlsplit(url)
    if not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        raise SourceError("s4hana_endpoint_invalid")
    return url


def check_service(path: str) -> str:
    """A service path (/sap/opu/odata/sap/API_BUSINESS_PARTNER), without a trailing slash."""
    path = path.rstrip("/")
    if not SERVICE_PATH.match(path) or any(s in (".", "..") for s in path.split("/")):
        raise SourceError("s4hana_service_invalid")
    return path


def auth_method(username: str | None, password_secret: str | None, token_url: str | None,
                client_id: str | None, client_secret_secret: str | None) -> str:
    """"basic" or "client_credentials": exactly one sign-in, complete; else
    s4hana_auth_method_invalid."""
    basic = (username, password_secret)
    oauth = (token_url, client_id, client_secret_secret)
    if all(v is not None for v in basic) and all(v is None for v in oauth):
        if not USERNAME.match(str(username)):
            raise SourceError("s4hana_auth_method_invalid")
        return "basic"
    if all(v is not None for v in oauth) and all(v is None for v in basic):
        return "client_credentials"
    raise SourceError("s4hana_auth_method_invalid")


class S4HanaConnector:
    kind = "s4hana"
    sap_capabilities = S4HANA_ODATA_V2
    resample = True  # records change in place: never skipped as unchanged (gap O1)

    def __init__(self, *, base_url: str, services: list[str] | None = None,
                 include: list[str] | None = None, exclude: list[str] | None = None,
                 mode: str = "sampled", sample_rows: int = 1000, sap_client: str | None = None,
                 odata_version: str = "v2",
                 username: str | None = None, password_secret: str | None = None,
                 token_url: str | None = None, client_id: str | None = None,
                 client_secret_secret: str | None = None,
                 mask: Callable[[str], str] = lambda name: name,
                 sleep: Callable[[float], None] | None = None):
        self.base_url = check_base_url(base_url)
        if odata_version not in {"v2", "v4"}:
            raise SourceError("s4hana_odata_version_invalid")
        self.odata_version = odata_version
        self.sap_capabilities = S4HANA_ODATA_V4 if odata_version == "v4" else S4HANA_ODATA_V2
        self.method = auth_method(username, password_secret, token_url, client_id,
                                  client_secret_secret)
        self.token_url = (check_endpoint(token_url, "s4hana_endpoint_not_https")
                          if token_url is not None else None)
        if sap_client is not None and not SAP_CLIENT.match(sap_client):
            raise SourceError("s4hana_sap_client_invalid")
        self.sap_client = sap_client  # sap R9: the tenant a resume cursor is bound to
        self.username, self.password_secret = username, password_secret
        self.client_id, self.client_secret_secret = client_id, client_secret_secret
        self.include = include if include is not None else ["*"]
        self.exclude = exclude or []
        self.mode, self.sample_rows = mode, sample_rows
        self.mask = mask
        self.retention_rules: list[Any] = []  # set by the runner (gap O3)
        self.now_ms = 0
        self.stats = {"services": 0, "services_not_found": 0, "services_not_permitted": 0,
                      "entity_sets": 0, "throttled_retries": 0}
        self._http = Http(self.stats, sleep)
        self._basic: str | None = None
        self._token: str | None = None
        query = {"sap-client": sap_client} if sap_client else {}
        self._services = {path: ODataService(self.base_url + path, http=self._http,
                                             authorization=self._authorization, query=query,
                                             version=odata_version)
                          for path in dict.fromkeys(check_service(s) for s in
                                                    (services or DEFAULT_SERVICES))}

    # --- signing in ---------------------------------------------------------------------
    def _authorization(self, renew: bool) -> str | None:
        if self.method == "basic":
            if renew:
                return None  # a refused password is not tried again
            if self._basic is None:
                password = read_secret(str(self.password_secret), "s4hana_secret_unreadable")
                self._basic = base64.b64encode(f"{self.username}:{password}".encode()).decode()
            return f"Basic {self._basic}"
        if renew or self._token is None:
            self._token = self._fetch_token()
        return f"Bearer {self._token}"

    def _fetch_token(self) -> str:
        """OAuth 2.0 client credentials at token_url; the client authenticates with HTTP Basic
        (RFC 6749 2.3.1). The token is sent to base_url only."""
        secret = read_secret(str(self.client_secret_secret), "s4hana_secret_unreadable")
        client = (urllib.parse.quote(str(self.client_id), safe="") + ":"
                  + urllib.parse.quote(secret, safe=""))
        request = urllib.request.Request(
            str(self.token_url), data=urllib.parse.urlencode({"grant_type": "client_credentials"}).encode(),
            headers={"Authorization": "Basic " + base64.b64encode(client.encode()).decode(),
                     "Accept": "application/json",
                     "Content-Type": "application/x-www-form-urlencoded"}, method="POST")
        try:
            token = json.loads(self._http.send(request))["access_token"]
        except HttpStatus as exc:
            raise SourceError("s4hana_unreachable" if exc.status == 0 else "s4hana_auth_failed") from None
        except (ValueError, KeyError, TypeError):
            raise SourceError("s4hana_auth_failed") from None
        if not isinstance(token, str) or not token:
            raise SourceError("s4hana_auth_failed")
        return token

    # --- listing ------------------------------------------------------------------------
    def _selected(self, name: str) -> bool:
        def matches(patterns: list[str]) -> bool:  # entity set names ignore case
            return any(fnmatch.fnmatch(name.lower(), p.lower()) for p in patterns)

        return matches(self.include) and not matches(self.exclude)

    def list_assets(self) -> Iterator[AssetRef]:
        found = missing = refused = 0
        for path, service in self._services.items():
            try:
                sets = service.entity_sets()
            except HttpStatus as exc:
                if exc.status == 404:
                    missing += 1  # not on this system, or not activated
                    continue
                if exc.status == 403:
                    refused += 1  # the user may not use this service
                    continue
                raise source_error("s4hana", exc) from None
            found += 1
            for name in sets:
                if not self._selected(name):
                    continue
                self.stats["entity_sets"] += 1
                yield AssetRef(locator=f"{path.strip('/')}/{name}", filename=f"{name}.sqltable",
                               # sap R9 (review N2): another client is another read
                               digest=f"s4hana:{self.odata_version}:{self.mode}" + (
                                   f":client={self.sap_client}" if self.sap_client else ""),
                               metadata={"kind": "table"})
        self.stats.update(services=found, services_not_found=missing,
                          services_not_permitted=refused)
        if not found:
            raise SourceError("s4hana_forbidden" if refused else "s4hana_service_missing")

    def refs_for(self, locators: list[str]) -> list[AssetRef]:  # no change watch for records
        raise SourceError("watch_not_supported")

    # --- reading ------------------------------------------------------------------------
    def _resolve(self, ref: AssetRef) -> tuple[ODataService, str]:
        path, _, name = ref.locator.rpartition("/")
        service = self._services.get("/" + path)
        if service is None or not NAME.match(name):
            raise AssetReadError("sql_table_unreadable")
        return service, name

    def probe(self, ref: AssetRef) -> None:
        """Read one record (for `sources test`)."""
        service, name = self._resolve(ref)
        try:
            service.records(name, 1)
        except HttpStatus as exc:
            raise read_error("s4hana", exc) from None

    def read(self, ref: AssetRef) -> bytes:
        raise AssetReadError("sql_tables_are_read_as_rows")

    def scan(self, ref: AssetRef, *, checkpoint: str | None = None,
             checkpoint_key: Any = None, checkpoint_context: str | None = None,
             start_part: int = 0, record_fingerprinter: Any = None
             ) -> tuple[list[Document] | ODataParts, str, dict[str, Any]]:
        """(documents, coverage, extra metadata) for one entity set, as SqlConnector.scan."""
        service, name = self._resolve(ref)
        try:
            return scan_set(service, name, mode=self.mode, sample_rows=self.sample_rows,
                            mask=self.mask, retention_rules=self.retention_rules,
                            now_ms=self.now_ms, checkpoint=checkpoint,
                            checkpoint_key=checkpoint_key,
                            checkpoint_context=checkpoint_context, start_part=start_part,
                            record_fingerprinter=record_fingerprinter)
        except HttpStatus as exc:
            raise read_error("s4hana", exc) from None
