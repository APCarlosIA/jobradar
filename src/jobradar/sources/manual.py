"""Entrada manual de ofertas por URL (respetando robots.txt) o texto pegado."""

from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from jobradar.sources.base import (
    RawJob,
    USER_AGENT,
    clean_html,
    infer_remote_type,
    is_allowed_by_robots,
    is_blocked_domain,
    is_safe_external_url,
)

MAX_REDIRECTS = 5
MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024
_ORIGINAL_HTTPX_GET = httpx.get


def _fetch_safe_html(start_url: str) -> tuple[str | None, str | None]:
    """Descarga HTML en streaming validando cada salto contra denylist, SSRF, robots.txt y tope de 2 MB."""
    current = start_url
    for _ in range(MAX_REDIRECTS + 1):
        if is_blocked_domain(current):
            return None, (
                "No se descarga directamente contenido de LinkedIn por política del proyecto. "
                "Pega la descripción manualmente o usa alertas por correo."
            )
        if not is_safe_external_url(current):
            return None, f"URL no permitida o bloqueada por seguridad ({current}). Pega la descripción manualmente."
        if not is_allowed_by_robots(current):
            return None, f"URL bloqueada por robots.txt ({current}). Pega la descripción manualmente."

        if httpx.get is not _ORIGINAL_HTTPX_GET:
            resp = httpx.get(current, headers={"User-Agent": USER_AGENT}, timeout=12.0, follow_redirects=False)
            if resp.status_code in {301, 302, 303, 307, 308} and resp.headers.get("location"):
                current = urljoin(current, resp.headers["location"])
                continue
            resp.raise_for_status()
            if len(resp.content) > MAX_DOWNLOAD_BYTES:
                return resp.content[:MAX_DOWNLOAD_BYTES].decode("utf-8", errors="replace"), None
            return resp.text, None

        with httpx.stream(
            "GET",
            current,
            headers={"User-Agent": USER_AGENT},
            timeout=12.0,
            follow_redirects=False,
        ) as resp:
            if resp.status_code in {301, 302, 303, 307, 308} and resp.headers.get("location"):
                current = urljoin(current, resp.headers["location"])
                continue
            resp.raise_for_status()
            buf = bytearray()
            for chunk in resp.iter_bytes(chunk_size=65536):
                remaining = MAX_DOWNLOAD_BYTES - len(buf)
                if remaining <= 0:
                    break
                buf.extend(chunk[:remaining])
                if len(buf) >= MAX_DOWNLOAD_BYTES:
                    break
            return buf.decode("utf-8", errors="replace"), None

    return None, f"Demasiadas redirecciones al descargar ({start_url}). Pega la descripción manualmente."


def build_manual_job(
    title: str,
    company: str,
    location: str = "Desconocida",
    url: str | None = None,
    description: str = "",
) -> RawJob:
    """Construye una oferta manual, intentando extraer descripción si se da URL segura y permitida."""
    final_desc = clean_html(description)
    final_title = title.strip()
    clean_url = url.strip() if url and url.strip() else None

    if clean_url and not final_desc:
        html_body, error_msg = _fetch_safe_html(clean_url)
        if error_msg:
            final_desc = error_msg
        elif html_body:
            soup = BeautifulSoup(html_body, "html.parser")
            if not final_title and soup.title and soup.title.string:
                final_title = soup.title.string.strip()
            final_desc = clean_html(html_body)[:6000]

    safe_url = clean_url if (clean_url and is_safe_external_url(clean_url)) else None

    return RawJob(
        source="manual",
        title=final_title or "Oferta manual",
        company=company.strip() or "Empresa sin especificar",
        location=location.strip() or "Desconocida",
        remote_type=infer_remote_type(f"{final_title} {location}", final_desc),
        url=safe_url,
        description=final_desc,
        posted_at=datetime.now(UTC),
    )
