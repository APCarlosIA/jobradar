"""Orquestación de ingesta multi-fuente con aislamiento de errores y registro."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
import logging

from sqlalchemy.orm import Session

from jobradar.fixtures_loader import purge_sample_fixtures
from jobradar.ingestion.enrich import enrich_descriptions
from jobradar.ingestion.dedup import ingest_jobs
from jobradar.models import SourceRun
from jobradar.profile.preferences import load_preferences
from jobradar.sources.adzuna import AdzunaSource
from jobradar.sources.arbeitnow import ArbeitnowSource
from jobradar.sources.ats import ATSSource
from jobradar.sources.base import JobSource, sanitize_error_message
from jobradar.sources.hackernews import HackerNewsHiringSource
from jobradar.sources.himalayas import HimalayasSource
from jobradar.sources.infojobs import InfoJobsSource
from jobradar.sources.jobicy import JobicySource
from jobradar.sources.jooble import JoobleSource
from jobradar.sources.jsearch import JSearchSource
from jobradar.sources.linkedin_email import LinkedInEmailSource
from jobradar.sources.regional import CastillaLeonSource, CataluniaSource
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
        CastillaLeonSource(),
        CataluniaSource(),
        AdzunaSource(),
        JoobleSource(),
        InfoJobsSource(),
        JSearchSource(),
        LinkedInEmailSource(),
    ]


def _fetch_one_source(src: JobSource) -> tuple[JobSource, datetime, list | None, Exception | None]:
    started_at = datetime.now(UTC)
    try:
        raw_jobs = src.fetch()
        return src, started_at, raw_jobs, None
    except Exception as exc:  # noqa: BLE001 - aislamiento explícito por fuente
        return src, started_at, None, exc


def run_ingestion(
    db: Session,
    sources: list[JobSource] | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
    max_workers: int = 6,
) -> list[SourceRun]:
    """Ejecuta las descargas de fuentes en paralelo y persiste en SQLite secuencialmente."""
    active_sources = sources if sources is not None else get_default_sources()
    runs: list[SourceRun] = []
    total = len(active_sources)
    if total == 0:
        return runs

    workers = max(1, min(max_workers, total))
    completed = 0

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_fetch_one_source, src) for src in active_sources]
        for fut in as_completed(futures):
            src, started_at, raw_jobs, fetch_exc = fut.result()
            run = SourceRun(source_name=src.name, started_at=started_at, status="ok")
            try:
                if fetch_exc is not None:
                    raise fetch_exc
                assert raw_jobs is not None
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
                safe_err = sanitize_error_message(exc)
                run.status = "error"
                run.error_message = safe_err
                logger.warning("Error ejecutando fuente '%s': %s", src.name, safe_err)
            finally:
                run.finished_at = datetime.now(UTC)
                db.add(run)
                db.commit()
                runs.append(run)
                completed += 1
                if on_progress is not None:
                    on_progress(completed, total, src.name)

    try:
        enrich_descriptions(db, load_preferences())
    except Exception as exc:  # noqa: BLE001 - completar textos es opcional, la búsqueda ya está guardada
        db.rollback()
        logger.warning("No se han podido completar las descripciones: %s", sanitize_error_message(exc))
    return runs
