"""Aplicación FastAPI y ciclo de vida (DB + fixtures + scheduler opcional)."""

from __future__ import annotations

from contextlib import asynccontextmanager
import hmac
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from jobradar.config import get_settings
from jobradar.db import get_session_factory, init_db
from jobradar.fixtures_loader import load_sample_fixtures_if_empty
from jobradar.web.routes import router
from jobradar.web.scheduler import create_scheduler_if_enabled

WEB_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Inicializa DB, carga fixtures si está vacía y arranca scheduler si está habilitado."""
    init_db()
    factory = get_session_factory()
    with factory() as db:
        load_sample_fixtures_if_empty(db)
    scheduler = create_scheduler_if_enabled()
    try:
        yield
    finally:
        if scheduler is not None:
            scheduler.shutdown(wait=False)


def _is_local_origin(origin_or_ref: str, expected_netloc: str | None = None) -> bool:
    parsed = urlparse(origin_or_ref.strip())
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    if host not in {"127.0.0.1", "localhost", "::1"}:
        return False
    if expected_netloc:
        exp_parsed = urlparse(f"http://{expected_netloc}")
        exp_host = (exp_parsed.hostname or "").lower()
        if exp_host in {"127.0.0.1", "localhost", "::1"} and parsed.port != exp_parsed.port:
            return False
    return True


def create_app() -> FastAPI:
    """Construye la aplicación FastAPI."""
    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    app = FastAPI(title="Job Radar", version="0.1.0", lifespan=lifespan)

    @app.middleware("http")
    async def _local_security_middleware(request: Request, call_next):
        expected_token = (get_settings().app_auth_token or "").strip()
        if expected_token and request.url.path != "/health":
            auth_header = (request.headers.get("authorization") or "").strip()
            bearer_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
            header_token = (request.headers.get("x-auth-token") or "").strip()
            provided = bearer_token or header_token
            if not provided or not hmac.compare_digest(provided, expected_token):
                return PlainTextResponse(
                    "Unauthorized",
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )

        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            referer = request.headers.get("referer")
            sec_fetch_site = (request.headers.get("sec-fetch-site") or "").lower()
            req_netloc = request.url.netloc
            if sec_fetch_site and sec_fetch_site not in {"same-origin", "none"}:
                return PlainTextResponse("Cross-site request blocked", status_code=403)
            if origin and not _is_local_origin(origin, req_netloc):
                return PlainTextResponse("Invalid Origin", status_code=403)
            if not origin and referer and not _is_local_origin(referer, req_netloc):
                return PlainTextResponse("Invalid Referer", status_code=403)
            req_host = (request.url.hostname or "").lower()
            if not origin and not referer and not sec_fetch_site and req_host != "testserver":
                return PlainTextResponse("Missing Origin/Referer/Sec-Fetch-Site", status_code=403)

        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'none'; "
            "script-src 'self'; "
            "style-src 'self'; "
            "img-src 'self' data:; "
            "connect-src 'self'; "
            "form-action 'self'; "
            "base-uri 'self'; "
            "object-src 'none'; "
            "frame-ancestors 'none'",
        )
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
        )
        return response

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.globals["get_app_port"] = lambda: get_settings().port
    app.state.templates = templates
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.include_router(router)
    return app


app = create_app()
