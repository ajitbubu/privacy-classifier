import os
import secrets
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from .extract import MAX_BYTES, validate_filename
from .pipeline import Pipeline
from .providers import build_model_detector
from .schema import ScanError, ScanResult
from .settings import load_settings

scan_gate = threading.Lock()


def authenticate(x_api_key: str | None = Header(default=None)):
    expected = os.getenv("PII_API_KEY", "")

    if len(expected) < 32:
        raise HTTPException(503, "server_api_key_not_configured")

    if not x_api_key or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(401, "unauthorized")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    app.state.pipeline = Pipeline(
        model_detector=build_model_detector(settings),
        model_revision=settings.model_revision,
    )
    app.state.settings = settings
    yield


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


@app.get("/health")
def health():
    return {
        "status": "ok",
        "deployment": "development_local_only",
        "provider": getattr(app.state, "settings", None)
        and app.state.settings.provider,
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
