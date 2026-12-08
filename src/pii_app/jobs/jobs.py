"""Scan jobs: the job file schema and the runner.

One run of one job:

  drain old alerts -> take source lease (or skipped_locked)
    -> heartbeat thread keeps the lease alive (separate from slow assets)
    -> for each asset: skip if unchanged, else read -> extract -> detect
       -> fingerprint -> store (one fenced transaction per asset)
    -> finish run + enqueue alert events (one fenced transaction)
    -> drain alerts

A failed asset is recorded with coverage failed:<code> and its earlier
findings are kept (never reported as removed). A run that loses its lease
stops at the next write and is marked superseded. Nothing here logs paths,
values or secrets: logs carry run, source and asset ids and fixed codes.
"""

import hashlib
import json
import logging
import os
import re
import threading
import time
from collections import Counter, deque
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Annotated, Any, Literal, Self, cast

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ..audit.keys import KeyRing, load_ledger_key
from ..audit.normalize import NORMALIZATION_VERSION
from ..connectors.base import AssetReadError, AssetRef, Parts, SourceError, discovery, mask_locator
from ..connectors.budget import Budget
from ..connectors.budget import using as using_budget
from ..connectors.fs import FsConnector
from ..connectors.sap_contract import bind_connector_contract, capabilities_of, connector_contract
from ..connectors.sql import TableParts
from ..detectors.merge import MERGE_VERSION
from ..extract.core import EXTRACTION_VERSION, extract_documents
from ..extract.properties import READERS as CREATED_READERS
from ..extract.properties import created_ms
from ..pipeline import Pipeline
from ..policy.engine import JURISDICTION_PATTERN
from ..policy.policy import POLICY_VERSION
from ..resolution.resolve import RESOLUTION_VERSION
from ..schema import ScanError, ScanResult
from ..settings import Settings
from ..store.store import AssetRecord, LeaseLost, Store
from .alerts import build_sink, drain
from .diff import complete_read
from .files import FileParts, streams
from .tasks import LedgerError, unseal_checkpoint, unseal_keyset_checkpoint

log = logging.getLogger(__name__)

# NAME_BASED_CANDIDATE: a metadata-only SQL table whose column names suggest
# personal data (gap A9); no value was read, so it is never a detection.
TIER_ORDER = ("RESTRICTED", "CONFIDENTIAL", "NAME_BASED_CANDIDATE", "UNDETERMINED")

EXIT_OK = 0
EXIT_ALERTS_PENDING = 4
EXIT_PARTIAL = 5
EXIT_SUPERSEDED = 6


class JobConfigError(Exception):
    """Invalid job file. Carries field locations only, never field values."""

    def __init__(self, code: str, fields: list[str] | None = None):
        self.code = code
        self.fields = fields or []
        super().__init__(code)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CopybookRule(_Strict):
    """Mainframe record files decoded with a COBOL copybook (mainframe.py)."""

    include: str  # a pattern, like the source's include list
    copybook: str  # path to the copybook text
    encoding: Literal["cp037", "cp500", "cp1140", "cp273", "cp1047", "ascii", "latin-1"] = "cp037"
    # fixed: records back to back; rdw: RECFM=V with record descriptors; bdw: RECFM=VB
    record_format: Literal["fixed", "rdw", "bdw"] = "fixed"


class FsSource(_Strict):
    kind: Literal["fs"]
    root: str
    include: list[str] = Field(default_factory=lambda: ["**"])
    exclude: list[str] = Field(default_factory=list)
    copybooks: list[CopybookRule] = Field(default_factory=list)
    # gap T51d (engine plan R-ING-5): a larger file is not read; it is recorded as failed
    # with file_size_limit, as a file over the extraction limit is, so coverage shows it.
    max_file_bytes: int | None = Field(default=None, ge=1)


class LogsSource(_Strict):
    """gap T144 (infra T9, R16): a folder of log files (connectors/logs.py), each read from where
    its last read ended; rotated names and gzip archives read as logs."""
    kind: Literal["logs"]
    root: str
    include: list[str] = Field(default_factory=lambda: ["**"])
    exclude: list[str] = Field(default_factory=list)
    # gap T145 (infra R16): live files (app.log) or rotated ones (app.log.1, .gz), so live traffic
    # and the backfill are two jobs, each with its own source and lease; all by default
    files: Literal["all", "live", "rotated"] = "all"


class SqlSource(_Strict):
    """A database (connectors/sql.py). The SQLAlchemy URL holds a password, so it
    lives in a mounted secret file, never in the job file."""

    kind: Literal["sql"]
    url_secret: str
    schemas: list[str] | None = None  # default: the connection's default schema
    include: list[str] = Field(default_factory=lambda: ["*"])  # table or schema.table patterns
    exclude: list[str] = Field(default_factory=list)
    mode: Literal["sampled", "full", "metadata_only"] = "sampled"
    sample_rows: int = Field(default=1000, ge=1, le=100_000)
    # A host-shared cap for checked-out SAP HANA connections, enforced by the store.
    max_concurrent_requests: int | None = Field(default=None, ge=1, le=256)
    # gap T142 (infra R10): read a replica only while it is at most this far behind its primary
    # (PostgreSQL, MySQL, MariaDB); off by default.
    max_replica_lag_seconds: int | None = Field(default=None, ge=0, le=86_400)


