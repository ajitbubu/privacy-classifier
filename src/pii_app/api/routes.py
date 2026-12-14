import errno
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import threading
import time
from collections import Counter, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import Annotated, Any, Literal, cast
from urllib.parse import quote, unquote

from fastapi import (
    Body,
    Depends,
    FastAPI,
    File,
    Header,
    HTTPException,
    Path,
    Query,
    Request,
    UploadFile,
)
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from ..audit.keys import (
    ROLES,
    KeyConfigError,
    KeyRing,
    api_key_actor,
    load_api_keys,
    load_api_permissions,
    load_api_roles,
    load_keyring,
    load_pseudonym_key,
    load_source_key,
)
from ..audit.lookup import lookup, sources_awaiting_rescan, upload_matches, uploads_awaiting_rescan
from ..audit.person import MAX_IDENTIFIERS, person_lookup
from ..connectors.base import mask_locator
from ..detectors.dictionary import CUSTOM_ENTITY, DictionaryError, custom_detector
from ..extract.core import (
    ALLOWED,
    MAX_BYTES,
    MAX_CHARS,
    MAX_PAGES,
    MAX_PIXELS,
    STREAM_MAX_BYTES,
    STREAMED,
    UPLOAD_MAX_BYTES,
    UPLOAD_MAX_FILES,
    max_file_bytes,
    validate_filename,
)
from ..jobs import saved as saved_sources
from ..jobs.folders import FolderError, browse, check_folder
from ..jobs.jobs import ScanOptions
from ..jobs.oauth import SignInError, SignIns, sign_in_base
from ..jobs.report import write_scan_report
from ..jobs.schedule import ScanSchedule
from ..pipeline import Pipeline
from ..policy.catalog import DATA_TYPES, PACK_LABELS, build_catalog, is_data_type
from ..providers import (
    build_adjudicator,
    build_extra_detectors,
    build_model_detector,
    build_ocr_engine,
    build_verifier,
)
from ..schema import Anchor, ScanError, ScanResult, Segment
from ..settings import Settings, load_settings
from ..store.retention import delete_scan_files
from ..store.storage import EncryptedStorage, StorageError, load_key
from ..store.store import (
    DEFAULT_DATA_CLASS,
    HOSTINGS,
    OWNER_MAX,
    RESIDENCY_MAX,
    ApprovalStale,
    Store,
    StoreError,
    UploadedFile,
    UploadSession,
    scheduled_due_ms,
)
from ..transform.detection_preview import detection_preview
from ..transform.document import file_document
from ..transform.pages import page_view
from ..transform.preview import MAX_FIRST, PreviewInputError, PreviewLimits, build_preview
from ..transform.receipt import build_receipt, receipt_pdf
from ..transform.redact import (
    KEYED_STYLES,
    LABEL_TEXT,
    LARGE_WRITERS,
    PLANNED_STYLES,
    STYLES,
    VAULT_STYLES,
    RedactionError,
    redactable_extensions,
)
from ..transform.redacted_log import log_csv, redacted_log
from ..transform.redaction_service import MAX_REDACT_BYTES, RedactionService
from ..transform.report_pdf import scan_report_pdf
from ..transform.results import results
from ..transform.vault import VaultError, build_vault
from . import inventory_export
from .elements import element_exists, object_elements, object_report
from .findings import export_csv, finding_detail, list_findings
from .inventory import (
    EXTENSION,
    GROUPS,
    INVENTORY_CATEGORIES,
    LIMITS,
    OBJECT_GROUPS,
    SHAPES,
    STATUSES,
    Filters,
    all_objects,
    inventory,
    scan_objects,
    system_objects,
    upload_files,
)
from .overview import overview as build_overview
from .redaction_overview import redaction_overview
from .reports import ReportError, build_report
from .sources import list_sources, scheduler_running

scan_gate = threading.Lock()


SHARED_KEY_ACTOR = "shared-key"


# --- who is calling ---------------------------------------------------------------
#
# Two ways in, both ending in an actor name:
#
#   X-API-Key header   scripts and the single-person local proxy, as before.
#   session cookie     a person signed in from a browser (POST /v1/session with
#                      their own API key). The cookie is HttpOnly and
#                      SameSite=Strict; it holds a random token whose SHA-256
#                      finds the session. Every write must also send the
#                      session's CSRF value in X-PII-Session-CSRF, which only a
#                      page that read the sign-in response can know.
#
# A header always wins over a cookie. Keys and tokens are never logged.

SESSION_COOKIE = "pii_session"
SESSION_CSRF_HEADER = "x-pii-session-csrf"
SESSION_TTL_MS = 12 * 60 * 60 * 1000  # then the person signs in again
# Guessing a key: after this many wrong keys within the window, sign-in is
# refused for everyone until the window has passed. Counted in this process, for
# all callers together: behind the proxy every caller has the same address.
SIGN_IN_FAILURES = 10  # wrong keys a minute from one client address
SIGN_IN_FAILURES_TOTAL = 100  # and from everyone: a ceiling on spread-out guessing
SIGN_IN_WINDOW_S = 60.0
_SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


def _key_actor(request: Request, presented: str | None) -> str:
    """The actor for an API key, or 401. With PII_API_KEYS_FILE, each key names
    a person; otherwise the single PII_API_KEY authenticates as the anonymous
    shared-key actor, which audited actions (approvals, suppressions) reject."""
    api_keys = getattr(request.app.state, "api_keys", None)
    if api_keys is not None:
        actor = api_key_actor(api_keys, presented)
        if actor is None:
            raise HTTPException(401, "unauthorized")
        return actor

    expected = os.getenv("PII_API_KEY", "")

    if len(expected) < 32:
        raise HTTPException(503, "server_api_key_not_configured")

    if not presented or not secrets.compare_digest(presented, expected):
        raise HTTPException(401, "unauthorized")
    return SHARED_KEY_ACTOR


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _session(request: Request) -> Any:
    """The live session of this request's cookie, or None. A session ends when
    it expires, when the person signs out, or when their key leaves the keys file."""
    token = request.cookies.get(SESSION_COOKIE)
    store = getattr(request.app.state, "store", None)
    if not token or store is None:
        return None
    row = store.session(_token_hash(token))
    if row is None or not row.key_digest:
        return None  # a session from before sessions named their key: sign in again
    # The session lives only while the very key it was signed in with is still
    # configured for the same person: rotating a key ends its sessions.
    api_keys = getattr(request.app.state, "api_keys", None)
    if api_keys is not None:
        known = api_keys.get(row.key_digest) == row.actor
    else:
        expected = hashlib.sha256(os.getenv("PII_API_KEY", "").encode()).hexdigest()
        known = row.actor == SHARED_KEY_ACTOR and secrets.compare_digest(row.key_digest, expected)
    return row if known else None


# Roles (keys.ROLES). One table for every route, so what a role may do is read
# in one place. A read needs viewer unless listed; a write needs admin unless
# listed, so a new write route is closed to reviewers until someone decides
# otherwise. Signing in and out is open to every role.
_UPLOAD = "/v1/upload-scans"
# gap T59: the folder picker shows the scanning machine's folders, and a folder source its path
# web W24: sources saved with credentials, their forms and events are an admin's too
ADMIN_READS = frozenset({"/v1/lookups", "/v1/folders", "/v1/folder-sources", "/v1/source-forms",
                         "/v1/saved-sources", "/v1/saved-sources/{name}/events",
                         "/v1/oauth/sign-ins/{state}"})  # web W43c
# PRD S8: who may control a scan
REVIEWER_WRITES = frozenset({
    ("POST", "/v1/scans"),
    ("POST", "/v1/source-runs/{run_id}/control"),  # web W41: as an upload scan's controls
    # web W92: out of the queue; the handler lets a reviewer take out only their own request
    ("DELETE", "/v1/saved-sources/{name}/scan"),
    ("POST", _UPLOAD),
    ("PATCH", _UPLOAD + "/{scan_id}"),  # PRD U9: naming the upload
    ("PUT", _UPLOAD + "/{scan_id}/files"),
    ("POST", _UPLOAD + "/{scan_id}/uploads"),  # web W20 (PRD U6): a file sent in pieces
    ("PATCH", _UPLOAD + "/{scan_id}/uploads/{upload_id}"),
    ("DELETE", _UPLOAD + "/{scan_id}/uploads/{upload_id}"),
    ("DELETE", _UPLOAD + "/{scan_id}/files/{scan_file_id}"),
    # Cancelling a draft. The handler asks for admin once the scan has started.
    ("DELETE", _UPLOAD + "/{scan_id}/files"),
    ("POST", _UPLOAD + "/{scan_id}/start"),
    ("POST", _UPLOAD + "/{scan_id}/control"),
    ("POST", _UPLOAD + "/{scan_id}/rescan"),
    ("POST", _UPLOAD + "/{scan_id}/files/{scan_file_id}/retry"),  # web W16 (PRD P9)
    ("PUT", _UPLOAD + "/{scan_id}/decisions/types/{entity}"),
    ("DELETE", _UPLOAD + "/{scan_id}/decisions/types/{entity}"),
    ("PUT", _UPLOAD + "/{scan_id}/decisions/findings/{occurrence_id}"),
    ("POST", _UPLOAD + "/{scan_id}/approve"),
    ("PUT", _UPLOAD + "/{scan_id}/redaction-style"),  # web W32
    ("POST", _UPLOAD + "/{scan_id}/files/{scan_file_id}/detection-preview"),  # gap T74
    ("PUT", "/v1/findings/{finding_id}/suppression"),
    ("DELETE", "/v1/findings/{finding_id}/suppression"),
    ("PUT", "/v1/inventory/sources/{name}/elements/review"),  # web W121
    ("POST", "/v1/reports"),  # web W21: a report reads; making one is a reviewer's
})


# gap T26c: detokenize is gated by the `detokenize` permission, not by a role.
PERMISSION_ROUTES = {("POST", "/v1/detokenize"): "detokenize"}


def required_role(method: str, path: str) -> str:
    """The least role that may call this route (path as the route declares it)."""
    if path == "/v1/session" or (method, path) in PERMISSION_ROUTES:
        return "viewer"
    if method in _SAFE_METHODS:
        return "admin" if path in ADMIN_READS else "viewer"
    return "reviewer" if (method, path) in REVIEWER_WRITES else "admin"


def actor_role(request: Request, actor: str) -> str | None:
    """The actor's role, or None: a key with no role, or the shared key, may do
    what it could before roles existed."""
    return (getattr(request.app.state, "api_roles", None) or {}).get(actor)


def _check_role(request: Request, actor: str) -> str:
    role = actor_role(request, actor)
    if role is not None:
        needed = required_role(request.method, request.scope["route"].path)
        if ROLES.index(role) < ROLES.index(needed):
            raise HTTPException(403, "role_required")
    return actor


def authenticate(request: Request, x_api_key: str | None = Header(default=None)) -> str:
    """Return the calling actor: from the X-API-Key header, else from the
    session cookie (see above). 403 if the actor's role does not cover the route."""
    if x_api_key is None:
        row = _session(request)
        if row is not None:
            presented = request.headers.get(SESSION_CSRF_HEADER, "")
            # Compared as bytes: compare_digest refuses non-ASCII str (a 500, not a 403).
            if request.method not in _SAFE_METHODS and not secrets.compare_digest(
                    presented.encode("utf-8", "surrogateescape"), row.csrf.encode()):
                raise HTTPException(403, "session_csrf_required")
            return _check_role(request, row.actor)
    return _check_role(request, _key_actor(request, x_api_key))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    keys_file = os.getenv("PII_API_KEYS_FILE")
    app.state.api_keys = load_api_keys(keys_file) if keys_file else None
    app.state.api_roles = load_api_roles(keys_file) if keys_file else None
    # gap T26c: who may detokenize; no role implies it.
    app.state.api_permissions = load_api_permissions(keys_file) if keys_file else {}
    app.state.pipeline = Pipeline(
        model_detector=build_model_detector(settings),
        model_revision=settings.model_revision,
        extra_detectors=build_extra_detectors(settings),
        verifier=build_verifier(settings),  # gap T28d
        adjudicator=build_adjudicator(settings),  # gap T49
        ocr_engine=build_ocr_engine(settings),
    )
    app.state.settings = settings
    # Monotonic times of recent wrong keys: "*" for everyone, then per client address.
    app.state.sign_in_failures = {"*": deque()}
    store_url = os.getenv("PII_STORE_URL")
    app.state.store = Store(store_url) if store_url else None
    ring_file = os.getenv("PII_HMAC_KEYRING")
    app.state.keyring = load_keyring(ring_file) if ring_file else None
    app.state.source_key = load_source_key(settings.source_key_file)  # web W24
    app.state.sign_ins = SignIns()  # web W43c: this process's pending sign-ins
    app.state.uploads = _build_uploads(settings, app.state.pipeline, app.state.store,
                                       app.state.keyring)
    yield
    if app.state.store is not None:
        app.state.store.close()
    if app.state.uploads is not None and app.state.uploads.redactions.vault is not None:
        app.state.uploads.redactions.vault.close()


