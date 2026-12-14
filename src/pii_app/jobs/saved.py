"""Sources added in the web UI, with their credentials (web W24, decided 2026-11-22).

A saved source is a row of store.folder_sources: its kind, its settings (the form's fields,
never a secret) and its credentials, encrypted under PII_SOURCE_KEY_FILE. A test or a run
decrypts them into memory, hands them to the connector as in-memory references
(connectors/base.secrets_in_memory) and builds the same job a job file would.

- One form per kind (FORMS): pydantic models, so the browser's form (form_schema) and the
  server's checks come from one place. Databases are separate fields; the server builds
  the URL, so no URL option or `sqlite:///` path can be slipped in.
- Credentials are write-only: nothing here returns them. They are encrypted with AES-GCM,
  bound to the source's name and kind, so a row's blob cannot be moved to another source.
- A field marked bound says where the credentials go (host, port, user, endpoint, login URL,
  tenant, client id, TLS, a pinned host key): changing one needs the credentials entered
  again, so a stored password is never sent somewhere new (check_change).
- Hosts named in a form must match PII_SOURCE_HOSTS when it is set (check_hosts).
- Test Connection lists the source and reads one item (jobs.probe_source); counts and fixed
  codes only. An SFTP server's host key is shown for the admin to confirm, never trusted
  on first use.
- Errors are fixed codes (SavedSourceError); values, hosts and paths are never logged.
"""

import copy
import dataclasses
import fnmatch
import hashlib
import ipaddress
import json
import logging
import os
import re
import socket
import ssl
import threading
from base64 import b64encode
from collections.abc import Callable
from types import UnionType
from typing import Annotated, Any, Literal, Union, get_args, get_origin
from urllib.parse import quote, urlsplit

import sqlalchemy as sa
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    create_model,
    field_validator,
    model_validator,
)

from ..audit.keys import KeyRing, SourceKey
from ..connectors.base import memory_secret, secrets_in_memory
from ..connectors.outreach import SCOPES as OUTREACH_SCOPES
from ..pipeline import Pipeline
from ..settings import Settings
from ..store.store import Store
from .folders import FolderError, check_folder, folder_job
from .jobs import (
    Job,
    JobConfigError,
    RunnerConfig,
    ScanOptions,
    build_connector,
    probe_source,
    run_job,
)

log = logging.getLogger(__name__)

TEST_LIST_LIMIT = 1000  # Test Connection counts this many items at most
_BLOB_VERSION = b"\x01"


class SavedSourceError(Exception):
    """A fixed code, never a value."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


# --- forms ---------------------------------------------------------------------------

_HOSTNAME = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")


def _host(value: str) -> str:
    """A host name or an IP address, lower case; never a URL, a port or a user."""
    host = value.strip().lower().strip("[]")
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        pass
    if not _HOSTNAME.match(host) or ".." in host:
        raise ValueError("not a host name")
    return host


def _https_url(value: str) -> str:
    parts = urlsplit(value.strip())
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("must be an https URL")
    _host(parts.hostname)
    return value.strip()


def _meta(label: str, *, bound: bool = False, host: bool = False, hint: str = "",
          multiline: bool = False, options: dict[str, str] | None = None,
          obtained: bool = False) -> dict[str, Any]:
    """A field's form metadata: its label and hint, whether it says where the credentials
    go (bound), names a host, or takes several lines; a choice's options in words (web W43a)."""
    return {"label": label, "hint": hint, "bound": bound, "host": host, "multiline": multiline,
            "option_labels": options or {}, "obtained": obtained}


TLS_WORDS = {"verify": "Encrypted, certificate checked",
             "require": "Encrypted, certificate not checked",
             "off": "Not encrypted (a network you control only)"}


def _extra(info: Any) -> dict[str, Any]:
    extra = info.json_schema_extra
    return extra if isinstance(extra, dict) else {}


Pattern = Annotated[str, Field(min_length=1, max_length=200)]
Patterns = Annotated[list[Pattern], Field(max_length=100)]
Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9_$#@][A-Za-z0-9_$#@.-]{0,127}$")]


