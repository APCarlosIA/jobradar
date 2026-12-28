"""Interfaz común de fuentes de ofertas, robots.txt y rate limiting."""

from __future__ import annotations

import calendar
import html
import ipaddress
import math
import re
import socket
import threading
import time
from abc import ABC, abstractmethod
from datetime import datetime, UTC
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from pydantic import BaseModel, field_validator

USER_AGENT = "JobRadarLocal/0.1 (+https://github.com/APCarlosIA)"

BLOCKED_FETCH_DOMAINS = ("linkedin.com",)
# origen -> (parser o None si fail-closed, expiración monotonic); los fallos caducan pronto para no bloquear para siempre
_ROBOTS_CACHE: dict[str, tuple[RobotFileParser | None, float]] = {}
_ROBOTS_TTL_OK_SEC = 24 * 3600.0
_ROBOTS_TTL_FAIL_SEC = 600.0

_EU_THOUSANDS_RE = re.compile(r"^\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?$")
_US_THOUSANDS_RE = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?$")
_EU_DECIMAL_RE = re.compile(r"^\d+,\d{1,2}$")
_NEGATED_REMOTE_RE = re.compile(
    r"\b(?:no\s+remote|not\s+(?:a\s+)?remote|non[\s-]?remote|sin\s+teletrabajo|no\s+remoto)\b",
    re.IGNORECASE,
)


def is_blocked_domain(url: str) -> bool:
    """Devuelve True si la URL pertenece a un dominio cuyo fetch directo está prohibido (p. ej. LinkedIn)."""
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    return any(host == d or host.endswith(f".{d}") for d in BLOCKED_FETCH_DOMAINS)


