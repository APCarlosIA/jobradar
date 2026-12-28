"""Deduplicación por URL canónica y por (empresa, título normalizado, ubicación)."""

from __future__ import annotations

from datetime import datetime, UTC
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobradar.models import Job
from jobradar.scoring.prefilter import STALE_SCORE
from jobradar.sources.base import RawJob

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "trk",
    "trackingid",
    "ref",
    "source",
    "gh_src",
    "lever-source",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "li_fat_id",
}

_REMOTE_LOC_TOKENS = {"remote", "remoto", "teletrabajo", "anywhere", "worldwide", "global"}


def _normalize_text(value: str) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower().replace(".", "")
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return " ".join(text.split())


def canonicalize_url(url: str | None) -> str | None:
    """Normaliza una URL http/https eliminando parámetros de tracking y barra final redundante."""
    if not url or not url.strip():
        return None
    parsed = urlparse(url.strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None

    clean_query = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS
    ]
    path = parsed.path.rstrip("/") or "/"
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            path,
            "",
            urlencode(sorted(clean_query)),
            "",
        )
    )


def _normalize_location_for_dedup(location: str) -> str:
    norm = _normalize_text(location)
    if not norm:
        return "desconocida"
    tokens = set(norm.split())
    if tokens & _REMOTE_LOC_TOKENS:
        return "remote"
    return norm


def build_dedup_key(company: str, title: str, location: str) -> str:
    """Construye la clave determinista `(empresa|título|ubicación)` normalizada."""
    return f"{_normalize_text(company)}|{_normalize_text(title)}|{_normalize_location_for_dedup(location)}"[:295]


def _as_utc(dt: datetime) -> datetime:
    return dt.astimezone(UTC) if dt.tzinfo else dt.replace(tzinfo=UTC)


_IN_CHUNK_SIZE = 500


def _chunked(values: list[str], size: int = _IN_CHUNK_SIZE):
    for i in range(0, len(values), size):
        yield values[i : i + size]


def _withdraw_estimated_salaries(db: Session, raw_jobs: list[RawJob]) -> None:
    """Retira importes guardados que Adzuna marca ahora como estimación suya.

    Se busca por el número del anuncio: la deduplicación puede juntar anuncios distintos.
    """
    # shortcut: un anuncio que no vuelve a llegar conserva su importe; no hay forma de saber si era estimado
    ids = [j.external_id for j in raw_jobs if j.source == "adzuna" and j.salary_predicted and j.external_id]
    for chunk in _chunked(ids):
        stmt = select(Job).where(
            Job.source == "adzuna",
            Job.external_id.in_(chunk),
            Job.salary_is_estimated.is_(False),  # la estimación de la IA se conserva
            Job.salary_min.is_not(None) | Job.salary_max.is_not(None),
        )
        for job in db.scalars(stmt):
            job.salary_min = job.salary_max = None
            job.score_hash = STALE_SCORE  # la nota se puso con ese salario
            if job.scoring_status == "scored":
                job.scoring_status = "pending_score"
                job.score_attempts = 0


def ingest_jobs(db: Session, raw_jobs: list[RawJob]) -> tuple[int, int]:
    """Inserta ofertas evitando duplicados por URL canónica o `dedup_key` (precarga por lotes sin N+1).

    Devuelve `(insertadas, duplicadas)`.
    """
    if not raw_jobs:
        return 0, 0

    prepared: list[tuple[RawJob, str | None, str]] = [
        (item, canonicalize_url(item.url), item.dedup_key or build_dedup_key(item.company, item.title, item.location))
        for item in raw_jobs
    ]

    all_dedup_keys = list(dict.fromkeys(dk for _, _, dk in prepared))
    all_canon_urls = list(dict.fromkeys(cu for _, cu, _ in prepared if cu))

    by_dedup_key: dict[str, Job] = {}
    by_canon_url: dict[str, Job] = {}

    for chunk in _chunked(all_dedup_keys):
        for job in db.scalars(select(Job).where(Job.dedup_key.in_(chunk))).all():
            by_dedup_key[job.dedup_key] = job
            if job.canonical_url:
                by_canon_url[job.canonical_url] = job

    missing_urls = [u for u in all_canon_urls if u not in by_canon_url]
    for chunk in _chunked(missing_urls):
        for job in db.scalars(select(Job).where(Job.canonical_url.in_(chunk))).all():
            by_dedup_key[job.dedup_key] = job
            if job.canonical_url:
                by_canon_url[job.canonical_url] = job

    inserted = 0
    duplicates = 0
    new_jobs: list[Job] = []

    for item, canon_url, dedup_key in prepared:
        existing = by_dedup_key.get(dedup_key)
        if existing is None and canon_url:
            existing = by_canon_url.get(canon_url)

        if existing is not None:
            if item.posted_at is not None:
                new_dt = _as_utc(item.posted_at)
                old_dt = _as_utc(existing.posted_at) if existing.posted_at else None
                if old_dt is None or new_dt > old_dt:
                    existing.posted_at = new_dt
            duplicates += 1
            continue

        job = Job(
            source=item.source,
            external_id=item.external_id,
            canonical_url=canon_url,
            dedup_key=dedup_key,
            title=item.title.strip()[:245],
            company=item.company.strip()[:175],
            location=item.location.strip()[:175],
            remote_type=item.remote_type,
            description=item.description,
            salary_min=item.salary_min,
            salary_max=item.salary_max,
            salary_currency=item.salary_currency,
            posted_at=_as_utc(item.posted_at) if item.posted_at is not None else None,
        )
        new_jobs.append(job)
        by_dedup_key[dedup_key] = job
        if canon_url:
            by_canon_url[canon_url] = job
        inserted += 1

    if new_jobs:
        db.add_all(new_jobs)
    _withdraw_estimated_salaries(db, raw_jobs)
    db.commit()
    return inserted, duplicates