class _Form(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Rows(_Form):
    mode: Literal["sampled", "full", "metadata_only"] = Field("sampled", json_schema_extra=_meta(
        "What to read", options={"sampled": "Some rows (a sample)", "full": "Every row",
                                 "metadata_only": "Column names only"}))
    sample_rows: int = Field(1000, ge=1, le=100_000, json_schema_extra=_meta("Rows to sample"))


class FsForm(_Form):
    root: str = Field(min_length=1, max_length=4096, json_schema_extra=_meta("Folder"))
    include: Patterns = Field(default_factory=lambda: ["**"], json_schema_extra=_meta("Include"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))


class SqlForm(_Rows):
    engine: Literal["postgresql", "mysql", "mariadb", "oracle", "mssql", "hana"] = Field(
        json_schema_extra=_meta("Database", bound=True, options={  # gap T61, T62, T104
            "postgresql": "PostgreSQL", "mysql": "MySQL", "mariadb": "MariaDB", "oracle": "Oracle",
            "mssql": "SQL Server", "hana": "SAP HANA"}))
    host: str = Field(json_schema_extra=_meta("Host", bound=True, host=True))
    port: int | None = Field(None, ge=1, le=65535, json_schema_extra=_meta(
        "Port", bound=True, hint="Default: the database's usual port; SAP HANA 30015, "
        "SAP HANA Cloud 443"))
    database: str = Field(pattern=r"^[^/?#@\s]{1,128}$", json_schema_extra=_meta(
        "Database name", hint="On Oracle, the service name (FREEPDB1); on SAP HANA, the schema "
        "to read"))
    username: str = Field(min_length=1, max_length=128, json_schema_extra=_meta("User", bound=True))
    tls: Literal["verify", "require", "off"] = Field("verify", json_schema_extra=_meta(
        "TLS", bound=True, options=TLS_WORDS,
        hint="The certificate is checked against this server's trusted authorities"))
    schemas: list[Name] | None = Field(None, max_length=50, json_schema_extra=_meta(
        "Schemas", hint="On MySQL and MariaDB, databases; on Oracle, the owners (users); on SAP "
        "HANA, schemas; default: the database above, or on Oracle the user's own"))
    include: Patterns = Field(default_factory=lambda: ["*"], json_schema_extra=_meta("Include"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))
    requests_per_minute: int | None = Field(None, ge=1, le=1_000_000,
                                            json_schema_extra=_meta(
                                                "Maximum database requests per minute"))
    max_concurrent_requests: int | None = Field(None, ge=1, le=256,
                                                json_schema_extra=_meta(
                                                    "SAP HANA concurrent connections"))

    _host = field_validator("host")(_host)


class SqlSecrets(_Form):
    password: str = Field(min_length=1, max_length=1024, json_schema_extra=_meta("Password"))


class MongoForm(_Rows):
    # web W47: the choices name their scheme, so an Atlas cluster name is not tried as a host
    scheme: Literal["mongodb", "mongodb+srv"] = Field("mongodb", json_schema_extra=_meta(
        "Connection", bound=True, options={
            "mongodb": "Host and port (mongodb://)",
            "mongodb+srv": "Atlas cluster or SRV name (mongodb+srv://)"}))
    host: str = Field(json_schema_extra=_meta(
        "Host", bound=True, host=True,
        hint="For Atlas (mongodb+srv://): the cluster name, such as cluster0.abcde.mongodb.net"))
    port: int | None = Field(None, ge=1, le=65535, json_schema_extra=_meta(
        "Port", bound=True, hint="Not used with mongodb+srv://"))
    username: str = Field(min_length=1, max_length=128, json_schema_extra=_meta("User", bound=True))
    auth_database: str = Field("admin", pattern=r'^[^/\\. "$*<>:|?]{1,63}$',
                               json_schema_extra=_meta("Authentication database", bound=True))
    replica_set: str | None = Field(None, pattern=r"^[A-Za-z0-9_.-]{1,64}$",
                                    json_schema_extra=_meta(
                                        "Replica set", hint="Not needed with mongodb+srv://: DNS gives it"))
    tls: Literal["verify", "require", "off"] = Field("verify", json_schema_extra=_meta(
        "TLS", bound=True, options=TLS_WORDS))
    databases: list[Annotated[str, Field(pattern=r'^[^/\\. "$*<>:|?]{1,63}$')]] | None = \
        Field(None, max_length=50, json_schema_extra=_meta("Databases", hint="default: every one you may list"))
    include: Patterns = Field(default_factory=lambda: ["*"], json_schema_extra=_meta("Include"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))

    _host = field_validator("host")(_host)


class S3Form(_Form):
    bucket: str = Field(pattern=r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$", json_schema_extra=_meta("Bucket"))
    prefix: str = Field("", max_length=1024, json_schema_extra=_meta("Prefix"))
    region: str | None = Field(None, pattern=r"^[a-z0-9-]{1,40}$", json_schema_extra=_meta("Region", bound=True))
    endpoint_url: str | None = Field(None, max_length=2048, json_schema_extra=_meta(
        "Endpoint URL", bound=True, host=True, hint="Only for S3-compatible stores (MinIO, Ceph)"))
    include: Patterns = Field(default_factory=lambda: ["**"], json_schema_extra=_meta("Include"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))

    @field_validator("endpoint_url")
    @classmethod
    def _endpoint(cls, value: str | None) -> str | None:
        return None if value is None else _https_url(value)


class S3Secrets(_Form):
    access_key_id: str = Field(pattern=r"^[A-Za-z0-9]{16,128}$", json_schema_extra=_meta("Access key ID"))
    secret_access_key: str = Field(min_length=16, max_length=256, json_schema_extra=_meta("Secret access key"))


class SftpForm(_Form):
    host: str = Field(json_schema_extra=_meta("Host", bound=True, host=True))
    port: int = Field(22, ge=1, le=65535, json_schema_extra=_meta("Port", bound=True))
    username: str = Field(min_length=1, max_length=64, json_schema_extra=_meta("User", bound=True))
    root: str = Field(".", min_length=1, max_length=4096, json_schema_extra=_meta("Folder"))
    host_key: str | None = Field(None, pattern=r"^(ssh-ed25519|ecdsa-sha2-nistp(256|384|521)|"
                                 r"ssh-rsa|rsa-sha2-(256|512)) [A-Za-z0-9+/]+={0,2}$",
                                 json_schema_extra=_meta("Host key", bound=True,
                                         hint="Shown by Test Connection; confirm it with the "
                                              "server's owner"))
    include: Patterns = Field(default_factory=lambda: ["**"], json_schema_extra=_meta("Include"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))

    _host = field_validator("host")(_host)


class SftpSecrets(_Form):
    password: str | None = Field(None, min_length=1, max_length=1024, json_schema_extra=_meta("Password"))
    private_key: str | None = Field(None, min_length=1, max_length=16_384, json_schema_extra=_meta(
        "Private key", multiline=True, hint="OpenSSH or PEM, without a passphrase"))


class SharePointForm(_Form):
    tenant_id: str = Field(pattern=r"^[A-Za-z0-9.-]{1,100}$", json_schema_extra=_meta("Tenant ID", bound=True))
    client_id: str = Field(pattern=r"^[A-Za-z0-9-]{1,100}$", json_schema_extra=_meta("Client ID", bound=True))
    site_hostname: str = Field(json_schema_extra=_meta("Site host", hint="contoso.sharepoint.com"))
    site_path: str = Field("", max_length=400, json_schema_extra=_meta("Site path", hint="sites/HR"))
    drive: str = Field("Documents", min_length=1, max_length=200, json_schema_extra=_meta("Library"))
    folder: str = Field("", max_length=1024, json_schema_extra=_meta("Folder"))
    include: Patterns = Field(default_factory=lambda: ["**"], json_schema_extra=_meta("Include"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))

    _site = field_validator("site_hostname")(_host)


class OneDriveForm(_Form):
    """gap T60: one user's OneDrive, with the same app registration as SharePoint Online."""
    tenant_id: str = Field(pattern=r"^[A-Za-z0-9.-]{1,100}$", json_schema_extra=_meta("Tenant ID", bound=True))
    client_id: str = Field(pattern=r"^[A-Za-z0-9-]{1,100}$", json_schema_extra=_meta("Client ID", bound=True))
    user: str = Field(pattern=r"^[^\s/?#]{1,320}$", json_schema_extra=_meta(
        "User", hint="Their sign-in name (alex@contoso.com) or object ID"))
    folder: str = Field("", max_length=1024, json_schema_extra=_meta("Folder"))
    include: Patterns = Field(default_factory=lambda: ["**"], json_schema_extra=_meta("Include"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))


class M365MailForm(_Form):
    """gap T63: the mailboxes to read, and only those, with SharePoint Online's kind of app."""
    tenant_id: str = Field(pattern=r"^[A-Za-z0-9.-]{1,100}$", json_schema_extra=_meta("Tenant ID", bound=True))
    client_id: str = Field(pattern=r"^[A-Za-z0-9-]{1,100}$", json_schema_extra=_meta("Client ID", bound=True))
    mailboxes: list[Annotated[str, Field(pattern=r"^[^\s/?#]{1,320}$")]] = Field(
        min_length=1, max_length=500, json_schema_extra=_meta(
            "Mailboxes", hint="Their addresses (hr@contoso.com, alex@contoso.com): only these are read"))
    since_days: int | None = Field(None, ge=1, le=3650, json_schema_extra=_meta(
        "Received in the last (days)", hint="Empty: every message"))


class SharePointServerForm(_Form):
    """gap T64: a library of a SharePoint Server (on-premises) site, NTLM with a service account."""
    site_url: str = Field(max_length=2048, json_schema_extra=_meta(
        "Site URL", bound=True, host=True, hint="https://sp.corp.example/sites/HR"))
    username: str = Field(pattern=r"^[^\s/:*?\"<>|]{1,256}$", json_schema_extra=_meta(
        "User", bound=True, hint="CORP\\svc-scan, or svc-scan@corp.example"))
    library: str = Field("Shared Documents", min_length=1, max_length=255, json_schema_extra=_meta(
        "Library", hint="Its name in the site's address (Shared Documents, not Documents)"))
    folder: str = Field("", max_length=1024, json_schema_extra=_meta("Folder"))
    tls: Literal["verify", "require"] = Field("verify", json_schema_extra=_meta(
        "TLS", bound=True, options={"verify": TLS_WORDS["verify"], "require": TLS_WORDS["require"]},
        hint="Always encrypted: NTLM is never sent over plain http"))
    include: Patterns = Field(default_factory=lambda: ["**"], json_schema_extra=_meta("Include"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))

    _site = field_validator("site_url")(_https_url)


class ClientSecret(_Form):
    client_secret: str = Field(min_length=1, max_length=1024, json_schema_extra=_meta("Client secret"))
    # web W43c: with Sign In (SharePoint Online, OneDrive), the refresh token the sign-in gave
    refresh_token: str | None = Field(None, min_length=1, max_length=16_384, json_schema_extra=_meta(
        "Signed-in session", obtained=True))


class ConsumerSecret(_Form):
    """web W43a: Salesforce calls it the consumer secret, beside the consumer key. web W43c:
    with Sign In, the refresh token the sign-in gave (obtained, never typed in the panel)."""
    client_secret: str = Field(min_length=1, max_length=1024, json_schema_extra=_meta("Consumer secret"))
    refresh_token: str | None = Field(None, min_length=1, max_length=4096, json_schema_extra=_meta(
        "Signed-in session", obtained=True))


class SalesforceForm(_Rows):
    login_url: str = Field(max_length=2048, json_schema_extra=_meta(
        "My Domain URL", bound=True, host=True, hint="https://<my-domain>.my.salesforce.com"))
    client_id: str = Field(min_length=1, max_length=255, json_schema_extra=_meta("Consumer key", bound=True))
    include: Patterns | None = Field(None, json_schema_extra=_meta(
        "Objects", hint="default: the common personal-data objects and custom objects"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))
    files: bool = Field(False, json_schema_extra=_meta(  # gap T54b
        "Files too", hint="Also scan the Salesforce Files the app's user can read"))

    _login = field_validator("login_url")(_https_url)


class HubSpotForm(_Rows):
    """gap T97: a HubSpot account's CRM records; the token names the account."""
    include: Patterns | None = Field(None, json_schema_extra=_meta(
        "Objects", hint="default: contacts, companies, deals, tickets, engagements and custom objects"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))


class AccessToken(_Form):
    """gap T97: a HubSpot private app's access token."""
    access_token: str = Field(min_length=1, max_length=1024, json_schema_extra=_meta("Access token"))


def _callback_url(value: str) -> str:
    """gap T98: this app's /oauth/callback page (https, or plain http on this machine)."""
    from .oauth import SignInError, check_redirect

    try:
        return check_redirect(value.strip())
    except SignInError:
        raise ValueError("must be this app's callback URL") from None


class OutreachForm(_Rows):
    """gap T98: the Outreach app a person signs in with; scans read as that person."""
    client_id: str = Field(min_length=1, max_length=255, json_schema_extra=_meta("Client ID", bound=True))
    redirect_uri: str = Field(max_length=2048, json_schema_extra=_meta(
        "Callback URL", hint="the callback URL below, as registered in the Outreach app"))
    include: Patterns | None = Field(None, json_schema_extra=_meta(
        "Records", hint="default: prospects, accounts, opportunities, mailings, calls, users"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))

    _callback = field_validator("redirect_uri")(_callback_url)


class SlackForm(_Form):
    """gap T99: the channels the customer's internal Slack app was added to."""
    include: Patterns = Field(default_factory=lambda: ["*"], json_schema_extra=_meta(
        "Channels", hint="channel names; the app reads only channels it was added to"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))
    months: int = Field(12, ge=1, le=120, json_schema_extra=_meta(
        "Months to read", hint="calendar months back, this one included"))
    files: bool = Field(True, json_schema_extra=_meta(
        "Files too", hint="Also scan the files shared in those channels"))


class BotToken(_Form):
    """gap T99: a Slack internal app's bot token (xoxb-...)."""
    bot_token: str = Field(min_length=1, max_length=1024, json_schema_extra=_meta("Bot token"))


def _highspot_url(value: str) -> str:
    """gap T100: an https URL on a highspot.com host."""
    from ..connectors.base import SourceError
    from ..connectors.highspot import check_api_url

    value = _https_url(value)
    try:
        return check_api_url(value)
    except SourceError:
        raise ValueError("must be the instance's highspot.com API URL") from None


class HighspotForm(_Form):
    """gap T100: an instance's API URL and key; the spots the API user may view."""
    api_url: str = Field(max_length=2048, json_schema_extra=_meta(
        "API URL", bound=True, host=True, hint="https://api-su2.highspot.com/v1.0 (Settings, Developer, Basics)"))
    client_key: str = Field(min_length=1, max_length=255, json_schema_extra=_meta("API key", bound=True))
    include: Patterns = Field(default_factory=lambda: ["*"], json_schema_extra=_meta(
        "Spots", hint="spot titles; the API user's view decides what can be read"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))

    _api = field_validator("api_url")(_highspot_url)


class HighspotSecret(_Form):
    """gap T100: the API secret beside the key."""
    client_secret: str = Field(min_length=1, max_length=1024, json_schema_extra=_meta("API secret"))

def _firebase_url(value: str | None) -> str | None:
    """gap T101: a Realtime Database URL on a Firebase database host, or none (the default)."""
    from ..connectors.base import SourceError
    from ..connectors.firebase import check_database_url

    if value is None or not value.strip():
        return None
    value = _https_url(value)
    try:
        return check_database_url(value)
    except SourceError:
        raise ValueError("must be the database's firebaseio.com or firebasedatabase.app URL") from None


class FirebaseForm(_Rows):
    """gap T101: a project and the parts of it to scan, read as a service account."""
    project_id: str = Field(pattern=r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$", json_schema_extra=_meta(
        "Project ID", bound=True, hint="Project settings, General"))
    firestore: bool = Field(True, json_schema_extra=_meta("Cloud Firestore"))
    users: bool = Field(True, json_schema_extra=_meta(
        "Authentication users", hint="Password hashes are never read"))
    storage: bool = Field(True, json_schema_extra=_meta("Cloud Storage files"))
    realtime_database: bool = Field(True, json_schema_extra=_meta("Realtime Database"))
    database: str = Field("(default)", pattern=r"^(\(default\)|[a-z][a-z0-9-]{3,62})$",
                          json_schema_extra=_meta("Firestore database", hint="(default), or a named database's ID"))
    database_url: str | None = Field(None, max_length=2048, json_schema_extra=_meta(
        "Realtime Database URL", bound=True, host=True,
        hint="Default: https://<project ID>-default-rtdb.firebaseio.com"))
    storage_bucket: str | None = Field(None, pattern=r"^[a-z0-9][a-z0-9._-]{1,220}[a-z0-9]$",
                                       json_schema_extra=_meta(
        "Storage bucket", hint="Default: <project ID>.firebasestorage.app, then <project ID>.appspot.com"))
    include: Patterns = Field(default_factory=lambda: ["*"], json_schema_extra=_meta(
        "Collections and keys", hint="Firestore collection IDs and Realtime Database top-level keys"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))
    file_include: Patterns = Field(default_factory=lambda: ["**"], json_schema_extra=_meta("Files"))
    file_exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude files"))

    _database_url = field_validator("database_url")(_firebase_url)

    @model_validator(mode="after")
    def _a_part(self) -> "FirebaseForm":
        if not (self.firestore or self.users or self.storage or self.realtime_database):
            raise ValueError("choose at least one part to scan")
        return self


class FirebaseSecret(_Form):
    """gap T101: the service account's JSON key."""
    service_account_json: str = Field(min_length=2, max_length=16_384, json_schema_extra=_meta(
        "Service account key", multiline=True, hint="The JSON key file's content"))


def _optional_https(value: str | None) -> str | None:
    return None if value is None or not value.strip() else _https_url(value)


def _s4hana_url(value: str) -> str:
    """gap T102: the system's https URL, with no user, query or fragment."""
    from ..connectors.base import SourceError
    from ..connectors.s4hana import check_base_url

    value = _https_url(value)
    try:
        return check_base_url(value)
    except SourceError:
        raise ValueError("must be the system's https URL, without a query") from None


def _s4hana_service(value: str) -> str:
    """gap T102: an OData service path."""
    from ..connectors.base import SourceError
    from ..connectors.s4hana import check_service

    try:
        return check_service(value.strip())
    except SourceError:
        raise ValueError("must be a service path such as /sap/opu/odata/sap/API_BUSINESS_PARTNER") from None


S4Service = Annotated[str, Field(min_length=2, max_length=1024)]
SapUser = Annotated[str, Field(pattern=r"^[^:\s]{1,256}$")]


class S4HanaForm(_Rows):
    """gap T102: an S/4HANA system's OData services, Basic or OAuth 2.0 client credentials."""
    base_url: str = Field(max_length=2048, json_schema_extra=_meta(
        "System URL", bound=True, host=True,
        hint="https://my-s4.example.com; S/4HANA Cloud: https://<tenant>-api.s4hana.cloud.sap"))
    sap_client: str | None = Field(None, pattern=r"^[0-9]{3}$", json_schema_extra=_meta(
        "Client", bound=True, hint="sap-client, three digits; empty: the system's default"))
    services: list[S4Service] = Field(
        default_factory=lambda: ["/sap/opu/odata/sap/API_BUSINESS_PARTNER"], min_length=1,
        max_length=50, json_schema_extra=_meta(
            "Services", hint="Exact OData service paths published by the SAP system/version"))
    odata_version: Literal["v2", "v4"] = Field(default="v2", json_schema_extra=_meta(
        "OData version", options={"v2": "OData V2", "v4": "OData V4"},
        hint="Select the version exposed by the configured SAP service"))
    username: SapUser | None = Field(None, json_schema_extra=_meta(
        "User", bound=True, hint="The communication user"))
    token_url: str | None = Field(None, max_length=2048, json_schema_extra=_meta(
        "Token URL", bound=True, host=True, hint="https://<host>/sap/bc/sec/oauth2/token?sap-client=<NNN>"))
    client_id: str | None = Field(None, min_length=1, max_length=255, json_schema_extra=_meta(
        "Client ID", bound=True))
    include: Patterns = Field(default_factory=lambda: ["*"], json_schema_extra=_meta(
        "Entity sets", hint="A_BusinessPartner, A_AddressEmailAddress..."))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))

    _base_url = field_validator("base_url")(_s4hana_url)
    _token_url = field_validator("token_url")(_optional_https)

    @field_validator("services")
    @classmethod
    def _services(cls, value: list[str]) -> list[str]:
        return [_s4hana_service(path) for path in value]


