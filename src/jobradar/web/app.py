"""Aplicación FastAPI y ciclo de vida (DB + fixtures + scheduler opcional)."""

from __future__ import annotations

from contextlib import asynccontextmanager
import hashlib
import os
import secrets
import time
import hmac
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from jobradar.config import get_settings
from jobradar.db import get_session_factory, init_db
from jobradar.fixtures_loader import load_sample_fixtures_if_empty, source_label
from jobradar.profile.regions import regions_for
from jobradar.scoring.providers import configured_providers, provider_label
from jobradar.web.routes import router
from jobradar.web.scheduler import create_scheduler_if_enabled

WEB_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"
AUTH_COOKIE = "jobradar_auth"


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


_COOKIE_KEY = os.urandom(32)
_TICKETS: dict[str, float] = {}  # ticket de login de un solo uso (lanzador) -> caducidad monotónica


def mint_login_ticket() -> str:
    """Ticket válido 60 s y de un solo uso: evita dejar el token real en el historial del navegador."""
    ticket = secrets.token_urlsafe(24)
    _TICKETS[ticket] = time.monotonic() + 60
    return ticket


def _consume_ticket(ticket: str) -> bool:
    expiry = _TICKETS.pop(ticket, 0.0)
    return bool(ticket) and expiry > time.monotonic()


def _cookie_value(token: str) -> str:
    """La cookie guarda un HMAC con clave aleatoria por proceso (se invalida al reiniciar), no el token."""
    return hmac.new(_COOKIE_KEY, token.encode(), hashlib.sha256).hexdigest()


def create_app() -> FastAPI:
    """Construye la aplicación FastAPI."""
    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    app = FastAPI(title="Job Radar", version="0.1.0", lifespan=lifespan)

    @app.middleware("http")
    async def _local_security_middleware(request: Request, call_next):
        expected_token = (get_settings().app_auth_token or "").strip()
        # Sin token, solo hosts locales: frena DNS rebinding (un dominio ajeno apuntando a 127.0.0.1)
        if not expected_token and request.url.hostname not in {"127.0.0.1", "localhost", "::1", "testserver"}:
            return PlainTextResponse("Host no permitido sin APP_AUTH_TOKEN", status_code=403)
        if expected_token and request.url.path != "/health":
            auth_header = (request.headers.get("authorization") or "").strip()
            bearer_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
            header_token = (request.headers.get("x-auth-token") or "").strip()
            cookie_ok = hmac.compare_digest((request.cookies.get(AUTH_COOKIE) or "").encode(), _cookie_value(expected_token).encode())
            provided = bearer_token or header_token
            if not cookie_ok and not (provided and hmac.compare_digest(provided.encode(), expected_token.encode())):
                # Acceso desde navegador: `/?token=...` una vez guarda una cookie HttpOnly y redirige limpio
                query_token = (request.query_params.get("token") or "").strip()
                ticket = request.query_params.get("ticket") or ""
                token_ok = bool(query_token) and hmac.compare_digest(query_token.encode(), expected_token.encode())
                if request.method == "GET" and (token_ok or _consume_ticket(ticket)):
                    resp = RedirectResponse(url="/" + request.url.path.lstrip("/"), status_code=303)  # evita //host (open redirect)
                    resp.set_cookie(AUTH_COOKIE, _cookie_value(expected_token), httponly=True, samesite="strict", path="/")
                    return resp
                return PlainTextResponse(
                    "Unauthorized. En el navegador abre /?token=<APP_AUTH_TOKEN> una vez.",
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
            "font-src 'self'; "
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
    templates.env.globals["configured_providers"] = configured_providers
    templates.env.filters["provider_label"] = provider_label
    templates.env.filters["source_label"] = source_label
    templates.env.globals["regions_for"] = regions_for
    app.state.templates = templates
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.include_router(router)
    return app


app = create_app()
