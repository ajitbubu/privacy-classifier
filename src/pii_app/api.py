import errno
import hashlib
import json
import os
import secrets
import shutil
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Literal
from urllib.parse import quote, unquote

from fastapi import Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from .catalog import DATA_TYPES, build_catalog
from .connectors.base import mask_locator
from .extract import (
    ALLOWED,
    MAX_BYTES,
    MAX_CHARS,
    MAX_PAGES,
    MAX_PIXELS,
    STREAM_MAX_BYTES,
    STREAMED,
    UPLOAD_MAX_BYTES,
    max_file_bytes,
    validate_filename,
)
from .keys import KeyRing, api_key_actor, load_api_keys, load_keyring
from .pipeline import Pipeline
from .preview import PreviewLimits, build_preview
from .providers import build_extra_detectors, build_model_detector, build_ocr_engine
from .redact import LARGE_WRITERS, STYLES, RedactionError, redactable_extensions
from .redaction_service import MAX_REDACT_BYTES, RedactionService
from .results import results
from .retention import delete_scan_files
from .schema import ScanError, ScanResult
from .settings import load_settings
from .storage import EncryptedStorage, StorageError, load_key
from .store import ApprovalStale, Store, StoreError, UploadedFile

scan_gate = threading.Lock()


SHARED_KEY_ACTOR = "shared-key"


def authenticate(request: Request, x_api_key: str | None = Header(default=None)) -> str:
    """Return the calling actor. With PII_API_KEYS_FILE, each key names a person;
    otherwise the single PII_API_KEY authenticates as the anonymous shared-key
    actor, which audited actions (tags, suppressions) must reject."""
    api_keys = getattr(request.app.state, "api_keys", None)
    if api_keys is not None:
        actor = api_key_actor(api_keys, x_api_key)
        if actor is None:
            raise HTTPException(401, "unauthorized")
        return actor

    expected = os.getenv("PII_API_KEY", "")

    if len(expected) < 32:
        raise HTTPException(503, "server_api_key_not_configured")

    if not x_api_key or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(401, "unauthorized")
    return SHARED_KEY_ACTOR


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    keys_file = os.getenv("PII_API_KEYS_FILE")
    app.state.api_keys = load_api_keys(keys_file) if keys_file else None
    app.state.pipeline = Pipeline(
        model_detector=build_model_detector(settings),
        model_revision=settings.model_revision,
        extra_detectors=build_extra_detectors(settings),
        ocr_engine=build_ocr_engine(settings),
    )
    app.state.settings = settings
    app.state.uploads = _build_uploads(settings, app.state.pipeline)
    yield
    if app.state.uploads is not None:
        app.state.uploads.store.close()


app = FastAPI(
    title="Local PII Classifier",
    version="0.2.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def private_responses(request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


UI_ROUTES = "/v1/upload-scans"


@app.middleware("http")
async def require_csrf_header(request, call_next):
    """UI write routes need X-PII-CSRF: 1, which a cross-site page cannot send
    without a CORS preflight this API never answers. The local proxy checks it
    too (web/src/proxyGuard.ts); this is the second layer (eng D5, outside #9)."""
    if (request.method not in ("GET", "HEAD", "OPTIONS")
            and request.url.path.startswith(UI_ROUTES)
            and request.headers.get("x-pii-csrf") != "1"):
        return JSONResponse({"detail": "csrf_header_required"}, status_code=403)
    return await call_next(request)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "deployment": "development_local_only",
        "provider": getattr(app.state, "settings", None)
        and app.state.settings.provider,
    }


@app.get("/v1/catalog", dependencies=[Depends(authenticate)])
def get_catalog():
    """Data types, display groups and regulation packs for the Configure screen."""
    return build_catalog()