class S4HanaSecrets(_Form):
    """gap T102: the user's password, or the OAuth client's secret (which, METHODS says)."""
    password: str | None = Field(None, min_length=1, max_length=1024, json_schema_extra=_meta("Password"))
    client_secret: str | None = Field(None, min_length=1, max_length=1024, json_schema_extra=_meta(
        "Client secret"))


def _successfactors_url(value: str) -> str:
    """gap T103: an https URL on a SuccessFactors API host."""
    from ..connectors.base import SourceError
    from ..connectors.successfactors import check_api_url

    value = _https_url(value)
    try:
        return check_api_url(value)
    except SourceError:
        raise ValueError("must be the SuccessFactors API host's URL") from None


class SuccessFactorsForm(_Rows):
    """gap T103: an instance's API host and company, the entities to read, and the API user."""
    api_url: str = Field(max_length=2048, json_schema_extra=_meta(
        "API URL", bound=True, host=True, hint="https://api4.successfactors.com (your data centre's API server)"))
    company_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$", json_schema_extra=_meta(
        "Company ID", bound=True))
    entities: list[Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")]] = Field(
        default_factory=lambda: ["User", "PerPerson", "PerPersonal", "PerEmail", "PerPhone",
                                 "PerAddressDEFLT", "PerNationalId", "PerEmergencyContacts",
                                 "EmpEmployment", "EmpJob"],
        min_length=1, max_length=200, json_schema_extra=_meta("Entities"))
    as_of_date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$",
                                   json_schema_extra=_meta(
                                       "Effective as-of date", hint="YYYY-MM-DD; blank uses "
                                       "SuccessFactors' current date"))
    from_date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$",
                                  json_schema_extra=_meta("History from", hint="YYYY-MM-DD"))
    to_date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$",
                                json_schema_extra=_meta("History through", hint="YYYY-MM-DD"))
    filter_parent_date: bool = Field(False, json_schema_extra=_meta(
        "Filter parent effective date", hint="Use for composite effective-dated child entities"))
    client_id: str | None = Field(None, min_length=1, max_length=255, json_schema_extra=_meta(
        "API key", bound=True, hint="The OAuth client application's API key"))
    user_id: SapUser | None = Field(None, json_schema_extra=_meta(
        "User ID", bound=True, hint="The API user the scanner reads as"))
    username: SapUser | None = Field(None, json_schema_extra=_meta(
        "User name", bound=True, hint="Without @company: it is added"))

    _api = field_validator("api_url")(_successfactors_url)

    @model_validator(mode="after")
    def _effective_date_scope(self) -> "SuccessFactorsForm":
        from ..connectors.base import SourceError
        from ..connectors.successfactors import effective_date_query

        try:
            effective_date_query(self.as_of_date, self.from_date, self.to_date,
                                 self.filter_parent_date)
        except SourceError:
            raise ValueError("invalid effective date scope") from None
        return self


class SuccessFactorsSecrets(_Form):
    """gap T103: the X.509 private key (SAML bearer), or the password (Basic)."""
    private_key: str | None = Field(None, min_length=16, max_length=16_384, json_schema_extra=_meta(
        "Private key", multiline=True, hint="PEM, or the base64 text SuccessFactors shows; never sent"))
    password: str | None = Field(None, min_length=1, max_length=1024, json_schema_extra=_meta("Password"))



class GoogleDriveForm(_Form):
    folder_id: str = Field("root", pattern=r"^[A-Za-z0-9_-]{1,200}$", json_schema_extra=_meta("Folder ID"))
    drive_id: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{1,200}$",
                                 json_schema_extra=_meta("Shared drive ID"))
    subject: str | None = Field(None, pattern=r"^[^@\s]{1,64}@[^@\s]{1,253}$", json_schema_extra=_meta(
        "Act as user", hint="Only with domain-wide delegation"))
    # web W43c: signing in with Google: the OAuth client (a web application) of the admin's project
    client_id: str | None = Field(None, pattern=r"^[A-Za-z0-9._-]{1,255}$", json_schema_extra=_meta(
        "Client ID", bound=True, hint="<number>-<id>.apps.googleusercontent.com"))
    include: Patterns = Field(default_factory=lambda: ["**"], json_schema_extra=_meta("Include"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))


class GoogleDriveSecrets(_Form):
    # a service account's methods need its key; signing in (web W43c) the client's secret and
    # the refresh token the sign-in gave instead (which, METHODS says)
    service_account_json: str | None = Field(None, min_length=2, max_length=16_384, json_schema_extra=_meta(
        "Service account key", multiline=True, hint="The JSON key file's content"))
    client_secret: str | None = Field(None, min_length=1, max_length=1024, json_schema_extra=_meta(
        "Client secret"))
    refresh_token: str | None = Field(None, min_length=1, max_length=4096, json_schema_extra=_meta(
        "Signed-in session", obtained=True))


class Db2iForm(_Rows):
    host: str = Field(json_schema_extra=_meta("Host", bound=True, host=True))
    user: str = Field(min_length=1, max_length=128, json_schema_extra=_meta("User", bound=True))
    libraries: list[Annotated[str, Field(pattern=r"^[A-Z0-9_#$@]{1,128}$")]] = Field(
        min_length=1, max_length=50, json_schema_extra=_meta("Libraries"))
    tls: bool = Field(True, json_schema_extra=_meta("TLS", bound=True))
    include: Patterns = Field(default_factory=lambda: ["*"], json_schema_extra=_meta("Include"))
    exclude: Patterns = Field(default_factory=list, json_schema_extra=_meta("Exclude"))

    _host = field_validator("host")(_host)


def _sap_base_url(value: str) -> str:
    """gap T105: the system's https ICM address, scheme, host and port only."""
    from ..connectors.base import SourceError
    from ..connectors.sap_rfc import check_base_url

    value = _https_url(value)
    try:
        return check_base_url(value)
    except SourceError:
        raise ValueError("must be https://<host>:<port>, with no path") from None


def _sap_default_tables() -> list[str]:
    from ..connectors.sap_rfc import DEFAULT_TABLES

    return list(DEFAULT_TABLES)


