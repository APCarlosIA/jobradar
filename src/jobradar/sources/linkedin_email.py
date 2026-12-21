"""Parser de alertas de empleo de LinkedIn desde `inbox/` (.eml/.html) o IMAP.

PROHIBIDO scrapear LinkedIn: solo procesa emails recibidos por el usuario.
"""

from __future__ import annotations

import email
import imaplib
import logging
from datetime import datetime
from email.message import Message
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from bs4 import BeautifulSoup

from jobradar.config import get_settings
from jobradar.sources.base import JobSource, RawJob, infer_remote_type, parse_datetime, sanitize_error_message

logger = logging.getLogger(__name__)
IMAP_PROCESSED_FOLDER = "JobRadar/Processed"
_IMAP_MAX_MESSAGES = 100


def _clean_linkedin_url(href: str) -> str:
    parsed = urlparse(href.strip())
    clean_q = [
        (k, v)
        for k, v in parse_qsl(parsed.query)
        if k.lower() not in {"trackingid", "trk", "utm_source", "utm_medium", "utm_campaign"}
    ]
    return urlunparse((parsed.scheme, parsed.netloc, parsed.path.rstrip("/") or "/", "", urlencode(clean_q), ""))


def parse_linkedin_html(html: str, posted_at: datetime | None = None) -> list[RawJob]:
    """Extrae ofertas (título, empresa, ubicación, enlace) del HTML de una alerta de LinkedIn."""
    soup = BeautifulSoup(html, "html.parser")
    jobs: list[RawJob] = []
    seen_urls: set[str] = set()

    for link in soup.find_all("a", href=True):
        href = str(link["href"])
        if "linkedin.com" not in href or "/jobs/view/" not in href:
            continue

        clean_url = _clean_linkedin_url(href)
        if clean_url in seen_urls:
            continue
        title = " ".join(link.get_text(" ", strip=True).split())
        if not title:
            continue
        seen_urls.add(clean_url)

        container = link.find_parent(["tr", "td", "div", "li"]) or link.parent
        lines = [
            " ".join(el.get_text(" ", strip=True).split())
            for el in (container.find_all(["div", "p", "span"], recursive=False) if container else [])
        ]
        lines = [ln for ln in lines if ln and ln != title]
        company = lines[0] if len(lines) >= 1 else "LinkedIn Alert"
        location = lines[1] if len(lines) >= 2 else "Desconocida"

        jobs.append(
            RawJob(
                source="linkedin_email",
                title=title,
                company=company,
                location=location,
                remote_type=infer_remote_type(f"{title} {location}"),
                url=clean_url,
                description=f"Alerta de LinkedIn: {title} en {company} ({location})",
                posted_at=posted_at,
            )
        )
    return jobs


def _extract_html_from_email(msg: Message) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True)
                if payload:
                    charset = part.get_content_charset() or "utf-8"
                    return payload.decode(charset, errors="replace")
    else:
        if msg.get_content_type() == "text/html":
            payload = msg.get_payload(decode=True)
            if payload:
                charset = msg.get_content_charset() or "utf-8"
                return payload.decode(charset, errors="replace")
    return ""


def parse_linkedin_eml(raw_bytes: bytes) -> list[RawJob]:
    """Parsea un archivo `.eml` de alerta de LinkedIn."""
    msg = email.message_from_bytes(raw_bytes)
    html = _extract_html_from_email(msg)
    if not html:
        return []
    posted_at = parse_datetime(msg.get("Date"))
    return parse_linkedin_html(html, posted_at=posted_at)


def _open_imap_ssl(host: str, port: int, timeout: float = 15.0):
    try:
        return imaplib.IMAP4_SSL(host, port, timeout=timeout)
    except TypeError:
        return imaplib.IMAP4_SSL(host, port)


class LinkedInEmailSource(JobSource):
    """Lee alertas de LinkedIn desde `inbox/` (.eml/.html) y opcionalmente IMAP."""

    name = "linkedin_email"

    def __init__(self, inbox_dir: Path | None = None) -> None:
        self.inbox_dir = inbox_dir
        self._pending_imap_ids: list[bytes] = []
        self.last_errors: list[str] = []

    def fetch(self) -> list[RawJob]:
        settings = get_settings()
        idir = self.inbox_dir or settings.inbox_dir
        jobs: list[RawJob] = []
        self._pending_imap_ids = []
        self.last_errors = []

        if idir.exists():
            for path in sorted(idir.iterdir()):
                if path.suffix.lower() == ".eml":
                    jobs.extend(parse_linkedin_eml(path.read_bytes()))
                elif path.suffix.lower() in {".html", ".htm"}:
                    jobs.extend(parse_linkedin_html(path.read_text(encoding="utf-8", errors="replace")))

        if settings.imap_user and settings.imap_password:
            try:
                jobs.extend(self._fetch_imap(settings))
            except (imaplib.IMAP4.error, OSError) as exc:
                # IMAP caído no debe descartar las alertas ya leídas de inbox/
                self.last_errors.append(f"imap ({type(exc).__name__})")
                logger.warning("IMAP no disponible: %s", sanitize_error_message(exc))

        return jobs

    def _fetch_imap(self, settings) -> list[RawJob]:
        collected: list[RawJob] = []
        with _open_imap_ssl(settings.imap_host, settings.imap_port) as client:
            client.login(settings.imap_user, settings.imap_password)
            client.select(settings.imap_folder, readonly=True)
            status, data = client.uid("search", None, '(FROM "jobalerts-noreply@linkedin.com")')
            if status != "OK" or not data or not data[0]:
                return []
            uids = data[0].split()[-_IMAP_MAX_MESSAGES:]
            for uid in uids:
                res_status, msg_data = client.uid("fetch", uid, "(RFC822)")
                if res_status == "OK" and msg_data and isinstance(msg_data[0], tuple):
                    parsed = parse_linkedin_eml(msg_data[0][1])
                    collected.extend(parsed)
                    if parsed:
                        self._pending_imap_ids.append(uid)
        return collected

    def on_ingested(self) -> None:
        """Mueve los correos procesados por UID a `JobRadar/Processed` solo tras persistir en DB."""
        if not self._pending_imap_ids:
            return
        settings = get_settings()
        if not bool(getattr(settings, "imap_delete_processed", False)):
            self._pending_imap_ids = []
            return
        if not settings.imap_user or not settings.imap_password:
            self._pending_imap_ids = []
            return

        uids_to_move = list(self._pending_imap_ids)
        self._pending_imap_ids = []
        try:
            with _open_imap_ssl(settings.imap_host, settings.imap_port) as client:
                client.login(settings.imap_user, settings.imap_password)
                client.create(IMAP_PROCESSED_FOLDER)
                client.select(settings.imap_folder, readonly=False)
                moved = 0
                for uid in uids_to_move:
                    copy_status, _ = client.uid("copy", uid, IMAP_PROCESSED_FOLDER)
                    if copy_status == "OK":
                        client.uid("store", uid, "+FLAGS", "\\Deleted")
                        moved += 1
                if moved:
                    client.expunge()
                logger.info("Movidos %s correos de LinkedIn a %s", moved, IMAP_PROCESSED_FOLDER)
        except Exception as exc:  # noqa: BLE001
            logger.warning("No se pudieron mover correos procesados en IMAP: %s", sanitize_error_message(exc))