@app.get("/v1/limits", dependencies=[Depends(authenticate)])
def get_limits():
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
        "max_redact_bytes": MAX_REDACT_BYTES,
        # ...except these, redacted at any accepted size (streamed).
        "large_redactable_extensions": sorted(LARGE_WRITERS),
        "max_pdf_pages": MAX_PAGES,
        "max_extracted_chars": MAX_CHARS,
        "max_image_pixels": MAX_PIXELS,
        "accepted_extensions": sorted(ALLOWED),
        "redactable_extensions": redactable_extensions(),
    }


def run_scan(data: bytes, filename: str):
    if not scan_gate.acquire(blocking=False):
        raise HTTPException(429, "scanner_busy")

    settings = app.state.settings
    try:
        return app.state.pipeline.scan(
            data,
            filename,
            ocr=settings.ocr,
            force_pdf_ocr=settings.force_pdf_ocr,
            ocr_lang=settings.ocr_lang,
        )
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
async def create_scan(file: UploadFile = File(...)):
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


def _build_uploads(settings, pipeline: Pipeline) -> Uploads | None:
    store_url = os.getenv("PII_STORE_URL")
    if not (settings.data_dir and store_url):
        return None
    store = Store(store_url)
    storage = EncryptedStorage(settings.data_dir, load_key(settings.storage_key_file))
    return Uploads(store, storage, load_keyring(os.getenv("PII_HMAC_KEYRING")),
                   RedactionService(store, storage, pipeline))


def uploads(request: Request) -> Uploads:
    configured = getattr(request.app.state, "uploads", None)
    if configured is None:
        raise HTTPException(503, "upload_scans_not_configured")
    return configured


_NOT_FOUND = {"scan_not_found", "occurrence_not_found", "output_not_found",
              "no_redacted_outputs", "file_not_found", "storage_object_missing"}


def _http_error(code: str) -> HTTPException:
    return HTTPException(404 if code in _NOT_FOUND else 409, code)


def _scan(up: Uploads, scan_id: str) -> dict:
    scan = up.store.get_scan(scan_id)
    if scan is None:
        raise HTTPException(404, "scan_not_found")
    return scan


_SCAN_FIELDS = ("id", "name", "state", "control", "created_by", "created_ms", "started_ms",
                "finished_ms", "expires_ms", "files_total", "files_state", "error_code", "config")
_FILE_FIELDS = ("id", "ordinal", "extension", "size_bytes", "stage", "coverage",
                "coverage_reasons", "error_code", "findings_count", "started_ms", "finished_ms")


def _file_view(file: dict) -> dict:
    return {"name": file["display_name"], **{k: file[k] for k in _FILE_FIELDS}}


def _scan_view(scan: dict, files: list[dict] | None = None) -> dict:
    view = {k: scan[k] for k in _SCAN_FIELDS}
    if files is not None:
        view["files"] = [_file_view(f) for f in files]
    return view