class SapRfcForm(_Rows):
    """gap T105: an SAP system's https address, its client, an RFC user and the tables."""
    base_url: str = Field(max_length=2048, json_schema_extra=_meta(
        "System URL", bound=True, host=True, hint="https://<host>:<port>, the system's ICM https port"))
    sap_client: str = Field(pattern=r"^[0-9]{3}$", json_schema_extra=_meta(
        "Client", bound=True, hint="Three digits, for example 100"))
    user: str = Field(min_length=1, max_length=40, json_schema_extra=_meta("RFC user", bound=True))
    tables: list[Annotated[str, Field(pattern=r"^[A-Z0-9_/]{1,30}$")]] = Field(
        default_factory=_sap_default_tables, min_length=1, max_length=500, json_schema_extra=_meta(
            "Tables", hint="default: KNA1, LFA1, ADRC, ADR6, ADR2, BUT000; add HR tables only "
                           "after HR owner approval"))
    max_rows: int = Field(100_000, ge=1, le=10_000_000,
                          json_schema_extra=_meta("Maximum rows per table",
                                                  hint="Full scans stop with partial coverage at "
                                                       "this limit"))
    hr_approved: bool = Field(False, json_schema_extra=_meta(
        "HR owner approved", hint="Required when selecting any PA* table"))

    _base = field_validator("base_url")(_sap_base_url)

    @model_validator(mode="after")
    def _hr_scope_requires_approval(self) -> "SapRfcForm":
        if any(table.startswith("PA") for table in self.tables) and not self.hr_approved:
            raise ValueError("sap_rfc_hr_approval_required")
        return self


class PasswordOnly(_Form):
    password: str = Field(min_length=1, max_length=1024, json_schema_extra=_meta("Password"))


class _None(_Form):
    pass


READING = {"include", "exclude", "mode", "sample_rows", "max_rows", "as_of_date",
           "from_date", "to_date", "filter_parent_date"}
FORMS: dict[str, tuple[type[_Form], type[_Form] | None, str]] = {
    # kind: (settings, credentials or None, the name shown)
    "fs": (FsForm, None, "Folder on this server"),
    "sql": (SqlForm, SqlSecrets, "SQL database"),
    "mongodb": (MongoForm, PasswordOnly, "MongoDB"),
    "s3": (S3Form, S3Secrets, "Amazon S3 and compatible stores"),
    "sftp": (SftpForm, SftpSecrets, "SFTP"),
    "sharepoint": (SharePointForm, ClientSecret, "SharePoint Online"),
    "onedrive": (OneDriveForm, ClientSecret, "OneDrive"),  # gap T60
    "m365mail": (M365MailForm, ClientSecret, "Microsoft 365 Mail"),  # gap T63
    "spserver": (SharePointServerForm, PasswordOnly, "SharePoint Server (on-premises)"),  # gap T64
    "salesforce": (SalesforceForm, ConsumerSecret, "Salesforce"),
    "gdrive": (GoogleDriveForm, GoogleDriveSecrets, "Google Drive"),
    "hubspot": (HubSpotForm, AccessToken, "HubSpot"),  # gap T97
    "outreach": (OutreachForm, ClientSecret, "Outreach"),  # gap T98
    "slack": (SlackForm, BotToken, "Slack"),  # gap T99
    "highspot": (HighspotForm, HighspotSecret, "Highspot"),  # gap T100
    "firebase": (FirebaseForm, FirebaseSecret, "Firebase"),  # gap T101
    "s4hana": (S4HanaForm, S4HanaSecrets, "SAP S/4HANA"),  # gap T102
    "successfactors": (SuccessFactorsForm, SuccessFactorsSecrets, "SAP SuccessFactors"),  # gap T103
    "db2i": (Db2iForm, PasswordOnly, "DB2 for i"),
    "sap_rfc": (SapRfcForm, PasswordOnly, "SAP ECC / S/4 tables (RFC)"),  # gap T105
}
# S3 may run with the server's own credentials (its role, the default chain): none given.
OPTIONAL_CREDENTIALS = {"s3"}


@dataclasses.dataclass(frozen=True)
class AuthMethod:
    """web W43a: one way a connector signs in: the box's title, the settings fields and the
    secrets that belong to it (every secret it names is needed), and what to set up first."""
    id: str
    label: str
    fields: tuple[str, ...]
    secrets: tuple[str, ...]
    setup: tuple[str, ...]
    # web W43c: a person signs in (OAuth authorization code): the provider and the scopes asked
    sign_in: str | None = None
    scopes: tuple[str, ...] = ()


