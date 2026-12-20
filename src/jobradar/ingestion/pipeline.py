"""Orquestación de ingesta multi-fuente con aislamiento de errores y registro."""

from __future__ import annotations

from datetime import UTC, datetime
import logging

from sqlalchemy.orm import Session

from jobradar.fixtures_loader import purge_sample_fixtures
from jobradar.ingestion.dedup import ingest_jobs
from jobradar.models import SourceRun
from jobradar.sources.adzuna import AdzunaSource
from jobradar.sources.arbeitnow import ArbeitnowSource
from jobradar.sources.ats import ATSSource
from jobradar.sources.base import JobSource
from jobradar.sources.hackernews import HackerNewsHiringSource
from jobradar.sources.himalayas import HimalayasSource
from jobradar.sources.infojobs import InfoJobsSource
from jobradar.sources.jobicy import JobicySource
from jobradar.sources.jooble import JoobleSource
from jobradar.sources.jsearch import JSearchSource
from jobradar.sources.linkedin_email import LinkedInEmailSource
from jobradar.sources.remoteok import RemoteOKSource
from jobradar.sources.remotive import RemotiveSource
from jobradar.sources.weworkremotely import WeWorkRemotelySource
from jobradar.sources.workingnomads import WorkingNomadsSource

logger = logging.getLogger(__name__)


def get_default_sources() -> list[JobSource]:
    """Devuelve la lista de plugins de fuentes configurados."""
    return [
        ATSSource(),
        ArbeitnowSource(),
        RemoteOKSource(),
        RemotiveSource(),
        HimalayasSource(),
        WeWorkRemotelySource(),
        JobicySource(),
        WorkingNomadsSource(),
        HackerNewsHiringSource(),
        AdzunaSource(),
        JoobleSource(),
        InfoJobsSource(),
        JSearchSource(),
        LinkedInEmailSource(),
    ]


def run_ingestion(db: Session, sources: list[JobSource] | None = None) -> list[SourceRun]:
    """Ejecuta todas las fuentes; si una falla, registra el error y continúa."""
    active_sources = sources if sources is not None else get_default_sources()
    runs: list[SourceRun] = []

    for src in active_sources:
        run = SourceRun(source_name=src.name, started_at=datetime.now(UTC), status="ok")
        try:
            raw_jobs = src.fetch()
            if raw_jobs:
                purge_sample_fixtures(db, commit=False)
            inserted, duplicates = ingest_jobs(db, raw_jobs)
            run.fetched_count = len(raw_jobs)
            run.inserted_count = inserted
            run.duplicate_count = duplicates
            partial_errors = getattr(src, "last_errors", None)
            if partial_errors:
                run.error_message = "Errores parciales: " + ", ".join(partial_errors[:10])
            on_ingested = getattr(src, "on_ingested", None)
            if callable(on_ingested):
                on_ingested()
        except Exception as exc:  # noqa: BLE001 - aislamiento explícito por fuente
            db.rollback()
            run.status = "error"
            run.error_message = f"{type(exc).__name__}: {exc}"
            logger.warning("Error ejecutando fuente '%s': %s", src.name, exc)
        finally:
            run.finished_at = datetime.now(UTC)
            db.add(run)
            db.commit()
            runs.append(run)

    return runs
