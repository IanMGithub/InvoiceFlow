"""Application entry point: uvicorn app.main:create_app --factory"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api import activity, catalog, invoices
from app.config import PROJECT_DIR, Settings, load_settings
from app.db import make_engine, upgrade_database
from app.errors import AppError
from app.extraction.registry import build_providers
from app.services.processing import recover_interrupted
from app.storage import FileStorage

logger = logging.getLogger("invoiceflow")
STATIC_DIR = PROJECT_DIR / "static" / "app"
HEADERS = {
    "content-security-policy": (
        "default-src 'self'; img-src 'self' data:; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "cache-control": "no-store",
}
DOCS_PATHS = ("/docs", "/openapi.json")


def _error(status: int, code: str, message: str, details=None) -> JSONResponse:
    return JSONResponse(
        {"code": code, "message": message, "details": details}, status_code=status
    )


def create_app(settings: Settings | None = None, providers=None) -> FastAPI:
    settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        backup = upgrade_database(settings.database_path)
        if backup:
            logger.warning("Database upgraded. The previous version is saved as %s", backup)
        app.state.engine = make_engine(settings.database_path)
        with Session(app.state.engine) as session:
            recover_interrupted(session)
        yield
        app.state.engine.dispose()

    app = FastAPI(title="InvoiceFlow API", version="1.0", lifespan=lifespan, redoc_url=None)
    app.state.settings = settings
    app.state.storage = FileStorage(settings.upload_dir)
    app.state.providers = build_providers(settings) if providers is None else providers

    @app.middleware("http")
    async def guard(request: Request, call_next):
        response = _refuse(request, settings)
        if response is None:
            response = await call_next(request)
        for name, value in HEADERS.items():
            # The API docs page loads its script from a CDN.
            if name != "content-security-policy" or request.url.path not in DOCS_PATHS:
                response.headers.setdefault(name, value)
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts))
    _add_error_handlers(app)

    for router in (invoices.router, invoices.exceptions_router, catalog.router, activity.router):
        app.include_router(router, prefix="/api/v1")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app


def _refuse(request: Request, settings: Settings) -> JSONResponse | None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    # There is no sign-in, so another website open in the same browser must
    # not be able to act here.
    origin = request.headers.get("origin")
    if origin and origin.split("://")[-1] != request.headers.get("host"):
        return _error(403, "CROSS_ORIGIN", "Requests from other websites are not allowed.")
    length = request.headers.get("content-length")
    if length is None or not length.isdigit():
        return _error(411, "LENGTH_REQUIRED", "The request must state its size.")
    if int(length) > settings.max_pdf_bytes + 64 * 1024:
        limit = settings.max_pdf_bytes // (1024 * 1024)
        return _error(413, "FILE_TOO_LARGE", f"The file is larger than {limit} MB.")
    return None


def _add_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def app_error(_request, exc: AppError):
        return _error(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, exc: RequestValidationError):
        # Submitted values are left out: they may be sensitive, and values
        # like NaN cannot be sent back as JSON.
        problems = [
            {
                "field": ".".join(str(part) for part in error["loc"][1:]),
                "message": error["msg"].removeprefix("Value error, "),
            }
            for error in exc.errors()
        ]
        return _error(422, "INVALID_REQUEST", "Some values are not valid.", problems)

    @app.exception_handler(HTTPException)
    async def http_error(_request, exc: HTTPException):
        return _error(exc.status_code, "HTTP_ERROR", str(exc.detail))

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        logger.error("%s %s failed: %s", request.method, request.url.path, type(exc).__name__)
        return _error(500, "INTERNAL_ERROR", "Something went wrong. Nothing was saved.")