_ENTRA = ("Register an app in Microsoft Entra ID.",)
_ENTRA_SECRET = "Create a client secret, and note the tenant ID and client ID."
METHODS: dict[str, tuple[AuthMethod, ...]] = {
    "fs": (AuthMethod("server_account", "Read access · the scanner's own account", (), (), (
        "The folder is on this server, or an SMB or NFS share mounted on it.",
        "The scanner's account can read it. Links are never followed.")),),
    "sql": (AuthMethod("password", "Database user · password", ("username",), ("password",), (
        "A user with read (SELECT) access to the tables to scan, and nothing more.",
        "The database is reachable from this server, on its host and port.",
        "Oracle: the database name is the service name (FREEPDB1); TLS is a TCPS listener.")),),
    "mongodb": (AuthMethod("password", "Database user · password", ("username", "auth_database"),
                           ("password",), (
        "A user with the read role on the databases to scan, and nothing more: MongoDB has no "
        "read-only connection setting.",
        "Use TLS unless the network is your own.")),),
    "s3": (
        AuthMethod("access_key", "Access key · read-only", (), ("access_key_id", "secret_access_key"), (
            "A key whose policy allows s3:ListBucket and s3:GetObject on the bucket.",)),
        AuthMethod("server_role", "The server's own role", (), (), (
            "The server runs with a role (an instance profile, or the default credential chain) "
            "allowed s3:ListBucket and s3:GetObject on the bucket.",))),
    "sftp": (
        AuthMethod("ssh_key", "SSH key", ("username",), ("private_key",), (
            "A user that can read the folders to scan, and a private key for it (no passphrase).",
            "Test Connection shows the server's host key: check its fingerprint with the "
            "server's owner before you trust it.")),
        AuthMethod("password", "Password", ("username",), ("password",), (
            "A user that can read the folders to scan, and its password.",
            "Test Connection shows the server's host key: check its fingerprint with the "
            "server's owner before you trust it."))),
    "sharepoint": (AuthMethod(
        "client_secret", "OAuth 2.0 · client credentials (app registration)",
        ("tenant_id", "client_id"), ("client_secret",), (*_ENTRA,
            "Give it the Microsoft Graph application permission Sites.Read.All, or Sites.Selected "
            "for one site, with admin consent.", _ENTRA_SECRET)),
        AuthMethod(
            "sign_in", "OAuth 2.0 · sign in with Microsoft (delegated)",
            ("tenant_id", "client_id"), ("client_secret", "refresh_token"), (*_ENTRA,
                "Add a Web platform with the callback URL below as a redirect URI.",
                "Give it the Microsoft Graph delegated permissions in the scopes below, with "
                "admin consent (Sites.Read.All and Files.Read.All need it).", _ENTRA_SECRET,
                "Sign in as a user who can read the library: scans read as that user."),
            sign_in="microsoft",
            scopes=("offline_access", "User.Read", "Sites.Read.All", "Files.Read.All"))),
    "onedrive": (AuthMethod(
        "client_secret", "OAuth 2.0 · client credentials (app registration)",
        ("tenant_id", "client_id"), ("client_secret",), (
            "Register an app in Microsoft Entra ID, or use the one SharePoint Online uses.",
            "Give it the Microsoft Graph application permission Files.Read.All, with admin "
            "consent.", _ENTRA_SECRET)),
        AuthMethod(
            "sign_in", "OAuth 2.0 · sign in with Microsoft (delegated)",
            ("tenant_id", "client_id"), ("client_secret", "refresh_token"), (*_ENTRA,
                "Add a Web platform with the callback URL below as a redirect URI.",
                "Give it the Microsoft Graph delegated permissions in the scopes below, with "
                "admin consent (Files.Read.All needs it).", _ENTRA_SECRET,
                "Sign in as the drive's owner, or a user it is shared with: scans read as them."),
            sign_in="microsoft", scopes=("offline_access", "User.Read", "Files.Read.All"))),
    "spserver": (AuthMethod("ntlm", "NTLM · a service account (user name and password)",
                            ("username",), ("password",), (
        "A domain account for the scanner, with Read on the library (Visitors, or a permission "
        "level with Read only), and nothing more.",
        "The site is reachable from this server over https. NTLM is never sent over plain http.",
        "Kerberos-only farms (NTLM turned off) are not supported.")),),
    "m365mail": (AuthMethod(
        "client_secret", "OAuth 2.0 · client credentials (app registration)",
        ("tenant_id", "client_id"), ("client_secret",), (*_ENTRA,
            "Give it the Microsoft Graph application permission Mail.Read, with admin consent. "
            "It reaches every mailbox in the tenant.",
            "Narrow it to the mailboxes listed below with an Exchange Online application access "
            "policy (New-ApplicationAccessPolicy, RestrictAccess, a mail-enabled security group).",
            _ENTRA_SECRET)),
        # web W44 (decided 2026-11-24): a person's sign-in reads what that person may open: their
        # own mailbox, and shared mailboxes they have been given access to; no other mailbox
        AuthMethod(
            "sign_in", "OAuth 2.0 · sign in with Microsoft (delegated)",
            ("tenant_id", "client_id"), ("client_secret", "refresh_token"), (*_ENTRA,
                "Add a Web platform with the callback URL below as a redirect URI.",
                "Give it the Microsoft Graph delegated permissions in the scopes below "
                "(Mail.Read for the person's own mailbox, Mail.Read.Shared for mailboxes shared "
                "with them).", _ENTRA_SECRET,
                "Sign in as the person whose mail is scanned. List their address, and any shared "
                "mailbox they have Read access to: no other mailbox can be opened this way."),
            sign_in="microsoft",
            scopes=("offline_access", "User.Read", "Mail.Read", "Mail.Read.Shared"))),
    "salesforce": (AuthMethod(
        "client_credentials", "OAuth 2.0 · client credentials flow (Connected App)",
        ("login_url", "client_id"), ("client_secret",), (
            "An integration user with Read on the objects to scan (for example the Minimum Access "
            "- API Only Integrations profile and a permission set).",
            "A Connected App with OAuth settings on and \u201cEnable Client Credentials Flow\u201d "
            "ticked; its callback URL is not used.",
            "In the app's policies, set Run As to the integration user. Then copy its consumer "
            "key and secret.")),
        AuthMethod(
            "web_server", "OAuth 2.0 · sign in (web server flow)",
            ("login_url", "client_id"), ("client_secret", "refresh_token"), (
                "A Connected App with OAuth settings on, the scopes below, and \u201cRequire Proof "
                "Key for Code Exchange (PKCE)\u201d ticked.",
                "Add the callback URL below to the app's Callback URLs.",
                "Copy its consumer key and secret, then sign in as a user with Read on the "
                "objects to scan: scans run as that user.",
                "In the app's policies, keep refresh tokens valid until revoked, or scans stop "
                "when the token expires."),
            sign_in="salesforce", scopes=("api", "refresh_token"))),
    "outreach": (AuthMethod(  # gap T98
        "web_server", "OAuth 2.0 · sign in", ("client_id", "redirect_uri"),
        ("client_secret", "refresh_token"), (
            "In Outreach's developer portal, create an app with the read scopes below, "
            "and add the callback URL below to its redirect URIs.",
            "Copy its client ID and secret, then sign in as a user who can see the records to "
            "scan: scans run as that user.",
            "Outreach replaces the session at every scan; the source keeps the newest one."),
        sign_in="outreach", scopes=OUTREACH_SCOPES),),
    "firebase": (AuthMethod(  # gap T101
        "service_account", "Service account · viewer roles", (), ("service_account_json",), (
            "In the project's Google Cloud console (IAM and Admin, Service Accounts), create a "
            "service account for the scanner and a JSON key for it.",
            "Grant it viewer roles only, for the parts to scan: Cloud Datastore Viewer "
            "(Firestore), Firebase Authentication Viewer (users), Storage Object Viewer (files) "
            "and Firebase Realtime Database Viewer.",
            "A part the project does not use is counted, not an error.")),),
    "s4hana": (  # gap T102
        AuthMethod("basic", "Basic · communication user and password", ("username",), ("password",), (
            "S/4HANA Cloud: a communication system for the scanner, a communication user with a "
            "password, and a communication arrangement for each API to scan (SAP_COM_0008 for "
            "Business Partner).",
            "On premise: a technical user with display authorizations for the business data and "
            "S_SERVICE for the services, which are activated in /IWFND/MAINT_SERVICE.",
            "The scanner only reads (GET), and sends the password over https to the system "
            "URL only.")),
        AuthMethod("client_credentials", "OAuth 2.0 · client credentials",
                   ("token_url", "client_id"), ("client_secret",), (
            "An OAuth 2.0 client for the scanner, allowed the scopes of the services to scan "
            "(on premise: SOAUTH2; S/4HANA Cloud: the communication arrangement's OAuth 2.0 "
            "inbound settings).",
            "The token URL is the system's token endpoint (with ?sap-client=<NNN> when the "
            "system needs it). The secret goes to it only, the token to the system URL only."))),
    "successfactors": (  # gap T103
        AuthMethod("saml_bearer", "OAuth 2.0 · SAML bearer (API key and private key)",
                   ("client_id", "user_id"), ("private_key",), (
            "In Admin Center, Manage OAuth2 Client Applications, register an application for the "
            "scanner and generate an X.509 certificate; keep its private key, and copy the API key.",
            "The user ID is the API user the scanner reads as: give it a permission role with "
            "read access to the employee data to scan (and API access), and nothing more.",
            "The assertion is signed here; the private key is never sent.")),
        AuthMethod("basic", "Basic · user name and password", ("username",), ("password",), (
            "An API user with read access to the entities to scan, and API login permission.",
            "SAP is retiring Basic authentication for the SuccessFactors API: prefer the SAML "
            "bearer method."))),
    "highspot": (AuthMethod(  # gap T100
        "api_key", "API key · key and secret", ("api_url", "client_key"), ("client_secret",), (
            "Ask Highspot support to enable API access for your instance, if it is not.",
            "Signed in as the user the scanner should read as (give it view access to the spots "
            "to scan, and nothing more): Settings, Developer, Basics. Copy the API URL, key "
            "and secret; generate them if there are none.",
            "Items that user may not download are counted, not read.")),),
    "slack": (AuthMethod(  # gap T99
        "internal_app", "Internal app · bot token", (), ("bot_token",), (
            "At api.slack.com/apps, create an app in your own workspace and keep it internal: "
            "do not distribute it (Slack limits distributed apps to one history call a minute).",
            "Bot token scopes, read only: channels:read, channels:history, groups:read, "
            "groups:history, files:read. Install it, and copy the bot token (xoxb-...).",
            "Add the app to each channel to scan. Direct messages are never read.")),),
    "hubspot": (AuthMethod(  # gap T97
        "private_app", "Private app · access token", (), ("access_token",), (
            "In HubSpot, create a private app (Settings, Integrations, Private Apps).",
            "Give it read scopes only, for the objects to scan (contacts, companies, deals, "
            "tickets and the engagements), and crm.schemas.custom.read with "
            "crm.objects.custom.read for custom objects. No write scope.",
            "Copy its access token. Objects it has no scope for are not listed.")),),
    "gdrive": (
        AuthMethod("service_account", "Service account · folders shared with it", (),
                   ("service_account_json",), (
            "A service account in a Google Cloud project with the Drive API enabled, and a JSON "
            "key for it.",
            "Share the folder with the service account's email as a Viewer, or add it to the "
            "shared drive as a Viewer.")),
        AuthMethod("delegation", "Service account · domain-wide delegation", ("subject",),
                   ("service_account_json",), (
            "A service account with a JSON key, and the Drive API enabled in its project.",
            "A Workspace admin grants its client ID the scope "
            "https://www.googleapis.com/auth/drive.readonly (Domain-wide delegation).",
            "The user to act as: their Drive is read as they see it.")),
        AuthMethod("sign_in", "OAuth 2.0 · sign in with Google", ("client_id",),
                   ("client_secret", "refresh_token"), (
            "In a Google Cloud project with the Drive API enabled, create an OAuth client ID of "
            "type Web application.",
            "Add the callback URL below to its Authorized redirect URIs.",
            "On the OAuth consent screen, add the scopes below (drive.readonly is a restricted "
            "scope: an Internal app needs no Google review).",
            "Sign in as a user who can see the folder: scans read as them."),
            sign_in="google",
            scopes=("openid", "email", "https://www.googleapis.com/auth/drive.readonly"))),
    "db2i": (AuthMethod("password", "IBM i user · password", ("user",), ("password",), (
        "A user profile with *USE on the libraries to scan, and nothing more.",)),),
    "sap_rfc": (AuthMethod(  # gap T105
        "password", "RFC user · password (Basic, over https)", ("user",), ("password",), (
            "Basis activates the ICF service /sap/bc/soap/rfc (transaction SICF) on the client to "
            "scan, reachable over https from this server.",
            "A system user (type B or C) for the scanner, with S_RFC for the function modules "
            "RFC_READ_TABLE and DDIF_FIELDINFO_GET (function groups SDTX and SDIFRUNTIME), and "
            "S_TABU_DIS or S_TABU_NAM with display only (activity 03) for the tables to scan.",
            "Nothing that changes data: the scanner only reads.")),),
}
# web W43a: what to scan rather than where or how to connect; shown closed by default
SCAN_FIELDS = {"include", "exclude", "mode", "sample_rows", "schemas", "databases", "since_days",
               "entities", "requests_per_minute", "max_concurrent_requests", "max_rows",
               "hr_approved", "as_of_date", "from_date", "to_date", "filter_parent_date"}  # gap T103/T117


# web W43b: a secret named instead of pasted: an environment variable or a file, by name only
SECRET_REF = re.compile(r"^(env:[A-Z][A-Z0-9_]{0,127}|file:[A-Za-z0-9][A-Za-z0-9._-]{0,127})$")
SECRET_REF_MAX_BYTES = 65_536


def check_refs(refs: dict[str, str], settings: Settings) -> None:
    """web W43b: every reference within what the server allows (PII_SECRET_REF_PREFIX for
    variables, PII_SECRET_REF_DIR for files), else source_secret_ref_not_allowed. Checked
    when a source is saved or tested and again before each run (the limits may change)."""
    for ref in refs.values():
        scheme, name = ref.split(":", 1)
        if scheme == "env" and not (settings.secret_ref_prefix and name.startswith(settings.secret_ref_prefix)):
            raise SavedSourceError("source_secret_ref_not_allowed")
        if scheme == "file" and not settings.secret_ref_dir:
            raise SavedSourceError("source_secret_ref_not_allowed")


def resolve_refs(refs: dict[str, str], settings: Settings) -> dict[str, str]:
    """web W43b: the referenced secrets' values, read now, held in memory only. A file must be
    a regular file directly in PII_SECRET_REF_DIR once links are followed. Fixed codes:
    source_secret_ref_not_allowed, source_secret_ref_missing."""
    check_refs(refs, settings)
    values = {}
    for field, ref in refs.items():
        scheme, name = ref.split(":", 1)
        if scheme == "env":
            value = os.environ.get(name, "")
        else:
            folder = os.path.realpath(settings.secret_ref_dir or "")
            path = os.path.realpath(os.path.join(folder, name))
            if os.path.dirname(path) != folder or not os.path.isfile(path):
                raise SavedSourceError("source_secret_ref_missing")
            try:
                with open(path, "rb") as handle:
                    data = handle.read(SECRET_REF_MAX_BYTES + 1)
                value = data.decode("utf-8")
            except (OSError, UnicodeDecodeError):
                raise SavedSourceError("source_secret_ref_missing") from None
            if len(data) > SECRET_REF_MAX_BYTES:
                raise SavedSourceError("source_secret_ref_missing")
            value = value.rstrip("\r\n")  # a file's last newline is not the secret's
        if not value:
            raise SavedSourceError("source_secret_ref_missing")
        values[field] = value
    return values


def referenced_all(kind: str, form: dict[str, Any]) -> bool:
    """web W43b: every secret the source's method needs is named, none stored: nothing saved is
    sent anywhere new, so a change of where it connects needs nothing typed again."""
    secrets = set(method_of(kind, form).secrets)
    return bool(secrets) and secrets <= set(form.get("secret_refs") or {})


def legacy_method(kind: str, settings: dict[str, Any], stored: set[str]) -> AuthMethod:
    """web W43a (review): the method of a source saved before methods, from its stored
    secrets' names as well as its settings: an SFTP source with a stored password signs in
    with a password, though the two methods' settings are alike."""
    inferred = method_of(kind, settings)
    if "auth_method" in settings:
        return inferred
    candidates = [m for m in METHODS[kind] if m.secrets and set(m.secrets) <= stored]
    return inferred if inferred in candidates or not candidates else candidates[0]


