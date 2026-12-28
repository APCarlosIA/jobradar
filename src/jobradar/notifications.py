"""Alertas diarias "Top N aplicables" (Telegram Bot opt-in + notificación de escritorio macOS)."""

from __future__ import annotations

from datetime import datetime, UTC
import logging
import subprocess
import sys
from typing import Any

import httpx
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from jobradar.config import get_settings
from jobradar.fixtures_loader import FIXTURE_SOURCE_PREFIX
from jobradar.models import Job
from jobradar.sources.base import sanitize_error_message

logger = logging.getLogger(__name__)


def select_top_alert_jobs(
    db: Session,
    *,
    min_score: float = 75.0,
    limit: int = 3,
) -> list[Job]:
    """Selecciona ofertas `aplicar` no notificadas con score >= umbral, ordenadas por score."""
    stmt = (
        select(Job)
        .where(
            Job.scoring_status == "scored",
            Job.verdict == "aplicar",
            Job.score_total >= min_score,
            Job.notified_at.is_(None),
            Job.kanban_status != "descartada",
            Job.source.not_like(f"{FIXTURE_SOURCE_PREFIX}%"),
        )
        .order_by(desc(Job.score_total), desc(Job.fetched_at))
        .limit(max(1, limit))
    )
    return list(db.scalars(stmt).all())


def format_digest_message(jobs: list[Job], *, port: int = 8000) -> str:
    """Formatea el resumen en texto limpio listo para Telegram o consola."""
    lines = [f"Job Radar — Top {len(jobs)} ofertas aplicables:"]
    for idx, job in enumerate(jobs, start=1):
        score_txt = f"{job.score_total:.1f}" if job.score_total is not None else "N/A"
        sal_txt = ""
        if job.salary_min:
            sal_txt = f" · {job.salary_min}-{job.salary_max or '?'} {job.salary_currency}"
            if job.salary_is_estimated:
                sal_txt += " (est.)"
        lines.append(
            f"\n{idx}. [{score_txt}] {job.title} @ {job.company} ({job.location}{sal_txt})"
        )
        lines.append(f"   Local: http://127.0.0.1:{port}/jobs/{job.id}")
        if job.canonical_url:
            lines.append(f"   Oferta: {job.canonical_url}")
        if job.source == "adzuna":
            lines.append("   Adzuna: https://www.adzuna.es")
    return "\n".join(lines)


def send_telegram_message(token: str, chat_id: str, text: str) -> bool:
    """Envía un mensaje plano vía API oficial de Telegram Bot."""
    if not token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    resp = httpx.post(
        url,
        json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
        timeout=12.0,
    )
    resp.raise_for_status()
    return True


def send_desktop_notification(title: str, body: str) -> bool:
    """Envía una notificación nativa de macOS sin interpolar texto en shell/AppleScript."""
    if sys.platform != "darwin":
        return False
    script = 'on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)\nend run'
    proc = subprocess.run(
        ["osascript", "-e", script, title, body[:240]],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    return proc.returncode == 0


def has_alert_channel_configured() -> bool:
    """Devuelve True si hay al menos un canal de alerta habilitado en configuración."""
    settings = get_settings()
    has_tg = bool(settings.telegram_bot_token.strip() and settings.telegram_chat_id.strip())
    return has_tg or bool(settings.desktop_notifications_enabled)


def send_daily_digest(db: Session, *, dry_run: bool = False) -> dict[str, Any]:
    """Selecciona el Top N aplicable, envía por los canales activos y marca `notified_at`."""
    settings = get_settings()
    jobs = select_top_alert_jobs(
        db,
        min_score=settings.alert_min_score,
        limit=settings.alert_max_items,
    )
    if not jobs:
        return {
            "count": 0,
            "message": "",
            "telegram_sent": False,
            "desktop_sent": False,
        }

    message = format_digest_message(jobs, port=settings.port)
    if dry_run:
        return {
            "count": len(jobs),
            "message": message,
            "telegram_sent": False,
            "desktop_sent": False,
        }

    telegram_sent = False
    desktop_sent = False
    tg_token = settings.telegram_bot_token.strip()
    tg_chat = settings.telegram_chat_id.strip()
    if tg_token and tg_chat:
        try:
            telegram_sent = send_telegram_message(tg_token, tg_chat, message)
        except httpx.HTTPError as exc:
            logger.warning("Error enviando alerta Telegram: %s", sanitize_error_message(exc))

    if settings.desktop_notifications_enabled:
        summary_line = ", ".join(f"{j.company} ({j.score_total:.0f}{', Adzuna' if j.source == 'adzuna' else ''})" for j in jobs if j.score_total is not None)
        desktop_sent = send_desktop_notification(
            f"Job Radar: {len(jobs)} ofertas aplicables",
            summary_line or message,
        )

    if telegram_sent or desktop_sent:
        now = datetime.now(UTC)
        for job in jobs:
            job.notified_at = now
        db.commit()

    return {
        "count": len(jobs),
        "message": message,
        "telegram_sent": telegram_sent,
        "desktop_sent": desktop_sent,
    }