class Db2iSource(_Strict):
    """An IBM i database, DB2 for i (connectors/db2i.py; `ibmi` extra; gap T53), through
    JTOpen. The password lives in a mounted secret file, never in the job file."""

    kind: Literal["db2i"]
    # A host name or IPv4 address only: it goes into the JDBC URL, where ";" or "/" would
    # add connection properties.
    host: str = Field(pattern=r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
    user: str = Field(min_length=1, max_length=128)
    password_secret: str
    # As the catalogue stores them: IBM i names are upper case unless created quoted.
    libraries: list[Annotated[str, Field(pattern=r"^[A-Z0-9_#$@]{1,128}$")]] = Field(
        min_length=1)
    include: list[str] = Field(default_factory=lambda: ["*"])  # table or LIBRARY.table patterns
    exclude: list[str] = Field(default_factory=list)
    mode: Literal["sampled", "full", "metadata_only"] = "sampled"
    sample_rows: int = Field(default=1000, ge=1, le=100_000)
    tls: bool = True
    driver_jar: str = "/opt/jtopen/jt400.jar"  # connectors/db2i.py DEFAULT_JAR


def _sap_rfc_default_tables() -> list[str]:
    from ..connectors.sap_rfc import DEFAULT_TABLES

    return list(DEFAULT_TABLES)


class SapRfcSource(_Strict):
    """SAP ECC / S/4 ABAP tables through RFC_READ_TABLE over SAP's SOAP-RFC service
    (connectors/sap_rfc.py; gap T105). The RFC user's password lives in a mounted secret file,
    never in the job file."""

    kind: Literal["sap_rfc"]
    base_url: str  # the system's https ICM address: https://<host>:<port>
    sap_client: str = Field(pattern=r"^[0-9]{3}$")
    user: str = Field(min_length=1, max_length=40)
    password_secret: str
    tables: list[Annotated[str, Field(pattern=r"^[A-Z0-9_/]{1,30}$")]] = Field(
        default_factory=_sap_rfc_default_tables, min_length=1, max_length=500)
    mode: Literal["sampled", "full", "metadata_only"] = "sampled"
    sample_rows: int = Field(default=1000, ge=1, le=100_000)
    max_rows: int = Field(default=100_000, ge=1, le=10_000_000)
    hr_approved: bool = False

    @model_validator(mode="after")
    def _https(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.sap_rfc import check_base_url

        if any(table.startswith("PA") for table in self.tables) and not self.hr_approved:
            raise ValueError("sap_rfc_hr_approval_required")

        try:
            check_base_url(self.base_url)
        except SourceError:
            raise ValueError("base_url must be https://<host>:<port>, with no path") from None
        return self


class S3Source(_Strict):
    """An S3 bucket or S3-compatible store (connectors/s3.py; `s3` extra)."""

    kind: Literal["s3"]
    bucket: str = Field(min_length=3, max_length=255)
    prefix: str = ""
    region: str | None = None
    endpoint_url: str | None = None  # S3-compatible stores (MinIO, Ceph)
    credentials_secret: str | None = None  # JSON key file; none = the default chain
    include: list[str] = Field(default_factory=lambda: ["**"])
    exclude: list[str] = Field(default_factory=list)


class SftpSource(_Strict):
    """An SFTP server (connectors/sftp.py; `sftp` extra). The host key is pinned
    by a known_hosts secret; credentials come from secret files."""

    kind: Literal["sftp"]
    host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=22, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=64)
    known_hosts_secret: str
    key_secret: str | None = None
    password_secret: str | None = None
    root: str = "."
    include: list[str] = Field(default_factory=lambda: ["**"])
    exclude: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _one_credential(self) -> Self:
        if not (self.key_secret or self.password_secret):
            raise ValueError("key_secret or password_secret is required")
        return self


class SharePointSource(_Strict):
    """A SharePoint Online library via Microsoft Graph (connectors/sharepoint.py)."""

    kind: Literal["sharepoint"]
    tenant_id: str = Field(min_length=1, max_length=100)
    client_id: str = Field(min_length=1, max_length=100)
    client_secret_secret: str
    refresh_token_secret: str | None = None  # web W43c: a person signed in (delegated)
    site_hostname: str = Field(min_length=1, max_length=253)  # contoso.sharepoint.com
    site_path: str = ""  # sites/HR
    drive: str = "Documents"
    folder: str = ""
    include: list[str] = Field(default_factory=lambda: ["**"])
    exclude: list[str] = Field(default_factory=list)
    graph_url: str = "https://graph.microsoft.com/v1.0"  # national clouds differ
    authority: str = "https://login.microsoftonline.com"

    @model_validator(mode="after")
    def _https(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.sharepoint import _check_endpoint

        try:
            _check_endpoint(self.graph_url)
            _check_endpoint(self.authority)
        except SourceError:
            raise ValueError("graph_url and authority must be https") from None
        return self


class OneDriveSource(_Strict):
    """One user's OneDrive for Business via Microsoft Graph (connectors/onedrive.py; gap T60)."""

    kind: Literal["onedrive"]
    tenant_id: str = Field(min_length=1, max_length=100)
    client_id: str = Field(min_length=1, max_length=100)
    client_secret_secret: str
    refresh_token_secret: str | None = None  # web W43c: a person signed in (delegated)
    user: str = Field(min_length=1, max_length=320)  # sign-in name (UPN) or object ID
    folder: str = ""
    include: list[str] = Field(default_factory=lambda: ["**"])
    exclude: list[str] = Field(default_factory=list)
    graph_url: str = "https://graph.microsoft.com/v1.0"
    authority: str = "https://login.microsoftonline.com"

    @model_validator(mode="after")
    def _https(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.http import check_endpoint

        try:
            check_endpoint(self.graph_url, "onedrive_endpoint_not_https")
            check_endpoint(self.authority, "onedrive_endpoint_not_https")
        except SourceError:
            raise ValueError("graph_url and authority must be https") from None
        return self


def _salesforce_default_include() -> list[str]:
    from ..connectors.salesforce import DEFAULT_INCLUDE

    return list(DEFAULT_INCLUDE)


class M365MailSource(_Strict):
    """The listed mailboxes of Microsoft 365 via Microsoft Graph (connectors/m365mail.py; gap T63):
    every message, bodies and attachments. Only these mailboxes are read."""

    kind: Literal["m365mail"]
    tenant_id: str = Field(min_length=1, max_length=100)
    client_id: str = Field(min_length=1, max_length=100)
    client_secret_secret: str
    refresh_token_secret: str | None = None
    mailboxes: list[Annotated[str, Field(pattern=r"^[^\s/?#]{1,320}$")]] = Field(
        min_length=1, max_length=500)
    since_days: int | None = Field(default=None, ge=1, le=3650)  # received in the last N days
    graph_url: str = "https://graph.microsoft.com/v1.0"
    authority: str = "https://login.microsoftonline.com"

    @model_validator(mode="after")
    def _https(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.http import check_endpoint

        try:
            check_endpoint(self.graph_url, "m365mail_endpoint_not_https")
            check_endpoint(self.authority, "m365mail_endpoint_not_https")
        except SourceError:
            raise ValueError("graph_url and authority must be https") from None
        return self


class SharePointServerSource(_Strict):
    """A SharePoint Server (on-premises) library via its REST API, NTLM sign-in
    (connectors/spserver.py; gap T64). The service account's password lives in a mounted
    secret file, never in the job file."""

    kind: Literal["spserver"]
    site_url: str = Field(min_length=1, max_length=2048)  # https://sp.corp.example/sites/HR
    username: str = Field(min_length=1, max_length=256)   # CORP\\svc-scan or svc-scan@corp.example
    password_secret: str
    library: str = Field(default="Shared Documents", min_length=1, max_length=255)
    folder: str = ""
    include: list[str] = Field(default_factory=lambda: ["**"])
    exclude: list[str] = Field(default_factory=list)
    tls_verify: bool = True
    tls_ca: str | None = None  # a CA bundle file, for a private authority

    @model_validator(mode="after")
    def _https(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.http import check_endpoint

        try:
            check_endpoint(self.site_url, "spserver_endpoint_not_https")
        except SourceError:
            raise ValueError("site_url must be https: NTLM is never sent over plain http") from None
        return self

class SalesforceSource(_Strict):
    """A Salesforce org's records via the REST API (connectors/salesforce.py; gap T54). The
    Connected App's client secret lives in a mounted secret file, never in the job file."""

    kind: Literal["salesforce"]
    login_url: str  # the org's My Domain: https://example.my.salesforce.com
    client_id: str = Field(min_length=1, max_length=255)
    client_secret_secret: str
    refresh_token_secret: str | None = None  # web W43c: a person signed in (web server flow)
    include: list[str] = Field(default_factory=_salesforce_default_include)  # object API names
    exclude: list[str] = Field(default_factory=list)
    mode: Literal["sampled", "full", "metadata_only"] = "sampled"
    sample_rows: int = Field(default=1000, ge=1, le=100_000)
    # gap T54b: Salesforce Files (ContentVersion) as documents, matched by file name
    files: bool = False
    file_include: list[str] = Field(default_factory=lambda: ["**"])
    file_exclude: list[str] = Field(default_factory=list)
    api_version: str = Field(default="64.0", pattern=r"^[1-9][0-9]\.0$")

    @model_validator(mode="after")
    def _https(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.http import check_endpoint

        try:
            check_endpoint(self.login_url, "salesforce_endpoint_not_https")
        except SourceError:
            raise ValueError("login_url must be https") from None
        return self


def _hubspot_default_include() -> list[str]:
    from ..connectors.hubspot import DEFAULT_INCLUDE

    return list(DEFAULT_INCLUDE)


class HubSpotSource(_Strict):
    """HubSpot CRM records via the CRM v3 API (connectors/hubspot.py; gap T97). The private
    app's access token lives in a mounted secret file, never in the job file."""

    kind: Literal["hubspot"]
    access_token_secret: str
    include: list[str] = Field(default_factory=_hubspot_default_include)  # object names
    exclude: list[str] = Field(default_factory=list)
    mode: Literal["sampled", "full", "metadata_only"] = "sampled"
    sample_rows: int = Field(default=1000, ge=1, le=100_000)
    api_url: str = "https://api.hubapi.com"

    @model_validator(mode="after")
    def _https(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.http import check_endpoint

        try:
            check_endpoint(self.api_url, "hubspot_endpoint_not_https")
        except SourceError:
            raise ValueError("api_url must be https") from None
        return self


def _outreach_default_include() -> list[str]:
    from ..connectors.outreach import RESOURCES

    return list(RESOURCES)


class OutreachSource(_Strict):
    """Outreach records via the REST API v2 (connectors/outreach.py; gap T98), as the person
    who signed in: their refresh token and the app's client secret live in secret files (a
    saved source keeps them encrypted), never in the job file."""

    kind: Literal["outreach"]
    client_id: str = Field(min_length=1, max_length=255)
    client_secret_secret: str
    refresh_token_secret: str
    redirect_uri: str = Field(max_length=2048)  # the callback URL the sign-in used
    include: list[str] = Field(default_factory=_outreach_default_include)  # resource names
    exclude: list[str] = Field(default_factory=list)
    mode: Literal["sampled", "full", "metadata_only"] = "sampled"
    sample_rows: int = Field(default=1000, ge=1, le=100_000)
    api_url: str = "https://api.outreach.io"

    @model_validator(mode="after")
    def _https(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.http import check_endpoint

        try:
            check_endpoint(self.api_url, "outreach_endpoint_not_https")
            check_endpoint(self.redirect_uri, "outreach_endpoint_not_https")
        except SourceError:
            raise ValueError("api_url and redirect_uri must be https") from None
        return self


class SlackSource(_Strict):
    """Slack channel messages and files via the Web API (connectors/slack.py; gap T99): the
    channels the customer's own internal app was added to. Its bot token lives in a mounted
    secret file, never in the job file."""

    kind: Literal["slack"]
    bot_token_secret: str
    include: list[str] = Field(default_factory=lambda: ["*"])  # channel names
    exclude: list[str] = Field(default_factory=list)
    months: int = Field(default=12, ge=1, le=120)  # calendar months back, the current one included
    files: bool = True
    api_url: str = "https://slack.com/api"
    files_url: str = "https://files.slack.com"

    @model_validator(mode="after")
    def _https(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.http import check_endpoint

        try:
            check_endpoint(self.api_url, "slack_endpoint_not_https")
            check_endpoint(self.files_url, "slack_endpoint_not_https")
        except SourceError:
            raise ValueError("api_url and files_url must be https") from None
        return self


class HighspotSource(_Strict):
    """Highspot content via its REST API v1.0 (connectors/highspot.py; gap T100). The API
    secret lives in a mounted secret file, never in the job file."""

    kind: Literal["highspot"]
    api_url: str  # the instance's API host: https://api-su2.highspot.com/v1.0
    client_key: str = Field(min_length=1, max_length=255)
    client_secret_secret: str
    include: list[str] = Field(default_factory=lambda: ["*"])  # spot titles
    exclude: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _https(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.highspot import check_api_url

        try:
            check_api_url(self.api_url)
        except SourceError:
            raise ValueError("api_url must be https on a highspot.com host") from None
        return self


class GoogleDriveSource(_Strict):
    """Google Drive files via the Drive API (connectors/gdrive.py; gap T55). The service
    account's JSON key lives in a mounted secret file, never in the job file."""

    kind: Literal["gdrive"]
    credentials_secret: str | None = None  # a service account's key; or, signed in (web W43c):
    client_id: str | None = Field(default=None, max_length=255)  # the OAuth client
    client_secret_secret: str | None = None
    refresh_token_secret: str | None = None
    # A folder's id (from its URL), "root" (My Drive), or with drive_id a shared drive's root.
    folder_id: str = Field(default="root", pattern=r"^[A-Za-z0-9_-]{1,200}$")
    drive_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,200}$")
    # Domain-wide delegation: the user the service account acts as.
    subject: str | None = Field(default=None, pattern=r"^[^@\s]{1,64}@[^@\s]{1,253}$")
    include: list[str] = Field(default_factory=lambda: ["**"])
    exclude: list[str] = Field(default_factory=list)
    api_url: str = "https://www.googleapis.com"
    token_url: str = "https://oauth2.googleapis.com/token"

    @model_validator(mode="after")
    def _https(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.http import check_endpoint

        try:
            check_endpoint(self.api_url, "gdrive_endpoint_not_https")
            check_endpoint(self.token_url, "gdrive_endpoint_not_https")
        except SourceError:
            raise ValueError("api_url and token_url must be https") from None
        signed_in = (self.client_id, self.client_secret_secret, self.refresh_token_secret)
        if (self.credentials_secret is None) == (not all(signed_in)) or (
                self.credentials_secret is not None and any(signed_in)):
            raise ValueError("a service account key, or a client with a refresh token (not both)")
        return self


class FirebaseSource(_Strict):
    """Firebase: Firestore, Authentication users, Storage files and the Realtime Database of one
    project (connectors/firebase.py; gap T101). The service account's JSON key lives in a mounted
    secret file, never in the job file."""

    kind: Literal["firebase"]
    project_id: str = Field(pattern=r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")  # Google Cloud's rule
    credentials_secret: str
    firestore: bool = True
    users: bool = True
    storage: bool = True
    realtime_database: bool = True
    database: str = Field(default="(default)", pattern=r"^(\(default\)|[a-z][a-z0-9-]{3,62})$")
    database_url: str | None = None  # default: https://<project_id>-default-rtdb.firebaseio.com
    storage_bucket: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]$")
    include: list[str] = Field(default_factory=lambda: ["*"])  # collection ids, database keys
    exclude: list[str] = Field(default_factory=list)
    file_include: list[str] = Field(default_factory=lambda: ["**"])  # Storage paths
    file_exclude: list[str] = Field(default_factory=list)
    mode: Literal["sampled", "full", "metadata_only"] = "sampled"
    sample_rows: int = Field(default=1000, ge=1, le=100_000)
    firestore_url: str = "https://firestore.googleapis.com"
    auth_url: str = "https://identitytoolkit.googleapis.com"
    storage_url: str = "https://storage.googleapis.com"
    token_url: str = "https://oauth2.googleapis.com/token"

    @model_validator(mode="after")
    def _checks(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.firebase import check_database_url
        from ..connectors.http import check_endpoint

        if not (self.firestore or self.users or self.storage or self.realtime_database):
            raise ValueError("choose at least one part: firestore, users, storage, realtime_database")
        try:
            for url in (self.firestore_url, self.auth_url, self.storage_url, self.token_url):
                check_endpoint(url, "firebase_endpoint_not_https")
            if self.database_url is not None:
                check_database_url(self.database_url)
        except SourceError:
            raise ValueError("endpoints must be https; database_url on firebaseio.com or "
                             "firebasedatabase.app") from None
        return self


def _s4hana_default_services() -> list[str]:
    from ..connectors.s4hana import DEFAULT_SERVICES

    return list(DEFAULT_SERVICES)


class S4HanaSource(_Strict):
    """SAP S/4HANA business data through its OData v2 or v4 APIs (connectors/s4hana.py; gap T102).
    Basic (username, password_secret) or OAuth 2.0 client credentials (token_url, client_id,
    client_secret_secret), exactly one; the secrets live in mounted files, never in the job file."""

    kind: Literal["s4hana"]
    base_url: str  # the system: https://my-s4.example.com
    services: list[str] = Field(default_factory=_s4hana_default_services, min_length=1, max_length=50)
    odata_version: Literal["v2", "v4"] = "v2"
    include: list[str] = Field(default_factory=lambda: ["*"])  # entity set names
    exclude: list[str] = Field(default_factory=list)
    mode: Literal["sampled", "full", "metadata_only"] = "sampled"
    sample_rows: int = Field(default=1000, ge=1, le=100_000)
    sap_client: str | None = Field(default=None, pattern=r"^[0-9]{3}$")
    username: str | None = None
    password_secret: str | None = None
    token_url: str | None = None
    client_id: str | None = Field(default=None, min_length=1, max_length=255)
    client_secret_secret: str | None = None

    @model_validator(mode="after")
    def _checks(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.http import check_endpoint
        from ..connectors.s4hana import auth_method, check_base_url, check_service

        try:
            auth_method(self.username, self.password_secret, self.token_url, self.client_id,
                        self.client_secret_secret)
        except SourceError:
            raise ValueError("sign in with username and password_secret, or with token_url, "
                             "client_id and client_secret_secret") from None
        try:
            check_base_url(self.base_url)
            if self.token_url is not None:
                check_endpoint(self.token_url, "s4hana_endpoint_not_https")
            for service in self.services:
                check_service(service)
        except SourceError:
            raise ValueError("base_url and token_url must be https; services are OData service "
                             "paths (/sap/opu/odata/sap/API_BUSINESS_PARTNER)") from None
        return self


def _successfactors_default_entities() -> list[str]:
    from ..connectors.successfactors import DEFAULT_ENTITIES

    return list(DEFAULT_ENTITIES)


class SuccessFactorsSource(_Strict):
    """SAP SuccessFactors employee data through the OData v2 API (connectors/successfactors.py;
    gap T103). OAuth 2.0 SAML bearer (client_id = the API key, user_id, private_key_secret) or
    Basic (username, password_secret), exactly one; the secrets live in mounted files."""

    kind: Literal["successfactors"]
    api_url: str  # the API host: https://api4.successfactors.com
    company_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    entities: list[str] = Field(default_factory=_successfactors_default_entities, min_length=1,
                                max_length=200)
    mode: Literal["sampled", "full", "metadata_only"] = "sampled"
    sample_rows: int = Field(default=1000, ge=1, le=100_000)
    as_of_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    from_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    to_date: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    filter_parent_date: bool = False
    client_id: str | None = Field(default=None, min_length=1, max_length=255)
    user_id: str | None = None
    private_key_secret: str | None = None
    username: str | None = None
    password_secret: str | None = None

    @model_validator(mode="after")
    def _checks(self) -> Self:
        from ..connectors.base import SourceError
        from ..connectors.odata import NAME
        from ..connectors.successfactors import auth_method, check_api_url, effective_date_query

        try:
            auth_method(self.client_id, self.user_id, self.private_key_secret, self.username,
                        self.password_secret)
        except SourceError:
            raise ValueError("sign in with client_id, user_id and private_key_secret, or with "
                             "username and password_secret") from None
        try:
            check_api_url(self.api_url)
            effective_date_query(self.as_of_date, self.from_date, self.to_date,
                                 self.filter_parent_date)
        except SourceError:
            raise ValueError("SuccessFactors endpoint or effective-date scope is invalid") from None
        if not all(NAME.match(name) for name in self.entities):
            raise ValueError("entities are OData entity names")
        return self


class MongoSource(_Strict):
    """MongoDB collections (connectors/mongodb.py; `mongodb` extra; gap T56). The URL holds a
    password, so it lives in a mounted secret file, never in the job file."""

    kind: Literal["mongodb"]
    url_secret: str
    # Default: every database but admin, local and config (MongoDB's own names rules).
    databases: list[Annotated[str, Field(pattern=r'^[^/\\. "$*<>:|?]{1,63}$')]] | None = None
    include: list[str] = Field(default_factory=lambda: ["*"])  # collection or db.collection
    exclude: list[str] = Field(default_factory=list)
    mode: Literal["sampled", "full", "metadata_only"] = "sampled"
    sample_rows: int = Field(default=1000, ge=1, le=100_000)


class WebhookAlert(_Strict):
    kind: Literal["webhook"]
    url_secret: str  # path to a mounted secret file holding the URL
    include_paths: bool = False  # masked locators in payloads; off by default


class SyslogAlert(_Strict):
    """Syslog to a SIEM: RFC 5424 with a CEF body (alerts.SyslogSink)."""

    kind: Literal["syslog"]
    host: str = Field(min_length=1, max_length=253)
    port: int | None = Field(default=None, ge=1, le=65535)  # 514 udp, 601 tcp, 6514 tls
    transport: Literal["udp", "tcp", "tls"] = "tls"
    ca_file: str | None = None  # CA bundle for a private SIEM certificate
    include_paths: bool = False


class EmailAlert(_Strict):
    """Email through SMTP (alerts.EmailSink)."""

    kind: Literal["email"]
    smtp_host: str = Field(min_length=1, max_length=253)
    port: int = Field(default=587, ge=1, le=65535)
    security: Literal["starttls", "tls", "none"] = "starttls"  # none: localhost only
    username: str | None = None
    password_secret: str | None = None
    sender: str = Field(pattern=r"^[^@\s]+@[^@\s]+$")
    recipients: list[str] = Field(min_length=1, max_length=50)
    include_paths: bool = False

    @model_validator(mode="after")
    def _checks(self) -> Self:
        if any(not re.match(r"^[^@\s,]+@[^@\s,]+$", r) for r in self.recipients):
            raise ValueError("recipients must be email addresses")
        if self.security == "none" and self.smtp_host not in ("localhost", "127.0.0.1", "::1"):
            raise ValueError("security none is only for a relay on localhost")
        return self


class TransformConfig(_Strict):
    """A transformed copy of a SQL source's tables (gap T27a; transform.py). The target's
    URL holds a password and write rights, so it lives in its own secret file."""

    target_url_secret: str
    target_schema: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
    style: str = "label"
    styles: dict[str, str] = Field(default_factory=dict)  # data type -> style
    style_options: dict[str, Any] = Field(default_factory=dict)
    data_types: list[str] | None = None  # None: every type detection finds
    # gap T27b: write the copy after each completed scheduled run (run and serve).
    after_each_run: bool = False
    # gap T44: a policy file decides each finding's action instead of style/styles.
    policy: str | None = None
    jurisdiction: str | None = Field(default=None, pattern=JURISDICTION_PATTERN)

    @model_validator(mode="after")
    def _policy_or_styles(self) -> Self:
        chosen = {"style", "styles", "style_options"} & self.model_fields_set
        if self.policy is not None and chosen:
            raise ValueError("policy replaces style, styles and style_options")
        if self.jurisdiction is not None and self.policy is None:
            raise ValueError("jurisdiction only applies with a policy")
        return self


# Sources supported by distributed task execution. SAP OData and SQL/HANA reads may commit
# bounded parts and resume them through the existing encrypted source checkpoints.
LEDGER_KINDS = ("fs", "s3", "sql", "s4hana", "successfactors", "sap_rfc")
DELTA_KINDS = ("sharepoint", "onedrive", "m365mail", "gdrive")  # gap T117 S9c: sources with a change feed


class Job(_Strict):
    version: Literal[1]
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
    source: (FsSource | SqlSource | Db2iSource | S3Source | SftpSource | SharePointSource
             | OneDriveSource | M365MailSource | SharePointServerSource | SalesforceSource
             | GoogleDriveSource | MongoSource | HubSpotSource | OutreachSource | SlackSource | HighspotSource
             | FirebaseSource | S4HanaSource | SuccessFactorsSource | SapRfcSource
             | LogsSource) = Field(
                 discriminator="kind")
    alerts: list[Annotated[WebhookAlert | SyslogAlert | EmailAlert, Field(discriminator="kind")]] = (
        Field(default_factory=list))
    full_rescan_every: int = Field(default=7, ge=1)
    interval_minutes: int | None = Field(default=None, ge=1, le=10080)  # for `serve`
    # `serve` also reads files as they change (gap C2); needs the "watch" extra.
    # The full run every interval_minutes stays: change events can be lost, and
    # network shares often deliver none.
    watch: bool = False
    schedule_hint: str | None = None
    retention_rules_ref: str | None = None
    transform: TransformConfig | None = None  # gap T27a
    # gap T112: how often the data changes and how costly it is to read (store.DATA_CLASSES):
    # the order `serve` reads due sources in; archive is read only when asked (Scan Now, run)
    data_class: Literal["hot", "warm", "cold", "archive"] = "warm"
    # gap T117: a SaaS source's requests per minute, shared by every worker reading it through
    # the store; none by default (the user's choice: no built-in limits). Providers' own
    # Retry-After is honoured without it.
    requests_per_minute: int | None = Field(default=None, ge=1)
    # gap T117 S9c: changes runs from the provider's change feed (Graph delta), every
    # changes_every_minutes between the full runs, which stay the reconciliation; off unless the
    # job asks (the user's choice). A full run takes the first checkpoint.
    changes: Literal["none", "delta"] = "none"
    changes_every_minutes: int | None = Field(default=None, ge=5, le=10080)
    # gap T130 (infra R29): distributed mode, chosen per job: `run` and `serve` queue this job's
    # full runs in the task ledger for the workers (PostgreSQL and PII_LEDGER_KEY_FILE); its
    # changes runs stay plain. Off by default: every other job runs as before.
    ledger: bool = False

    @model_validator(mode="after")
    def _watch_needs_folder(self) -> Self:
        if self.watch and self.source.kind != "fs":
            raise ValueError("watch is only for folder sources")
        if self.changes == "delta" and self.source.kind not in DELTA_KINDS:
            raise ValueError("changes: delta is only for " + ", ".join(DELTA_KINDS))
        if self.changes == "delta" and self.changes_every_minutes is None:
            raise ValueError("changes: delta needs changes_every_minutes")
        if self.ledger and self.source.kind not in LEDGER_KINDS:  # gap T130
            raise ValueError("ledger: true is only for " + ", ".join(LEDGER_KINDS))
        if self.transform is not None and self.source.kind != "sql":
            raise ValueError("transform is only for SQL sources")
        return self


def load_job(path: str) -> Job:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except OSError:
        raise JobConfigError("job_file_unreadable") from None
    except yaml.YAMLError:
        raise JobConfigError("job_file_not_yaml") from None
    try:
        job = Job.model_validate(raw)
    except ValidationError as exc:
        fields = sorted({".".join(str(part) for part in error["loc"]) for error in exc.errors()})
        raise JobConfigError("job_invalid", fields) from None
    if job.retention_rules_ref:  # a path to a rules file: check it now, not at the first run
        from ..policy.retention_policy import RetentionConfigError, load_rules

        try:
            load_rules(job.retention_rules_ref)
        except RetentionConfigError as exc:
            raise JobConfigError(exc.code, exc.fields) from None
    return job


class ScanOptions(_Strict):
    """web W113: choices for one requested scan of a saved source, from Choose Data and Configure
    Detection. Each narrows or widens only that run; the source's saved settings are unchanged.

    - objects: of what the source lists, read only these (masked locators, as the Data Inventory
      names them). The others are left as their last read recorded them (as an unchanged file is
      skipped), never taken to be gone.
    - full_read: read every listed object again, changed or not (the opposite of "only what changed").
    - files: a source with attached files (Salesforce, Slack) reads them, or not, this time.
    - data_types: look only for these. Findings of other types the last read held are carried
      forward (store.record_asset looked_for), never marked not found.
    """

    objects: list[Annotated[str, Field(min_length=1, max_length=1000)]] | None = Field(
        default=None, min_length=1, max_length=1000)
    full_read: bool = False
    files: bool | None = None
    data_types: list[Annotated[str, Field(min_length=1, max_length=100)]] | None = Field(
        default=None, min_length=1, max_length=500)

    def applied_to(self, job: "Job") -> "Job":
        """The job as this scan runs it: only `files` changes a setting, where the kind has one."""
        if self.files is None or "files" not in type(job.source).model_fields:
            return job
        return job.model_copy(update={"source": job.source.model_copy(update={"files": self.files})})


@dataclass(frozen=True)
class RunnerConfig:
    heartbeat_seconds: float = 15.0
    stale_after_seconds: float = 120.0
    claim_ttl_seconds: float = 300.0
    # web W41: a run the upload worker makes gives way, between files, to a queued upload
    # scan or redaction (uploads first, gap T59); it ends paused and is asked for again.
    yield_to_uploads: bool = False

    @classmethod
    def from_env(cls) -> "RunnerConfig":
        config = cls(
            heartbeat_seconds=float(os.getenv("PII_HEARTBEAT_SECONDS", "15")),
            stale_after_seconds=float(os.getenv("PII_LEASE_STALE_SECONDS", "120")),
            claim_ttl_seconds=float(os.getenv("PII_ALERT_CLAIM_TTL_SECONDS", "300")),
        )
        if config.stale_after_seconds < 2 * config.heartbeat_seconds:
            raise JobConfigError("lease_stale_must_be_at_least_twice_heartbeat")
        return config


@dataclass(frozen=True)
class RunOutcome:
    run_id: str
    status: str
    summary: dict[str, Any]
    exit_code: int


class _Heartbeat(threading.Thread):
    """Keeps the lease fresh independently of asset processing time, so a slow
    asset is not mistaken for a dead run. Sets `lost` if the lease moved."""

    def __init__(self, store: Store, lease: Any, interval: float):
        super().__init__(daemon=True)
        self.store, self.lease, self.interval = store, lease, interval
        self.stop = threading.Event()
        self.lost = threading.Event()

    def run(self) -> None:
        while not self.stop.wait(self.interval):
            try:
                self.store.heartbeat(self.lease)
            except LeaseLost:
                self.lost.set()
                return


def probe_source(connector: Any, limit: int | None = None) -> dict[str, Any]:
    """List the source and read its first asset, scanning and storing nothing: `sources
    test`, and Test Connection in the web UI (web W24). Counts and fixed codes only, never a
    name. With a limit, listing stops after that many assets ("more": True). Returns
    {"error": code} when the source cannot be listed, else {"status": "ok" | "failed",
    "assets", "more", "first_asset_read": None | "ok" | code}."""
    first, count, more = None, 0, False
    try:
        for ref in connector.list_assets():
            first = first or ref
            count += 1
            if limit is not None and count >= limit:
                more = True
                break
    except SourceError as exc:
        return {"error": exc.code}
    read = None
    if first is not None:
        try:
            getattr(connector, "probe", connector.read)(first)
            read = "ok"
        except AssetReadError as exc:
            read = exc.code
    return {"status": "ok" if read in (None, "ok") else "failed", "assets": count,
            "more": more, "first_asset_read": read}


def build_connector(job: Job, keyring: KeyRing | None = None) -> Any:
    source = job.source
    if source.kind == "sql":
        from ..connectors.sql import SqlConnector

        mask = (lambda name: mask_locator(name, keyring.fingerprint)) if keyring else (lambda n: n)
        return SqlConnector(source.url_secret, schemas=source.schemas, include=source.include,
                            exclude=source.exclude, mode=source.mode,
                            sample_rows=source.sample_rows, mask=mask,
                            max_replica_lag_seconds=source.max_replica_lag_seconds)
    if source.kind == "sap_rfc":  # gap T105
        from ..connectors.sap_rfc import SapRfcConnector

        mask = (lambda name: mask_locator(name, keyring.fingerprint)) if keyring else (lambda n: n)
        return SapRfcConnector(
            base_url=source.base_url, sap_client=source.sap_client, user=source.user,
            password_secret=source.password_secret, tables=source.tables, mode=source.mode,
            sample_rows=source.sample_rows, max_rows=source.max_rows,
            hr_approved=source.hr_approved, mask=mask)
    if source.kind == "db2i":  # gap T53
        from ..connectors.db2i import Db2iConnector

        mask = (lambda name: mask_locator(name, keyring.fingerprint)) if keyring else (lambda n: n)
        return Db2iConnector(source.host, source.user, source.password_secret, source.libraries,
                             include=source.include, exclude=source.exclude, mode=source.mode,
                             sample_rows=source.sample_rows, tls=source.tls,
                             driver_jar=source.driver_jar, mask=mask)
    if source.kind == "s3":
        from ..connectors.s3 import S3Connector

        return S3Connector(source.bucket, source.prefix, region=source.region,
                           endpoint_url=source.endpoint_url,
                           credentials_secret=source.credentials_secret,
                           include=source.include, exclude=source.exclude)
    if source.kind == "sftp":
        from ..connectors.sftp import SftpConnector

        return SftpConnector(source.host, port=source.port, username=source.username,
                             known_hosts_secret=source.known_hosts_secret,
                             key_secret=source.key_secret, password_secret=source.password_secret,
                             root=source.root, include=source.include, exclude=source.exclude)
    if source.kind == "sharepoint":
        from ..connectors.sharepoint import SharePointConnector

        return SharePointConnector(
            tenant_id=source.tenant_id, client_id=source.client_id,
            client_secret_secret=source.client_secret_secret, site_hostname=source.site_hostname,
            site_path=source.site_path, drive=source.drive, folder=source.folder,
            refresh_token_secret=source.refresh_token_secret,
            include=source.include, exclude=source.exclude, graph_url=source.graph_url,
            authority=source.authority)
    if source.kind == "onedrive":  # gap T60
        from ..connectors.onedrive import OneDriveConnector

        return OneDriveConnector(
            tenant_id=source.tenant_id, client_id=source.client_id,
            client_secret_secret=source.client_secret_secret, user=source.user,
            folder=source.folder, refresh_token_secret=source.refresh_token_secret,
            include=source.include, exclude=source.exclude,
            graph_url=source.graph_url, authority=source.authority)
    if source.kind == "spserver":  # gap T64
        from ..connectors.spserver import SharePointServerConnector

        return SharePointServerConnector(
            site_url=source.site_url, username=source.username,
            password_secret=source.password_secret, library=source.library, folder=source.folder,
            include=source.include, exclude=source.exclude, tls_verify=source.tls_verify,
            tls_ca=source.tls_ca)
    if source.kind == "m365mail":  # gap T63
        from ..connectors.m365mail import M365MailConnector

        return M365MailConnector(
            tenant_id=source.tenant_id, client_id=source.client_id,
            client_secret_secret=source.client_secret_secret,
            refresh_token_secret=source.refresh_token_secret, mailboxes=source.mailboxes,
            since_days=source.since_days, graph_url=source.graph_url, authority=source.authority)
    if source.kind == "salesforce":  # gap T54
        from ..connectors.salesforce import SalesforceConnector

        mask = (lambda name: mask_locator(name, keyring.fingerprint)) if keyring else (lambda n: n)
        return SalesforceConnector(
            login_url=source.login_url, client_id=source.client_id,
            client_secret_secret=source.client_secret_secret,
            refresh_token_secret=source.refresh_token_secret, include=source.include,
            exclude=source.exclude, mode=source.mode, sample_rows=source.sample_rows,
            files=source.files, file_include=source.file_include,
            file_exclude=source.file_exclude, api_version=source.api_version, mask=mask)
    if source.kind == "hubspot":  # gap T97
        from ..connectors.hubspot import HubSpotConnector

        mask = (lambda name: mask_locator(name, keyring.fingerprint)) if keyring else (lambda n: n)
        return HubSpotConnector(
            access_token_secret=source.access_token_secret, include=source.include,
            exclude=source.exclude, mode=source.mode, sample_rows=source.sample_rows,
            api_url=source.api_url, mask=mask)
    if source.kind == "outreach":  # gap T98
        from ..connectors.outreach import OutreachConnector

        mask = (lambda name: mask_locator(name, keyring.fingerprint)) if keyring else (lambda n: n)
        return OutreachConnector(
            client_id=source.client_id, client_secret_secret=source.client_secret_secret,
            refresh_token_secret=source.refresh_token_secret, redirect_uri=source.redirect_uri,
            include=source.include, exclude=source.exclude, mode=source.mode,
            sample_rows=source.sample_rows, api_url=source.api_url, mask=mask)
    if source.kind == "slack":  # gap T99
        from ..connectors.slack import SlackConnector

        return SlackConnector(
            bot_token_secret=source.bot_token_secret, include=source.include,
            exclude=source.exclude, months=source.months, files=source.files,
            api_url=source.api_url, files_url=source.files_url)
    if source.kind == "highspot":  # gap T100
        from ..connectors.highspot import HighspotConnector

        return HighspotConnector(
            api_url=source.api_url, client_key=source.client_key,
            client_secret_secret=source.client_secret_secret, include=source.include,
            exclude=source.exclude)
    if source.kind == "firebase":  # gap T101
        from ..connectors.firebase import FirebaseConnector

        mask = (lambda name: mask_locator(name, keyring.fingerprint)) if keyring else (lambda n: n)
        return FirebaseConnector(
            project_id=source.project_id, credentials_secret=source.credentials_secret,
            firestore=source.firestore, users=source.users, storage=source.storage,
            realtime_database=source.realtime_database, database=source.database,
            database_url=source.database_url, storage_bucket=source.storage_bucket,
            include=source.include, exclude=source.exclude, file_include=source.file_include,
            file_exclude=source.file_exclude, mode=source.mode, sample_rows=source.sample_rows,
            mask=mask, firestore_url=source.firestore_url, auth_url=source.auth_url,
            storage_url=source.storage_url, token_url=source.token_url)
    if source.kind == "s4hana":  # gap T102
        from ..connectors.s4hana import S4HanaConnector

        mask = (lambda name: mask_locator(name, keyring.fingerprint)) if keyring else (lambda n: n)
        return S4HanaConnector(
            base_url=source.base_url, services=source.services, include=source.include,
            exclude=source.exclude, mode=source.mode, sample_rows=source.sample_rows,
            sap_client=source.sap_client, odata_version=source.odata_version,
            username=source.username,
            password_secret=source.password_secret, token_url=source.token_url,
            client_id=source.client_id, client_secret_secret=source.client_secret_secret, mask=mask)
    if source.kind == "successfactors":  # gap T103
        from ..connectors.successfactors import SuccessFactorsConnector

        mask = (lambda name: mask_locator(name, keyring.fingerprint)) if keyring else (lambda n: n)
        return SuccessFactorsConnector(
            api_url=source.api_url, company_id=source.company_id, entities=source.entities,
            mode=source.mode, sample_rows=source.sample_rows, client_id=source.client_id,
            as_of_date=source.as_of_date, from_date=source.from_date, to_date=source.to_date,
            filter_parent_date=source.filter_parent_date,
            user_id=source.user_id, private_key_secret=source.private_key_secret,
            username=source.username, password_secret=source.password_secret, mask=mask)
    if source.kind == "mongodb":  # gap T56
        from ..connectors.mongodb import MongoConnector

        mask = (lambda name: mask_locator(name, keyring.fingerprint)) if keyring else (lambda n: n)
        return MongoConnector(source.url_secret, databases=source.databases,
                              include=source.include, exclude=source.exclude, mode=source.mode,
                              sample_rows=source.sample_rows, mask=mask)
    if source.kind == "gdrive":  # gap T55
        from ..connectors.gdrive import GoogleDriveConnector

        return GoogleDriveConnector(
            credentials_secret=source.credentials_secret, client_id=source.client_id,
            client_secret_secret=source.client_secret_secret,
            refresh_token_secret=source.refresh_token_secret, folder_id=source.folder_id,
            drive_id=source.drive_id, subject=source.subject, include=source.include,
            exclude=source.exclude, api_url=source.api_url, token_url=source.token_url)
    if source.kind == "logs":  # gap T144
        from ..connectors.logs import LogsConnector

        logs = LogsConnector(source.root, include=source.include, exclude=source.exclude,
                             files=source.files)
        if keyring is not None:  # the checkpoint's digests
            logs.mac, logs.key_id = keyring.mac, keyring.active
        return logs
    connector = FsConnector(source.root, source.include, source.exclude,
                            record_patterns=[rule.include for rule in source.copybooks],
                            max_file_bytes=source.max_file_bytes)
    if source.copybooks:
        from ..extract.mainframe import CopybookError, load_layout

        try:
            connector.layouts = [load_layout(rule.copybook, rule.encoding, rule.record_format)
                                 for rule in source.copybooks]
        except CopybookError as exc:
            raise JobConfigError(exc.code) from None
    return connector


# Findings of one streamed mainframe record file held for its transaction (about 13 KB each;
# /review of PR #8). Before streaming, such a file was refused over 10 MB.
MAX_FINDINGS_PER_RECORD_FILE = 50_000


def scan_config_hash(pipeline: Pipeline, settings: Settings) -> str:
    """Anything that changes detection output. A change forces rescans."""
    config: dict[str, Any] = {
        "detectors": [getattr(d, "name", type(d).__name__) for d in pipeline.detectors],
        "model_reference": pipeline.model_reference,
        "policy_version": POLICY_VERSION,
        "normalization_version": NORMALIZATION_VERSION,
        "ocr": settings.ocr,
        "ocr_lang": settings.ocr_lang,
        "force_pdf_ocr": settings.force_pdf_ocr,
        # web W31 (review of PR #9): what extraction reads; a new version rescans everything.
        "extraction_version": EXTRACTION_VERSION,
    }
    # Added only for non-default engines so existing Tesseract hashes (and the
    # skip-unchanged state built on them) stay valid.
    if settings.ocr_engine != "tesseract":
        config["ocr_engine"] = [settings.ocr_engine, settings.ocr_det_model,
                                settings.ocr_rec_model]
    # gap T24: the merge step only acts on model findings, so rules-only hashes stay valid.
    if pipeline.model_reference:
        config["merge_version"] = MERGE_VERSION
        config["resolution_version"] = RESOLUTION_VERSION  # gap T25
        if pipeline.verifier is not None:
            config["verifier"] = pipeline.verifier.name
        if pipeline.adjudicator is not None:  # gap T49; absent by default: hashes stay valid
            config["adjudicator"] = pipeline.adjudicator.endpoint
        # gap T51e: scores can differ on a GPU. Added only off the CPU, so the hashes of
        # runs before the device setting existed (all on the CPU) stay valid.
        devices = {getattr(d, "device", "cpu") for d in pipeline.detectors} - {"cpu"}
        if devices:
            config["device"] = sorted(devices)
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


def with_layouts(config_hash: str, connector: Any) -> str:
    """A changed copybook re-reads the files: its layouts are part of what reading them means
    (run_job; a ledger run's start and each of its workers, gap T125)."""
    if not getattr(connector, "layouts", None):
        return config_hash
    return hashlib.sha256(
        (config_hash + "".join(layout.fingerprint for layout in connector.layouts)).encode()
    ).hexdigest()


def run_versions(pipeline: Pipeline, keyring: KeyRing, config_hash: str,
                 connector_kind: str | None = None,
                 store_schema_revision: str | None = None,
                 protocol_version: str | None = None) -> dict[str, Any]:
    """What a run records it read with (run_job; a ledger run too, gap T114)."""
    versions = {
        "policy_version": POLICY_VERSION,
        "model_reference": pipeline.model_reference,
        "normalization_version": NORMALIZATION_VERSION,
        "extraction_version": EXTRACTION_VERSION,
        "result_schema_version": ScanResult.model_fields["schema_version"].default,
        "store_schema_revision": store_schema_revision,
        "key_id": keyring.active,
        "scan_config_hash": config_hash,
    }
    contract = connector_contract(connector_kind, protocol_version) if connector_kind else None
    if contract is not None:
        versions["connector_contract"] = contract
    return versions


# gap T120 (infra R2, R23): how far a full read of each kind is one consistent baseline.
# versioned_object: each object read is the version listed (S3: one GET If-Match its ETag);
# baseline_plus_changes: a full run plus the change feed from a checkpoint taken before it lists
# (job `changes: delta`); best_effort: no snapshot, an object changed while the run reads may be
# read in either state, and the next run reads it again. None of the kinds is a snapshot yet.
VERSIONED_KINDS = ("s3",)


def consistency_of(job: "Job") -> str:
    if job.changes == "delta":
        return "baseline_plus_changes"
    return "versioned_object" if job.source.kind in VERSIONED_KINDS else "best_effort"


def baseline_manifest(job: "Job", keyring: KeyRing, config_hash: str,
                      cutoff_ms: int) -> dict[str, Any]:
    """gap T120 (infra R2): what a full run's baseline is: its source scope (a keyed digest of
    the source settings, never names or paths), the detection settings it reads with, its
    cutoff (when it started, before it listed) and its consistency method. Recorded with the
    run's versions; a ledger run's workers read with the job as the run recorded it."""
    scope = json.dumps(job.source.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return {"scope": keyring.mac("baseline-scope", scope), "key_id": keyring.active,
            "config": config_hash, "cutoff_ms": cutoff_ms, "consistency": consistency_of(job)}


def tier_for(labels: Iterable[str]) -> str:
    labels = set(labels)
    for tier in TIER_ORDER[:-1]:
        if tier in labels:
            return tier
    return "CONFIDENTIAL" if labels else "UNDETERMINED"


_SAFE_CODE = re.compile(r"^[a-z0-9_]{1,80}$")


def safe_code(value: str) -> str:
    return value if _SAFE_CODE.match(value or "") else "unexpected_error"


GRAPH_KINDS = ("sharepoint", "onedrive", "m365mail")


def source_budget(job: Job, store: Store) -> Budget:
    """gap T117: the provider budget a job's requests share with every worker. Microsoft Graph
    throttles a tenant's app, so its sources (SharePoint, OneDrive, mail) share one per tenant and
    app. SAP OData and RFC sources share a system budget across named sources, SQL sources one
    per database host; any other source has its own."""
    source: Any = job.source
    if source.kind in GRAPH_KINDS:
        scope = f"graph:{source.tenant_id}:{source.client_id}"
    elif source.kind == "s4hana":
        scope = f"sap:s4hana:{source.base_url}"
    elif source.kind == "successfactors":
        scope = f"sap:successfactors:{source.api_url}:{source.company_id}:{source.client_id}"
    elif source.kind == "sap_rfc":
        scope = f"sap:rfc:{source.base_url}"
    elif source.kind == "sql":
        # sap R8: SQL jobs on one database host share its budget, whatever their names or
        # credential files: the connector's request hook (HANA's only) passes the host and port
        # it connected to, and the budget is keyed by scope and host. The URL secret is never
        # read here; only the connector reads it, when it connects.
        scope = "sql"
    else:
        scope = f"source:{job.name}"
    max_concurrent = getattr(source, "max_concurrent_requests", None)
    return Budget(store, scope, job.requests_per_minute, max_concurrent)


def run_job(
    job: Job,
    *,
    store: Store,
    pipeline: Pipeline,
    keyring: KeyRing,
    settings: Settings,
    config: RunnerConfig,
    connector: Any = None,
    only: set[str] | None = None,
    started_by: str | None = None,
    options: ScanOptions | None = None,
    delta: bool = False,
) -> RunOutcome:
    """One run of a job (_run_job), its requests under the source's provider budget (gap T117):
    a provider's long Retry-After defers the objects it touches, never sleeps. delta: a changes
    run from the source's change feed (gap T117 S9c)."""
    with using_budget(source_budget(job, store)):
        return _run_job(job, store=store, pipeline=pipeline, keyring=keyring, settings=settings,
                        config=config, connector=connector, only=only, started_by=started_by,
                        options=options, delta=delta)


def _feed_id(metadata: dict[str, Any]) -> Any:
    """The id a change feed names an object by: a Graph item's, a message's or a Drive file's."""
    return metadata.get("item_id") or metadata.get("message_id") or metadata.get("file_id")


def _gone(store: Store, source_id: str, changes: Any, handled: set[str]) -> list[str]:
    """gap T117 S9c: the assets a change feed's changes leave without a place: an item deleted,
    moved out or no longer selected; a file under a folder deleted, moved or renamed (its files
    were listed again under their new paths); a file read this run under another path (moved or
    renamed). Never one this run read or tried."""
    root = changes.state.get("root")
    moved = {_feed_id(ref.metadata) for ref in changes.refs}
    gone = []
    for asset_id, locator, metadata in store.asset_metadata_of(source_id):
        if locator in handled:
            continue
        item = _feed_id(metadata)
        if (root in changes.stale_folders or item in changes.gone_items or item in moved
                or set(metadata.get("folder_ids") or ()) & changes.stale_folders):
            gone.append(asset_id)
    return gone


def _run_job(
    job: Job,
    *,
    store: Store,
    pipeline: Pipeline,
    keyring: KeyRing,
    settings: Settings,
    config: RunnerConfig,
    connector: Any = None,
    only: set[str] | None = None,
    started_by: str | None = None,
    options: ScanOptions | None = None,
    delta: bool = False,
) -> RunOutcome:
    """One run of a job. With `only` (source-relative paths from a change
    watch), a changes run: just those files are read. It lists nothing else,
    so no other asset is touched or taken to be gone, and it ends as "changes"
    or "changes_partial" (store.CHANGES_STATUSES), never as a full run.

    gap T117 S9c: with delta, a changes run from the source's change feed: the files changed
    since the checkpoint are read, those the feed reports gone are marked removed (the user's
    choice: gone at once), and the checkpoint moves on. A job with changes: delta has each full
    run take a checkpoint before it lists and keep it when it ends completed or partial. An
    expired checkpoint is dropped: changes runs wait for the next full run."""
    if delta and (only is not None or job.changes != "delta"):
        raise JobConfigError("job_changes_off", ["changes"])
    rules = None
    if job.retention_rules_ref:
        from ..policy.retention_policy import RetentionConfigError, load_rules

        try:
            rules = load_rules(job.retention_rules_ref)
        except RetentionConfigError as exc:
            raise JobConfigError(exc.code, exc.fields) from None
    if options is not None:  # web W113
        job = options.applied_to(job)
    chosen = set(options.objects) if options is not None and options.objects else None
    looked_for = set(options.data_types) if options is not None and options.data_types else None
    connector = connector or build_connector(job, keyring)
    feed = job.changes == "delta" and only is None
    if feed:  # gap T117 S9c: folder names kept as keyed digests in the checkpoint
        connector.name_digest = partial(keyring.mac, "change-folder")
        connector.digest_key_id = keyring.active
    sinks = [build_sink(alert) for alert in job.alerts]
    include_paths = any(alert.include_paths for alert in job.alerts)
    claim_ttl_ms = int(config.claim_ttl_seconds * 1000)

    source_id = store.ensure_source(job.name, job.source.kind)
    if sinks:
        drain(store, source_id, job.name, sinks, claim_ttl_ms)
    checkpoint = store.change_checkpoint(source_id) if delta else None
    if delta and checkpoint is None:  # no full run has taken one yet
        return RunOutcome("", "changes_waiting", {}, EXIT_OK)

    config_hash = bind_connector_contract(
        with_layouts(scan_config_hash(pipeline, settings), connector), job.source.kind,
        getattr(job.source, "odata_version", None))
    versions = run_versions(pipeline, keyring, config_hash, job.source.kind,
                            store.schema_revision(), getattr(job.source, "odata_version", None))
    completed_before = store.count_runs(source_id, ("completed", "partial"))
    full_rescan = (only is None and not delta
                   and completed_before % job.full_rescan_every == job.full_rescan_every - 1)
    if options is not None and options.full_read and only is None:
        full_rescan = True  # web W113: "only what changed" switched off for this scan
    chosen_options = options.model_dump(exclude_defaults=True) if options is not None else None

    if only is None and not delta:  # gap T120: a full run is a baseline
        versions["baseline"] = baseline_manifest(job, keyring, config_hash, store.clock())
    run_id, lease = store.start_run(
        source_id, job.model_dump(mode="json"), versions,
        stale_after_ms=int(config.stale_after_seconds * 1000),
        kind=None if only is None and not delta else "changes", started_by=started_by,
    )
    if lease is None:
        log.info("run skipped: source locked", extra={"run_id": run_id})
        return RunOutcome(run_id, "skipped_locked", {}, EXIT_OK)

    now_ms = store.clock()  # the run's date, for retention (gap O3)
    if rules and hasattr(connector, "retention_rules"):
        connector.retention_rules, connector.now_ms = rules, now_ms
    heartbeat = _Heartbeat(store, lease, config.heartbeat_seconds)
    heartbeat.start()
    counts: Counter[str] = Counter()
    failures: Counter[str] = Counter()
    new_by_entity: Counter[str] = Counter()
    new_by_tier: Counter[str] = Counter()
    new_asset_ids: list[str] = []
    new_locators: list[str] = []
    drifted: list[dict[str, Any]] = []
    new_tables: list[str] = []
    over_retention = 0
    handled: set[str] = set()  # masked locators this run read or tried

    try:
        # gap T113: the listing a page at a time, each page read before the next is asked for
        changes = link = None
        try:
            if delta:  # gap T117 S9c
                changes = connector.changes(checkpoint)
                listing = _Listing(changes.refs)
            else:
                if feed:  # taken before the listing: a change made while it lists is not missed
                    link = connector.change_checkpoint()
                listing = _Listing(connector if only is None else connector.refs_for(sorted(only)))
            listing.fill()
        except SourceError as exc:
            if delta and exc.code.endswith("_changes_expired"):
                store.drop_change_checkpoint(lease)
            store.finish_run(lease, "failed", {"error": exc.code}, error_code=exc.code,
                             events=[("run_failed", {"run_id": run_id, "error": exc.code})]
                             if sinks else None)
            return _finish(store, source_id, job, sinks, claim_ttl_ms, run_id, "failed",
                           {"error": exc.code})

        # web W41: progress as the run goes, and a Pause or Stop read between files; the total
        # is known once the listing has ended (gap T113), until then "listing"
        found = done = 0
        store.run_progress(lease, listing.total, 0, 0)
        checked = 0.0
        while True:
            try:
                next_ref = listing.next()
            except SourceError as exc:  # the listing failed part way (gap T113): as below
                summary_lost: dict[str, Any] = {"error": exc.code, "assets": dict(counts),
                                                "failures": dict(failures)}
                store.finish_run(lease, "failed", summary_lost, error_code=exc.code,
                                 events=[("run_failed", {"run_id": run_id, "error": exc.code})]
                                 if sinks else None)
                return _finish(store, source_id, job, sinks, claim_ttl_ms, run_id, "failed",
                               summary_lost)
            if next_ref is None:
                break
            ref = next_ref
            if heartbeat.lost.is_set():
                raise LeaseLost()
            if time.monotonic() - checked >= CONTROL_CHECK_SECONDS:
                checked = time.monotonic()
                ending = _ending(store, run_id, config)
                if ending is not None:
                    # The files read so far keep their results; those not reached keep their
                    # earlier state (as for a failed run), so nothing is taken to be gone.
                    status, reason = ending
                    early: dict[str, Any] = {"assets": dict(counts), "failures": dict(failures),
                                             "reason": reason}
                    if chosen_options:  # web W113: a resumed run keeps them
                        early["scan_options"] = chosen_options
                    store.finish_run(lease, status, early)
                    if reason == "uploads_first":  # asked for again: it goes on after them
                        store.request_after_uploads(job.name, started_by, chosen_options or None)
                    log.info("run ended early", extra={"run_id": run_id, "status": status})
                    return _finish(store, source_id, job, sinks, claim_ttl_ms, run_id, status, early)
            locator = mask_locator(ref.locator, keyring.fingerprint)
            if changes is not None:  # only a changes run asks (_gone); a full run's would grow
                handled.add(locator)  # with every object it lists
            try:
                outcome = _scan_asset(
                    store, lease, connector, pipeline, keyring, settings, ref, locator,
                    config_hash, full_rescan, rules, now_ms,
                    read=chosen is None or locator in chosen, looked_for=looked_for,
                )
            except SourceError as exc:
                # The source went away mid-run (connection lost, mount gone): end
                # the run as failed now, rather than leave it "running" until its
                # lease goes stale. Assets not reached keep their earlier state.
                summary: dict[str, Any] = {"error": exc.code, "assets": dict(counts),
                                           "failures": dict(failures)}
                store.finish_run(lease, "failed", summary, error_code=exc.code,
                                 events=[("run_failed", {"run_id": run_id, "error": exc.code})]
                                 if sinks else None)
                return _finish(store, source_id, job, sinks, claim_ttl_ms, run_id, "failed",
                               summary)
            counts[outcome["result"]] += 1
            found += outcome.get("found", 0)
            done += 1
            store.run_progress(lease, listing.total, done, found)
            if outcome.get("failure"):
                failures[outcome["failure"]] += 1
            for (entity, label), count in _new_counts(outcome).items():
                new_by_entity[entity] += count
                new_by_tier[label] += count
            if outcome.get("new") or outcome.get("new_counts"):
                new_asset_ids.append(outcome["asset_id"])
                new_locators.append(locator)
            if outcome.get("drift"):
                drifted.append({"asset_id": outcome["asset_id"], **outcome["drift"]})
            if any(item["status"] == "exceeds" for item in outcome.get("retention", [])):
                over_retention += 1
            if outcome.get("first_seen") and completed_before:
                new_tables.append(outcome["asset_id"])

        summary = {
            "assets": dict(counts),
            "failures": dict(failures),
            "new_findings": sum(new_by_entity.values()),
            "connector": getattr(connector, "stats", {}),
            "full_rescan": full_rescan,
        }
        if chosen_options:
            summary["scan_options"] = chosen_options
        if rules:
            summary["retention"] = {"assets_exceeding": over_retention}
        if drifted or new_tables:
            summary["schema_drift"] = {"tables_changed": len(drifted), "new_tables": len(new_tables)}
        if changes is not None:  # gap T117 S9c
            removed = store.remove_assets(lease, _gone(store, source_id, changes, handled))
            status = "changes_partial" if failures else "changes"
            summary["changes"] = {"read": len(changes.refs), "removed": removed}
            if failures:  # what failed or waited is delivered again by the next changes run,
                summary["changes"]["checkpoint_kept"] = True  # not left for the next full run
            else:
                store.save_change_checkpoint(lease, changes.state)
        elif only is None:
            status = "partial" if failures else "completed"
            if link is not None:
                store.save_change_checkpoint(lease, connector.checkpoint_state(link))
            if status == "completed" and job.transform is not None and job.transform.after_each_run:
                summary["transform"] = _transform_after_run(job, pipeline, settings)
        else:
            status = "changes_partial" if failures else "changes"
            summary["changed_paths"] = len(only)
        events = []
        if sinks and new_by_entity:
            payload = {
                "run_id": run_id,
                "new_findings": sum(new_by_entity.values()),
                "by_entity": dict(new_by_entity),
                "by_tier": dict(new_by_tier),
                "asset_ids": new_asset_ids[:200],
            }
            if include_paths:
                payload["locators"] = new_locators[:200]
            events.append(("new_findings", payload))
        if sinks and failures:
            events.append(("run_partial", {"run_id": run_id, "failures": dict(failures)}))
        if sinks and (drifted or new_tables):
            # gap C4. Column names are masked like locators; no values.
            events.append(("schema_drift", {"run_id": run_id, "tables": drifted[:200],
                                            "new_table_asset_ids": new_tables[:200]}))
        store.finish_run(lease, status, summary, events=events)
        return _finish(store, source_id, job, sinks, claim_ttl_ms, run_id, status, summary)

    except LeaseLost:
        store.mark_superseded(run_id)
        log.warning("run superseded: lease lost", extra={"run_id": run_id})
        return RunOutcome(run_id, "superseded", dict(counts), EXIT_SUPERSEDED)
    finally:
        heartbeat.stop.set()
        heartbeat.join(timeout=5)
        if hasattr(connector, "close"):
            connector.close()


CONTROL_CHECK_SECONDS = 1.0  # how often a run reads a Pause or Stop (web W41)


class _Listing:
    """gap T113: a run's listing, a page at a time: from the connector's discover pages
    (connectors.base.discovery), or a changes run's given refs. `total` is how many objects were
    listed, once the listing has ended; None while it goes on."""

    def __init__(self, source: Any):
        self._pages = None if isinstance(source, list) else discovery(source)
        self._buffer: deque[AssetRef] = deque(source if isinstance(source, list) else ())
        self._cursor: str | None = None
        self._ended = self._pages is None
        self._listed = len(self._buffer)

    @property
    def total(self) -> int | None:
        return self._listed if self._ended else None

    def fill(self) -> None:
        """Take the next page when the last is used up (SourceError when the listing fails)."""
        while not self._buffer and not self._ended:
            assert self._pages is not None
            page = self._pages.discover(self._cursor)
            self._buffer.extend(page.items)
            self._listed += len(page.items)
            self._cursor, self._ended = page.cursor, page.cursor is None

    def next(self) -> AssetRef | None:
        self.fill()
        return self._buffer.popleft() if self._buffer else None


def _ending(store: Store, run_id: str, config: RunnerConfig) -> tuple[str, str] | None:
    """(status, reason) to end the run with now, or None: a reviewer's Stop or Pause on it,
    else, for a run that gives way, a queued upload scan or redaction."""
    asked = store.run_control(run_id)
    if asked is not None:
        return ("stopped" if asked[0] == "stop" else "paused"), "requested"
    if config.yield_to_uploads and store.upload_work_waiting():
        return "paused", "uploads_first"
    return None


def _transform_after_run(job: Job, pipeline: Pipeline, settings: Settings) -> dict[str, Any]:
    """gap T27b: the transformed copy, after a completed run, still under the run's lease.
    Its outcome is part of the run's summary; a failed copy does not change what the scan
    found, so the run's status stays, and the exit code says partial."""
    from ..transform.sql_copy import TransformError, transform_job

    try:
        result = transform_job(job, pipeline, settings)
    except TransformError as exc:
        return {"ok": False, "error": exc.code}
    except Exception as exc:  # never the message or a traceback: they can hold values
        log.error("transform failed", extra={"error_type": type(exc).__name__})
        return {"ok": False, "error": "transform_failed"}
    # /review of PR #10: a failed drop of an old copy is partial too, not success
    return {"ok": not result["tables_refused"] and not result["drop_failures"], **result}


def _finish(store: Store, source_id: str, job: Job, sinks: list[Any], claim_ttl_ms: int,
            run_id: str, status: str, summary: dict[str, Any]) -> RunOutcome:
    delivery = drain(store, source_id, job.name, sinks, claim_ttl_ms) if sinks else {}
    pending = store.pending_event_count(source_id) if sinks else 0
    summary = {**summary, "alerts": {**delivery, "pending": pending}}
    if status in ("partial", "failed", "changes_partial", "paused", "stopped") or not summary.get(
            "transform", {}).get("ok", True):
        code = EXIT_PARTIAL
    elif pending:
        code = EXIT_ALERTS_PENDING
    else:
        code = EXIT_OK
    return RunOutcome(run_id, status, summary, code)


def _column_entities(stored: list[Any], metadata: dict[str, Any],
                     mask: Callable[[str], str]) -> dict[str, list[str]]:
    """Entities per (masked) column of a table: from findings at sql/<column>,
    or from column names in metadata-only mode."""
    found: dict[str, set[str]] = {}
    for item in stored:
        if item.structural_path.startswith("sql/"):
            found.setdefault(mask(item.structural_path[4:]), set()).add(item.entity)
    for candidate in metadata.get("name_based_candidates", []):
        found.setdefault(candidate["column"], set()).add(candidate["entity"])
    return {column: sorted(entities) for column, entities in found.items()}


# sap R14: what a metadata_only read of an entity set records about its columns
_SCHEMA_KEYS = ("columns", "column_names", "column_types", "column_nullable",
                "column_primary_key", "column_max_length", "name_based_candidates")


def _schema_drift(previous: Any, metadata: dict[str, Any]) -> dict[str, Any] | None:
    """gap C4: what changed in a table since its last good read. Only gains in a
    column's entities count: a sample can miss rows, so a loss is not evidence."""
    old = previous.asset_metadata if previous is not None else {}
    if "column_names" not in old:
        return None
    old_columns, new_columns = set(old["column_names"]), set(metadata["column_names"])
    old_entities = old.get("column_entities", {})
    gained = {}
    for column, entities in metadata.get("column_entities", {}).items():
        added = sorted(set(entities) - set(old_entities.get(column, [])))
        if added:
            gained[column] = added
    drift = {"added_columns": sorted(new_columns - old_columns),
             "dropped_columns": sorted(old_columns - new_columns),
             "new_entities_by_column": gained}
    return drift if any(drift.values()) else None


def _with_retention(metadata: dict[str, Any], rules: Any, entities: set[str], now_ms: int,
                    complete: bool = True) -> dict[str, Any]:
    """gap A5/O3: the asset's retention results for this run's date. The
    entities the rules matched are kept (retention_entities) for the next
    partial read, which adds to them instead of replacing them."""
    if not rules:
        return metadata
    from ..policy.retention_policy import evaluate

    return {**metadata, "retention_entities": sorted(entities),
            "retention": evaluate(rules, metadata, entities, now_ms, complete)}


def _held_entities(store: Store, previous: Any) -> set[str]:
    """The entities retention matched at the asset's last read: what a sample
    adds to, and what an unchanged or failed read keeps."""
    kept = previous.asset_metadata.get("retention_entities")
    return set(kept) if kept is not None else store.asset_entities(previous.id)


def reads_rows(connector: Any, ref: AssetRef) -> bool:
    """Whether an asset is read as rows (connectors/sql.py) rather than bytes. Per asset: a
    connector with scan() can list files too, marked kind "file" (Salesforce Files, gap T54b)."""
    return hasattr(connector, "scan") and ref.metadata.get("kind") != "file"


def asset_documents(connector: Any, ref: AssetRef, settings: Settings,
                    pipeline: Pipeline, checkpoint: dict[str, Any] | None = None,
                    *, odata_checkpoint: str | None = None, checkpoint_key: Any = None,
                    checkpoint_context: str | None = None, start_part: int = 0,
                    record_fingerprinter: Any = None,
                    sql_checkpoint_state: tuple[tuple[str, ...], tuple[Any, ...], int]
                    | None = None, checkpoint_metadata: dict[str, Any] | None = None,
                    ) -> tuple[Any, str | None, dict[str, Any]]:
    """(documents, coverage or None, extra metadata) of one listed asset, as a run reads it.
    Shared with the review export (gap T28d2). checkpoint: a log file's, from its last read
    (gap T144); without one a log is read from its start."""
    if getattr(connector, "kind", None) == "logs":  # gap T144: from where its last read ended
        from ..connectors.logs import LogParts

        return LogParts(connector, ref, checkpoint), None, {}
    sap_capabilities = capabilities_of(connector)
    if sap_capabilities is not None and sap_capabilities.product == "sap_rfc_soap":
        if getattr(connector, "mode", None) == "full":
            return connector.scan_parts(ref, record_fingerprinter=record_fingerprinter), None, {}
        return cast(tuple[Any, str | None, dict[str, Any]], connector.scan(
            ref, record_fingerprinter=record_fingerprinter))
    if sap_capabilities is not None and sap_capabilities.product in {
            "s4hana_odata_v2", "s4hana_odata_v4", "successfactors_odata_v2"}:
        return cast(tuple[Any, str | None, dict[str, Any]], connector.scan(
            ref, checkpoint=odata_checkpoint, checkpoint_key=checkpoint_key,
            checkpoint_context=checkpoint_context, start_part=start_part,
            record_fingerprinter=record_fingerprinter))
    if reads_rows(connector, ref):  # rows, not bytes (connectors/sql.py)
        if sap_capabilities is not None and sap_capabilities.product == "sap_hana_sql":
            return cast(tuple[Any, str | None, dict[str, Any]], connector.scan(
                ref, checkpoint_state=sql_checkpoint_state, checkpoint_key=checkpoint_key,
                checkpoint_context=checkpoint_context, start_part=start_part,
                previous_metadata=checkpoint_metadata,
                record_fingerprinter=record_fingerprinter))
        return cast(tuple[Any, str | None, dict[str, Any]], connector.scan(ref))
    if "copybook" in ref.metadata:  # mainframe records, read a record at a time (mainframe.py)
        return connector.layouts[ref.metadata["copybook"]].stream(connector.open(ref)), None, {}
    if streams(connector, ref):  # gap T116: past one read's limit, read and committed in parts
        return FileParts(connector, ref, settings, pipeline.ocr_engine), None, {}
    data = connector.read(ref)
    documents = extract_documents(
        data, ref.filename, ocr=settings.ocr,
        force_pdf_ocr=settings.force_pdf_ocr, ocr_lang=settings.ocr_lang,
        ocr_engine=pipeline.ocr_engine,
    )
    # The doc_created retention clock: the date the file records, kept with the asset.
    return documents, None, {"created_ms": created_ms(data, ref.filename)} \
        if _records_created(ref.filename) else {}


def odata_checkpoint_context(base: str, product: str, connector: Any) -> str:
    """sap R9: what an OData resume cursor is sealed to. A cursor is a URL under one service
    root, in one protocol version, for one tenant (review N2: S/4 sap_client, SuccessFactors
    company_id); a moved source, another version or another tenant never unseals the old one."""
    root = getattr(connector, "base_url", None) or getattr(connector, "api_url", "")
    tenant = getattr(connector, "sap_client", None) or getattr(connector, "company_id", None)
    return ":".join((base, product, str(root), f"tenant={tenant or ''}"))


def _scan_parts(store: Store, lease: Any, parts: Parts, pipeline: Pipeline,
                keyring: KeyRing, ref: AssetRef, locator: str, config_hash: str, previous: Any,
                rules: Any, now_ms: int, looked_for: set[str] | None) -> dict[str, Any]:
    """gap T115: an object too large for one read (a table, a collection; gap T116: a file),
    read and committed a part at a time. A table's column labels come from a sample of it; while parts remain the
    object's coverage is reading:k/n (never complete, so what earlier reads found stays
    unverified, never not detected), and the last part writes the whole object's coverage, which
    retires what no part saw again. The tier, column entities and retention row counts are
    those of every part together."""
    def mask(name: str) -> str:
        return mask_locator(name, keyring.fingerprint)

    labels: dict[str, list[str]] | None = None
    table_sample = getattr(parts, "table_sample", None)
    if isinstance(parts, TableParts) or callable(table_sample):
        resuming = getattr(parts, "start_part", 0) > 0 and previous is not None
        if resuming and isinstance(previous.asset_metadata.get("column_labels"), dict):
            labels = previous.asset_metadata["column_labels"]
        elif callable(table_sample):
            sample, sampled = table_sample()
            labels = pipeline.table_labels(sample, keyring.fingerprint, sampled["column_profile"])
            del sample, sampled
        else:
            assert isinstance(parts, TableParts)
            sample, sampled = parts.sample()
            labels = pipeline.table_labels(sample, keyring.fingerprint, sampled["column_profile"])
            del sample, sampled
    narrowed = looked_for is not None and previous is not None
    held = previous is not None and not previous.coverage.startswith("failed")
    internal: set[str] = set()
    entities: set[str] = set()
    columns: dict[str, set[str]] = {}
    retention: dict[str, dict[str, int]] = {}
    counts = dict.fromkeys(parts.counted, 0)
    found = 0
    if getattr(parts, "start_part", 0) > 0 and previous is not None:
        for name in parts.counted:
            counts[name] = int(previous.asset_metadata.get(name, 0))
        for column, kept in previous.asset_metadata.get("column_entities", {}).items():
            columns[column] = set(kept)
        for rule, values in previous.asset_metadata.get("retention_rows", {}).items():
            retention[rule] = dict(values)
        found = int(previous.asset_metadata.get("findings_found", 0))
    new: Counter[tuple[str, str]] = Counter()  # counts, never the findings: memory stays a part's
    recorded_hash = config_hash if looked_for is None else hashlib.sha256(
        f"{config_hash}:some_types".encode()).hexdigest()
    for part in parts:
        if getattr(parts, "restarted", False) and part.number == 1:
            # An expired provider cursor restarts the asset from page one. Discard aggregates
            # restored from the old prefix (and any suffix read before the cursor failed).
            internal.clear()
            entities.clear()
            columns.clear()
            retention.clear()
            counts = dict.fromkeys(parts.counted, 0)
            found = 0
            new.clear()
        if labels is not None:
            stored = pipeline.scan_table_part(part.documents, keyring.fingerprint, labels)
        else:
            stored = [item for document in part.documents
                      for item in pipeline.scan_document_split(document, keyring.fingerprint)]
        if looked_for is not None:
            stored = [item for item in stored if item.entity in looked_for]
        found += len(stored)
        internal |= {item.internal_label for item in stored}
        entities |= {item.entity for item in stored}
        base = {**ref.metadata, **parts.metadata()}
        for column, kept in _column_entities(stored, base, mask).items():
            columns.setdefault(column, set()).update(kept)
        for rule, rule_counts in part.extra.pop("retention_rows", {}).items():
            summed = retention.setdefault(rule, {})
            for name, count in rule_counts.items():
                summed[name] = summed.get(name, 0) + count
        for name in parts.counted:
            counts[name] += part.extra[name]
        # sap R14: a last part that ended on a limit (RfcParts rows or cells) is no whole read
        partial = not part.last or narrowed or not parts.complete
        # gap T144: a log read from its last offset still holds what earlier reads found
        holds = partial or parts.appended
        tier = tier_for(internal)
        if holds and previous is not None and previous.tier in TIER_ORDER \
                and TIER_ORDER.index(previous.tier) < TIER_ORDER.index(tier):
            tier = previous.tier  # as a sample: earlier findings stay until the read is whole
        column_entities = {column: sorted(kept) for column, kept in columns.items()}
        if holds and held and "column_names" in base:
            for column, kept in previous.asset_metadata.get("column_entities", {}).items():
                if column in base["column_names"]:
                    column_entities[column] = sorted(set(column_entities.get(column, []))
                                                     | set(kept))
        metadata: dict[str, Any] = {**base, **part.extra, **counts,
                                    "findings_found": found,
                                    "read_in_parts": part.number, "snapshot": parts.snapshot}
        if labels is not None:  # a table (gap T46)
            metadata.update(column_labels=labels, column_entities=column_entities)
        if retention:
            metadata["retention_rows"] = retention
        kept_entities = entities | (_held_entities(store, previous)
                                    if rules and holds and previous is not None else set())
        metadata = _with_retention(metadata, rules, kept_entities, now_ms, not partial)
        # sap R20: a part that is not the last has at least one after it, so an estimate the
        # read has outrun (an RFC table, an OData entity with no count) never shows k/k
        coverage = parts.coverage() if part.last \
            else f"reading:{part.number}/{max(parts.expected, part.number + 1)}"
        result = store.record_asset(lease, AssetRecord(
            locator=locator, asset_digest=ref.digest, scan_config_hash=recorded_hash,
            coverage=coverage, tier=tier, metadata=metadata,
        ), stored, looked_for=looked_for, carried=parts.appended)
        seen: set[tuple[Any, ...]] = set()  # a value is new in one part only (record_asset)
        for item in stored:
            key = (item.structural_path, item.entity,
                   item.fingerprint.digest if item.fingerprint is not None else "")
            if key in result["new_keys"] and key not in seen:
                seen.add(key)
                new[(item.entity, item.internal_label)] += 1
        del stored, seen
    table = labels is not None
    return {"result": "scanned", "asset_id": result["asset_id"], "new_counts": new,
            "drift": _schema_drift(previous, metadata) if table else None, "found": found,
            "first_seen": previous is None and table, "retention": metadata.get("retention", [])}


def _new_counts(outcome: dict[str, Any]) -> Counter[tuple[str, str]]:
    """New findings by (entity, internal label): an object read in parts (gap T115) reports
    counts, every other its new findings."""
    if "new_counts" in outcome:
        return cast(Counter[tuple[str, str]], outcome["new_counts"])
    return Counter((item.entity, item.internal_label) for item in outcome.get("new", []))


def _records_created(filename: str) -> bool:
    return Path(filename).suffix.lower() in CREATED_READERS


def _created(previous: Any, connector: Any, ref: AssetRef, rules: Any) -> dict[str, Any]:
    """An unchanged file's creation date, as its last read recorded it. A file read before
    the doc_created clock existed is read once more for it, when a rule uses that clock."""
    if previous is not None and "created_ms" in previous.asset_metadata:
        return {"created_ms": previous.asset_metadata["created_ms"]}
    if not any(rule.clock == "doc_created" for rule in rules or []) or reads_rows(connector, ref) \
            or "copybook" in ref.metadata or not _records_created(ref.filename):
        return {}
    try:
        if streams(connector, ref):  # gap T137: past one read's limit, from the file opened alike
            return {"created_ms": FileParts(connector, ref, Settings(), None).created_ms()}
        return {"created_ms": created_ms(connector.read(ref), ref.filename)}
    except (AssetReadError, ScanError):
        return {}  # clock_unavailable this run; the next run tries again


def _scan_asset(store: Store, lease: Any, connector: Any, pipeline: Pipeline, keyring: KeyRing,
                settings: Settings, ref: AssetRef, locator: str, config_hash: str,
                full_rescan: bool, rules: Any = None, now_ms: int = 0, *, read: bool = True,
                looked_for: set[str] | None = None) -> dict[str, Any]:
    """web W113: read=False, an object this scan was not asked to read: left as its last read
    recorded it (a new one is not recorded at all); looked_for, the data types this read keeps
    (the rest, already held, are carried forward by record_asset)."""
    previous = store.asset_state(lease.source_id, locator)
    if not read and previous is None:
        return {"result": "skipped_not_chosen"}
    unchanged = (
        previous is not None
        and previous.asset_digest == ref.digest
        and previous.scan_config_hash == config_hash
        and not previous.coverage.startswith("failed")
        # gap T143: a read in parts that stopped part way (the process killed) is read again
        and not previous.coverage.startswith("reading:")
    )
    # gap eng D7: a child's age changes without the file changing; always re-read.
    holds_child_age = previous is not None and store.asset_has_entity(previous.id, "CHILD_AGE")

    # databases change in place (gap O1); a file they list is skipped when unchanged (gap T54b)
    resample = getattr(connector, "resample", False) and reads_rows(connector, ref)
    if not read or (unchanged and not full_rescan and not holds_child_age and not resample):
        # gap T144: a log file's checkpoint stays, so its next read starts where its last ended
        kept = {k: v for k, v in previous.asset_metadata.items() if k.startswith("log")} \
            if getattr(connector, "kind", None) == "logs" else {}
        metadata = _with_retention({**kept, **ref.metadata,
                                    **_created(previous, connector, ref, rules)},
                                   rules, _held_entities(store, previous), now_ms,
                                   complete_read(previous.coverage))
        store.record_asset(lease, AssetRecord(
            # not read: its last read's digest and settings stay, so a change is still read later
            locator=locator, asset_digest=ref.digest if read else previous.asset_digest,
            scan_config_hash=config_hash if read else previous.scan_config_hash,
            coverage=previous.coverage, tier=previous.tier, metadata=metadata,
        ), None)
        return {"result": "skipped_unchanged" if read else "skipped_not_chosen",
                "retention": metadata.get("retention", [])}

    coverage, metadata = "full", ref.metadata
    odata_checkpoint: str | None = None  # a resumed read's cursor (the failure path looks)
    start_part = 0
    sql_checkpoint_state = None
    try:
        stored: list[Any] = []
        # gap T144: a log file goes on from its last read's checkpoint, when that read was with
        # these settings, for every data type, and did not fail
        checkpoint = previous.asset_metadata.get("log") if (
            previous is not None and looked_for is None
            and previous.scan_config_hash == config_hash
            and not previous.coverage.startswith("failed")) else None
        checkpoint_key = None
        checkpoint_context = None
        checkpoint_metadata = None
        sap_capabilities = capabilities_of(connector)
        scan_ref = ref
        sap_plan: dict[str, Any] | None = None
        if sap_capabilities is not None:
            try:
                sap_plan = sap_capabilities.run_plan(getattr(connector, "mode", "sampled"))
            except ValueError as exc:
                raise AssetReadError(str(exc)) from None
            scan_ref = AssetRef(ref.locator, ref.filename, ref.digest,
                                {**ref.metadata, "sap_scan_plan": sap_plan})
        odata_kind = sap_capabilities is not None and sap_capabilities.product in {
            "s4hana_odata_v2", "s4hana_odata_v4", "successfactors_odata_v2"}
        hana_kind = sap_capabilities is not None and sap_capabilities.product == "sap_hana_sql"
        rfc_kind = sap_capabilities is not None and sap_capabilities.product == "sap_rfc_soap"
        record_fingerprinter = None
        if odata_kind or hana_kind or rfc_kind:
            assert sap_capabilities is not None

            def record_fingerprinter(values: list[tuple[str, Any]]) -> Any:
                return keyring.record_identity(
                    f"sap-row:{lease.source_id}:{sap_capabilities.product}:{ref.locator}", values)
        resumable = sap_capabilities is not None and sap_capabilities.resumable_full_read \
            and getattr(connector, "mode", None) == "full"
        if (odata_kind or hana_kind) and resumable and settings.ledger_key_file:
            checkpoint_key = load_ledger_key(settings.ledger_key_file)
            if checkpoint_key is None:
                raise AssetReadError("ledger_checkpoint_key_unavailable")
            checkpoint_context = ":".join((lease.source_id, locator, ref.digest, config_hash))
            if odata_kind:
                assert sap_capabilities is not None
                checkpoint_context = odata_checkpoint_context(
                    checkpoint_context, sap_capabilities.product, connector)
            if (previous is not None and previous.asset_digest == ref.digest
                    and previous.scan_config_hash == config_hash
                    and (previous.coverage.startswith("reading:")
                         or previous.coverage.startswith("failed:"))
                    and looked_for is None):
                checkpoint_field = "odata_checkpoint" if odata_kind else "sql_checkpoint"
                sealed = previous.asset_metadata.get(checkpoint_field)
                if isinstance(sealed, str):
                    try:
                        if odata_kind:
                            odata_checkpoint = unseal_checkpoint(
                                checkpoint_key, checkpoint_context, sealed)
                        else:
                            sql_checkpoint_state = unseal_keyset_checkpoint(
                                checkpoint_key, checkpoint_context, sealed)
                            checkpoint_metadata = previous.asset_metadata
                        start_part = int(previous.asset_metadata.get("read_in_parts", 0))
                    except (LedgerError, TypeError, ValueError):
                        # A corrupt cursor or rotated key cannot be trusted. The part-one
                        # generation reset makes a fresh read the safe recovery path.
                        odata_checkpoint, start_part = None, 0
        documents, scanned, extra = asset_documents(
            connector, scan_ref, settings, pipeline, checkpoint, odata_checkpoint=odata_checkpoint,
            checkpoint_key=checkpoint_key, checkpoint_context=checkpoint_context,
            start_part=start_part, sql_checkpoint_state=sql_checkpoint_state,
            checkpoint_metadata=checkpoint_metadata,
            record_fingerprinter=record_fingerprinter)
        if isinstance(documents, Parts):  # gap T115: too large for one read
            return _scan_parts(store, lease, documents, pipeline, keyring, scan_ref, locator,
                               config_hash, previous, rules, now_ms, looked_for)
        if scanned is not None:
            coverage = scanned
        profile = extra.pop("column_profile", None)
        metadata = {**scan_ref.metadata, **extra}
        if profile is not None:  # a table: the column classifier is a prior (gap T46)
            stored, labels = pipeline.scan_table(documents, keyring.fingerprint, profile)
            metadata["column_labels"] = labels
        else:
            # A streamed record file (up to STREAM_MAX_BYTES) keeps every finding in memory
            # until the asset's one transaction: past the cap it fails, never truncated.
            cap = MAX_FINDINGS_PER_RECORD_FILE if "copybook" in ref.metadata else None
            for document in documents:
                stored.extend(pipeline.scan_document_split(document, keyring.fingerprint))
                if cap is not None and len(stored) > cap:
                    raise ScanError("asset_finding_limit")
    except (AssetReadError, ScanError) as exc:
        code = safe_code(exc.code)
        # gap T115: a table read in parts may have written some: what they hold stays
        previous = store.asset_state(lease.source_id, locator)
        kept = dict(previous.asset_metadata) if previous is not None else {}
        kept.pop("key", None)  # a raw S3 object key stored before 2026-11-16; never kept
        if (odata_checkpoint is not None or sql_checkpoint_state is not None) \
                and int(kept.get("read_in_parts", 0)) == start_part and code != "throttled":
            # sap R9: a resumed read that failed before it committed a part of its own (its
            # cursor refused, 5xx, out of the root) keeps no cursor: the next run reads from
            # page one, never the same failing cursor run after run. Review N1: throttling is
            # the provider's state, not the cursor's, so a throttled resume keeps it.
            for name in ("odata_checkpoint", "sql_checkpoint", "read_in_parts"):
                kept.pop(name, None)
        store.record_asset(lease, AssetRecord(
            locator=locator, asset_digest=ref.digest, scan_config_hash=config_hash,
            coverage=f"failed:{code}",
            tier=previous.tier if previous is not None else "UNDETERMINED",
            # Keep what the last good read recorded (a table's columns, for C4,
            # and its retention results, re-dated for this run).
            metadata=_with_retention(
                {**kept, **ref.metadata} if previous is not None else ref.metadata, rules,
                _held_entities(store, previous) if previous is not None else set(), now_ms,
                previous is None or complete_read(previous.coverage)),
        ), None)
        log.info("asset failed", extra={"code": code})
        return {"result": "failed", "failure": code}

    if looked_for is not None:  # web W113: only the chosen types are kept from this read
        stored = [item for item in stored if item.entity in looked_for]
    narrowed = looked_for is not None and previous is not None
    tier = tier_for(item.internal_label for item in stored)
    if tier == "UNDETERMINED" and metadata.get("name_based_candidates"):
        tier = "NAME_BASED_CANDIDATE"
    if (not complete_read(coverage) or narrowed) and previous is not None and previous.tier in TIER_ORDER \
            and TIER_ORDER.index(previous.tier) < TIER_ORDER.index(tier):
        # A partial read (a sample) that missed earlier findings proves nothing:
        # they stay, as unverified, and so does the tier they set.
        tier = previous.tier
    drift = None
    unread = bool(metadata.get("metadata_unavailable")) and previous is not None
    if unread:
        # sap R14 (review N3): no $metadata is no reading of the columns, not their loss: the
        # previous read's columns stay (and their entities, below), and no drift is reported
        metadata = {**metadata, **{name: previous.asset_metadata[name] for name in _SCHEMA_KEYS
                                   if name in previous.asset_metadata}}
    if "column_names" in metadata:  # a database table
        columns = _column_entities(stored, metadata,
                                   lambda name: mask_locator(name, keyring.fingerprint))
        if previous is not None and (not complete_read(coverage) or narrowed) \
                and not previous.coverage.startswith("failed"):
            for column, kept in previous.asset_metadata.get("column_entities", {}).items():
                if column in metadata["column_names"]:  # a sample: keep what earlier reads saw
                    columns[column] = sorted(set(columns.get(column, [])) | set(kept))
        metadata = {**metadata, "column_entities": columns}
        drift = None if unread else _schema_drift(previous, metadata)
    entities = {item.entity for item in stored}
    complete = complete_read(coverage)
    if rules and (not complete or narrowed) and previous is not None:
        entities |= _held_entities(store, previous)  # as the tier: a sample proves no absence
    metadata = _with_retention(metadata, rules, entities, now_ms, complete)
    # web W113: a read for some data types is not a read for all: the next whole scan reads it again
    recorded_hash = config_hash if looked_for is None else hashlib.sha256(
        f"{config_hash}:some_types".encode()).hexdigest()
    result = store.record_asset(lease, AssetRecord(
        locator=locator, asset_digest=ref.digest, scan_config_hash=recorded_hash,
        coverage=coverage, tier=tier, metadata=metadata,
    ), stored, looked_for=looked_for)
    new_keys = result["new_keys"]
    new, seen = [], set()
    for item in stored:
        # record_asset refuses a finding without a fingerprint (finding_without_fingerprint)
        key = (item.structural_path, item.entity,
               item.fingerprint.digest if item.fingerprint is not None else "")
        if key in new_keys and key not in seen:
            seen.add(key)
            new.append(item)
    return {"result": "scanned", "asset_id": result["asset_id"], "new": new, "drift": drift,
            "found": len(stored),
            "first_seen": previous is None and "column_names" in metadata,
            "retention": metadata.get("retention", [])}