def check_secrets(kind: str, form: dict[str, Any], available: set[str], code: str) -> None:
    """web W43a/b (review): a chosen method has every secret it needs, typed, stored (as
    `available` says) or named on the server; else SavedSourceError(code)."""
    if "auth_method" not in form:
        return
    needed = set(method_of(kind, form).secrets)
    if not needed <= available | set(form.get("secret_refs") or {}):
        raise SavedSourceError(code)


def method_of(kind: str, settings: dict[str, Any]) -> AuthMethod:
    """The source's sign-in method: the one it was saved with; for a source saved before web
    W43a, the first whose own fields it has set (Google Drive's "act as user"), else the
    connector's first."""
    methods = METHODS[kind]
    chosen = settings.get("auth_method")
    for method in methods:
        if method.id == chosen:
            return method
    if chosen is not None:
        raise SavedSourceError("source_auth_method_unknown")
    shared = set.intersection(*(set(m.fields) for m in methods))
    for method in methods:
        own = set(method.fields) - shared
        if own and all(settings.get(name) not in (None, "") for name in own):
            return method
    return methods[0]


def _field_view(name: str, info: Any, secret: bool) -> dict[str, Any]:
    base = info.annotation
    if get_origin(base) in (Union, UnionType):  # X | None: the form's field is X
        base = next(a for a in get_args(base) if a is not type(None))
    kind, options = "text", None
    if get_origin(base) is Literal:
        kind, options = "select", list(get_args(base))
    elif base is bool:
        kind = "bool"
    elif base is int:
        kind = "number"
    elif get_origin(base) is list:
        kind = "list"
    extra = _extra(info)
    default = None if info.is_required() else info.get_default(call_default_factory=True)
    return {"name": name, "label": extra.get("label", name), "type": "secret" if secret else kind,
            "options": options, "option_labels": extra.get("option_labels") or {},
            "required": info.is_required(),
            "default": None if secret else default, "hint": extra.get("hint", ""),
            "bound": bool(extra.get("bound")), "host": bool(extra.get("host")),
            "multiline": bool(extra.get("multiline"))}


def form_schema() -> dict[str, Any]:
    """Every kind's form for the browser: field names, labels, types, defaults; which are
    secret (credentials), which say where they go (bound) and which name a host."""
    kinds = []
    for kind, (form, secrets, label) in FORMS.items():
        signing_in = {name for method in METHODS[kind] for name in method.fields}
        fields = []
        # where to connect first; what to read (shared by many kinds) last
        for name, info in sorted(form.model_fields.items(), key=lambda item: item[0] in READING):
            view = _field_view(name, info, False)
            # web W43a: under the sign-in method, where to connect, or what to scan
            view["section"] = ("auth" if name in signing_in else
                               "scan" if name in SCAN_FIELDS else "connection")
            fields.append(view)
        credentials = []
        for name, info in (secrets.model_fields.items() if secrets else []):
            view = _field_view(name, info, True)
            view["obtained"] = bool(_extra(info).get("obtained"))  # web W43c: from signing in
            credentials.append(view)
        kinds.append({
            "kind": kind, "label": label, "fields": fields, "credentials": credentials,
            "credentials_optional": kind in OPTIONAL_CREDENTIALS,
            "methods": [{"id": m.id, "label": m.label, "fields": list(m.fields),
                         "credentials": list(m.secrets), "setup": list(m.setup),
                         "sign_in": m.sign_in, "scopes": list(m.scopes)}
                        for m in METHODS[kind]],
        })
    return {"kinds": kinds}


def parse(kind: str, settings: dict[str, Any],
          credentials: dict[str, Any] | None) -> tuple[dict[str, Any], dict[str, str] | None]:
    """The form's settings and credentials checked: (settings, credentials or None).
    SavedSourceError: source_kind_unknown, source_settings_invalid,
    source_credentials_invalid."""
    if kind not in FORMS:
        raise SavedSourceError("source_kind_unknown")
    form, secrets, _ = FORMS[kind]
    settings = dict(settings)
    chosen = settings.pop("auth_method", None)  # web W43a: kept with the settings
    refs = settings.pop("secret_refs", None) or {}  # web W43b: names, never values
    settings.pop("signed_in_as", None)  # web W43c: set by the server from a sign-in only
    method = method_of(kind, {"auth_method": chosen})
    secret_names = {n for n, i in (secrets.model_fields.items() if secrets else [])
                    if not _extra(i).get("obtained")}  # a sign-in's token is never named
    if (not isinstance(refs, dict) or not set(refs) <= secret_names
            or not all(isinstance(r, str) and SECRET_REF.match(r) for r in refs.values())
            or (chosen is not None and not set(refs) <= set(method.secrets))):
        raise SavedSourceError("source_settings_invalid")
    try:
        checked = form.model_validate(settings).model_dump(mode="json")
    except ValidationError:
        raise SavedSourceError("source_settings_invalid") from None  # never the values
    if chosen is not None:
        # web W43a: another method's fields are not this one's (Google Drive's "act as user")
        others = {n for m in METHODS[kind] if m is not method for n in m.fields} - set(method.fields)
        for name in others:
            checked[name] = form.model_fields[name].get_default(call_default_factory=True)
        if any(checked.get(name) in (None, "") for name in method.fields):
            raise SavedSourceError("source_settings_invalid")
        checked["auth_method"] = method.id
    if refs:
        checked["secret_refs"] = dict(sorted(refs.items()))
    if credentials is None:
        return checked, None
    if secrets is None:
        raise SavedSourceError("source_credentials_invalid")
    if set(credentials) & set(refs):  # web W43b: a referenced secret is not also typed
        raise SavedSourceError("source_credentials_invalid")
    # the typed ones checked by the form's own rules; a referenced one is checked when read
    fields: dict[str, Any] = {n: (i.annotation, i) for n, i in secrets.model_fields.items()
                              if n not in refs}
    model: type[BaseModel] = secrets if not refs else create_model(
        "Typed", __config__=ConfigDict(extra="forbid"), **fields)
    try:
        values = {k: v for k, v in model.model_validate(credentials).model_dump().items()
                  if v is not None}
    except ValidationError:
        raise SavedSourceError("source_credentials_invalid") from None
    if chosen is not None and set(values) | set(refs) != set(method.secrets):
        raise SavedSourceError("source_credentials_invalid")  # exactly what the method needs
    if kind == "sftp" and not values:
        raise SavedSourceError("source_credentials_invalid")  # a password or a key
    return checked, values


def bound_fields(kind: str) -> set[str]:
    form = FORMS[kind][0]
    return {name for name, info in form.model_fields.items()
            if _extra(info).get("bound")}


def check_change(kind: str, before: dict[str, Any], after: dict[str, Any],
                 new_credentials: bool) -> None:
    """A change to where the credentials go needs them entered again
    (source_credentials_required): a stored password is never sent somewhere new."""
    if new_credentials:
        return
    if any(before.get(name) != after.get(name) for name in bound_fields(kind)):
        raise SavedSourceError("source_credentials_required")
    # web W43a: another way of signing in needs its own credentials (none for the server's role)
    method = method_of(kind, after)
    if method.secrets and method_of(kind, before).id != method.id:
        raise SavedSourceError("source_credentials_required")


def hosts_of(kind: str, settings: dict[str, Any]) -> list[str]:
    hosts = []
    for name, info in FORMS[kind][0].model_fields.items():
        if not _extra(info).get("host") or not settings.get(name):
            continue
        value = str(settings[name])
        hosts.append(_host(urlsplit(value).hostname or "") if "://" in value else value)
    return hosts