class NewScan(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class ScanConfig(BaseModel):
    pack: str
    data_types: list[str] | None = None  # None: the pack's own types
    mode: Literal["strict", "balanced"] = "balanced"
    style: str = "label"


class Control(BaseModel):
    action: Literal["pause", "resume", "stop"]


@app.post("/v1/upload-scans", status_code=201)
def create_upload_scan(body: NewScan, actor: str = Depends(authenticate),
                       up: Uploads = Depends(uploads)):
    scan_id = up.store.create_draft_scan(body.name.strip(), actor,
                                         retention_days=app.state.settings.retention_days)
    return _scan_view(up.store.get_scan(scan_id), [])


SCAN_LIST_LIMIT = 200  # newest first; "truncated" says when older scans were left out


@app.get("/v1/upload-scans", dependencies=[Depends(authenticate)])
def list_upload_scans(up: Uploads = Depends(uploads)):
    scans = up.store.list_scans(limit=SCAN_LIST_LIMIT + 1)
    truncated = len(scans) > SCAN_LIST_LIMIT
    scans = scans[:SCAN_LIST_LIMIT]
    progress = up.store.scan_progress([scan["id"] for scan in scans])
    empty = {"files_finished": 0, "findings": 0}
    return {"scans": [{**_scan_view(scan), "progress": progress.get(scan["id"], empty)}
                      for scan in scans],
            "truncated": truncated}


WORKER_STALE_MS = 30_000  # the UI banner shows after this long without a heartbeat


@app.get("/v1/health", dependencies=[Depends(authenticate)])
def get_health(request: Request):
    """API and worker status for the system banner (design 2B). The worker writes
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


@app.delete("/v1/upload-scans/{scan_id}/files", dependencies=[Depends(authenticate)])
def delete_upload_scan_files(scan_id: str, up: Uploads = Depends(uploads)):
    """"Delete Scan Files Now" (eng D23): only when idle; 409 scan_busy while the
    scan is running or pausing or a redaction is queued or running."""
    try:
        delete_scan_files(up.store, up.storage, scan_id, "user_request")
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return _scan_view(up.store.get_scan(scan_id), up.store.list_scan_files(scan_id))


@app.get("/v1/upload-scans/{scan_id}", dependencies=[Depends(authenticate)])
def get_upload_scan(scan_id: str, up: Uploads = Depends(uploads)):
    return _scan_view(_scan(up, scan_id), up.store.list_scan_files(scan_id))


@app.put("/v1/upload-scans/{scan_id}/files", status_code=201,
         dependencies=[Depends(authenticate)])
async def upload_file(scan_id: str, request: Request,
                      x_file_name: str = Header(...), content_length: int = Header(...),
                      up: Uploads = Depends(uploads)):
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
    await run_in_threadpool(_admit_upload, up, scan_id, content_length)

    received = 0
    pending = bytearray()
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
    return await run_in_threadpool(_register_upload, up, scan_id, name, extension, writer.result)


UPLOAD_WRITE_BYTES = 1024 * 1024  # bytes handed to the threadpool per write


def _admit_upload(up: Uploads, scan_id: str, content_length: int) -> None:
    if _scan(up, scan_id)["state"] != "draft":
        raise HTTPException(409, "scan_not_draft")
    used = sum(f["size_bytes"] for f in up.store.list_scan_files(scan_id))
    if used + content_length > UPLOAD_MAX_BYTES:
        raise HTTPException(413, "upload_size_limit")
    if shutil.disk_usage(up.storage.root).free < content_length + FREE_DISK_MARGIN:
        raise HTTPException(507, "storage_full")


def _register_upload(up: Uploads, scan_id: str, name: str, extension: str, stored) -> dict:
    # Mask the stem only: "a@example.com.txt" is itself an email address, and
    # masking it whole would drop the extension the download needs.
    display_name = mask_locator(name[:-len(extension)], up.keyring.fingerprint) + extension
    try:
        file_id = up.store.add_scan_file(scan_id, UploadedFile(
            display_name=display_name, extension=extension, size_bytes=stored.size_bytes,
            content_sha256=stored.sha256, storage_key=stored.storage_key))
    except StoreError as exc:
        up.storage.delete(stored.storage_key)  # nothing points at it
        if exc.code == "upload_size_limit":  # a concurrent upload took the room
            raise HTTPException(413, exc.code) from None
        raise _http_error(exc.code) from None
    file = next(f for f in up.store.list_scan_files(scan_id) if f["id"] == file_id)
    return _file_view(file)


@app.delete("/v1/upload-scans/{scan_id}/files/{scan_file_id}",
            dependencies=[Depends(authenticate)])
def remove_draft_file(scan_id: str, scan_file_id: str, up: Uploads = Depends(uploads)):
    """Upload screen's Remove: drafts only; the encrypted object goes too."""
    try:
        key = up.store.remove_draft_file(scan_id, scan_file_id)
    except StoreError as exc:
        raise _http_error(exc.code) from None
    up.storage.delete(key)
    return _scan_view(up.store.get_scan(scan_id), up.store.list_scan_files(scan_id))


@app.post("/v1/upload-scans/{scan_id}/start", dependencies=[Depends(authenticate)])
def start_upload_scan(scan_id: str, body: ScanConfig, up: Uploads = Depends(uploads)):
    packs = {pack["id"] for pack in build_catalog()["packs"]}
    if body.pack not in packs:
        raise HTTPException(422, "unknown_pack")
    if body.data_types is not None and (not body.data_types
                                        or not set(body.data_types) <= set(DATA_TYPES)):
        raise HTTPException(422, "unknown_data_type")
    if body.style not in STYLES:
        raise HTTPException(422, "unknown_style")
    config = body.model_dump()
    config_hash = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    try:
        up.store.queue_scan(scan_id, config, config_hash)
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return _scan_view(up.store.get_scan(scan_id), up.store.list_scan_files(scan_id))


@app.post("/v1/upload-scans/{scan_id}/control", dependencies=[Depends(authenticate)])
def control_upload_scan(scan_id: str, body: Control, up: Uploads = Depends(uploads)):
    try:
        up.store.request_control(scan_id, body.action)
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return _scan_view(up.store.get_scan(scan_id))


@app.get("/v1/upload-scans/{scan_id}/results", dependencies=[Depends(authenticate)])
def get_results(scan_id: str, up: Uploads = Depends(uploads)):
    """Scan Results counts: coverage, detected = redacted + not redacted +
    awaiting (totals, per type, per file), reasons, and the redaction run."""
    _scan(up, scan_id)
    return results(up.store, scan_id)


class Rescan(BaseModel):
    mode: Literal["strict", "balanced"] | None = None


@app.post("/v1/upload-scans/{scan_id}/rescan", dependencies=[Depends(authenticate)])
def rescan_upload_scan(scan_id: str, body: Rescan, up: Uploads = Depends(uploads)):
    """Scan the same files again, e.g. "Scan Again with Strict Off" (design 2A).
    Decisions carry over to findings at the same position."""
    scan = _scan(up, scan_id)
    config = {**scan["config"], **({"mode": body.mode} if body.mode else {})}
    config_hash = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    try:
        up.store.requeue_scan(scan_id, config, config_hash)
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return _scan_view(up.store.get_scan(scan_id))


# --- redacted outputs (eng D26: latest completed run only) ----------------------------

@app.get("/v1/upload-scans/{scan_id}/redactions", dependencies=[Depends(authenticate)])
def get_redactions(scan_id: str, up: Uploads = Depends(uploads)):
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


def _attachment(name: str) -> dict:
    return {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"}


@app.get("/v1/upload-scans/{scan_id}/redactions/files/{scan_file_id}",
         dependencies=[Depends(authenticate)])
def download_redacted_file(scan_id: str, scan_file_id: str, up: Uploads = Depends(uploads)):
    try:
        name, chunks = up.redactions.open_output(scan_id, scan_file_id)
    except RedactionError as exc:
        raise _http_error(exc.code) from None
    return StreamingResponse(chunks, media_type="application/octet-stream",
                             headers=_attachment(f"redacted-{name}"))


@app.get("/v1/upload-scans/{scan_id}/redactions/archive", dependencies=[Depends(authenticate)])
def download_redacted_archive(scan_id: str, up: Uploads = Depends(uploads)):
    try:
        stream = up.redactions.stream_zip(scan_id)
    except RedactionError as exc:
        raise _http_error(exc.code) from None
    return StreamingResponse(stream, media_type="application/zip",
                             headers=_attachment("redacted-files.zip"))


# --- review and approval (eng D4, D13, D17, D22, D27; design 3C/3D) -----------------
#
# Decisions and approvals are audited ("Approved by <person>"), so they need a
# named key from PII_API_KEYS_FILE; the anonymous shared key gets 403.

def named_actor(actor: str = Depends(authenticate)) -> str:
    if actor == SHARED_KEY_ACTOR:
        raise HTTPException(403, "named_actor_required")
    return actor


def _style(scan: dict, style: str | None) -> str:
    chosen = style or scan["config"].get("style") or "label"
    if chosen not in STYLES:
        raise HTTPException(422, "unknown_style")
    return chosen


@app.get("/v1/upload-scans/{scan_id}/preview", dependencies=[Depends(authenticate)])
def get_preview(scan_id: str, request: Request, page: int = Query(1, ge=1),
                style: str | None = None, up: Uploads = Depends(uploads)):
    """One page (25 rows) of findings with masked values, their effective
    decisions, the per-type Decisions table, and the hashes to send back on
    approval. Masked strings are computed now and never stored."""
    scan = _scan(up, scan_id)
    settings = request.app.state.settings
    return build_preview(up.store, up.storage, scan_id, page, _style(scan, style),
                         PreviewLimits(settings.file_timeout_seconds, settings.file_memory_mb))


class TypeDecision(BaseModel):
    decision: Literal["redact", "keep"]
    style: str | None = None
    reason: str | None = Field(default=None, max_length=500)


class FindingDecision(BaseModel):
    decision: Literal["redact", "keep"] | None  # None: follow the type rule again
    style: str | None = None
    reason: str | None = Field(default=None, max_length=500)


def _check_style(style: str | None) -> None:
    if style is not None and style not in STYLES:
        raise HTTPException(422, "unknown_style")


@app.put("/v1/upload-scans/{scan_id}/decisions/types/{entity}")
def put_type_decision(scan_id: str, entity: str, body: TypeDecision,
                      actor: str = Depends(named_actor), up: Uploads = Depends(uploads)):
    _scan(up, scan_id)
    if entity not in DATA_TYPES:
        raise HTTPException(422, "unknown_data_type")
    _check_style(body.style)
    try:
        up.store.set_type_decision(scan_id, entity, body.decision, body.style, body.reason,
                                   actor)
    except StoreError as exc:
        raise HTTPException(422 if exc.code == "keep_reason_required" else 409,
                            exc.code) from None
    return {"entity": entity, "decision": body.decision}


@app.delete("/v1/upload-scans/{scan_id}/decisions/types/{entity}")
def delete_type_decision(scan_id: str, entity: str, actor: str = Depends(named_actor),
                         up: Uploads = Depends(uploads)):
    _scan(up, scan_id)
    up.store.clear_type_decision(scan_id, entity, actor)
    return {"entity": entity, "decision": None}


@app.put("/v1/upload-scans/{scan_id}/decisions/findings/{occurrence_id}")
def put_finding_decision(scan_id: str, occurrence_id: str, body: FindingDecision,
                         actor: str = Depends(named_actor), up: Uploads = Depends(uploads)):
    if up.store.occurrence_scan_id(occurrence_id) != scan_id:
        raise HTTPException(404, "occurrence_not_found")
    _check_style(body.style)
    try:
        up.store.set_occurrence_decision(occurrence_id, body.decision, body.style,
                                         body.reason, actor)
    except StoreError as exc:
        raise HTTPException(422 if exc.code == "keep_reason_required" else 409,
                            exc.code) from None
    return {"occurrence_id": occurrence_id, "decision": body.decision}


class Approval(BaseModel):
    style: str
    hashes: dict[str, str]  # from the preview the reviewer saw
    confirm: Literal[True]  # the "I have reviewed..." checkbox


@app.post("/v1/upload-scans/{scan_id}/approve", status_code=202)
def approve(scan_id: str, body: Approval, actor: str = Depends(named_actor),
            up: Uploads = Depends(uploads)):
    """Approve and Redact (eng D17): runs exactly the previewed snapshot, or
    409 approval_stale naming what changed ("Preview again")."""
    _scan(up, scan_id)
    _check_style(body.style)
    removals = {f["id"]: f["removals"] or [] for f in up.store.list_scan_files(scan_id)}
    try:
        run_id = up.redactions.approve(scan_id, actor, body.style, body.hashes, removals)
    except ApprovalStale as exc:
        raise HTTPException(409, {"code": "approval_stale", "changed": exc.dimensions}) from None
    except StoreError as exc:
        raise _http_error(exc.code) from None
    return {"run_id": run_id, "state": "queued"}