_SECRET_URL_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(/bot)[^/\s]+(/)", re.IGNORECASE), r"\1[REDACTED]\2"),
    (re.compile(r"([?&](?:app_key|api_key|apikey|token|secret|password|key)=)[^&\s'\"]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"(jooble\.org/api/)[^/\s'\"]+", re.IGNORECASE), r"\1[REDACTED]"),
)


def sanitize_error_message(exc: Exception) -> str:
    """Devuelve un resumen seguro de error sin exponer tokens ni API keys en URLs."""
    if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
        return f"{type(exc).__name__}: HTTP {exc.response.status_code}"
    msg = f"{type(exc).__name__}: {exc}"
    for pattern, repl in _SECRET_URL_PATTERNS:
        msg = pattern.sub(repl, msg)
    return msg


def _is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped.is_global
    return ip.is_global


def is_safe_external_url(url: str) -> bool:
    """Valida que la URL sea http/https y apunte solo a IPs globales públicas (anti-SSRF/XSS)."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.lower().strip(".")
    if host in {"localhost", "0.0.0.0"} or host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return _is_public_ip(ip)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            addr = info[4][0]
            ip = ipaddress.ip_address(addr)
            if not _is_public_ip(ip):
                return False
    except OSError:
        # En entornos sin DNS (p. ej. tests offline), permitimos hostnames públicos sintéticos
        pass
    return True


def response_peer_is_public(resp: Any) -> bool:
    """Comprueba la IP real a la que conectó httpx (cierra el TOCTOU de DNS entre validar y conectar)."""
    stream = (getattr(resp, "extensions", None) or {}).get("network_stream")
    addr = stream.get_extra_info("server_addr") if stream is not None else None
    if not addr:
        return True  # sin dato (p. ej. doble de test): no se puede comprobar
    try:
        return _is_public_ip(ipaddress.ip_address(addr[0]))
    except ValueError:
        return False


def parse_salary(value: Any) -> int | None:
    """Normaliza salarios numéricos (int, float o string ES/US) a entero positivo o None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or value <= 0:
            return None
        return round(value)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        match = re.search(r"(\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?!\d)|\d[\d.,]*)(\s?k(?:\b|(?=eur)))?", raw, flags=re.IGNORECASE)
        if not match:
            return None
        token = re.sub(r"\s", "", match.group(1)).strip(".,")
        if not token:
            return None
        if _EU_THOUSANDS_RE.match(token):
            normalized = token.replace(".", "").replace(",", ".")
        elif _US_THOUSANDS_RE.match(token):
            normalized = token.replace(",", "")
        elif _EU_DECIMAL_RE.match(token):
            normalized = token.replace(",", ".")
        else:
            normalized = token.replace(",", "")
        try:
            num = float(normalized) * (1000 if match.group(2) else 1)
        except ValueError:
            return None
        if not math.isfinite(num) or num <= 0:
            return None
        return round(num)
    return None


class RawJob(BaseModel):
    """Oferta cruda normalizada devuelta por cualquier fuente."""

    source: str
    external_id: str | None = None
    title: str
    company: str
    location: str = "Desconocida"
    remote_type: str = "unknown"  # remote | hybrid | onsite | unknown
    url: str | None = None
    description: str = ""
    salary_min: int | None = None
    salary_max: int | None = None
    salary_currency: str = "EUR"
    # La fuente marca el salario como estimación suya: hay que retirar el que se guardó antes
    salary_predicted: bool = False
    posted_at: datetime | None = None
    # Para fuentes sin empresa, donde empresa+puesto+lugar juntaría ofertas distintas
    dedup_key: str | None = None

    @field_validator("salary_min", "salary_max", mode="before")
    @classmethod
    def _coerce_salary(cls, value: Any) -> int | None:
        return parse_salary(value)


def parse_datetime(value: Any) -> datetime | None:
    """Normaliza timestamps (segundos/ms), ISO 8601, RFC 2822 o struct_time a datetime UTC."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, time.struct_time):
        return datetime.fromtimestamp(calendar.timegm(value), tz=UTC)
    if isinstance(value, (int, float)):
        ts = float(value)
        # Timestamps en milisegundos (p. ej. Lever createdAt)
        if ts > 1e11:
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=UTC)
        except (OSError, OverflowError, ValueError):
            return None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if raw.isdigit():
            return parse_datetime(int(raw))
        iso = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
        try:
            dt = datetime.fromisoformat(iso)
            return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
        except ValueError:
            pass
        try:
            dt = parsedate_to_datetime(raw)
            return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)
        except (TypeError, ValueError):
            return None
    return None


_HTML_TAG_RE = re.compile(
    r"</?(?:p|div|br|ul|ol|li|h[1-6]|span|a|strong|b|em|i|u|section|article|"
    r"header|footer|main|nav|aside|table|thead|tbody|tr|td|th|blockquote|pre|"
    r"code|hr|dl|dt|dd|img|script|style|noscript|html|body|head|font|center|"
    r"small|sub|sup|figure|figcaption)\b[^>]*>",
    re.IGNORECASE,
)

_BLOCK_TAGS = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "header",
        "footer",
        "main",
        "nav",
        "aside",
        "blockquote",
        "pre",
        "table",
        "thead",
        "tbody",
        "dl",
        "figure",
        "figcaption",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "ul",
        "ol",
    }
)


def _normalize_plain_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    joined = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", joined).strip()


def _render_html_node(node: Any, parts: list[str]) -> None:
    if isinstance(node, Comment):
        return
    if isinstance(node, NavigableString):
        text = re.sub(r"\s+", " ", str(node).replace("\xa0", " "))
        if text:
            parts.append(text)
        return
    if not isinstance(node, Tag):
        return

    name = (node.name or "").lower()
    if name in {"script", "style", "noscript"}:
        return
    if name == "br":
        parts.append("\n")
        return
    if name == "hr":
        parts.append("\n\n")
        return
    if name == "li":
        item_parts: list[str] = []
        for child in node.children:
            _render_html_node(child, item_parts)
        item_text = _normalize_plain_text("".join(item_parts))
        if item_text:
            # Evita doble viñeta si el texto ya empieza por guion o punto de lista
            if re.match(r"^[-•*]\s+", item_text):
                parts.append(f"\n{item_text}\n")
            else:
                parts.append(f"\n- {item_text}\n")
        return
    if name == "tr":
        cells: list[str] = []
        for child in node.children:
            if isinstance(child, Tag) and (child.name or "").lower() in {"td", "th"}:
                cell_parts: list[str] = []
                for c in child.children:
                    _render_html_node(c, cell_parts)
                cell_text = _normalize_plain_text("".join(cell_parts))
                if cell_text:
                    cells.append(cell_text)
        if cells:
            parts.append("\n" + " | ".join(cells) + "\n")
        return
    if name in _BLOCK_TAGS:
        parts.append("\n\n")
        for child in node.children:
            _render_html_node(child, parts)
        parts.append("\n\n")
        return

    for child in node.children:
        _render_html_node(child, parts)


def clean_html(raw_html: str) -> str:
    """Convierte HTML (incluso doblemente escapado) a texto limpio y legible."""
    if not raw_html:
        return ""

    text = raw_html
    for _ in range(3):
        unescaped = html.unescape(text)
        if unescaped == text:
            break
        text = unescaped

    if not _HTML_TAG_RE.search(text):
        return _normalize_plain_text(text)

    soup = BeautifulSoup(text, "html.parser")
    for unwanted in soup(["script", "style", "noscript"]):
        unwanted.decompose()

    parts: list[str] = []
    for child in soup.children:
        _render_html_node(child, parts)
    return _normalize_plain_text("".join(parts))


def _detect_modality(fragment: str) -> str | None:
    lower = (fragment or "").lower()
    if not lower:
        return None
    cleaned = _NEGATED_REMOTE_RE.sub(" ", lower)
    if any(
        k in cleaned
        for k in ("100% remote", "fully remote", "full remote", "100% remoto", "teletrabajo 100%", "remote-first")
    ):
        return "remote"
    if any(k in cleaned for k in ("hybrid", "híbrido", "hibrido")):
        return "hybrid"
    if any(k in cleaned for k in ("remote", "remoto", "teletrabajo", "anywhere", "worldwide")):
        return "remote"
    if any(k in cleaned for k in ("on-site", "onsite", "presencial", "in-office")):
        return "onsite"
    return None


def infer_remote_type(text: str, body_text: str = "") -> str:
    """Deduce modalidad (remote/hybrid/onsite) priorizando cabecera (título+ubicación) frente al cuerpo."""
    header_match = _detect_modality(text)
    if header_match is not None:
        return header_match
    body_match = _detect_modality(body_text)
    return body_match or "unknown"


def is_allowed_by_robots(url: str, user_agent: str = USER_AGENT) -> bool:
    """Comprueba `robots.txt` del dominio (fail-closed y bloqueando LinkedIn explícitamente)."""
    if is_blocked_domain(url) or not is_safe_external_url(url):
        return False
    parsed = urlparse(url)
    origin = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    entry = _ROBOTS_CACHE.get(origin)
    if entry is None or time.monotonic() >= entry[1]:
        rp = RobotFileParser()
        rules: RobotFileParser | None = None  # 401/403/429/5xx/error de red -> fail-closed
        try:
            resp = httpx.get(f"{origin}/robots.txt", headers={"User-Agent": user_agent}, timeout=5.0)
            if resp.status_code in (200, 404):
                rp.parse(resp.text.splitlines() if resp.status_code == 200 else [])
                rules = rp
        except httpx.HTTPError:
            pass
        ttl = _ROBOTS_TTL_OK_SEC if rules is not None else _ROBOTS_TTL_FAIL_SEC
        entry = _ROBOTS_CACHE[origin] = (rules, time.monotonic() + ttl)
    cached = entry[0]
    if cached is None:
        return False
    return cached.can_fetch(user_agent, url)


class RateLimiter:
    """Limitador thread-safe de frecuencia entre peticiones HTTP."""

    def __init__(self, min_interval_sec: float = 0.5) -> None:
        self.min_interval_sec = min_interval_sec
        self._last_call = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_call
            if elapsed < self.min_interval_sec:
                time.sleep(self.min_interval_sec - elapsed)
            self._last_call = time.monotonic()


class JobSource(ABC):
    """Contrato común que deben implementar todas las fuentes de ofertas."""

    name: str = "base"

    @abstractmethod
    def fetch(self) -> list[RawJob]:
        """Obtiene ofertas normalizadas desde la fuente."""
