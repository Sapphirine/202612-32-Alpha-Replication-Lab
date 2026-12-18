"""A small, local-only API with exactly one research creation path."""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, Header, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from app.adapters.database import Database
from app.config import ROOT, VERSION, Settings
from app.domain.errors import LabError
from app.domain.models import CloudAttachRequest, StopRequest, StudyRequest
from app.services.studies import Studies


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp, limit: int):
        self.app, self.limit = app, limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return
        chunks = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            size += len(message.get("body", b""))
            if size > self.limit:
                await JSONResponse(
                    {"error": {"code": "UPLOAD_TOO_LARGE", "message": "Request exceeds 11 MiB."}},
                    status_code=413,
                )(scope, receive, send)
                return
            chunks.append(message)
            if not message.get("more_body", False):
                break
        index = 0
        async def replay() -> dict:
            nonlocal index
            if index < len(chunks):
                item = chunks[index]
                index += 1
                return item
            return await receive()
        await self.app(scope, replay, send)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    db = Database(settings)
    studies = Studies(settings, db)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        db.initialize()
        yield

    app = FastAPI(
        title="Alpha Replication Lab - Paper to QC",
        version=VERSION,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
    )
    app.state.studies = studies
    app.state.database = db
    app.add_middleware(BodyLimitMiddleware, limit=settings.max_upload_bytes)
    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=["localhost", "127.0.0.1", "testserver"],
    )

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            parsed = urlparse(origin) if origin else None
            if origin and (parsed.scheme not in {"http", "https"} or parsed.netloc != request.headers.get("host")):
                return JSONResponse(
                    {"error": {
                        "code": "ORIGIN_DENIED",
                        "message": "Use this application's local browser origin.",
                    }},
                    status_code=403,
                )
            if request.headers.get("X-Alpha-Client") != "local-ui":
                return JSONResponse(
                    {"error": {
                        "code": "CLIENT_HEADER_REQUIRED",
                        "message": "Use the local UI or the documented API header.",
                    }},
                    status_code=403,
                )
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        return response

    @app.exception_handler(LabError)
    async def lab_error(request: Request, error: LabError):
        return JSONResponse(
            {"error": {"code": error.code, "message": error.message}},
            status_code=error.status_code,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        return JSONResponse(
            {"error": {"code": "INVALID_REQUEST", "message": "Invalid or missing request fields."}},
            status_code=422,
        )

    @app.get("/api/health")
    def health():
        with db.connection() as conn:
            worker = conn.execute("SELECT pid,heartbeat_at FROM worker_health WHERE id=1").fetchone()
        alive = bool(worker and (datetime.now(timezone.utc) - datetime.fromisoformat(worker["heartbeat_at"])).total_seconds() < 20)
        return {"status": "OK", "version": VERSION, "ready": settings.ready,
                "ai_configured": settings.llm_enabled, "model": settings.openai_model or None,
                "qc_configured": settings.qc_enabled and settings.qc_configured,
                "worker_alive": alive, "factor_download_enabled": settings.factor_download_enabled,
                "notice": "AI is required. Provider access and live cloud compatibility are not proven by configuration checks."}

    @app.post("/api/connections/quantconnect")
    def check_connection():
        return app.state.studies.cloud.check_connection()

    @app.get("/api/studies")
    def list_studies():
        return app.state.studies.list()

    @app.post("/api/studies", status_code=202)
    async def create_study(
        paper: UploadFile = File(...), options: str = Form(...),
        key: str = Header(alias="Idempotency-Key"),
    ):
        try:
            request = StudyRequest.model_validate_json(options)
        except (ValueError, ValidationError):
            raise LabError(
                "INVALID_STUDY",
                "Supply valid historical dates and explicit AI/cloud consent.",
                422,
            ) from None
        try:
            content = await paper.read(settings.max_pdf_bytes + 1)
            return app.state.studies.create(request, content, paper.filename or "paper.pdf", key)
        finally:
            await paper.close()

    @app.get("/api/studies/{identity}")
    def study_detail(identity: str):
        return app.state.studies.detail(identity)

    @app.post("/api/studies/{identity}/stop")
    def stop_study(identity: str, request: StopRequest):
        return app.state.studies.stop(identity)

    @app.post("/api/studies/{identity}/resume")
    def resume_study(identity: str):
        row = db.study(identity)
        if row["status"] != "CLOUD" or not row["cloud_run_id"]:
            raise LabError("NOT_PAUSED", "Only an existing cloud study can resume tracking.", 409)
        app.state.studies.cloud.resume(row["cloud_run_id"])
        return app.state.studies.detail(identity)

    @app.post("/api/studies/{identity}/reconcile")
    def reconcile_study(identity: str, request: CloudAttachRequest):
        row = db.study(identity)
        if row["status"] != "CLOUD" or not row["cloud_run_id"]:
            raise LabError(
                "NOT_UNCERTAIN",
                "No existing uncertain cloud submission to reconcile.",
                409,
            )
        try:
            app.state.studies.cloud.reconcile(row["cloud_run_id"], request)
        except (ValueError, KeyError, TypeError):
            raise LabError(
                "RECONCILE_NOT_MATCHED",
                "No unique matching remote task was found. No new task was submitted.",
                409,
            ) from None
        return app.state.studies.detail(identity)

    @app.get("/api/studies/{identity}/results")
    def results(identity: str):
        return app.state.studies.result(identity)

    @app.get("/api/studies/{identity}/download/{filename}")
    def download(identity: str, filename: str):
        content = app.state.studies.download(identity, filename)
        types = {
            "html": "text/html",
            "json": "application/json",
            "csv": "text/csv",
            "zip": "application/zip",
        }
        return Response(content, media_type=types.get(filename.rsplit(".", 1)[-1], "application/octet-stream"),
                        headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(ROOT / "frontend/index.html")

    app.mount("/assets", StaticFiles(directory=ROOT / "frontend/assets"), name="assets")
    return app


app = create_app()