def _network(entry: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    try:
        return ipaddress.ip_network(entry, strict=False)
    except ValueError:
        return None


def _address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    address = ipaddress.ip_address(text.split("%", 1)[0])  # an IPv6 zone is not the address
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def host_allowed(host: str, allowed: tuple[str, ...]) -> bool:
    """/cso of W24: an IP literal must be inside an IP range of the list; a name must match
    a name pattern, or resolve only to addresses inside its IP ranges. A name pattern never
    matches an IP literal, and an IP range is never compared as text, so a name such as
    10.0.4.x.example cannot pass for an address in 10.0.4.0/24. (A name may still resolve
    differently when the connector looks it up again a moment later: DNS rebinding is not
    covered; see W24.)"""
    networks = [n for n in map(_network, allowed) if n is not None]
    patterns = [e for e in allowed if _network(e) is None]
    try:
        literal = _address(host)
    except ValueError:
        literal = None
    if literal is not None:
        return any(literal in network for network in networks)
    if any(fnmatch.fnmatchcase(host, pattern) for pattern in patterns):
        return True
    if not networks:
        return False
    try:
        found = {_address(str(info[4][0])) for info in socket.getaddrinfo(host, None)}
    except (OSError, UnicodeError, ValueError):
        return False  # not resolved: it cannot be shown to be inside a range
    return bool(found) and all(any(a in network for network in networks) for a in found)


def check_hosts(kind: str, settings: dict[str, Any], allowed: tuple[str, ...]) -> None:
    """PII_SOURCE_HOSTS, when set: every host the form names must be allowed by it
    (host_allowed), else source_host_not_allowed."""
    if not allowed:
        return
    for host in hosts_of(kind, settings):
        if not host_allowed(host, allowed):
            raise SavedSourceError("source_host_not_allowed")


# --- credentials -----------------------------------------------------------------------

def _aad(name: str, kind: str) -> bytes:
    return f"pii-saved-source:v1:{name}:{kind}".encode()


def seal(key: SourceKey | None, name: str, kind: str, credentials: dict[str, str]) -> bytes:
    """Credentials encrypted for one source (AES-GCM, bound to its name and kind)."""
    if key is None:
        raise SavedSourceError("source_key_not_configured")
    nonce = os.urandom(12)
    data = json.dumps(credentials, separators=(",", ":")).encode()
    return _BLOB_VERSION + nonce + AESGCM(bytes(key)).encrypt(nonce, data, _aad(name, kind))


def unseal(key: SourceKey | None, name: str, kind: str, blob: bytes) -> dict[str, str]:
    if key is None:
        raise SavedSourceError("source_key_not_configured")
    if not blob.startswith(_BLOB_VERSION) or len(blob) < 29:
        raise SavedSourceError("source_credentials_unreadable")
    try:
        data = AESGCM(bytes(key)).decrypt(blob[1:13], blob[13:], _aad(name, kind))
    except InvalidTag:  # another key, or another source's credentials
        raise SavedSourceError("source_credentials_unreadable") from None
    values: dict[str, str] = json.loads(data)
    return values


# --- jobs ------------------------------------------------------------------------------

def _system_ca() -> str:
    paths = ssl.get_default_verify_paths()
    for candidate in (paths.cafile, paths.openssl_cafile):
        if candidate and os.path.isfile(candidate):
            return candidate
    raise SavedSourceError("source_tls_ca_missing")


def sql_url(form: dict[str, Any], password: str) -> str:
    """The SQLAlchemy URL for a SqlForm, built here (never typed): quoted by SQLAlchemy,
    with TLS options from the form only."""
    engine, tls = form["engine"], form["tls"]
    query: dict[str, str] = {}
    if engine == "postgresql":
        query["sslmode"] = {"verify": "verify-full", "require": "require", "off": "disable"}[tls]
        if tls == "verify":
            query["sslrootcert"] = "system"
        query["connect_timeout"] = "10"  # libpq has none by default: a test would hang
        driver = "postgresql+psycopg"
    elif engine == "oracle":  # gap T61: read by connectors/sql.oracle_dsn, which honours them
        url = sa.engine.URL.create(
            "oracle+oracledb", username=form["username"], password=password, host=form["host"],
            port=form["port"], query={
                "service_name": form["database"], "protocol": "tcp" if tls == "off" else "tcps",
                "ssl_server_dn_match": "true" if tls == "verify" else "false"})
        return url.render_as_string(hide_password=False)
    elif engine == "mssql":  # gap T62: read by connectors/sql.mssql_args
        url = sa.engine.URL.create("mssql+pymssql", username=form["username"], password=password,
                                   host=form["host"], port=form["port"], database=form["database"],
                                   query={"encrypt": tls})
        return url.render_as_string(hide_password=False)
    elif engine == "hana":  # gap T104: read by connectors/sql.hana_args; the database is a schema
        url = sa.engine.URL.create(
            "hana", username=form["username"], password=password, host=form["host"],
            port=form["port"] or 30015, query={
                "encrypt": "false" if tls == "off" else "true",
                "sslValidateCertificate": "true" if tls == "verify" else "false"})
        return url.render_as_string(hide_password=False)
    else:  # PyMySQL: any ssl option makes TLS required, never silently dropped
        if tls == "verify":
            query.update(ssl_ca=_system_ca(), ssl_check_hostname="true")
        elif tls == "require":
            query["ssl_check_hostname"] = "false"
        else:
            query["ssl_disabled"] = "true"
        driver = f"{engine}+pymysql"
    url = sa.engine.URL.create(driver, username=form["username"], password=password,
                               host=form["host"], port=form["port"],
                               database=form["database"], query=query)
    return url.render_as_string(hide_password=False)


def mongo_url(form: dict[str, Any], password: str) -> str:
    host = form["host"] if ":" not in form["host"] else f"[{form['host']}]"
    if form["port"] and form["scheme"] == "mongodb":
        host = f"{host}:{form['port']}"
    query = [f"authSource={quote(form['auth_database'], safe='')}"]
    if form["replica_set"]:
        query.append(f"replicaSet={quote(form['replica_set'], safe='')}")
    query.append({"verify": "tls=true", "require": "tls=true&tlsInsecure=true",
                  "off": "tls=false"}[form["tls"]])
    return (f"{form['scheme']}://{quote(form['username'], safe='')}:{quote(password, safe='')}"
            f"@{host}/?{'&'.join(query)}")


def _source(kind: str, form: dict[str, Any],
            credentials: dict[str, str]) -> tuple[dict[str, Any], dict[str, str]]:
    """The job's source with secret fields to fill from memory: (source, {field: value})."""
    if "auth_method" in form:  # web W43a: only the chosen method's secrets are used
        method = method_of(kind, form)
        credentials = {k: v for k, v in credentials.items() if k in method.secrets}
    common = {k: form[k] for k in ("include", "exclude", "mode", "sample_rows") if k in form}
    if kind == "fs":
        return {"kind": "fs", "root": form["root"], **common}, {}
    if kind == "sql":
        schemas = form["schemas"]
        if not schemas and form["engine"] == "hana":  # gap T104: the database field is a schema
            schemas = [form["database"]]
        return ({"kind": "sql", "schemas": schemas,
                 "max_concurrent_requests": form.get("max_concurrent_requests")
                 if form["engine"] == "hana" else None, **common},
                {"url_secret": sql_url(form, credentials["password"])})
    if kind == "mongodb":
        return ({"kind": "mongodb", "databases": form["databases"], **common},
                {"url_secret": mongo_url(form, credentials["password"])})
    if kind == "s3":
        source = {"kind": "s3", "bucket": form["bucket"], "prefix": form["prefix"],
                  "region": form["region"], "endpoint_url": form["endpoint_url"], **common}
        return source, ({"credentials_secret": json.dumps(credentials)} if credentials else {})
    if kind == "sftp":
        if not form["host_key"]:
            raise SavedSourceError("sftp_host_key_unconfirmed")
        name = form["host"] if form["port"] == 22 else f"[{form['host']}]:{form['port']}"
        secrets = {"known_hosts_secret": f"{name} {form['host_key']}"}
        if "password" in credentials:
            secrets["password_secret"] = credentials["password"]
        if "private_key" in credentials:
            secrets["key_secret"] = credentials["private_key"]
        return ({"kind": "sftp", "host": form["host"], "port": form["port"],
                 "username": form["username"], "root": form["root"], **common}, secrets)
    if kind == "spserver":  # gap T64
        return ({"kind": "spserver", **{k: form[k] for k in ("site_url", "username", "library", "folder")},
                 "tls_verify": form["tls"] == "verify", **common},
                {"password_secret": credentials["password"]})
    if kind == "m365mail":  # gap T63
        secret_fields = {"client_secret_secret": credentials["client_secret"]}
        if "refresh_token" in credentials:  # web W44: signed in, reads as that person
            secret_fields["refresh_token_secret"] = credentials["refresh_token"]
        return ({"kind": "m365mail", "tenant_id": form["tenant_id"], "client_id": form["client_id"],
                 "mailboxes": form["mailboxes"], "since_days": form["since_days"]}, secret_fields)
    if kind in ("sharepoint", "onedrive"):  # gap T60: OneDrive reads as SharePoint does
        where = (("site_hostname", "site_path", "drive", "folder") if kind == "sharepoint"
                 else ("user", "folder"))
        secret_fields = {"client_secret_secret": credentials["client_secret"]}
        if "refresh_token" in credentials:  # web W43c: signed in
            secret_fields["refresh_token_secret"] = credentials["refresh_token"]
        return ({"kind": kind, **{k: form[k] for k in ("tenant_id", "client_id", *where)},
                 **common}, secret_fields)
    if kind == "salesforce":
        source = {"kind": "salesforce", "login_url": form["login_url"],
                  "client_id": form["client_id"], "files": form.get("files", False), **common}
        if form["include"] is None:
            source.pop("include")
        secret_fields = {"client_secret_secret": credentials["client_secret"]}
        if "refresh_token" in credentials:  # web W43c: signed in
            secret_fields["refresh_token_secret"] = credentials["refresh_token"]
        return source, secret_fields
    if kind == "outreach":  # gap T98
        source = {"kind": "outreach", "client_id": form["client_id"],
                  "redirect_uri": form["redirect_uri"], **common}
        if form["include"] is None:
            source.pop("include")
        return source, {"client_secret_secret": credentials["client_secret"],
                        "refresh_token_secret": credentials["refresh_token"]}
    if kind == "firebase":  # gap T101
        return ({"kind": "firebase", **{k: form[k] for k in (
                    "project_id", "database", "database_url", "storage_bucket", "firestore", "users",
                    "storage", "realtime_database", "file_include", "file_exclude")}, **common},
                {"credentials_secret": credentials["service_account_json"]})
    if kind == "s4hana":  # gap T102: Basic, or OAuth 2.0 client credentials
        source = {"kind": "s4hana", "base_url": form["base_url"], "services": form["services"],
                  "odata_version": form["odata_version"],
                  "sap_client": form["sap_client"], **common}
        if method_of(kind, form).id == "basic":
            return {**source, "username": form["username"]}, {"password_secret": credentials["password"]}
        return ({**source, "token_url": form["token_url"], "client_id": form["client_id"]},
                {"client_secret_secret": credentials["client_secret"]})
    if kind == "successfactors":  # gap T103: SAML bearer, or Basic
        source = {"kind": "successfactors", "api_url": form["api_url"],
                  "company_id": form["company_id"], "entities": form["entities"],
                  **{k: form[k] for k in ("as_of_date", "from_date", "to_date",
                                          "filter_parent_date")}, **common}
        if method_of(kind, form).id == "basic":
            return {**source, "username": form["username"]}, {"password_secret": credentials["password"]}
        return ({**source, "client_id": form["client_id"], "user_id": form["user_id"]},
                {"private_key_secret": credentials["private_key"]})
    if kind == "highspot":  # gap T100
        return ({"kind": "highspot", "api_url": form["api_url"], "client_key": form["client_key"],
                 "include": form["include"], "exclude": form["exclude"]},
                {"client_secret_secret": credentials["client_secret"]})
    if kind == "slack":  # gap T99
        return ({"kind": "slack", "include": form["include"], "exclude": form["exclude"],
                 "months": form["months"], "files": form["files"]},
                {"bot_token_secret": credentials["bot_token"]})
    if kind == "hubspot":  # gap T97
        source = {"kind": "hubspot", **common}
        if form["include"] is None:
            source.pop("include")
        return source, {"access_token_secret": credentials["access_token"]}
    if kind == "gdrive":
        source = {"kind": "gdrive", "folder_id": form["folder_id"], "drive_id": form["drive_id"],
                  "subject": form["subject"], **common}
        if "refresh_token" in credentials:  # web W43c: signed in with Google
            return ({**source, "client_id": form["client_id"]},
                    {"client_secret_secret": credentials["client_secret"],
                     "refresh_token_secret": credentials["refresh_token"]})
        return source, {"credentials_secret": credentials["service_account_json"]}
    if kind == "sap_rfc":  # gap T105
        return ({"kind": "sap_rfc", **{k: form[k] for k in ("base_url", "sap_client", "user",
                                                               "tables", "max_rows", "hr_approved")},
                 **common}, {"password_secret": credentials["password"]})
    if kind == "db2i":
        return ({"kind": "db2i", "host": form["host"], "user": form["user"],
                 "libraries": form["libraries"], "tls": form["tls"], **common},
                {"password_secret": credentials["password"]})
    raise SavedSourceError("source_kind_unknown")


class _Prepared:
    """A saved source's job, with its credentials held in memory while the block runs. web
    W43d: a refresh token the provider replaced while it ran is handed to on_rotated as the
    block ends, so it can be kept (Microsoft rotates them; Salesforce revokes the old one)."""

    def __init__(self, name: str, kind: str, form: dict[str, Any], credentials: dict[str, str],
                 interval_minutes: int | None,
                 on_rotated: Callable[[str], None] | None = None):
        self.name, self.kind, self.form = name, kind, form
        self.credentials, self.interval_minutes = credentials, interval_minutes
        self.on_rotated = on_rotated
        self._refs: dict[str, str] = {}

    def __enter__(self) -> Job:
        source, secret_values = _source(self.kind, self.form, self.credentials)
        self._held = secrets_in_memory(secret_values)
        refs = self._refs = self._held.__enter__()
        try:
            return Job.model_validate({"version": 1, "name": self.name,
                                       "interval_minutes": self.interval_minutes,
                                       **({"requests_per_minute": self.form["requests_per_minute"]}
                                          if self.kind == "sql" and self.form.get(
                                              "requests_per_minute") is not None else {}),
                                       "source": {**source, **refs}})
        except ValidationError:
            self._held.__exit__(None, None, None)
            raise SavedSourceError("source_settings_invalid") from None

    def __exit__(self, *exc: object) -> None:
        ref = self._refs.get("refresh_token_secret")
        now = memory_secret(ref) if ref else None
        self._held.__exit__(None, None, None)
        if now and now != self.credentials.get("refresh_token") and self.on_rotated is not None:
            try:
                self.on_rotated(now)
            except Exception as exc:  # keeping it is best effort: the old one may still work
                log.warning("rotated token not kept", extra={"error": type(exc).__name__})


def keep_rotated(store: Store, key: SourceKey | None, row: dict[str, Any]) -> Callable[[str], None]:
    """web W43d: on_rotated for a stored source: its credentials sealed again with the new
    refresh token, only if they are still those the block started with."""
    def keep(token: str) -> None:
        if row.get("credentials") is None:
            return
        stored = unseal(key, row["name"], row["kind"], row["credentials"])
        if "refresh_token" not in stored:
            return
        stored["refresh_token"] = token
        store.replace_saved_credentials(row["name"], seal(key, row["name"], row["kind"], stored),
                                        expected=row["credentials"])
    return keep


def prepared(row: dict[str, Any], key: SourceKey | None, settings: Settings,
             on_rotated: Callable[[str], None] | None = None) -> _Prepared:
    """A stored row's job, ready to enter: hosts and the folder checked again (the allowlist
    or PII_SCAN_ROOTS may have changed), credentials decrypted."""
    kind, form = row["kind"], dict(row["settings"] or {})
    if kind == "fs":
        form = {"include": ["**"], "exclude": [], **form, "root": row["root"]}
        try:
            check_folder(form["root"], settings.scan_roots)
        except FolderError as exc:
            raise SavedSourceError(exc.code) from None
    check_hosts(kind, form, settings.source_hosts)
    credentials = (unseal(key, row["name"], kind, row["credentials"])
                   if row["credentials"] is not None else {})
    credentials = {**credentials, **resolve_refs(form.get("secret_refs") or {}, settings)}  # W43b
    if FORMS[kind][1] is not None and not credentials and kind not in OPTIONAL_CREDENTIALS:
        raise SavedSourceError("source_credentials_missing")
    return _Prepared(row["name"], kind, form, credentials, row["interval_minutes"], on_rotated)


# --- Test Connection ---------------------------------------------------------------------

def sftp_host_key(host: str, port: int, timeout: float = 15.0) -> tuple[str, str]:
    """The server's host key ("type base64") and its SHA256 fingerprint, for the admin to
    confirm. Nothing is sent but the SSH handshake."""
    try:
        import paramiko
    except ImportError:
        raise SavedSourceError("sftp_extra_missing") from None
    transport = None
    try:
        transport = paramiko.Transport((host, port))
        transport.banner_timeout = transport.handshake_timeout = timeout
        transport.start_client(timeout=timeout)
        key = transport.get_remote_server_key()
    except (OSError, paramiko.SSHException, EOFError):
        raise SavedSourceError("sftp_unreachable") from None
    finally:
        if transport is not None:
            transport.close()
    digest = b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")
    return f"{key.get_name()} {key.get_base64()}", f"SHA256:{digest}"


def test_connection(job_ctx: _Prepared, keyring: KeyRing | None) -> dict[str, Any]:
    """List the source and read one item: {"ok", "assets", "more", "code"}; counts and
    fixed codes only."""
    try:
        with job_ctx as job:
            try:
                connector = build_connector(job, keyring)
            except JobConfigError as exc:
                return {"ok": False, "code": exc.code}
            try:
                probe = probe_source(connector, limit=TEST_LIST_LIMIT)
            finally:
                close = getattr(connector, "close", None)
                if close is not None:
                    try:
                        close()
                    except Exception:  # closing is best effort
                        pass
    except SavedSourceError as exc:
        return {"ok": False, "code": exc.code}
    except Exception as exc:  # a connector's own error: its message may hold a value
        log.warning("source test failed", extra={"error": type(exc).__name__})
        return {"ok": False, "code": "source_test_failed"}
    if "error" in probe:
        return {"ok": False, "code": probe["error"]}
    read = probe["first_asset_read"]
    return {"ok": probe["status"] == "ok", "assets": probe["assets"], "more": probe["more"],
            "code": None if read in (None, "ok") else read}


def test_draft(kind: str, form: dict[str, Any], credentials: dict[str, str],
               settings: Settings, keyring: KeyRing | None,
               on_rotated: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Test Connection for a form not yet saved. An SFTP server whose host key is not yet
    confirmed answers with that key and its fingerprint, and nothing else is tried."""
    check_hosts(kind, form, settings.source_hosts)
    credentials = {**credentials, **resolve_refs(form.get("secret_refs") or {}, settings)}  # W43b
    if kind == "fs":
        try:
            form = {**form, "root": check_folder(form["root"], settings.scan_roots)}
        except FolderError as exc:
            return {"ok": False, "code": exc.code}
    if kind == "sftp" and not form["host_key"]:
        host_key, fingerprint = sftp_host_key(form["host"], form["port"])
        return {"ok": False, "code": "sftp_host_key_unconfirmed", "host_key": host_key,
                "fingerprint": fingerprint}
    return test_connection(_Prepared("source-test", kind, form, credentials, None, on_rotated),
                           keyring)


# --- the worker's step -----------------------------------------------------------------

def _options(raw: Any) -> ScanOptions | None:
    """web W113: a request's stored choices. Ones that no longer read refuse the run
    (scan_options_invalid), never run with the source's whole settings instead."""
    if raw is None:
        return None
    try:
        return ScanOptions.model_validate(raw)
    except ValidationError:
        raise JobConfigError("scan_options_invalid") from None


class SavedScans:
    """The upload worker's saved-source step (folder sources since gap T59, every kind
    since web W24): claim one requested or due source and run it. The worker calls it only
    when no upload scan or redaction is waiting (uploads first), and a run gives way to one
    queued meanwhile, between files (web W41); the worker's heartbeat goes on."""

    def __init__(self, store: Store, pipeline: Pipeline, keyring: KeyRing, settings: Settings,
                 heartbeat: Callable[[], None], config: RunnerConfig | None = None,
                 heartbeat_seconds: float = 10.0, source_key: SourceKey | None = None):
        self.store, self.pipeline, self.keyring, self.settings = store, pipeline, keyring, settings
        self.heartbeat, self.heartbeat_seconds = heartbeat, heartbeat_seconds
        self.config = config or RunnerConfig.from_env()
        self.source_key = source_key
        self._with_ocr: Pipeline | None = None

    def _pipeline(self) -> Pipeline:
        """The worker's pipeline with the configured OCR engine: a source's files are
        extracted in this process, while an upload's child process builds its own."""
        if self._with_ocr is None:
            scoped = copy.copy(self.pipeline)
            if scoped.ocr_engine is None and self.settings.ocr:
                from ..providers import build_ocr_engine

                scoped.ocr_engine = build_ocr_engine(self.settings)
            self._with_ocr = scoped
        return self._with_ocr

    def _beat(self, stop: threading.Event) -> None:
        while not stop.wait(self.heartbeat_seconds):
            try:
                self.heartbeat()
            except Exception as exc:  # never the message: the run goes on regardless
                log.warning("worker heartbeat failed", extra={"error": type(exc).__name__})

    def _config(self) -> RunnerConfig:
        """web W41: a run the worker makes gives way, between files, to a queued upload."""
        return dataclasses.replace(self.config, yield_to_uploads=True)

    def run_once(self) -> bool:
        """Run one claimed source. Returns False when none was requested or due."""
        source = self.store.claim_folder_scan()
        if source is None:
            return False
        stop = threading.Event()
        beat = threading.Thread(target=self._beat, args=(stop,), daemon=True)
        beat.start()
        try:
            options = _options(source.get("request_options"))  # web W113: this scan's choices
            if source["kind"] == "fs" and not source["settings"]:
                # gap T59's folder source: checked again (a link now, or PII_SCAN_ROOTS changed)
                check_folder(source["root"], self.settings.scan_roots)
                run_job(folder_job(source), store=self.store, pipeline=self._pipeline(),
                        keyring=self.keyring, settings=self.settings, config=self._config(),
                        started_by=source.get("requested_by"), options=options)
            else:
                with prepared(source, self.source_key, self.settings,  # web W43d
                              keep_rotated(self.store, self.source_key, source)) as job:
                    run_job(job, store=self.store, pipeline=self._pipeline(),
                            keyring=self.keyring, settings=self.settings, config=self._config(),
                            started_by=source.get("requested_by"), options=options)
        except (FolderError, JobConfigError, SavedSourceError) as exc:
            log.warning("saved source not run", extra={"code": exc.code})
            self.store.record_source_event(source["name"], source["kind"], "run_refused",
                                           exc.code, "worker")
        finally:
            stop.set()
            beat.join()
        return True
