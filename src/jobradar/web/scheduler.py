"""Scheduler opcional cada 6h. NUNCA usa AgyCliProvider."""

from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler

from jobradar.config import get_settings
from jobradar.db import get_session_factory
from jobradar.ingestion.pipeline import run_ingestion
from jobradar.notifications import has_alert_channel_configured, send_daily_digest
from jobradar.profile.builder import build_profile_summary, has_profile_text
from jobradar.profile.preferences import load_preferences
from jobradar.scoring.prefilter import run_prefilter_if_needed
from jobradar.scoring.providers.gemini_api import GeminiApiProvider
from jobradar.scoring.scorer import score_pending_jobs
from jobradar.web.refresh_manager import pipeline_lock

logger = logging.getLogger(__name__)


def get_scheduled_provider() -> GeminiApiProvider:
    """Devuelve exclusivamente GeminiApiProvider para tareas programadas."""
    settings = get_settings()
    return GeminiApiProvider(api_key=settings.gemini_api_key, model=settings.gemini_model)


def run_scheduled_refresh() -> None:
    """Ejecuta ingesta + prefiltro + scoring programado solo con GeminiApiProvider."""
    if not pipeline_lock.acquire(blocking=False):
        logger.info("Refresco programado omitido: ya hay un refresco o scoring en curso")
        return
    try:
        _run_scheduled_refresh_locked()
    finally:
        pipeline_lock.release()


def _run_scheduled_refresh_locked() -> None:
    settings = get_settings()
    factory = get_session_factory()
    with factory() as db:
        runs = run_ingestion(db)
        prefs = load_preferences()
        passed, filtered = run_prefilter_if_needed(db, prefs)
        logger.info("Refresco programado: %s fuentes, %s listas para puntuar, %s filtradas", len(runs), passed, filtered)
        if settings.gemini_api_key and has_profile_text():
            provider = get_scheduled_provider()
            summary = build_profile_summary()
            scored = score_pending_jobs(db, provider=provider, summary=summary, prefs=prefs)
            logger.info("Scoring programado completado: %s ofertas evaluadas", scored)
            if has_alert_channel_configured():
                digest = send_daily_digest(db)
                logger.info("Digest programado: %s ofertas notificadas", digest["count"])


def create_scheduler_if_enabled() -> BackgroundScheduler | None:
    """Crea e inicia APScheduler solo si `AUTO_REFRESH_ENABLED=true`."""
    settings = get_settings()
    if not settings.auto_refresh_enabled:
        return None
    scheduler = BackgroundScheduler()
    scheduler.add_job(
        run_scheduled_refresh,
        "interval",
        hours=max(1, settings.auto_refresh_hours),
        id="jobradar_auto_refresh",
        replace_existing=True,
    )
    scheduler.start()
    return scheduler