app = FastAPI(
    title="Local PII Classifier",
    version="0.2.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def private_responses(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


# Routes a browser writes to: the upload scans, and signing in and out; reports (web W21).
UI_ROUTES = ("/v1/upload-scans", "/v1/session", "/v1/policies", "/v1/custom-types", "/v1/reports",
             "/v1/folder-sources", "/v1/saved-sources", "/v1/source-tests",  # gap T59, web W24
             "/v1/source-runs",  # web W41
             "/v1/oauth")  # web W43c: signing in to a source


@app.middleware("http")
async def require_csrf_header(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """UI write routes need X-PII-CSRF: 1, which a cross-site page cannot send
    without a CORS preflight this API never answers. The local proxy checks it
    too (web/src/proxyGuard.ts); this is the second layer (ui eng D5, outside #9)."""
    if (request.method not in ("GET", "HEAD", "OPTIONS")
            and request.url.path.startswith(UI_ROUTES)
            and request.headers.get("x-pii-csrf") != "1"):
        return JSONResponse({"detail": "csrf_header_required"}, status_code=403)
    return await call_next(request)


@app.get("/health", response_model=None)
def health() -> Any:
    return {
        "status": "ok",
        "deployment": "development_local_only",
        "provider": getattr(app.state, "settings", None)
        and app.state.settings.provider,
    }


@app.get("/v1/catalog", dependencies=[Depends(authenticate)], response_model=None)
def get_catalog(request: Request) -> Any:
    """Data types, display groups and regulation packs for the Configure screen,
    with the custom data types people have added (their own category, no pack)."""
    store = getattr(request.app.state, "store", None)
    return build_catalog(store.list_custom_types() if store is not None else None)


# PRD U5: limits shown before upload
@app.get("/v1/limits", dependencies=[Depends(authenticate)], response_model=None)
def get_limits(request: Request) -> Any:
    """Per-file limits and per-type capability, so the UI states only what the
    backend does: a type in accepted_extensions is scanned; one also in
    redactable_extensions gets a redacted copy."""
    return {
        "max_file_bytes": MAX_BYTES,
        # Upload scans: types read in batches take files up to max_large_file_bytes,
        # all files of one scan together up to max_upload_bytes. Redacted copies
        # are made for files up to max_redact_bytes.
        "large_file_extensions": sorted(STREAMED & ALLOWED),
        "max_large_file_bytes": STREAM_MAX_BYTES,
        "max_upload_bytes": UPLOAD_MAX_BYTES,
        "max_upload_files": UPLOAD_MAX_FILES,  # web W20 (PRD U5): stored and still sending
        "max_redact_bytes": MAX_REDACT_BYTES,
        # ...except these, redacted at any accepted size (streamed).
        "large_redactable_extensions": sorted(LARGE_WRITERS),
        "max_pdf_pages": MAX_PAGES,
        "max_extracted_chars": MAX_CHARS,
        "max_image_pixels": MAX_PIXELS,
        "accepted_extensions": sorted(ALLOWED),
        "redactable_extensions": redactable_extensions(),
        # gap T26b: the redaction styles this server can write; hash and pseudonymize
        # only with PII_PSEUDONYM_KEY_FILE.
        "styles": [style for style in STYLES
                   if (style not in KEYED_STYLES or _pseudonym_key_configured(request))
                   and (style not in VAULT_STYLES or _vault(request) is not None)],
    }


def _vault(request: Request) -> Any:
    """gap T26c: the tokenize vault, or None when it is off."""
    up = getattr(request.app.state, "uploads", None)
    return None if up is None else up.redactions.vault


def _pseudonym_key_configured(request: Request) -> bool:
    up = getattr(request.app.state, "uploads", None)
    return bool(up is not None and up.redactions.pseudonym_key)


def run_scan(data: bytes, filename: str) -> ScanResult:
    if not scan_gate.acquire(blocking=False):
        raise HTTPException(429, "scanner_busy")

    settings = app.state.settings
    try:
        return cast(ScanResult, app.state.pipeline.scan(
            data,
            filename,
            ocr=settings.ocr,
            force_pdf_ocr=settings.force_pdf_ocr,
            ocr_lang=settings.ocr_lang,
        ))
    except ScanError as exc:
        raise HTTPException(422, exc.code) from None
    except Exception:
        raise HTTPException(500, "scan_failed") from None
    finally:
        scan_gate.release()


@app.post(
    "/v1/scans",
    response_model=ScanResult,
    dependencies=[Depends(authenticate)],
)
async def create_scan(file: UploadFile = File(...)) -> Any:
    try:
        filename = file.filename or ""
        try:
            validate_filename(filename)
        except ScanError as exc:
            raise HTTPException(422, exc.code) from None

        chunks = []
        size = 0

        while chunk := await file.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_BYTES:
                raise HTTPException(413, "file_size_limit")
            chunks.append(chunk)

        return await run_in_threadpool(run_scan, b"".join(chunks), filename)
    finally:
        await file.close()


# --- upload scans (UI): /v1/upload-scans ----------------------------------------------
#
# POST /v1/scans above stays the synchronous one-file scan. Upload scans are
# queued for the worker (python -m pii_app.worker) and need PII_STORE_URL,
# PII_DATA_DIR, PII_STORAGE_KEY_FILE and PII_HMAC_KEYRING; without them these
# routes answer 503 upload_scans_not_configured.
#
# Uploads are a raw request body (not multipart, which spools plaintext to a
# temp file) streamed straight into the encrypting writer. The file name comes
# in the X-File-Name header (URL-encoded) so it never appears in a URL, and is
# masked with mask_locator before it is stored. Responses never carry storage
# keys, digests or detected values.

FREE_DISK_MARGIN = 64 * 1024 * 1024


@dataclass
class Uploads:
    store: Store
    storage: EncryptedStorage
    keyring: KeyRing
    redactions: RedactionService


def _build_uploads(settings: Settings, pipeline: Pipeline, store: Store | None,
                   keyring: KeyRing | None) -> Uploads | None:
    if not (settings.data_dir and store):
        return None
    if keyring is None:
        raise KeyConfigError("hmac_key_unavailable")
    storage = EncryptedStorage(settings.data_dir, load_key(settings.storage_key_file))
    return Uploads(store, storage, keyring, RedactionService(
        store, storage, pipeline,
        pseudonym_key=load_pseudonym_key(settings.pseudonym_key_file),
        vault=build_vault(settings), keyring=keyring))  # gap T52a


def uploads(request: Request) -> Uploads:
    configured = getattr(request.app.state, "uploads", None)
    if configured is None:
        raise HTTPException(503, "upload_scans_not_configured")
    return cast(Uploads, configured)


_NOT_FOUND = {"scan_not_found", "occurrence_not_found", "output_not_found",
              "no_redacted_outputs", "file_not_found", "storage_object_missing",
              "finding_not_found", "suppression_not_found", "policy_not_found", "report_not_found",
              "custom_type_not_found"}


def _http_error(code: str) -> HTTPException:
    return HTTPException(404 if code in _NOT_FOUND else 409, code)


def _scan(up: Uploads, scan_id: str) -> dict[str, Any]:
    scan = up.store.get_scan(scan_id)
    if scan is None:
        raise HTTPException(404, "scan_not_found")
    return scan


_SCAN_FIELDS = ("id", "name", "state", "control", "created_by", "created_ms", "started_ms",
                "finished_ms", "expires_ms", "files_total", "files_state", "error_code", "config",
                "active_ms", "segment_started_ms")  # PRD P3, P8: active time (web W5)
_FILE_FIELDS = ("id", "ordinal", "extension", "size_bytes", "stage", "coverage",
                "coverage_reasons", "error_code", "findings_count", "started_ms", "finished_ms",
                "progress_done", "progress_total", "progress_unit",  # web W16 (PRD P6)
                "members")  # web W19 (PRD U7): an archive's files


def _file_view(file: dict[str, Any]) -> dict[str, Any]:
    return {"name": file["display_name"], **{k: file[k] for k in _FILE_FIELDS}}


def _scan_view(scan: dict[str, Any] | None,
               files: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if scan is None:  # deleted between the action and this read (gap T50b)
        raise HTTPException(404, "scan_not_found")
    view = {k: scan[k] for k in _SCAN_FIELDS}
    if files is not None:
        view["files"] = [_file_view(f) for f in files]
    return view


# PRD U9: the upload's name
class NewScan(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class StyleOptionsBody(BaseModel):
    """Options of the redaction styles (PRD X3, X5, X7); redact.StyleOptions."""
    model_config = ConfigDict(extra="forbid")

    asterisk_char: Literal["*", "X", "#"] = "*"
    asterisk_fixed: bool = False  # a fixed length, so the value's length is not revealed
    label_brackets: Literal["square", "angle", "curly"] = "square"
    label_case: Literal["upper", "title"] = "upper"
    partial_keep: int = Field(default=4, ge=1, le=6)
    partial_side: Literal["end", "start"] = "end"
    # "[PERSON 1]", "[PERSON 2]": the same value has the same number in the whole scan (X6).
    label_numbered: bool = False
    # gap T75: a partial mask keeps each word's first letter of a name
    partial_names: bool = False
    # Data type -> the text of its label (PRD X4), e.g. {"IN_AADHAAR": "AADHAAR"}.
    label_text: dict[str, str] = Field(default_factory=dict)

    @field_validator("label_text")
    @classmethod
    def _label_text(cls, value: dict[str, str]) -> dict[str, str]:
        for entity, text in value.items():
            if not is_data_type(entity) or not LABEL_TEXT.match(text):
                raise ValueError("label_text")
        return value


# PRD X1, C7: default style and confidence
class ScanConfig(BaseModel):
    pack: str
    data_types: list[str] | None = None  # None: the pack's own types
    mode: Literal["strict", "balanced", "broad"] = "balanced"  # gap T73: Broad offered
    style: str = "label"
    style_options: StyleOptionsBody = Field(default_factory=StyleOptionsBody)
    # Review of PR #9: data type -> the style it is written with when redacted (a saved
    # policy's per-type styles). How it is written, never whether (store.effective_style).
    type_styles: dict[str, str] = Field(default_factory=dict)


def _check_type_styles(type_styles: dict[str, str], up: "Uploads | None" = None) -> None:
    for entity, style in type_styles.items():
        if not is_data_type(entity):
            raise HTTPException(422, "unknown_data_type")
        _check_style(style, up)


class Control(BaseModel):
    action: Literal["pause", "resume", "stop"]


@app.post("/v1/upload-scans", status_code=201, response_model=None)
def create_upload_scan(body: NewScan, actor: str = Depends(authenticate),
                       up: Uploads = Depends(uploads)) -> Any:
    scan_id = up.store.create_draft_scan(body.name.strip(), actor,
                                         retention_days=app.state.settings.retention_days)
    return _scan_view(up.store.get_scan(scan_id), [])


SCAN_LIST_LIMIT = 200  # newest first; "truncated" says when older scans were left out


@app.get("/v1/upload-scans", dependencies=[Depends(authenticate)], response_model=None)
def list_upload_scans(up: Uploads = Depends(uploads)) -> Any:
    scans = up.store.list_scans(limit=SCAN_LIST_LIMIT + 1)
    truncated = len(scans) > SCAN_LIST_LIMIT
    scans = scans[:SCAN_LIST_LIMIT]
    progress = up.store.scan_progress([scan["id"] for scan in scans])
    empty = {"files_finished": 0, "findings": 0, "percent": 0}
    return {"scans": [{**_scan_view(scan), "progress": progress.get(scan["id"], empty)}
                      for scan in scans],
            "truncated": truncated}


# web W26 (PRD V4): the Overview page in one read
@app.get("/v1/overview", dependencies=[Depends(authenticate)], response_model=None)
def get_overview(request: Request, weeks: int = Query(default=8, ge=1, le=26),
                 organization: str | None = Query(default=None, max_length=OWNER_MAX),
                 department: str | None = Query(default=None, max_length=OWNER_MAX),
                 up: Uploads = Depends(uploads)) -> Any:
    # web W120: an organization or department narrows the source figures; uploads left out
    return build_overview(up.store, int(time.time() * 1000), weeks, organization=organization or None,
                          department=department or None,
                          policy_path=request.app.state.settings.policy_path)  # web W129


# web W22: scheduled sources, their schedule and latest run (read-only; jobs stay in files)
@app.get("/v1/sources", dependencies=[Depends(authenticate)], response_model=None)
def get_sources(up: Uploads = Depends(uploads)) -> Any:
    return list_sources(up.store)


# gap T59: a folder on the scanning machine, chosen in the web UI and read in place by the
# upload worker. Browsing and folder sources are an admin's (ADMIN_READS; writes default to
# admin). Paths are never logged.
class FolderSourceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")  # a job name
    path: str = Field(min_length=1, max_length=4096)
    interval_minutes: int | None = Field(default=None, ge=15, le=10080)
    scan_now: bool = True


def _folder_error(exc: FolderError) -> HTTPException:
    return HTTPException(404 if exc.code == "folder_not_found" else 422, exc.code)


@app.get("/v1/folders", dependencies=[Depends(authenticate)], response_model=None)
def get_folders(request: Request, path: str | None = Query(default=None, max_length=4096)) -> Any:
    try:
        return browse(path, request.app.state.settings.scan_roots)
    except FolderError as exc:
        raise _folder_error(exc) from None


@app.get("/v1/folder-sources", dependencies=[Depends(authenticate)], response_model=None)
def get_folder_sources(up: Uploads = Depends(uploads)) -> Any:
    return {"folder_sources": up.store.folder_sources()}


@app.post("/v1/folder-sources", status_code=201, response_model=None)
def create_folder_source(body: FolderSourceBody, request: Request,
                         actor: str = Depends(authenticate), up: Uploads = Depends(uploads)) -> Any:
    try:
        root = check_folder(body.path, request.app.state.settings.scan_roots)
    except FolderError as exc:
        raise _folder_error(exc) from None
    try:
        return up.store.add_folder_source(body.name, root, body.interval_minutes, actor,
                                          body.scan_now)
    except StoreError as exc:
        # sap R18: as /v1/saved-sources (a revoked name is 410, never an unhandled 500)
        if exc.code in _NAME_REFUSALS:
            raise _source_error(exc.code) from None
        raise


def _scan_choices(body: ScanOptions | None) -> dict[str, Any] | None:
    """web W113: a Scan Now's choices for that scan, checked before they are queued."""
    if body is None:
        return None
    if body.data_types and not all(is_data_type(entity) for entity in body.data_types):
        raise HTTPException(422, "unknown_data_type")
    return body.model_dump(exclude_defaults=True) or None


@app.post("/v1/folder-sources/{name}/scan", status_code=202, response_model=None)
def scan_folder_source(name: str, actor: str = Depends(authenticate),
                       up: Uploads = Depends(uploads),
                       body: ScanOptions | None = Body(default=None)) -> Any:
    if not up.store.request_folder_scan(name, actor, _scan_choices(body)):
        raise HTTPException(404, "folder_source_not_found")
    return {"requested": True}


@app.delete("/v1/folder-sources/{name}", status_code=204, response_model=None)
def delete_folder_source(name: str, actor: str = Depends(authenticate),
                         up: Uploads = Depends(uploads)) -> Response:
    # sap R18 (user decision 2026-12-07): a delete leaves no tombstone; only revoke does
    saved = up.store.saved_source(name)
    if saved is None or saved["kind"] != "fs" or not up.store.delete_folder_source(name, actor):
        raise HTTPException(404, "folder_source_not_found")
    return Response(status_code=204)


# web W41: source runs on the Scans page, with Pause / Resume / Stop. Names of sources and
# of the people who asked; never a file's name or a value.
@app.get("/v1/source-runs", dependencies=[Depends(authenticate)], response_model=None)
def get_source_runs(days: int = Query(7, ge=1, le=3650), up: Uploads = Depends(uploads)) -> Any:
    rows, truncated = up.store.source_runs(up.store.clock() - days * 86_400_000)
    # web W48: sources asked to scan that wait for the worker; one listed as a paused run (it
    # gave way to an upload and is asked for again) is that run's row already
    going = {r["source"] for r in rows if r["status"] in ("running", "paused", "resumed")}
    queued = [q for q in up.store.queued_sources() if q["source"] not in going]
    return {"runs": rows, "truncated": truncated, "queued": queued}


class RunControl(BaseModel):
    action: Literal["pause", "resume", "stop"]


def _owner_only(request: Request, actor: str) -> bool:
    """web W11 (PRD S8; web K18): a reviewer controls only the scans they started; an admin any.
    A key with no role (or the shared key) may do what it could before roles existed."""
    return actor_role(request, actor) == "reviewer"


def _owner_or_admin(request: Request, actor: str, scan: dict[str, Any]) -> None:
    """web W11, W17: Pause, Resume, Stop, Rescan and Retry on an upload scan are its owner's
    or an admin's (owner_required)."""
    if _owner_only(request, actor) and scan["created_by"] != actor:
        raise HTTPException(403, "owner_required")


@app.post("/v1/source-runs/{run_id}/control", response_model=None)
def control_source_run(run_id: str, body: RunControl, request: Request,
                       actor: str = Depends(authenticate), up: Uploads = Depends(uploads)) -> Any:
    named_actor(actor)  # who paused, resumed or stopped it is recorded on the run
    try:
        state = up.store.control_run(run_id, body.action, actor, _owner_only(request, actor))
    except ValueError as exc:
        code = str(exc)
        status = {"run_not_found": 404, "owner_required": 403}.get(code, 409)
        raise HTTPException(status, code) from None
    return {"state": state}


# web W24 (decided 2026-11-22): sources of every kind added in the web UI, with their
# credentials. Admin only (ADMIN_READS; writes default to admin), with the UI's CSRF header.
# Credentials are write-only: no route returns them. Every change, test, run request and
# delete is in source_events. Codes only, never a value, host or path.
SourceName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")]


class SourceTestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(max_length=20)
    settings: dict[str, Any]
    credentials: dict[str, Any] | None = None


class _Scheduled(BaseModel):
    """web W93: a dated schedule, or the older interval (from the last scan), not both."""
    model_config = ConfigDict(extra="forbid")

    interval_minutes: int | None = Field(default=None, ge=15, le=10080)
    schedule: ScanSchedule | None = None

    @model_validator(mode="after")
    def _one(self) -> "_Scheduled":
        if self.schedule is not None and self.interval_minutes is not None:
            raise ValueError("give a schedule or an interval, not both")
        return self

    def schedule_dict(self) -> dict[str, Any] | None:
        return self.schedule.model_dump() if self.schedule is not None else None


class SavedSourceBody(_Scheduled):
    name: SourceName
    kind: str = Field(max_length=20)
    settings: dict[str, Any]
    credentials: dict[str, Any] | None = None
    scan_now: bool = False


class SavedSourceChange(_Scheduled):
    settings: dict[str, Any]
    credentials: dict[str, Any] | None = None  # None: keep the stored ones


class ScanScheduleChange(_Scheduled):
    """web W93: Schedule on the Sources page: only the schedule changes."""


class DataClassChange(BaseModel):
    """gap T112: a saved source's data class (store.DATA_CLASSES)."""
    model_config = ConfigDict(extra="forbid")

    data_class: Literal["hot", "warm", "cold", "archive"]


class SavedSourceTest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    settings: dict[str, Any] | None = None  # an edit not yet saved; None: the stored one
    credentials: dict[str, Any] | None = None


_SOURCE_STATUS = {"source_name_taken": 409, "saved_source_not_found": 404,
                  "source_key_not_configured": 503,
                  "source_revoked": 410,
                  # sap R18 (user decision 2026-12-07): a deleted source's history keeps its name
                  "source_name_has_history": 409,
                  "source_not_found": 404, "scheduler_not_running": 409}  # web W23
# Why a new source's name is refused (sap R18).
_NAME_REFUSALS = {"source_name_taken", "source_revoked", "source_name_has_history"}


def _source_error(code: str) -> HTTPException:
    return HTTPException(_SOURCE_STATUS.get(code, 422), code)


def _saved_view(row: dict[str, Any], key: Any = None) -> dict[str, Any]:
    settings = dict(row["settings"] or {})
    if row["kind"] == "fs":
        settings.setdefault("root", row["root"])
    if key is not None and "auth_method" not in settings and row.get("credentials") is not None \
            and len(saved_sources.METHODS.get(row["kind"], ())) > 1:
        # web W43a (review): saved before methods: show the one its stored secrets imply (names
        # only, never a value), so the panel does not offer the other
        try:
            names = set(saved_sources.unseal(key, row["name"], row["kind"], row["credentials"]))
            settings["auth_method"] = saved_sources.legacy_method(row["kind"], settings, names).id
        except saved_sources.SavedSourceError:
            pass
    return {"name": row["name"], "kind": row["kind"], "settings": settings,
            "interval_minutes": row["interval_minutes"], "created_by": row["created_by"],
            "created_ms": row["created_ms"], "scan_requested": row["requested_ms"] is not None,
            "data_class": row.get("data_class") or DEFAULT_DATA_CLASS,  # gap T112
            "credentials": {"set": row["credentials_set"], "set_by": row["credentials_set_by"],
                            "set_ms": row["credentials_set_ms"]}}


GRANT = "grant:"  # web W43c: a finished sign-in, by its state; swapped for its refresh token here


def _checked_form(request: Request, kind: str, settings: dict[str, Any],
                  credentials: dict[str, Any] | None, *, actor: str = "",
                  use_up: bool = False) -> tuple[dict[str, Any], dict[str, str] | None]:
    config = request.app.state.settings
    grant = None
    token = (credentials or {}).get("refresh_token")
    if isinstance(token, str) and token.startswith(GRANT):
        grant = token[len(GRANT):]
        credentials = {**(credentials or {}), "refresh_token": "from-a-sign-in"}
    request.state.grant = grant  # web W43d: a rotated token goes back to this sign-in
    form, values = saved_sources.parse(kind, settings, credentials)
    saved_sources.check_hosts(kind, form, config.source_hosts)
    saved_sources.check_refs(form.get("secret_refs") or {}, config)  # web W43b
    if grant is not None and values is not None:
        try:
            values["refresh_token"], form["signed_in_as"] = request.app.state.sign_ins.take(
                grant, actor=actor, kind=kind, base_url=sign_in_base(kind, form),
                client_id=str(form.get("client_id", "")), use_up=use_up)
        except SignInError as exc:
            raise saved_sources.SavedSourceError(exc.code) from None
    if kind == "fs":
        try:
            form["root"] = check_folder(form["root"], config.scan_roots)
        except FolderError as exc:
            raise saved_sources.SavedSourceError(exc.code) from None
    return form, values


@app.get("/v1/source-forms", dependencies=[Depends(authenticate)], response_model=None)
def get_source_forms(request: Request) -> Any:
    config = request.app.state.settings
    return {**saved_sources.form_schema(),
            "key_configured": request.app.state.source_key is not None,
            "hosts_limited": bool(config.source_hosts),
            # web W43b: what a secret may be named as instead of typed (None: not allowed)
            "secret_refs": {"env_prefix": config.secret_ref_prefix,
                            "dir": config.secret_ref_dir}}


class SignInStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: str = Field(max_length=20)
    settings: dict[str, Any]
    credentials: dict[str, Any] | None = None
    redirect_uri: str = Field(max_length=2048)
    name: str | None = Field(default=None, max_length=100)  # a saved source signing in again


class SignInFinish(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str | None = Field(default=None, max_length=4096)
    error: str | None = Field(default=None, max_length=200)


@app.post("/v1/oauth/sign-ins", response_model=None)
def start_sign_in(body: SignInStart, request: Request, actor: str = Depends(authenticate),
                  up: Uploads = Depends(uploads)) -> Any:
    """web W43c: begin signing in to a source: its app's ID and secret are checked as the
    app-only method's are, then the provider's sign-in URL is answered."""
    config = request.app.state.settings
    methods = saved_sources.METHODS.get(body.kind, ())
    signing = next((m for m in methods if m.sign_in), None)
    if signing is None:
        raise _source_error("oauth_not_supported")
    settings = {**body.settings, "auth_method": signing.id}
    try:
        if body.name is not None and not body.credentials:  # signing in again: its stored secret
            row = _stored(up, body.name)
            if row["kind"] != body.kind:
                raise saved_sources.SavedSourceError("source_kind_unknown")
            form, _ = _checked_form(request, body.kind, settings, None)
            saved_sources.check_change(body.kind, dict(row["settings"] or {}), form, False)
            stored = (saved_sources.unseal(request.app.state.source_key, row["name"], row["kind"],
                                           row["credentials"]) if row["credentials"] else {})
            secret = stored.get("client_secret")
        else:
            # the method's fields and secrets checked as they will be saved, the sign-in's
            # token still to come
            form, values = _checked_form(request, body.kind, settings,
                                         {**(body.credentials or {}), "refresh_token": "to-come"})
            secret = (values or {}).get("client_secret")
        secret = secret or saved_sources.resolve_refs(form.get("secret_refs") or {},
                                                      config).get("client_secret")
        if not secret:
            raise saved_sources.SavedSourceError("source_credentials_missing")
        result = request.app.state.sign_ins.start(
            kind=body.kind, actor=actor, base_url=sign_in_base(body.kind, form),
            client_id=form["client_id"],
            client_secret=secret, redirect_uri=body.redirect_uri, scopes=signing.scopes)
    except (saved_sources.SavedSourceError, SignInError) as exc:
        raise _source_error(exc.code) from None
    up.store.record_source_event(body.name or "(new)", body.kind, "sign_in_started", "ok", actor)
    return result


@app.post("/v1/oauth/sign-ins/{state}/finish", response_model=None)
def finish_sign_in(state: str, body: SignInFinish, request: Request,
                   actor: str = Depends(authenticate)) -> Any:
    """web W43c: the provider's answer, posted by this app's /oauth/callback page."""
    try:
        return request.app.state.sign_ins.finish(state=state[:100], actor=actor, code=body.code,
                                                 error=body.error)
    except SignInError as exc:
        raise _source_error(exc.code) from None


@app.get("/v1/oauth/sign-ins/{state}", response_model=None)
def sign_in_status(state: str, request: Request, actor: str = Depends(authenticate)) -> Any:
    try:
        return request.app.state.sign_ins.status(state[:100], actor)
    except SignInError as exc:
        raise _source_error(exc.code) from None


@app.get("/v1/saved-sources", dependencies=[Depends(authenticate)], response_model=None)
def get_saved_sources(request: Request, up: Uploads = Depends(uploads)) -> Any:
    key = request.app.state.source_key
    return {"saved_sources": [_saved_view({**row, "credentials": (up.store.saved_source(row["name"]) or {})
                                           .get("credentials")}, key)
                              for row in up.store.saved_sources()]}


@app.post("/v1/source-tests", response_model=None)
def test_source(body: SourceTestBody, request: Request, actor: str = Depends(authenticate),
                up: Uploads = Depends(uploads)) -> Any:
    """Test Connection for a form not yet saved."""
    try:
        form, values = _checked_form(request, body.kind, body.settings, body.credentials,
                                     actor=actor)
        saved_sources.check_secrets(body.kind, form, set(values or {}),  # web W43 (review)
                                    "source_credentials_missing")
        if saved_sources.FORMS[body.kind][1] is not None and not values \
                and not form.get("secret_refs") \
                and body.kind not in saved_sources.OPTIONAL_CREDENTIALS:
            raise saved_sources.SavedSourceError("source_credentials_missing")
        result = saved_sources.test_draft(body.kind, form, values or {},
                                          request.app.state.settings, request.app.state.keyring,
                                          _keep_in_grant(request, actor))
    except saved_sources.SavedSourceError as exc:
        result = {"ok": False, "code": exc.code}
    up.store.record_source_event("(new)", body.kind[:20], "tested",
                                 "ok" if result["ok"] else result["code"], actor)
    return result


@app.post("/v1/saved-sources", status_code=201, response_model=None)
def create_saved_source(body: SavedSourceBody, request: Request,
                        actor: str = Depends(authenticate), up: Uploads = Depends(uploads)) -> Any:
    try:
        form, values = _checked_form(request, body.kind, body.settings, body.credentials,
                                     actor=actor, use_up=True)
        saved_sources.check_secrets(body.kind, form, set(values or {}),  # web W43 (review)
                                    "source_credentials_missing")
        needs = saved_sources.FORMS[body.kind][1] is not None
        if needs and not values and not form.get("secret_refs") \
                and body.kind not in saved_sources.OPTIONAL_CREDENTIALS:
            raise saved_sources.SavedSourceError("source_credentials_missing")
        if body.kind == "sftp" and not form["host_key"]:
            raise saved_sources.SavedSourceError("sftp_host_key_unconfirmed")
        blob = (saved_sources.seal(request.app.state.source_key, body.name, body.kind, values)
                if values else None)
        row = up.store.add_saved_source(
            body.name, body.kind, body.interval_minutes, actor, body.scan_now,
            root=form["root"] if body.kind == "fs" else None, settings=form, credentials=blob,
            schedule=body.schedule_dict())
    except saved_sources.SavedSourceError as exc:
        raise _source_error(exc.code) from None
    except StoreError as exc:
        if exc.code in _NAME_REFUSALS:
            raise _source_error(exc.code) from None
        raise
    return _saved_view({**row, "credentials_set": blob is not None})


def _keep_in_grant(request: Request, actor: str) -> Callable[[str], None] | None:
    """web W43d: on_rotated for a test that used a new sign-in's grant: the pending sign-in
    keeps the provider's new refresh token, so the later save stores the live one."""
    grant = getattr(request.state, "grant", None)
    if grant is None:
        return None
    sign_ins = request.app.state.sign_ins
    return lambda token: sign_ins.rotate(grant, actor=actor, token=token)


def _with_stored(request: Request, row: dict[str, Any],
                 credentials: dict[str, Any] | None) -> dict[str, Any] | None:
    """web W43c: signing in again sends only the new sign-in; the source's other stored
    secrets (its app's client secret) come with it, unless it is going somewhere new
    (check_change still applies to the settings sent)."""
    token = (credentials or {}).get("refresh_token")
    if (not isinstance(token, str) or not token.startswith(GRANT) or set(credentials or {}) != {"refresh_token"}
            or row["credentials"] is None):
        return credentials
    stored = saved_sources.unseal(request.app.state.source_key, row["name"], row["kind"],
                                  row["credentials"])
    return {**{k: v for k, v in stored.items() if k != "refresh_token"}, "refresh_token": token}


def _before(request: Request, row: dict[str, Any]) -> tuple[dict[str, Any], set[str]]:
    """web W43 (review): a saved source's settings, its method inferred from its stored
    secrets when saved before methods, and those secrets' names (never their values)."""
    before = dict(row["settings"] or {})
    stored: set[str] = set()
    if row["credentials"] is not None:
        stored = set(saved_sources.unseal(request.app.state.source_key, row["name"], row["kind"],
                                          row["credentials"]))
    if "auth_method" not in before and stored:
        before["auth_method"] = saved_sources.legacy_method(row["kind"], before, stored).id
    return before, stored


def _stored(up: Uploads, name: str) -> dict[str, Any]:
    row = up.store.saved_source(name)
    if row is None:
        raise _source_error("saved_source_not_found")
    return row


@app.put("/v1/saved-sources/{name}", response_model=None)
def change_saved_source(name: str, body: SavedSourceChange, request: Request,
                        actor: str = Depends(authenticate), up: Uploads = Depends(uploads)) -> Any:
    row = _stored(up, name)
    kind = row["kind"]
    try:
        credentials = _with_stored(request, row, body.credentials)
        merged = credentials is not body.credentials  # stored secrets came with a new sign-in
        form, values = _checked_form(request, kind, body.settings, credentials,
                                     actor=actor, use_up=True)
        before, stored = _before(request, row)
        if "signed_in_as" not in form and before.get("signed_in_as") and values is None \
                and saved_sources.method_of(kind, before).id == saved_sources.method_of(kind, form).id:
            form["signed_in_as"] = before["signed_in_as"]  # web W43c: still that sign-in
        # web W43 (review): secrets the server merged in were not typed by the caller, so a
        # change of where the source connects still needs them typed again
        saved_sources.check_change(kind, before, form, (values is not None and not merged)
                                   or saved_sources.referenced_all(kind, form))
        if values is None:
            saved_sources.check_secrets(kind, form, stored, "source_credentials_required")
        clear = (not values and row["credentials"] is not None
                 and saved_sources.referenced_all(kind, form))
        if kind == "sftp" and not form["host_key"]:
            raise saved_sources.SavedSourceError("sftp_host_key_unconfirmed")
        blob = (saved_sources.seal(request.app.state.source_key, name, kind, values)
                if values else None)
    except saved_sources.SavedSourceError as exc:
        raise _source_error(exc.code) from None
    up.store.update_saved_source(name, settings=form, interval_minutes=body.interval_minutes,
                                 actor=actor, credentials=blob, clear_credentials=clear,
                                 root=form["root"] if kind == "fs" else None,
                                 schedule=body.schedule_dict())
    return _saved_view(next(r for r in up.store.saved_sources() if r["name"] == name))


@app.post("/v1/saved-sources/{name}/test", response_model=None)
def test_saved_source(name: str, body: SavedSourceTest, request: Request,
                      actor: str = Depends(authenticate), up: Uploads = Depends(uploads)) -> Any:
    """Test Connection for a saved source, or for an edit of it before it is saved: the
    stored credentials go only where they went before (check_change)."""
    row = _stored(up, name)
    kind, config = row["kind"], request.app.state.settings
    try:
        key = request.app.state.source_key
        if body.settings is None and body.credentials is None:
            result = saved_sources.test_connection(
                saved_sources.prepared(row, key, config,
                                       saved_sources.keep_rotated(up.store, key, row)),  # W43d
                request.app.state.keyring)
        else:
            credentials = _with_stored(request, row, body.credentials)
            merged = credentials is not body.credentials
            form, values = _checked_form(request, kind, body.settings or dict(row["settings"] or {}),
                                         credentials, actor=actor)
            before, _ = _before(request, row)
            saved_sources.check_change(kind, before, form, (values is not None and not merged)
                                       or saved_sources.referenced_all(kind, form))
            if values is None:
                values = (saved_sources.unseal(request.app.state.source_key, name, kind,
                                               row["credentials"])
                          if row["credentials"] is not None else {})
            # web W43d: a rotated token goes back to the new sign-in it came from, else to the
            # stored credentials it was read from
            keep = (_keep_in_grant(request, actor) if getattr(request.state, "grant", None)
                    else saved_sources.keep_rotated(up.store, key, row))
            result = saved_sources.test_draft(kind, form, values, config,
                                              request.app.state.keyring, keep)
    except saved_sources.SavedSourceError as exc:
        result = {"ok": False, "code": exc.code}
    up.store.record_source_event(name, kind, "tested",
                                 "ok" if result["ok"] else result["code"], actor)
    return result


@app.post("/v1/saved-sources/{name}/scan", status_code=202, response_model=None)
def scan_saved_source(name: str, actor: str = Depends(authenticate),
                      up: Uploads = Depends(uploads),
                      body: ScanOptions | None = Body(default=None)) -> Any:
    if not up.store.request_folder_scan(name, actor, _scan_choices(body)):
        raise _source_error("saved_source_not_found")
    return {"requested": True}


# web W92: take a saved source out of the queue before its run starts (a reviewer their own
# request, an admin anyone's)
@app.delete("/v1/saved-sources/{name}/scan", status_code=204, response_model=None)
def cancel_saved_source_scan(name: str, request: Request, actor: str = Depends(authenticate),
                             up: Uploads = Depends(uploads)) -> Response:
    saved = up.store.saved_source(name)
    if saved is None:
        raise _source_error("saved_source_not_found")
    if saved["requested_ms"] is None:
        raise HTTPException(404, "not_queued")
    if _owner_only(request, actor) and saved["requested_by"] != actor:
        raise HTTPException(403, "owner_required")
    if not up.store.cancel_source_request(name, actor):
        raise HTTPException(404, "not_queued")  # its run started meanwhile
    return Response(status_code=204)


# web W93: a saved source's schedule on its own (an admin's, as its other settings are); the
# reply says when it is next scanned
@app.put("/v1/saved-sources/{name}/scan-schedule", response_model=None)
def set_saved_scan_schedule(name: str, body: ScanScheduleChange, actor: str = Depends(authenticate),
                            up: Uploads = Depends(uploads)) -> Any:
    if not up.store.set_scan_schedule(name, schedule=body.schedule_dict(),
                                      interval_minutes=body.interval_minutes, actor=actor):
        raise _source_error("saved_source_not_found")
    row = up.store.saved_source(name)
    assert row is not None
    started = up.store.latest_started_ms(name)
    return {"schedule": row["schedule"], "interval_minutes": row["interval_minutes"],
            "next_scan_ms": scheduled_due_ms(row, started)}


# gap T112: a saved source's data class on its own (an admin's, as its schedule is); the reply
# says when it is next scanned (never on its own for archive)
@app.put("/v1/saved-sources/{name}/data-class", response_model=None)
def set_saved_data_class(name: str, body: DataClassChange, actor: str = Depends(authenticate),
                         up: Uploads = Depends(uploads)) -> Any:
    if not up.store.set_data_class(name, body.data_class, actor):
        raise _source_error("saved_source_not_found")
    row = up.store.saved_source(name)
    assert row is not None
    return {"data_class": row["data_class"],
            "next_scan_ms": scheduled_due_ms(row, up.store.latest_started_ms(name))}


class ScheduleSwitch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    on: bool


# web W23: the canvas's on/off switch for a saved source's schedule (an admin's, as its other
# settings are); off, it is not run when due, but Scan Now still runs it
@app.put("/v1/saved-sources/{name}/schedule", response_model=None)
def switch_saved_schedule(name: str, body: ScheduleSwitch, actor: str = Depends(authenticate),
                          up: Uploads = Depends(uploads)) -> Any:
    if not up.store.set_schedule_on(name, body.on, actor):
        raise _source_error("saved_source_not_found")
    return {"on": body.on}


# web W23: Scan Now for a source a job file defines; its scheduler runs it at its next look.
# An admin's, as a saved source's Scan Now is.
@app.post("/v1/sources/{name}/scan", status_code=202, response_model=None)
def scan_job_source(name: str, actor: str = Depends(authenticate),
                    up: Uploads = Depends(uploads)) -> Any:
    job = up.store.job_file_sources().get(name)
    saved = up.store.saved_source(name)
    if job is None or (saved is not None and saved["kind"] == job["kind"]):
        raise _source_error("source_not_found")  # a saved source has its own Scan Now
    if not scheduler_running(job, up.store.clock()):
        raise _source_error("scheduler_not_running")  # nothing would pick the request up
    up.store.request_job_scan(name, actor)
    return {"requested": True}


@app.delete("/v1/saved-sources/{name}", status_code=204, response_model=None)
def delete_saved_source(name: str, actor: str = Depends(authenticate),
                        up: Uploads = Depends(uploads)) -> Response:
    if not up.store.delete_folder_source(name, actor):  # sap R18: no tombstone
        raise _source_error("saved_source_not_found")
    return Response(status_code=204)


@app.post("/v1/sources/{name}/revoke", response_model=None)
def revoke_source(name: str, actor: str = Depends(authenticate),
                  up: Uploads = Depends(uploads)) -> dict[str, Any]:
    """Fence a source for good and hide its prior results. sap R18 (user decision 2026-12-07):
    nothing is purged; the response says so."""
    if not up.store.revoke_source(name, actor):
        raise _source_error("saved_source_not_found")
    return {"source": name, "status": "revoked", "results_hidden": True,
            "purge": "not_performed",
            "note": ("Its runs and findings are hidden, not erased: they stay in storage until "
                     "retention or a manual purge removes them.")}


@app.get("/v1/saved-sources/{name}/events", dependencies=[Depends(authenticate)],
         response_model=None)
def get_saved_source_events(name: str, up: Uploads = Depends(uploads)) -> Any:
    return {"events": up.store.source_events(name)}


class ReportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["summary", "inventory", "record", "risk"]
    format: Literal["csv", "html"] = "html"
    pack: str | None = Field(default=None, max_length=40)
    scan_id: str | None = Field(default=None, max_length=64)
    examples: bool = False


# web W21: reports, generated on request and kept with who made them
@app.get("/v1/reports", dependencies=[Depends(authenticate)], response_model=None)
def get_reports(up: Uploads = Depends(uploads)) -> Any:
    return {"reports": up.store.list_reports()}


@app.post("/v1/reports", status_code=201, response_model=None)
def create_report(body: ReportBody, actor: str = Depends(authenticate),
                  up: Uploads = Depends(uploads)) -> Any:
    try:
        title, content, rows = build_report(up.store, body.kind, body.format,
                                            int(time.time() * 1000), actor, pack=body.pack,
                                            scan_id=body.scan_id, examples=body.examples)
    except ReportError as exc:
        raise HTTPException(404 if exc.code.endswith("_not_found") else 422, exc.code) from None
    return up.store.add_report(body.kind, title, body.model_dump(exclude={"format"}), body.format,
                               rows, content, actor)


@app.get("/v1/reports/{report_id}/download", dependencies=[Depends(authenticate)],
         response_model=None)
def download_saved_report(report_id: str, up: Uploads = Depends(uploads)) -> Response:
    report = up.store.report(report_id)
    if report is None:
        raise HTTPException(404, "report_not_found")
    media = "text/csv; charset=utf-8" if report["format"] == "csv" else "text/html; charset=utf-8"
    # Served as a download, never rendered on the app's origin: the page is the report's
    # own file, and its names come from uploads and sources.
    return Response(report["content"], media_type=media, headers={
        "Content-Disposition": f'attachment; filename="report-{report_id}.{report["format"]}"',
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})


# web W28: redaction jobs across scans, what waits for approval, how categories were masked
@app.get("/v1/redaction", dependencies=[Depends(authenticate)], response_model=None)
def get_redaction(up: Uploads = Depends(uploads)) -> Any:
    return redaction_overview(up.store)


FindingScope = Literal["uploads", "sources"]
FindingStatus = Literal["needs_action", "all", "awaiting", "not_redacted", "redacted", "open",
                        "not_sensitive"]


# web W25: findings across uploads, or across scheduled sources (never mixed: web K15)
@app.get("/v1/findings", dependencies=[Depends(authenticate)], response_model=None)
def get_findings(scope: FindingScope = "uploads", status: FindingStatus = "needs_action",
                 category: str | None = Query(default=None, max_length=20),
                 pack: str | None = Query(default=None, max_length=40),
                 source: str | None = Query(default=None, max_length=64),
                 q: str = Query(default="", max_length=200),
                 offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=200),
                 after: str | None = Query(default=None, max_length=64),
                 up: Uploads = Depends(uploads)) -> Any:
    try:  # gap T132: after, a row's id: the page after it (keyset)
        return list_findings(up.store, scope, status, category, pack, source, q, offset, limit,
                             after)
    except LookupError:
        raise HTTPException(400, "after_not_found") from None


@app.get("/v1/findings/export", dependencies=[Depends(authenticate)], response_model=None)
def get_findings_export(scope: FindingScope = "uploads", status: FindingStatus = "all",
                        category: str | None = Query(default=None, max_length=20),
                        pack: str | None = Query(default=None, max_length=40),
                        source: str | None = Query(default=None, max_length=64),
                        q: str = Query(default="", max_length=200),
                        up: Uploads = Depends(uploads)) -> Response:
    # streamed a page at a time (review fix, gap T121); the first page is read before it starts
    lines = export_csv(up.store, scope, status, category, pack, source, q)
    return StreamingResponse(lines, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="findings-{scope}.csv"'})


@app.get("/v1/findings/{scope}/{finding_id}", dependencies=[Depends(authenticate)],
         response_model=None)
def get_finding(scope: FindingScope, finding_id: str, up: Uploads = Depends(uploads)) -> Any:
    detail = finding_detail(up.store, scope, finding_id)
    if detail is None:
        raise HTTPException(404, "finding_not_found")
    return detail


WORKER_STALE_MS = 30_000  # the UI banner shows after this long without a heartbeat


@app.get("/v1/health", dependencies=[Depends(authenticate)], response_model=None)
def get_health(request: Request) -> Any:
    """API and worker status for the system banner (ui design 2B). The worker writes
    a heartbeat every loop; none for 30 s means scans and redactions won't move."""
    configured = getattr(request.app.state, "uploads", None)
    now = int(time.time() * 1000)
    if configured is None:
        return {"api": "ok", "worker": "not_configured", "worker_last_seen_ms": None,
                "now_ms": now}
    last = configured.store.worker_last_seen()
    worker = ("never_seen" if last is None
              else "ok" if now - last <= WORKER_STALE_MS else "stale")
    return {"api": "ok", "worker": worker, "worker_last_seen_ms": last, "now_ms": now}


@app.delete("/v1/upload-scans/{scan_id}/files", response_model=None)
def delete_upload_scan_files(scan_id: str, request: Request, actor: str = Depends(authenticate),
                             up: Uploads = Depends(uploads)) -> Any:
    """"Delete Scan Files Now" (ui eng D23): only when idle; 409 scan_busy while the
    scan is running, pausing or stopping, or a redaction is queued or running. A reviewer
    may discard a draft (cancelling an upload); after that it needs an admin."""
    scan = up.store.get_scan(scan_id)
    if scan is not None and scan["state"] != "draft" and actor_role(request, actor) == "reviewer":
        raise HTTPException(403, "role_required")
    try:
        delete_scan_files(up.store, up.storage, scan_id, "user_request", actor)
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return _scan_view(up.store.get_scan(scan_id), up.store.list_scan_files(scan_id))


@app.get("/v1/upload-scans/{scan_id}", dependencies=[Depends(authenticate)], response_model=None)
def get_upload_scan(scan_id: str, up: Uploads = Depends(uploads)) -> Any:
    view = _scan_view(_scan(up, scan_id), up.store.list_scan_files(scan_id))
    view["events"] = up.store.scan_events(scan_id)  # PRD S7, V7: the timeline, with who and when
    return view


# PRD U9 (web W7): the person names the upload; the name is theirs, shown in the UI
@app.patch("/v1/upload-scans/{scan_id}", response_model=None)
def rename_upload_scan(scan_id: str, body: NewScan, actor: str = Depends(authenticate),
                       up: Uploads = Depends(uploads)) -> Any:
    try:
        up.store.rename_scan(scan_id, body.name.strip())
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return _scan_view(up.store.get_scan(scan_id), up.store.list_scan_files(scan_id))


@app.put("/v1/upload-scans/{scan_id}/files", status_code=201,
         dependencies=[Depends(authenticate)], response_model=None)
async def upload_file(scan_id: str, request: Request,
                      x_file_name: str = Header(...), content_length: int = Header(...),
                      up: Uploads = Depends(uploads)) -> Any:
    name = unquote(x_file_name)
    try:
        extension = validate_filename(name)
    except ScanError as exc:
        raise HTTPException(422, exc.code) from None
    if content_length <= 0:
        raise HTTPException(422, "empty_file")
    if content_length > max_file_bytes(extension):
        raise HTTPException(413, "file_size_limit")
    # Store calls, encryption, writes and fsync are blocking: they run in the
    # threadpool so one large upload doesn't stall every other request.
    reservation = await run_in_threadpool(_admit_upload, up, scan_id, content_length)
    try:
        return await _receive_upload(request, up, scan_id, name, extension, content_length,
                                     reservation)
    except BaseException:
        # web W7: an upload that ends without a stored file holds nothing
        await run_in_threadpool(up.store.release_upload, reservation)
        raise


async def _receive_upload(request: Request, up: Uploads, scan_id: str, name: str,
                          extension: str, content_length: int, reservation: str) -> Any:
    received = 0
    pending = bytearray()
    touched = time.monotonic()
    try:
        writer = up.storage.writer(scan_id)
        await run_in_threadpool(writer.__enter__)
    except StorageError:
        raise HTTPException(404, "scan_not_found") from None
    try:
        try:
            async for chunk in request.stream():
                received += len(chunk)
                if received > content_length:
                    raise HTTPException(400, "body_exceeds_declared_length")
                pending += chunk
                if len(pending) >= UPLOAD_WRITE_BYTES:
                    await run_in_threadpool(writer.write, bytes(pending))
                    pending.clear()
                    if time.monotonic() - touched > UPLOAD_TOUCH_S:  # web W7: still sending
                        await run_in_threadpool(up.store.touch_upload, reservation)
                        touched = time.monotonic()
            if received != content_length:
                raise HTTPException(400, "incomplete_upload")
            if pending:
                await run_in_threadpool(writer.write, bytes(pending))
        except BaseException as exc:
            await run_in_threadpool(writer.__exit__, type(exc), exc, exc.__traceback__)
            raise
        await run_in_threadpool(writer.__exit__, None, None, None)
    except ClientDisconnect:
        raise HTTPException(400, "incomplete_upload") from None
    except StorageError:
        raise HTTPException(404, "scan_not_found") from None
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise HTTPException(507, "storage_full") from None
        raise HTTPException(500, "upload_failed") from None
    return await run_in_threadpool(_register_upload, up, scan_id, _display_name(up, name, extension),
                                   extension, writer.result, reservation)


UPLOAD_WRITE_BYTES = 1024 * 1024  # bytes handed to the threadpool per write
UPLOAD_TOUCH_S = 30.0  # web W7: renew an upload's reservation this often (its TTL is 120 s)


# With the files stored and those still uploading: the upload's size (PRD U5) and, web W20,
# its number of files.
_UPLOAD_FULL = frozenset({"upload_size_limit", "upload_file_count_limit"})


def _admit_upload(up: Uploads, scan_id: str, content_length: int,
                  session: UploadSession | None = None) -> str:
    """Hold room for the file (web W7); returns the reservation."""
    if _scan(up, scan_id)["state"] != "draft":
        raise HTTPException(409, "scan_not_draft")
    if shutil.disk_usage(up.storage.root).free < content_length + FREE_DISK_MARGIN:
        raise HTTPException(507, "storage_full")
    try:
        return up.store.reserve_upload(scan_id, content_length, session)
    except StoreError as exc:
        if exc.code in _UPLOAD_FULL:
            raise HTTPException(413, exc.code) from None
        raise _http_error(exc.code) from None


def _display_name(up: Uploads, name: str, extension: str) -> str:
    # Mask the stem only: "a@example.com.txt" is itself an email address, and
    # masking it whole would drop the extension the download needs.
    return mask_locator(name[:-len(extension)], up.keyring.fingerprint) + extension


def _register_upload(up: Uploads, scan_id: str, display_name: str, extension: str,
                     stored: Any, reservation: str) -> dict[str, Any]:
    try:
        file_id = up.store.add_scan_file(scan_id, UploadedFile(
            display_name=display_name, extension=extension, size_bytes=stored.size_bytes,
            content_sha256=stored.sha256, storage_key=stored.storage_key), reservation)
    except StoreError as exc:
        up.storage.delete(stored.storage_key)  # nothing points at it
        if exc.code in _UPLOAD_FULL:  # a concurrent upload took the room
            raise HTTPException(413, exc.code) from None
        raise _http_error(exc.code) from None
    file = next(f for f in up.store.list_scan_files(scan_id) if f["id"] == file_id)
    return _file_view(file)


# --- web W20 (PRD U6): a large file sent in pieces ------------------------------------
# The browser opens an upload with the file's name and size, then sends it in pieces, each
# with Upload-Offset, the position it starts at. After a dropped connection it asks how far the
# server got (GET) and resends from there. The last piece finishes the file, added to the scan
# as a PUT's file is (201 with the file); before that a piece answers with the new offset.
UPLOAD_PIECE_BYTES = 8 * 1024 * 1024  # what the browser sends per request: whole storage blocks


class NewUpload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=1000)
    size: int = Field(gt=0)


def _upload_view(upload_id: str, offset: int, size: int) -> dict[str, Any]:
    return {"id": upload_id, "offset": offset, "size": size, "piece_bytes": UPLOAD_PIECE_BYTES}


def _end_upload(up: Uploads, session: dict[str, Any]) -> None:
    """The upload will not be finished: its object and its reservation go."""
    up.storage.discard_upload(session["storage_key"])
    up.store.release_upload(session["id"])


@app.post(_UPLOAD + "/{scan_id}/uploads", status_code=201, dependencies=[Depends(authenticate)],
          response_model=None)
def begin_upload(scan_id: str, body: NewUpload, up: Uploads = Depends(uploads)) -> Any:
    try:
        extension = validate_filename(body.name)
    except ScanError as exc:
        raise HTTPException(422, exc.code) from None
    if body.size > max_file_bytes(extension):
        raise HTTPException(413, "file_size_limit")
    if _scan(up, scan_id)["state"] != "draft":
        raise HTTPException(409, "scan_not_draft")
    storage_key = up.storage.begin_upload(scan_id)
    try:
        upload_id = _admit_upload(up, scan_id, body.size, UploadSession(
            storage_key, _display_name(up, body.name, extension), extension))
    except BaseException:
        up.storage.discard_upload(storage_key)
        raise
    return _upload_view(upload_id, 0, body.size)


@app.get(_UPLOAD + "/{scan_id}/uploads/{upload_id}", dependencies=[Depends(authenticate)],
         response_model=None)
def get_upload(scan_id: str, upload_id: str, up: Uploads = Depends(uploads)) -> Any:
    session = up.store.upload_session(upload_id, scan_id)
    if session is None:
        raise HTTPException(404, "upload_not_found")
    try:
        offset = up.storage.upload_offset(session["storage_key"], session["size_bytes"])
    except StorageError:
        raise HTTPException(404, "upload_not_found") from None
    return _upload_view(upload_id, offset, session["size_bytes"])


def _resume_upload(up: Uploads, scan_id: str, upload_id: str) -> dict[str, Any]:
    try:
        return up.store.resume_upload(upload_id, scan_id)
    except StoreError as exc:
        if exc.code == "scan_not_draft":  # the scan started or its files went: nothing to add to
            session = up.store.upload_session(upload_id, scan_id)
            if session is not None:
                _end_upload(up, session)
        if exc.code in _UPLOAD_FULL:  # it went quiet, and other files took its room
            raise HTTPException(413, exc.code) from None
        raise HTTPException(404 if exc.code == "upload_not_found" else 409, exc.code) from None


@app.patch(_UPLOAD + "/{scan_id}/uploads/{upload_id}", dependencies=[Depends(authenticate)],
           response_model=None)
async def append_upload(scan_id: str, upload_id: str, request: Request,
                        upload_offset: int = Header(..., ge=0),
                        content_length: int = Header(..., ge=0),
                        up: Uploads = Depends(uploads)) -> Any:
    session = await run_in_threadpool(_resume_upload, up, scan_id, upload_id)
    size = session["size_bytes"]
    try:
        appender = up.storage.upload_appender(session["storage_key"], size)
        await run_in_threadpool(appender.__enter__)
    except StorageError as exc:
        raise HTTPException(409 if exc.code == "upload_busy" else 404,
                            exc.code if exc.code == "upload_busy" else "upload_not_found") from None
    stored = None
    try:
        if appender.offset != upload_offset:  # the browser asks where to resume (GET)
            raise HTTPException(409, "upload_offset_mismatch")
        if upload_offset + content_length > size:
            raise HTTPException(400, "body_exceeds_declared_length")
        stored = await _receive_piece(request, up, appender, content_length, upload_id)
    except OSError as exc:
        if isinstance(exc, FileNotFoundError):  # cancelled while this piece arrived
            raise HTTPException(404, "upload_not_found") from None
        if exc.errno == errno.ENOSPC:
            raise HTTPException(507, "storage_full") from None
        raise HTTPException(500, "upload_failed") from None
    except StorageError:
        await run_in_threadpool(_end_upload, up, session)  # it cannot be finished
        raise HTTPException(500, "upload_failed") from None
    finally:
        await run_in_threadpool(appender.__exit__, None, None, None)
    if stored is None:
        return _upload_view(upload_id, appender.offset, size)
    try:
        view = await run_in_threadpool(_register_upload, up, scan_id, session["display_name"],
                                       session["extension"], stored, upload_id)
    except BaseException:
        await run_in_threadpool(up.store.release_upload, upload_id)
        raise
    return JSONResponse(view, status_code=201)


async def _receive_piece(request: Request, up: Uploads, appender: Any, content_length: int,
                         upload_id: str) -> Any:
    """Add one piece; returns the stored file when it was the last. A piece cut off keeps
    what arrived in whole blocks (the appender drops the rest), so the browser resends less."""
    received = 0
    pending = bytearray()
    touched = time.monotonic()
    try:
        async for chunk in request.stream():
            received += len(chunk)
            if received > content_length:
                raise HTTPException(400, "body_exceeds_declared_length")
            pending += chunk
            if len(pending) >= UPLOAD_WRITE_BYTES:
                await run_in_threadpool(appender.write, bytes(pending))
                pending.clear()
                if time.monotonic() - touched > UPLOAD_TOUCH_S:  # still sending: keep its room
                    await run_in_threadpool(up.store.touch_upload, upload_id)
                    touched = time.monotonic()
    except ClientDisconnect:
        received = -1
    if pending:
        await run_in_threadpool(appender.write, bytes(pending))
    if received != content_length:
        raise HTTPException(400, "incomplete_upload")
    if appender.offset < appender.size:
        return None
    return await run_in_threadpool(appender.finish)


@app.delete(_UPLOAD + "/{scan_id}/uploads/{upload_id}", dependencies=[Depends(authenticate)],
            response_model=None)
def cancel_upload(scan_id: str, upload_id: str, up: Uploads = Depends(uploads)) -> Any:
    session = up.store.upload_session(upload_id, scan_id)
    if session is None:
        raise HTTPException(404, "upload_not_found")
    _end_upload(up, session)


@app.delete("/v1/upload-scans/{scan_id}/files/{scan_file_id}",
            dependencies=[Depends(authenticate)], response_model=None)
def remove_draft_file(scan_id: str, scan_file_id: str, up: Uploads = Depends(uploads)) -> Any:
    """Upload screen's Remove: drafts only; the encrypted object goes too."""
    try:
        key = up.store.remove_draft_file(scan_id, scan_file_id)
    except StoreError as exc:
        raise _http_error(exc.code) from None
    up.storage.delete(key)
    return _scan_view(up.store.get_scan(scan_id), up.store.list_scan_files(scan_id))


def _check_scan_config(body: ScanConfig, custom: set[str] | None = None) -> None:
    """custom: the custom data types that exist (start), or None to accept any
    well-formed custom id (a policy may outlive the type it names)."""
    packs = {pack["id"] for pack in build_catalog()["packs"]}
    if body.pack not in packs:
        raise HTTPException(422, "unknown_pack")
    known = (lambda entity: entity in DATA_TYPES or entity in custom) if custom is not None \
        else is_data_type
    if body.data_types is not None and (not body.data_types
                                        or not all(known(e) for e in body.data_types)):
        raise HTTPException(422, "unknown_data_type")
    _check_style(body.style)  # gap T43: fpe is refused by name
    if body.style not in STYLES:
        raise HTTPException(422, "unknown_style")
    _check_type_styles(body.type_styles)


# PRD S1
def _scan_config(body: ScanConfig, up: Uploads) -> dict[str, Any]:
    """A checked scan configuration, with the definitions of the custom types it uses copied
    in: deleting or re-adding one later cannot change what this scan looked for."""
    custom = {row["entity"]: row for row in up.store.list_custom_types()}
    _check_scan_config(body, set(custom))
    _check_style(body.style, up)
    _check_type_styles(body.type_styles, up)
    config = body.model_dump()
    chosen = [custom[entity]["definition"] for entity in body.data_types or [] if entity in custom]
    if chosen:
        config["custom_types"] = chosen
    return config


def _config_hash(config: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


@app.post("/v1/upload-scans/{scan_id}/start", response_model=None)
def start_upload_scan(scan_id: str, body: ScanConfig, actor: str = Depends(authenticate),
                      up: Uploads = Depends(uploads)) -> Any:
    config = _scan_config(body, up)
    config_hash = _config_hash(config)
    try:
        up.store.queue_scan(scan_id, config, config_hash, actor)  # PRD S7
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return _scan_view(up.store.get_scan(scan_id), up.store.list_scan_files(scan_id))


@app.post("/v1/upload-scans/{scan_id}/control", response_model=None)
def control_upload_scan(scan_id: str, body: Control, request: Request,
                        actor: str = Depends(authenticate), up: Uploads = Depends(uploads)) -> Any:
    _owner_or_admin(request, actor, _scan(up, scan_id))
    try:
        up.store.request_control(scan_id, body.action, actor)  # PRD S7
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return _scan_view(up.store.get_scan(scan_id))


@app.get("/v1/upload-scans/{scan_id}/results", dependencies=[Depends(authenticate)], response_model=None)
def get_results(scan_id: str, up: Uploads = Depends(uploads)) -> Any:
    """Scan Results counts: coverage, detected = redacted + not redacted +
    awaiting (totals, per type, per file), reasons, and the redaction run."""
    _scan(up, scan_id)
    return results(up.store, scan_id)


# web W17 (PRD P10): in-app notices: upload scans that finished, failed or were stopped after the
# pause limit since the given time. Scan names and times only.
@app.get("/v1/notices", dependencies=[Depends(authenticate)], response_model=None)
def get_notices(since_ms: int = Query(default=0, ge=0), up: Uploads = Depends(uploads)) -> Any:
    return {"notices": up.store.notices(since_ms), "now_ms": up.store.clock()}


# web W17 (PRD R8): the summary report as PDF, the same numbers as the CSV and Scan Results
@app.get("/v1/upload-scans/{scan_id}/report.pdf", dependencies=[Depends(authenticate)],
         response_model=None)
def download_report_pdf(scan_id: str, up: Uploads = Depends(uploads)) -> Any:
    scan = _scan(up, scan_id)
    body = scan_report_pdf(scan, results(up.store, scan_id))
    return Response(body, media_type="application/pdf",
                    headers=_attachment(f"scan-report-{scan_id[:8]}.pdf"))


# PRD R8: summary report (CSV)
@app.get("/v1/upload-scans/{scan_id}/report", dependencies=[Depends(authenticate)], response_model=None)
def download_report(scan_id: str, up: Uploads = Depends(uploads)) -> Any:
    """Download Report: the Scan Results counts as CSV. Still available after
    the scan's files are deleted (from the saved counts)."""
    _scan(up, scan_id)
    out = io.StringIO()
    write_scan_report(results(up.store, scan_id), out)
    return Response(out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers=_attachment(f"scan-report-{scan_id[:8]}.csv"))


def _reviewer(request: Request, actor: str) -> None:
    """A named reviewer or admin: what they see is recorded under their name."""
    named_actor(actor)
    role = actor_role(request, actor)
    if role is not None and ROLES.index(role) < ROLES.index("reviewer"):
        raise HTTPException(403, "role_required")


_LogEntity = Query(default=None, max_length=100)
_LogFile = Query(default=None, max_length=36)
_LogStyle = Query(default=None, max_length=20)
_LogText = Query(default=None, max_length=200)  # web W101: a file name or place


# web W13 (PRD R5, R9, X10): the Redacted Log, one row per redacted value (shape, place,
# style, masked output where the style allows it; never a value). A reviewer's, and each
# first page or download is on the scan's timeline (who and when).
@app.get("/v1/upload-scans/{scan_id}/redacted-log", response_model=None)
def get_redacted_log(scan_id: str, request: Request, entity: str | None = _LogEntity,
                     file_id: str | None = _LogFile, style: str | None = _LogStyle,
                     q: str | None = _LogText,
                     offset: int = Query(default=0, ge=0),
                     limit: int = Query(default=50, ge=1, le=200),
                     actor: str = Depends(authenticate), up: Uploads = Depends(uploads)) -> Any:
    _scan(up, scan_id)
    _reviewer(request, actor)
    log = redacted_log(up.store, scan_id, entity=entity, file_id=file_id, style=style, q=q,
                       offset=offset, limit=limit)
    if offset == 0:  # paging through the same view is not a new view
        up.store.record_event(scan_id, "redacted_log_viewed", actor)
    return log


@app.get("/v1/upload-scans/{scan_id}/redacted-log.csv", response_model=None)
def download_redacted_log(scan_id: str, request: Request, entity: str | None = _LogEntity,
                          file_id: str | None = _LogFile, style: str | None = _LogStyle,
                          q: str | None = _LogText,
                          actor: str = Depends(authenticate),
                          up: Uploads = Depends(uploads)) -> Any:
    _scan(up, scan_id)
    _reviewer(request, actor)
    body = log_csv(up.store, scan_id, entity=entity, file_id=file_id, style=style, q=q)
    up.store.record_event(scan_id, "redacted_log_exported", actor)
    return Response(body, media_type="text/csv; charset=utf-8",
                    headers=_attachment(f"redacted-log-{scan_id[:8]}.csv"))


class Rescan(BaseModel):
    mode: Literal["strict", "balanced", "broad"] | None = None  # gap T73
    # "Scan the Other N Files": only the files a stop left unscanned.
    only: Literal["not_scanned"] | None = None
    # web W30 (PRD C10): what to look for this time (pack, data types, confidence)
    config: ScanConfig | None = None


# web W30 (K19): what a new configuration does not change on a scan again: how values are
# written when redacted is the redaction job's to choose
_REDACTION_FIELDS = ("style", "style_options", "type_styles")


# PRD C10: re-scan without uploading again
@app.post("/v1/upload-scans/{scan_id}/rescan", response_model=None)
def rescan_upload_scan(scan_id: str, body: Rescan, request: Request,
                       actor: str = Depends(authenticate), up: Uploads = Depends(uploads)) -> Any:
    """Scan the same files again, e.g. "Scan Again with Strict Off" (ui design 2A).
    Decisions carry over to findings at the same position. With only, the
    files already scanned keep their results, so the settings cannot change."""
    scan = _scan(up, scan_id)
    _owner_or_admin(request, actor, scan)  # web W17: as Pause and Stop (K18)
    if body.only and (body.mode or body.config):
        raise HTTPException(422, "mode_not_allowed_with_only")
    if body.mode and body.config:
        raise HTTPException(422, "mode_not_allowed_with_config")
    if body.config is not None:  # web W30 (PRD C10): scan again with other settings
        fresh = _scan_config(body.config, up)
        config = {**fresh, **{k: scan["config"][k] for k in _REDACTION_FIELDS if k in scan["config"]}}
    else:
        config = {**scan["config"], **({"mode": body.mode} if body.mode else {})}
    config_hash = _config_hash(config)
    try:
        up.store.requeue_scan(scan_id, config, config_hash,
                              only_not_scanned=body.only is not None, actor=actor)  # PRD S7
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return _scan_view(up.store.get_scan(scan_id))


# web W16 (PRD P9): scan one failed file again, with the scan's settings; the others keep
# their results. Recorded on the scan's timeline (who and when).
@app.post("/v1/upload-scans/{scan_id}/files/{scan_file_id}/retry", response_model=None)
def retry_scan_file(scan_id: str, scan_file_id: str, request: Request,
                    actor: str = Depends(authenticate), up: Uploads = Depends(uploads)) -> Any:
    _owner_or_admin(request, actor, _scan(up, scan_id))  # web W17: as Pause and Stop (K18)
    try:
        up.store.retry_file(scan_id, scan_file_id, actor=actor)
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return _scan_view(up.store.get_scan(scan_id), up.store.list_scan_files(scan_id))


# --- redacted outputs (ui eng D26: latest completed run only) ----------------------------

@app.get("/v1/upload-scans/{scan_id}/redactions", dependencies=[Depends(authenticate)], response_model=None)
def get_redactions(scan_id: str, up: Uploads = Depends(uploads)) -> Any:
    _scan(up, scan_id)
    latest = up.redactions.outputs(scan_id)
    if latest is None:
        raise HTTPException(404, "no_redacted_outputs")
    return {
        "run_id": latest["id"], "approved_by": latest["approved_by"],
        "approved_ms": latest["approved_ms"], "finished_ms": latest["finished_ms"],
        "files": [{"scan_file_id": f["scan_file_id"], "name": f["display_name"],
                   "status": f["status"], "reason_code": f["reason_code"],
                   "downloadable": f["status"] == "verified" and bool(f["output_key"])}
                  for f in latest["files"]],
    }


# web W55 (redesign E2): a redacted copy's receipt, a reviewer's (as the Redacted Log), each
# opening or download on the scan's timeline. The latest run that is not superseded, or ?run_id=.
def _receipt(up: Uploads, scan_id: str, scan_file_id: str, run_id: str | None) -> dict[str, Any]:
    _scan(up, scan_id)
    row = up.store.redaction_receipt(scan_id, scan_file_id, run_id)
    if row is None:
        raise HTTPException(404, "receipt_not_found")
    return build_receipt(row)


_RunId = Query(default=None, max_length=36)


@app.get("/v1/upload-scans/{scan_id}/redactions/files/{scan_file_id}/receipt", response_model=None)
def get_receipt(scan_id: str, scan_file_id: str, request: Request, run_id: str | None = _RunId,
                actor: str = Depends(authenticate), up: Uploads = Depends(uploads)) -> Any:
    _reviewer(request, actor)
    receipt = _receipt(up, scan_id, scan_file_id, run_id)
    up.store.record_event(scan_id, "receipt_viewed", actor)
    return receipt


@app.get("/v1/upload-scans/{scan_id}/redactions/files/{scan_file_id}/receipt.pdf", response_model=None)
def get_receipt_pdf(scan_id: str, scan_file_id: str, request: Request, run_id: str | None = _RunId,
                    actor: str = Depends(authenticate), up: Uploads = Depends(uploads)) -> Any:
    _reviewer(request, actor)
    receipt = _receipt(up, scan_id, scan_file_id, run_id)
    up.store.record_event(scan_id, "receipt_viewed", actor)
    return Response(receipt_pdf(receipt, int(time.time() * 1000)), media_type="application/pdf",
                    headers=_attachment(f"receipt-{receipt['file']['name']}.pdf"))


def _attachment(name: str) -> dict[str, Any]:
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"}


@app.get("/v1/upload-scans/{scan_id}/redactions/files/{scan_file_id}",
         dependencies=[Depends(authenticate)], response_model=None)
def download_redacted_file(scan_id: str, scan_file_id: str, up: Uploads = Depends(uploads)) -> Any:
    try:
        name, chunks = up.redactions.open_output(scan_id, scan_file_id)
    except RedactionError as exc:
        raise _http_error(exc.code) from None
    return StreamingResponse(chunks, media_type="application/octet-stream",
                             headers=_attachment(f"redacted-{name}"))


@app.get("/v1/upload-scans/{scan_id}/redactions/archive", dependencies=[Depends(authenticate)], response_model=None)
def download_redacted_archive(scan_id: str, up: Uploads = Depends(uploads)) -> Any:
    try:
        stream = up.redactions.stream_zip(scan_id)
    except RedactionError as exc:
        raise _http_error(exc.code) from None
    return StreamingResponse(stream, media_type="application/zip",
                             headers=_attachment("redacted-files.zip"))


# --- review and approval (ui eng D4, D13, D17, D22, D27; ui design 3C/3D) -----------------
#
# Decisions and approvals are audited ("Approved by <person>"), so they need a
# named key from PII_API_KEYS_FILE; the anonymous shared key gets 403.

def named_actor(actor: str = Depends(authenticate)) -> str:
    if actor == SHARED_KEY_ACTOR:
        raise HTTPException(403, "named_actor_required")
    return actor


def _style(scan: dict[str, Any], style: str | None) -> str:
    chosen = style or scan["config"].get("style") or "label"
    _check_style(chosen)
    if chosen not in STYLES:
        raise HTTPException(422, "unknown_style")
    return chosen


@app.get("/v1/upload-scans/{scan_id}/preview", dependencies=[Depends(authenticate)], response_model=None)
def get_preview(scan_id: str, request: Request, page: int = Query(1, ge=1),
                style: str | None = None, file: str | None = Query(None, max_length=64),
                place: str | None = Query(None, max_length=200),
                first: int | None = Query(None, ge=1, le=MAX_FIRST),
                compare: str | None = None, up: Uploads = Depends(uploads)) -> Any:
    """One page (25 rows) of findings with masked values, their effective
    decisions, the per-type Decisions table, and the hashes to send back on
    approval. Masked strings are computed now and never stored.
    web W15: file= and place= narrow the rows to one file or one of its places (from
    `places`); first=N gives the first N findings of every place instead; compare=<style>
    adds what each row would be with that default style (offered as styles are: a keyed or
    vault style only where it is configured), never part of the hashes."""
    scan = _scan(up, scan_id)
    settings = request.app.state.settings
    chosen = _style(scan, style)
    _check_style(chosen, up)
    if compare is not None:
        _check_style(compare, up)
    try:
        return build_preview(up.store, up.storage, scan_id, page, chosen,
                             PreviewLimits(settings.file_timeout_seconds, settings.file_memory_mb),
                             file=file, place=place, first=first, compare=compare)
    except PreviewInputError as exc:
        raise HTTPException(422, str(exc)) from None


# web W33 (K6, K20): a file's text with its detections. Shapes by default; the original
# only for a named reviewer or admin who asks, recorded on the scan's timeline (who and
# when, never the text).
@app.get("/v1/upload-scans/{scan_id}/files/{scan_file_id}/document", response_model=None)
def get_file_document(scan_id: str, scan_file_id: str, request: Request, original: bool = False,
                      style: str | None = None, actor: str = Depends(authenticate),
                      up: Uploads = Depends(uploads)) -> Any:
    scan = _scan(up, scan_id)
    chosen = _style(scan, style)  # web W34: the redaction job's style, as Preview takes it
    file = next((f for f in up.store.list_scan_files(scan_id) if f["id"] == scan_file_id), None)
    if file is None:
        raise HTTPException(404, "file_not_found")
    if original:
        named_actor(actor)
        role = actor_role(request, actor)
        if role is not None and ROLES.index(role) < ROLES.index("reviewer"):
            raise HTTPException(403, "role_required")
    settings = request.app.state.settings
    document = file_document(up.store, up.storage, scan, file, original,
                             PreviewLimits(settings.file_timeout_seconds, settings.file_memory_mb),
                             chosen)
    if original and document["sections"]:  # only when some original text was shown
        up.store.record_event(scan_id, "original_viewed", actor)
    return document


# gap T74: before the scan, one file's first place detected at the Broad level with every type
# on, as shapes, each candidate with the levels that keep it; Configure narrows it to the
# person's choices. A draft only (a started scan has its results); a reviewer's (it runs the
# model); one at a time, like /v1/scan. Nothing is stored; a detection failure is an error.
# web W97: with a PDF's or image's first page as a picture, and `original` (Show Values), recorded.
@app.post("/v1/upload-scans/{scan_id}/files/{scan_file_id}/detection-preview", response_model=None)
def post_detection_preview(scan_id: str, scan_file_id: str, request: Request, original: bool = False,
                           place: int = Query(default=0, ge=0, le=10_000),  # web W103
                           actor: str = Depends(authenticate), up: Uploads = Depends(uploads)) -> Any:
    scan = _scan(up, scan_id)
    if original:  # web W97: the original is a named reviewer's
        named_actor(actor)
    if scan["state"] != "draft":
        raise HTTPException(409, "scan_not_draft")
    file = next((f for f in up.store.list_scan_files(scan_id) if f["id"] == scan_file_id), None)
    if file is None:
        raise HTTPException(404, "file_not_found")
    if not scan_gate.acquire(blocking=False):
        raise HTTPException(429, "scanner_busy")
    settings = request.app.state.settings
    try:
        view = detection_preview(up.storage, request.app.state.pipeline, settings, up.keyring.fingerprint,
                                 scan, file, PreviewLimits(settings.file_timeout_seconds, settings.file_memory_mb),
                                 original, actor != SHARED_KEY_ACTOR, place)
        # web W97 (K6): a page shown, or a text's original, is recorded (who and when, never it)
        page = view.get("page")
        if page and page["before"] is not None:
            up.store.record_event(scan_id, "values_viewed" if original else "original_viewed", actor)
        elif original and view["unavailable_reason"] is None:
            up.store.record_event(scan_id, "original_viewed", actor)
        return view
    except ScanError as exc:  # never zero candidates for a detector that failed
        raise HTTPException(422, exc.code) from None
    finally:
        scan_gate.release()


# web W40 (K6): one page of an image or PDF as it looks, detected values painted out and
# placed, beside the page as the copy will hold it. The page shows text the scan did not
# flag, so it is the original: a named reviewer or admin, recorded on the scan's timeline
# (who and when, never the page). web W95 (K1 departure): `values=true`, a reviewer's Show
# Values, leaves the found values on the page, recorded as values_viewed instead.
@app.get("/v1/upload-scans/{scan_id}/files/{scan_file_id}/pages/{page}", response_model=None)
def get_file_page(scan_id: str, scan_file_id: str, request: Request, page: int = Path(ge=1),
                  style: str | None = None, values: bool = False, actor: str = Depends(authenticate),
                  up: Uploads = Depends(uploads)) -> Any:
    scan = _scan(up, scan_id)
    chosen = _style(scan, style)
    file = next((f for f in up.store.list_scan_files(scan_id) if f["id"] == scan_file_id), None)
    if file is None:
        raise HTTPException(404, "file_not_found")
    named_actor(actor)
    role = actor_role(request, actor)
    if role is not None and ROLES.index(role) < ROLES.index("reviewer"):
        raise HTTPException(403, "role_required")
    settings = request.app.state.settings
    view = page_view(up.store, up.storage, scan, file, page,
                     PreviewLimits(settings.file_timeout_seconds, settings.file_memory_mb), chosen,
                     values)
    if view["unavailable_reason"] is None:  # only when a page was shown
        up.store.record_event(scan_id, "values_viewed" if values else "original_viewed", actor)
    return view


class TypeDecision(BaseModel):
    decision: Literal["redact", "keep"]
    style: str | None = None
    reason: str | None = Field(default=None, max_length=500)


class FindingDecision(BaseModel):
    decision: Literal["redact", "keep"] | None  # None: follow the type rule again
    style: str | None = None
    reason: str | None = Field(default=None, max_length=500)


def _check_style(style: str | None, up: Uploads | None = None) -> None:
    if style in PLANNED_STYLES:  # gap T43: named in the spec, not built
        raise HTTPException(422, "style_not_implemented")
    if style is not None and style not in STYLES:
        raise HTTPException(422, "unknown_style")
    # gap T26a: hash and pseudonymize need PII_PSEUDONYM_KEY_FILE.
    if up is not None and style in KEYED_STYLES and not up.redactions.pseudonym_key:
        raise HTTPException(409, "pseudonym_key_not_configured")
    # gap T26c: tokenize needs the vault (PII_VAULT_KEY_FILE, _URL, _RETENTION_DAYS).
    if up is not None and style in VAULT_STYLES and up.redactions.vault is None:
        raise HTTPException(409, "vault_not_configured")


@app.put("/v1/upload-scans/{scan_id}/decisions/types/{entity}", response_model=None)
def put_type_decision(scan_id: str, entity: str, body: TypeDecision,
                      actor: str = Depends(named_actor), up: Uploads = Depends(uploads)) -> Any:
    _scan(up, scan_id)
    if not is_data_type(entity):
        raise HTTPException(422, "unknown_data_type")
    _check_style(body.style, up)
    try:
        up.store.set_type_decision(scan_id, entity, body.decision, body.style, body.reason,
                                   actor)
    except StoreError as exc:
        raise HTTPException(422 if exc.code == "keep_reason_required" else 409,
                            exc.code) from None
    return {"entity": entity, "decision": body.decision}


@app.delete("/v1/upload-scans/{scan_id}/decisions/types/{entity}", response_model=None)
def delete_type_decision(scan_id: str, entity: str, actor: str = Depends(named_actor),
                         up: Uploads = Depends(uploads)) -> Any:
    _scan(up, scan_id)
    up.store.clear_type_decision(scan_id, entity, actor)
    return {"entity": entity, "decision": None}


@app.put("/v1/upload-scans/{scan_id}/decisions/findings/{occurrence_id}", response_model=None)
def put_finding_decision(scan_id: str, occurrence_id: str, body: FindingDecision,
                         actor: str = Depends(named_actor), up: Uploads = Depends(uploads)) -> Any:
    if up.store.occurrence_scan_id(occurrence_id) != scan_id:
        raise HTTPException(404, "occurrence_not_found")
    _check_style(body.style, up)
    try:
        up.store.set_occurrence_decision(occurrence_id, body.decision, body.style,
                                         body.reason, actor)
    except StoreError as exc:
        raise HTTPException(422 if exc.code == "keep_reason_required" else 409,
                            exc.code) from None
    return {"occurrence_id": occurrence_id, "decision": body.decision}


class RedactionStyleBody(BaseModel):
    style: str
    style_options: StyleOptionsBody = Field(default_factory=StyleOptionsBody)
    type_styles: dict[str, str] = Field(default_factory=dict)  # review of PR #9


# web W32 (K19): detection and redaction are separate; the redaction job sets the style
@app.put("/v1/upload-scans/{scan_id}/redaction-style", response_model=None)
def put_redaction_style(scan_id: str, body: RedactionStyleBody, actor: str = Depends(named_actor),
                        up: Uploads = Depends(uploads)) -> Any:
    _scan(up, scan_id)
    _check_style(body.style, up)
    _check_type_styles(body.type_styles, up)
    try:
        up.store.set_redaction_style(scan_id, body.style, body.style_options.model_dump(),
                                     body.type_styles, actor)
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return _scan_view(up.store.get_scan(scan_id))


class Approval(BaseModel):
    style: str
    hashes: dict[str, str]  # from the preview the reviewer saw
    confirm: Literal[True]  # the "I have reviewed..." checkbox


@app.post("/v1/upload-scans/{scan_id}/approve", status_code=202, response_model=None)
def approve(scan_id: str, body: Approval, actor: str = Depends(named_actor),
            up: Uploads = Depends(uploads)) -> Any:
    """Approve and Redact (ui eng D17): runs exactly the previewed snapshot, or
    409 approval_stale naming what changed ("Preview again")."""
    _scan(up, scan_id)
    _check_style(body.style, up)
    removals = {f["id"]: f["removals"] or [] for f in up.store.list_scan_files(scan_id)}
    try:
        run_id = up.redactions.approve(scan_id, actor, body.style, body.hashes, removals)
    except ApprovalStale as exc:
        raise HTTPException(409, {"code": "approval_stale", "changed": exc.dimensions}) from None
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return {"run_id": run_id, "state": "queued"}


# --- scheduled-scan suppressions (gap E5) ----------------------------------------
# A reviewer marks a finding of a scheduled source a false positive: it is left
# out of alerts not yet sent and shown as suppressed in the inventory report
# (which lists finding ids). Detection and the asset's tier do not change.
# Setting or lifting one needs a named key; both are kept in a history.

def job_store(request: Request) -> Store:
    store = getattr(request.app.state, "store", None)
    if store is None:
        raise HTTPException(503, "store_not_configured")
    return cast(Store, store)


class Suppression(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


def _suppression(row: dict[str, Any]) -> dict[str, Any]:
    return {"finding_id": row["finding_id"], "reason": row["reason"],
            "suppressed_by": row["actor"], "suppressed_ms": row["created_ms"]}


@app.put("/v1/findings/{finding_id}/suppression", response_model=None)
def suppress_finding(finding_id: str, body: Suppression, actor: str = Depends(named_actor),
                     store: Store = Depends(job_store)) -> Any:
    """Idempotent: repeating it keeps the first reviewer, reason and time."""
    try:
        return _suppression(store.suppress_finding(finding_id, body.reason, actor))
    except StoreError as exc:
        raise _http_error(exc.code) from None


@app.delete("/v1/findings/{finding_id}/suppression", status_code=204, response_model=None)
def lift_suppression(finding_id: str, actor: str = Depends(named_actor),
                     store: Store = Depends(job_store)) -> Any:
    try:
        store.lift_suppression(finding_id, actor)
    except StoreError as exc:
        raise _http_error(exc.code) from None


# --- source owners (web W61) ---------------------------------------------------------
# Who answers for a scheduled source. Admin only (a write not in REVIEWER_WRITES) and a named
# key (audited: who and when); from a browser, the proxy's X-PII-CSRF and the session's CSRF
# value apply as to every write. Keyed by the source's name, so a saved source can have one
# before its first run. The owner text is never logged.

class SourceOwner(BaseModel):
    owner: str = Field(min_length=1, max_length=OWNER_MAX)


@app.put("/v1/sources/{name}/owner", response_model=None)
def set_source_owner(name: str, body: SourceOwner, actor: str = Depends(named_actor),
                     store: Store = Depends(job_store)) -> Any:
    try:
        row = store.set_source_owner(name, body.owner, actor)
    except StoreError as exc:
        raise HTTPException(404 if exc.code == "source_not_found" else 422, exc.code) from None
    return {"source": row["name"], "owner": row["owner"], "set_by": row["set_by"],
            "set_ms": row["set_ms"]}


# --- applications and a source's business context (web W119) ----------------------------
# Any role reads applications; an admin writes them and a source's context (writes not in
# REVIEWER_WRITES), with a named key (who and when are kept, each change a source event). The
# texts are shown and exported, never logged.

class ApplicationBody(BaseModel):
    name: str = Field(min_length=1, max_length=OWNER_MAX)
    organization: str | None = Field(default=None, max_length=OWNER_MAX)
    department: str | None = Field(default=None, max_length=OWNER_MAX)
    owner: str | None = Field(default=None, max_length=OWNER_MAX)


class SourceContextBody(BaseModel):
    application_id: str | None = Field(default=None, max_length=36)
    hosting: Literal["on_prem", "cloud", "this_computer"] | None = None
    residency: str | None = Field(default=None, max_length=RESIDENCY_MAX)


def _application_error(exc: StoreError) -> HTTPException:
    status = {"application_not_found": 404, "application_name_taken": 409}.get(exc.code, 422)
    return HTTPException(status, exc.code)


@app.get("/v1/applications", dependencies=[Depends(authenticate)], response_model=None)
def get_applications(store: Store = Depends(job_store)) -> Any:
    """Every application with how many sources it holds."""
    held = Counter(c["application_id"] for c in store.source_contexts().values() if c["application_id"])
    return {"applications": [{k: a[k] for k in ("id", "name", "organization", "department", "owner")}
                             | {"sources": held[a["id"]]} for a in store.applications()]}


@app.post("/v1/applications", status_code=201, response_model=None)
def create_application(body: ApplicationBody, actor: str = Depends(named_actor),
                       store: Store = Depends(job_store)) -> Any:
    try:
        return store.save_application(None, body.name, body.organization, body.department,
                                      body.owner, actor)
    except StoreError as exc:
        raise _application_error(exc) from None


@app.put("/v1/applications/{application_id}", response_model=None)
def change_application(application_id: str, body: ApplicationBody, actor: str = Depends(named_actor),
                       store: Store = Depends(job_store)) -> Any:
    try:
        return store.save_application(application_id, body.name, body.organization,
                                      body.department, body.owner, actor)
    except StoreError as exc:
        raise _application_error(exc) from None


@app.delete("/v1/applications/{application_id}", status_code=204, response_model=None)
def remove_application(application_id: str, actor: str = Depends(named_actor),
                       store: Store = Depends(job_store)) -> Response:
    if not store.delete_application(application_id, actor):
        raise HTTPException(404, "application_not_found")
    return Response(status_code=204)


@app.put("/v1/sources/{name}/context", response_model=None)
def set_source_context(name: str, body: SourceContextBody, actor: str = Depends(named_actor),
                       store: Store = Depends(job_store)) -> Any:
    try:
        row = store.set_source_context(name, body.application_id, body.hosting, body.residency, actor)
    except StoreError as exc:
        status = {"source_not_found": 404, "application_not_found": 404}.get(exc.code, 422)
        raise HTTPException(status, exc.code) from None
    return {"source": row["name"], "application_id": row["application_id"], "hosting": row["hosting"],
            "residency": row["residency"], "set_by": row["set_by"], "set_ms": row["set_ms"]}


# --- the Data Inventory (web W62) ------------------------------------------------------
# Any signed-in role reads it, as the Findings page; counts, data types and masked locators
# only. Unknown filter values are refused (422), never read as "nothing matches".

_INVENTORY_SHAPES = {*SHAPES.values(), "unknown"}
_INVENTORY_TYPES = {"table", "collection", "message", "record_file", "file", "mailbox"}


def _inventory_filters(type_: list[str], kind: str | None, shape: str | None,
                       object_type: str | None, regulation: str | None, q: str,
                       high_risk: bool, not_fully_read: bool, group: str | None,
                       groups: tuple[str, ...]) -> Filters:
    if any(not is_data_type(t) for t in type_):
        raise HTTPException(422, "inventory_unknown_type")
    if kind is not None and kind not in saved_sources.FORMS:
        raise HTTPException(422, "inventory_unknown_kind")
    if shape is not None and shape not in _INVENTORY_SHAPES:
        raise HTTPException(422, "inventory_unknown_shape")
    if object_type is not None and object_type not in _INVENTORY_TYPES:
        raise HTTPException(422, "inventory_unknown_object_type")
    if regulation is not None and regulation not in set(PACK_LABELS.values()):
        raise HTTPException(422, "inventory_unknown_regulation")
    if group is not None and group not in groups:
        raise HTTPException(422, "inventory_unknown_group")
    return Filters(types=list(dict.fromkeys(type_)), kind=kind, shape=shape,
                   object_type=object_type, regulation=regulation, q=q.strip(),
                   high_risk=high_risk, not_fully_read=not_fully_read)


@app.get("/v1/inventory", dependencies=[Depends(authenticate)], response_model=None)
def get_inventory(type_: list[str] = Query(default=[], alias="type", max_length=50),
                  kind: str | None = None, shape: str | None = None,
                  object_type: str | None = None, regulation: str | None = None,
                  q: str = Query(default="", max_length=200), high_risk: bool = False,
                  not_fully_read: bool = False, group: str | None = None,
                  application: str | None = Query(default=None, max_length=36),
                  organization: str | None = Query(default=None, max_length=OWNER_MAX),
                  department: str | None = Query(default=None, max_length=OWNER_MAX),
                  hosting: str | None = None,
                  store: Store = Depends(job_store)) -> Any:
    filters = _inventory_filters(type_, kind, shape, object_type, regulation, q, high_risk,
                                 not_fully_read, group, GROUPS)
    return inventory(store, _with_context(store, filters, application, organization, department,
                                          hosting), group)


def _with_context(store: Store, filters: Filters, application: str | None, organization: str | None,
                  department: str | None, hosting: str | None) -> Filters:
    """web W119: the business-context filters, refused when unknown (never "nothing matches")."""
    if application not in (None, "none") and application not in {a["id"] for a in store.applications()}:
        raise HTTPException(422, "inventory_unknown_application")
    if hosting is not None and hosting not in (*HOSTINGS, "not_set"):
        raise HTTPException(422, "inventory_unknown_hosting")
    return replace(filters, application=application, organization=organization or None,
                   department=department or None, hosting=hosting)


@app.get("/v1/inventory/sources/{name}", response_model=None)
def get_inventory_system(name: str, request: Request,
                         type_: list[str] = Query(default=[], alias="type", max_length=50),
                         shape: str | None = None, object_type: str | None = None,
                         regulation: str | None = None, q: str = Query(default="", max_length=200),
                         group: str | None = None, value: str | None = Query(default=None, max_length=200),
                         offset: int = Query(default=0, ge=0),
                         limit: int = Query(default=200), status: str | None = None,
                         found: Literal["yes", "no"] | None = None,
                         category: str | None = None,
                         ext: str | None = Query(default=None, max_length=11),
                         actor: str = Depends(authenticate),
                         store: Store = Depends(job_store)) -> Any:
    """One system's objects, worst first, in pages (web W114: of `limit` rows). Admins (and keys
    without a role) see a saved mail source's configured mailbox addresses instead of their
    masked tags. web W132: filtered by findings found, a category and a file extension."""
    if category is not None and category not in INVENTORY_CATEGORIES:
        raise HTTPException(422, "inventory_unknown_category")
    if ext is not None and not EXTENSION.fullmatch(ext):
        raise HTTPException(422, "inventory_unknown_extension")
    filters = _inventory_filters(type_, None, shape, object_type, regulation, q, False, False,
                                 group, OBJECT_GROUPS)
    view = system_objects(store, name, filters, group, value if group else None, offset,
                          limit=_inventory_limit(limit),
                          is_admin=actor_role(request, actor) in ("admin", None),
                          keyring=getattr(request.app.state, "keyring", None),
                          status=_inventory_status(status), found=found, category=category,
                          extension=ext)
    if view is None:
        raise HTTPException(404, "source_not_found")
    return view


def _inventory_status(status: str | None) -> str | None:  # web W115
    if status is not None and status not in STATUSES:
        raise HTTPException(422, "inventory_unknown_status")
    return status


def _inventory_limit(limit: int) -> int:
    if limit not in LIMITS:
        raise HTTPException(422, "inventory_unknown_limit")
    return limit


# web W114: the Data Objects tab, every object of the scanned systems (masked names, no value)
@app.get("/v1/inventory/objects", dependencies=[Depends(authenticate)], response_model=None)
def get_inventory_objects(q: str = Query(default="", max_length=200),
                          offset: int = Query(default=0, ge=0), limit: int = Query(default=10),
                          status: str | None = None,
                          system: str | None = Query(default=None, max_length=200),
                          object_type: str | None = None,
                          store: Store = Depends(job_store)) -> Any:
    if object_type is not None and object_type not in _INVENTORY_TYPES:
        raise HTTPException(422, "inventory_unknown_object_type")
    return all_objects(store, q.strip(), offset, _inventory_limit(limit),
                       status=_inventory_status(status), system=system, object_type=object_type)


# web W114: the uploaded files, a place of their own beside the sources (web K15)
@app.get("/v1/inventory/uploads", dependencies=[Depends(authenticate)], response_model=None)
def get_inventory_uploads(q: str = Query(default="", max_length=200),
                          offset: int = Query(default=0, ge=0), limit: int = Query(default=10),
                          found: Literal["yes", "no"] | None = None,  # web W132
                          up: Uploads = Depends(uploads)) -> Any:
    return upload_files(up.store, q.strip(), offset, _inventory_limit(limit), found)


# web W113: Choose Data's object list for one scan of a source (names masked, never a value)
@app.get("/v1/inventory/sources/{name}/objects", dependencies=[Depends(authenticate)],
         response_model=None)
def get_scan_objects(name: str, store: Store = Depends(job_store)) -> Any:
    view = scan_objects(store, name)
    if view is None:
        raise HTTPException(404, "source_not_found")
    return view


# --- web W121: a data object's elements, and a reviewer's decision on one ----------------

class ElementReviewBody(BaseModel):
    object: str = Field(min_length=1, max_length=300)
    path: str = Field(max_length=1000)  # empty: a data type within a file
    entity: str = Field(min_length=1, max_length=100)
    decision: Literal["confirmed", "rejected", "none"]
    reason: str | None = Field(default=None, max_length=500)


@app.get("/v1/inventory/sources/{name}/elements", dependencies=[Depends(authenticate)],
         response_model=None)
def get_object_elements(request: Request, name: str,
                        object_key: str = Query(alias="object", min_length=1, max_length=300),
                        store: Store = Depends(job_store)) -> Any:
    view = object_elements(store, name, object_key, request.app.state.settings.policy_path)
    if view is None:
        raise HTTPException(404, "object_not_found")
    return view


# web W134: one object's Summary or Detailed Report (CSV; never a value)
@app.get("/v1/inventory/sources/{name}/report", dependencies=[Depends(authenticate)],
         response_model=None)
def get_object_report(request: Request, name: str,
                      object_key: str = Query(alias="object", min_length=1, max_length=300),
                      level: Literal["summary", "detailed"] = "summary",
                      store: Store = Depends(job_store)) -> Response:
    report = object_report(store, name, object_key, request.app.state.settings.policy_path, level)
    if report is None:
        raise HTTPException(404, "object_not_found")
    object_name, body = report
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{name}-{object_name}").strip("-")[:120]
    return Response(body, media_type="text/csv; charset=utf-8",
                    headers=_attachment(f"{stem}-{level}.csv"))


@app.put("/v1/inventory/sources/{name}/elements/review", response_model=None)
def review_object_element(name: str, body: ElementReviewBody, actor: str = Depends(named_actor),
                          store: Store = Depends(job_store)) -> Any:
    """Confirm, reject (Not Sensitive: marks the element's findings, reason required) or clear
    a reviewer's decision on one element. The reason is returned, never logged."""
    reason = (body.reason or "").strip() or None
    if body.decision == "rejected" and reason is None:
        raise HTTPException(422, "element_reason_required")
    if not is_data_type(body.entity):
        raise HTTPException(422, "inventory_unknown_type")
    found = element_exists(store, name, body.object, body.path, body.entity)
    if found is None:
        raise HTTPException(404, "element_not_found")
    system, base = found
    try:
        row = store.review_element(name=name, kind=system["kind"], source_id=system["source_id"],
                                   object_key=base.key, asset_ids=base.asset_ids, path=body.path,
                                   entity=body.entity, decision=body.decision,
                                   reason=reason if body.decision == "rejected" else None,
                                   actor=actor)
    except StoreError as exc:
        raise HTTPException(409 if exc.code == "element_review_conflict" else 422, exc.code) from None
    if row is None:
        return {"decision": None}
    return {"decision": row["decision"], "reason": row["reason"], "by": row["actor"],
            "at_ms": row["created_ms"]}


@app.get("/v1/inventory/export", response_model=None)
def get_inventory_export(request: Request, format: Literal["csv", "xlsx"] = "csv",
                         level: Literal["systems", "objects"] = "systems",
                         system: str | None = Query(default=None, max_length=200),
                         type_: list[str] = Query(default=[], alias="type", max_length=50),
                         kind: str | None = None, shape: str | None = None,
                         object_type: str | None = None, regulation: str | None = None,
                         q: str = Query(default="", max_length=200), high_risk: bool = False,
                         not_fully_read: bool = False,
                         application: str | None = Query(default=None, max_length=36),
                         organization: str | None = Query(default=None, max_length=OWNER_MAX),
                         department: str | None = Query(default=None, max_length=OWNER_MAX),
                         hosting: str | None = None, actor: str = Depends(authenticate),
                         store: Store = Depends(job_store)) -> Response:
    """The inventory as CSV (one level) or XLSX (Systems, Objects, About), with the page's
    filters; from a system page, `system` limits it to that system's objects. Admins' files
    carry configured mailbox addresses, as their page does."""
    filters = _with_context(store, _inventory_filters(type_, kind, shape, object_type, regulation, q,
                                                      high_risk, not_fully_read, None, GROUPS),
                            application, organization, department, hosting)
    if system is not None and system_objects(store, system, Filters(), limit=0) is None:
        raise HTTPException(404, "source_not_found")
    admin = actor_role(request, actor) in ("admin", None)
    keyring = getattr(request.app.state, "keyring", None)
    stem = "data-inventory" if system is None else f"data-inventory-{system}"
    if format == "xlsx":
        body = inventory_export.export_xlsx(store, filters, system, is_admin=admin, keyring=keyring)
        return Response(body, headers=_attachment(f"{stem}.xlsx"), media_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))
    chunks = inventory_export.export_csv(store, filters, "objects" if system else level, system,
                                         is_admin=admin, keyring=keyring)
    return StreamingResponse(chunks, media_type="text/csv; charset=utf-8",
                             headers=_attachment(f"{stem}-{'objects' if system else level}.csv"))


@app.get("/v1/sources/{source}/suppressions", dependencies=[Depends(authenticate)], response_model=None)
def list_suppressions(source: str, request: Request, store: Store = Depends(job_store)) -> Any:
    """A source's suppressions (source = the job name). `orphaned` is true when
    the finding's fingerprint key is no longer in the key ring: the value can
    never match that finding again, so if it is still there it is reported as
    a new finding and needs review again. null when this API has no key ring."""
    source_id = store.source_id(source)
    if source_id is None:
        raise HTTPException(404, "source_not_found")
    keyring = request.app.state.keyring
    key_ids = None if keyring is None else {keyring.active, *keyring.retired}
    return {"suppressions": [
        {**_suppression(row._mapping), "entity": row.entity,
         "structural_path": row.structural_path, "locator": row.locator,
         "orphaned": None if key_ids is None else row.key_id not in key_ids}
        for row in store.suppressions_for_source(source_id)
    ]}


# --- data-subject lookup (gap E2) -------------------------------------------------

class Lookup(BaseModel):
    entity: str = Field(min_length=1, max_length=100)
    value: str = Field(min_length=1, max_length=500)


@app.post("/v1/lookup", response_model=None)
def lookup_value(body: Lookup, request: Request, actor: str = Depends(named_actor),
                 store: Store = Depends(job_store)) -> Any:
    """Where a value was found in scheduled sources and in upload scans still holding their
    files (TODOS.md, redesign R6). The value is fingerprinted in memory and never stored,
    logged or returned. Needs a named key: this route can tell whether a given person's
    identifier is in the estate, and every lookup is recorded (who, which data type, how
    many matches: source findings plus upload files)."""
    keyring = request.app.state.keyring
    if keyring is None:
        raise HTTPException(503, "hmac_key_unavailable")
    try:
        matches = lookup(store, keyring, body.entity, body.value)
        uploads = upload_matches(store, keyring, body.entity, body.value)
    except ScanError:
        raise HTTPException(422, "unknown_data_type") from None
    store.record_lookup(actor, body.entity, len(matches) + len(uploads))  # before the answer leaves
    # Sources and upload scans whose findings of this type predate the current normalization
    # rules and were not scanned again yet: no match there does not mean absent.
    return {"entity": body.entity, "matches": matches,
            "awaiting_rescan": sources_awaiting_rescan(store, body.entity),
            "uploads": uploads,
            "uploads_awaiting_rescan": uploads_awaiting_rescan(store, body.entity)}


class PersonIdentifier(BaseModel):
    entity: str = Field(min_length=1, max_length=100)
    value: str = Field(min_length=1, max_length=500)


class PersonLookup(BaseModel):
    identifiers: list[PersonIdentifier] = Field(min_length=1, max_length=MAX_IDENTIFIERS)


@app.post("/v1/lookup/person", response_model=None)
def lookup_person(body: PersonLookup, request: Request, actor: str = Depends(named_actor),
                  store: Store = Depends(job_store)) -> Any:
    """web W112: one person found by several identifiers, answered by place (audit/person.py).
    As /v1/lookup: admins with their own sign-in, values fingerprinted in memory and never
    stored, logged or returned; each identifier recorded (who, data type, matches) before the
    answer leaves."""
    keyring = request.app.state.keyring
    if keyring is None:
        raise HTTPException(503, "hmac_key_unavailable")
    try:
        answer, audit = person_lookup(store, keyring, [(i.entity, i.value) for i in body.identifiers])
    except ScanError:
        raise HTTPException(422, "unknown_data_type") from None
    for entity, matches in audit:
        store.record_lookup(actor, entity, matches)
    return answer


@app.get("/v1/lookups", dependencies=[Depends(named_actor)], response_model=None)
def list_lookups(limit: int = Query(default=100, ge=1, le=1000),
                 store: Store = Depends(job_store)) -> Any:
    """The lookup audit trail, newest first."""
    return {"lookups": [
        {"actor": row.actor, "entity": row.entity, "matches": row.matches,
         "looked_up_ms": row.created_ms} for row in store.lookup_history(limit)]}


# --- the tokenize vault (gap T26c; docs/designs/tokenize-vault.md) ----------------

class Detokenize(BaseModel):
    token: str = Field(min_length=1, max_length=40)
    reason: str = Field(min_length=1, max_length=500)


@app.post("/v1/detokenize", response_model=None)
def detokenize(body: Detokenize, request: Request, actor: str = Depends(named_actor)) -> Any:
    """The value behind one token, for someone with the `detokenize` permission (a key
    in PII_API_KEYS_FILE that lists it; no role implies it). One token per request, with
    a reason; every request is audited before anything is returned, and rate limited.
    The value is in this response only: never logged or stored elsewhere."""
    vault = _vault(request)
    if vault is None:
        raise HTTPException(409, "vault_not_configured")
    if "detokenize" not in request.app.state.api_permissions.get(actor, frozenset()):
        raise HTTPException(403, "permission_required")
    try:
        value = vault.detokenize(body.token, actor, body.reason)
    except VaultError as exc:
        status = {"rate_limited": 429, "reason_required": 422,
                  "token_not_found": 404, "token_unreadable": 404}.get(exc.code, 503)
        raise HTTPException(status, exc.code) from None
    return {"token": body.token, "value": value}


class VaultErase(BaseModel):
    entity: str = Field(min_length=1, max_length=100)
    value: str = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=1, max_length=500)


@app.post("/v1/vault/erase", response_model=None)
def vault_erase(body: VaultErase, request: Request, actor: str = Depends(named_actor)) -> Any:
    """A data subject's erasure: delete the vault row for this value, so every token
    for it resolves to nothing. Admin; audited; the value is never stored or logged."""
    vault = _vault(request)
    if vault is None:
        raise HTTPException(409, "vault_not_configured")
    if not is_data_type(body.entity):
        raise HTTPException(422, "unknown_data_type")
    try:
        erased = vault.erase(body.entity, body.value, actor, body.reason)
    except VaultError as exc:
        raise HTTPException(422 if exc.code == "reason_required" else 503, exc.code) from None
    return {"entity": body.entity, "erased": erased}


# --- browser sign-in (TODOS.md "Real browser login") -------------------------------

_sign_in_lock = threading.Lock()


class SignIn(BaseModel):
    api_key: str = Field(min_length=1, max_length=500)


@app.post("/v1/session", response_model=None)
def sign_in(body: SignIn, request: Request, response: Response,
            store: Store = Depends(job_store)) -> Any:
    """Sign in with your own API key. Sets the session cookie and returns the
    CSRF value to send as X-PII-Session-CSRF on every write. A new session is
    made each time; the key is checked and then forgotten. Too many wrong
    keys in a minute and sign-in is refused (429) until the minute has passed."""
    buckets = request.app.state.sign_in_failures
    client = request.client.host if request.client else "unknown"
    with _sign_in_lock:
        now = time.monotonic()
        for name in list(buckets):
            bucket = buckets[name]
            while bucket and now - bucket[0] > SIGN_IN_WINDOW_S:
                bucket.popleft()
            if not bucket and name != "*":
                del buckets[name]  # forget quiet clients
        for name, limit in ((client, SIGN_IN_FAILURES), ("*", SIGN_IN_FAILURES_TOTAL)):
            bucket = buckets.get(name)
            if bucket and len(bucket) >= limit:
                wait = int(SIGN_IN_WINDOW_S - (now - bucket[0])) + 1
                raise HTTPException(429, "too_many_sign_in_attempts",
                                    headers={"Retry-After": str(wait)})
    try:
        actor = _key_actor(request, body.api_key)
    except HTTPException as exc:
        if exc.status_code == 401:
            with _sign_in_lock:
                stamp = time.monotonic()
                buckets.setdefault(client, deque()).append(stamp)
                buckets["*"].append(stamp)
        raise
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    key_digest = hashlib.sha256(body.api_key.encode("utf-8")).hexdigest()
    expires_ms = store.create_session(_token_hash(token), actor, csrf, SESSION_TTL_MS, key_digest)
    # Behind a proxy that ends TLS the API sees http: PII_SESSION_COOKIE_SECURE=1
    # marks the cookie Secure anyway.
    secure = request.url.scheme == "https" or os.getenv("PII_SESSION_COOKIE_SECURE") == "1"
    response.set_cookie(
        SESSION_COOKIE, token, max_age=SESSION_TTL_MS // 1000, path="/", httponly=True,
        samesite="strict", secure=secure)
    return {"actor": actor, "role": actor_role(request, actor), "signed_in_with": "session",
            "csrf": csrf, "expires_ms": expires_ms}


@app.get("/v1/session", response_model=None)
def current_session(request: Request, actor: str = Depends(authenticate),
                    x_api_key: str | None = Header(default=None)) -> Any:
    """Who is signed in. With a session: its CSRF value and expiry, so a page
    that was reloaded can keep working."""
    row = None if x_api_key is not None else _session(request)
    if row is None:
        return {"actor": actor, "role": actor_role(request, actor), "signed_in_with": "api_key",
                "csrf": None, "expires_ms": None}
    return {"actor": actor, "role": actor_role(request, actor), "signed_in_with": "session",
            "csrf": row.csrf, "expires_ms": row.expires_ms}


@app.delete("/v1/session", status_code=204, response_model=None)
def sign_out(request: Request, response: Response, _actor: str = Depends(authenticate),
             store: Store = Depends(job_store)) -> Any:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        store.delete_session(_token_hash(token))
    response.delete_cookie(SESSION_COOKIE, path="/")


# --- saved policies (PRD C1, C8) ----------------------------------------------------
# A policy is a named starting point for Configure Detection: the data types
# that are on, the confidence level, the default style, its options and any
# per-type styles. Applying one only fills in the new scan's choices; the scan
# still stores its own configuration when it starts.

class PolicyBody(ScanConfig):
    name: str = Field(min_length=1, max_length=100)
    data_types: list[str] = Field(min_length=1)  # always the full selection
    overrides: dict[str, str] = Field(default_factory=dict)  # data type -> style
    # A policy's per-type styles are its `overrides`; a scan started from it sends them
    # as type_styles. Not stored twice.
    type_styles: dict[str, str] = Field(default_factory=dict, exclude=True)


def _policy_view(row: dict[str, Any]) -> dict[str, Any]:
    return {"id": row["id"], "name": row["name"], "created_by": row["created_by"],
            "created_ms": row["created_ms"], "updated_by": row["updated_by"],
            "updated_ms": row["updated_ms"], **row["config"]}


def _checked_policy(body: PolicyBody) -> tuple[str, dict[str, Any]]:
    """The policy's name and the configuration it stores, checked as a scan's would be."""
    name = body.name.strip()
    if not name:
        raise HTTPException(422, "policy_name_required")
    _check_scan_config(body)
    if not all(is_data_type(e) for e in body.overrides) \
            or not set(body.overrides.values()) <= set(STYLES):
        raise HTTPException(422, "unknown_style")
    return name, body.model_dump(exclude={"name"})


@app.get("/v1/policies", dependencies=[Depends(authenticate)], response_model=None)
def list_policies(store: Store = Depends(job_store)) -> Any:
    return {"policies": [_policy_view(row) for row in store.list_policies()]}


@app.post("/v1/policies", status_code=201, response_model=None)
def save_policy(body: PolicyBody, actor: str = Depends(authenticate),
                store: Store = Depends(job_store)) -> Any:
    name, config = _checked_policy(body)
    try:
        return _policy_view(store.create_policy(name, config, actor))
    except StoreError as exc:
        raise _http_error(exc.code) from None


@app.put("/v1/policies/{policy_id}", response_model=None)
def update_policy(policy_id: str, body: PolicyBody, actor: str = Depends(authenticate),
                  store: Store = Depends(job_store)) -> Any:
    """web W50: a policy edited in place: its name and everything it holds are replaced.
    Scans that started from it keep their own configuration."""
    name, config = _checked_policy(body)
    try:
        return _policy_view(store.update_policy(policy_id, name, config, actor))
    except StoreError as exc:
        raise _http_error(exc.code) from None


@app.delete("/v1/policies/{policy_id}", status_code=204, dependencies=[Depends(authenticate)], response_model=None)
def delete_policy(policy_id: str, store: Store = Depends(job_store)) -> Any:
    try:
        store.delete_policy(policy_id)
    except StoreError as exc:
        raise _http_error(exc.code) from None


# --- custom data types (PRD C2 "custom") --------------------------------------------
# A person adds a named pattern from Configure Detection; a scan that switches
# it on copies its definition (start_upload_scan). The pattern is a regular
# expression typed in a browser, so:
#   - adding or deleting one needs a named key, and records who added it;
#   - lengths are capped and the expression must compile (dictionary.Entry);
#   - at scan time every match runs under a time limit, so a slow expression
#     fails that file explicitly (dictionary_timeout) instead of hanging it;
#   - patterns are returned to signed-in people, and never logged.

class PatternBody(BaseModel):
    """How a custom type is found: dictionary.Entry without its entity."""
    model_config = ConfigDict(extra="forbid")

    pattern: str = Field(min_length=1, max_length=500)
    label_regex: str | None = Field(default=None, min_length=1, max_length=200)
    validator: Literal["none", "luhn", "verhoeff", "mod36"] = "none"
    window: int = Field(default=40, ge=1, le=200)


class CustomTypeEdit(PatternBody):
    """web W50: what an edit may change. The name stays (the entity is made from it)."""
    description: str = Field(default="", max_length=200)


class CustomTypeBody(CustomTypeEdit):
    name: str = Field(min_length=1, max_length=60)


# web W51: trying a pattern on sample text before saving it
TRY_TEXT_MAX = 5000
TRY_MATCHES_MAX = 100


class PatternTryBody(PatternBody):
    text: str = Field(min_length=1, max_length=TRY_TEXT_MAX)


def _definition(entity: str, body: PatternBody) -> dict[str, Any]:
    """A custom type's definition, its expressions compiled (422 when one does not)."""
    definition = {"entity": entity, "pattern": body.pattern, "label_regex": body.label_regex,
                  "validator": body.validator, "window": body.window}
    try:
        custom_detector({"custom_types": [definition]})
    except DictionaryError:
        raise HTTPException(422, "custom_type_pattern_invalid") from None
    return definition


def _custom_type_view(row: dict[str, Any]) -> dict[str, Any]:
    definition = row["definition"]
    return {"id": row["id"], "entity": row["entity"], "name": row["name"],
            "description": row["description"], "pattern": definition["pattern"],
            "label_regex": definition["label_regex"], "validator": definition["validator"],
            "window": definition["window"], "created_by": row["created_by"],
            "created_ms": row["created_ms"], "updated_by": row["updated_by"],
            "updated_ms": row["updated_ms"]}


@app.get("/v1/custom-types", dependencies=[Depends(authenticate)], response_model=None)
def list_custom_types(store: Store = Depends(job_store)) -> Any:
    return {"custom_types": [_custom_type_view(row) for row in store.list_custom_types()]}


@app.post("/v1/custom-types", status_code=201, response_model=None)
def add_custom_type(body: CustomTypeBody, actor: str = Depends(named_actor),
                    store: Store = Depends(job_store)) -> Any:
    name = " ".join(body.name.split())
    entity = "CUSTOM_" + re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")[:40].strip("_")
    if not CUSTOM_ENTITY.match(entity):
        raise HTTPException(422, "custom_type_name_invalid")
    definition = _definition(entity, body)
    try:
        row = store.create_custom_type(entity, name, body.description.strip(), definition, actor)
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return _custom_type_view(row)


@app.put("/v1/custom-types/{custom_type_id}", response_model=None)
def update_custom_type(custom_type_id: str, body: CustomTypeEdit,
                       actor: str = Depends(named_actor), store: Store = Depends(job_store)) -> Any:
    """web W50: edited in place. Scans that already started keep the definition they copied;
    the next scan that switches it on copies this one."""
    existing = store.custom_type(custom_type_id)
    if existing is None:
        raise _http_error("custom_type_not_found")
    definition = _definition(existing["entity"], body)
    try:
        row = store.update_custom_type(custom_type_id, body.description.strip(), definition, actor)
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return _custom_type_view(row)


@app.post("/v1/custom-types/try", response_model=None, dependencies=[Depends(named_actor)])
def try_custom_type(body: PatternTryBody) -> Any:
    """web W51: where a pattern finds something in sample text a person typed, before it is
    saved: the scan's own detector (label, check, time limit), positions only. The text is
    the person's own and is never stored or logged; no value is returned. Positions are
    Python character offsets (code points)."""
    detector = custom_detector({"custom_types": [_definition("CUSTOM_TRY", body)]})
    assert detector is not None  # one definition was given
    try:
        found = detector.detect(Segment(id="try", text=body.text, method="text",
                                        anchor=Anchor(path="try")))
    except ScanError:
        raise HTTPException(422, "custom_type_pattern_too_slow") from None
    return {"matches": [{"start": d.start, "end": d.end} for d in found[:TRY_MATCHES_MAX]],
            "more": len(found) > TRY_MATCHES_MAX}


@app.delete("/v1/custom-types/{custom_type_id}", status_code=204,
            dependencies=[Depends(named_actor)], response_model=None)
def delete_custom_type(custom_type_id: str, store: Store = Depends(job_store)) -> Any:
    """Scans that already started keep the definition they copied."""
    try:
        store.delete_custom_type(custom_type_id)
    except StoreError as exc:
        raise _http_error(exc.code) from None
