"""Completa el texto de las ofertas que su listado trae casi vacías."""

from __future__ import annotations

import logging
from urllib.parse import quote

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from jobradar.models import Job
from jobradar.profile.preferences import Preferences
from jobradar.scoring.prefilter import evaluate_prefilter
from jobradar.sources.base import RateLimiter, USER_AGENT, clean_html, sanitize_error_message

logger = logging.getLogger(__name__)


def enrich_descriptions(db: Session, prefs: Preferences, limit: int = 40) -> int:
    """Pide el detalle a SmartRecruiters solo de las ofertas pendientes que pasan tus reglas.

    Una oferta ya puntuada no se toca: su nota quedaría basada en otro texto.
    """
    candidates = db.scalars(
        select(Job)
        .where(
            Job.source.like("smartrecruiters:%"),
            Job.scoring_status.in_(("pending_prefilter", "pending_score")),
            func.length(func.coalesce(Job.description, "")) < 200,
        )
        .order_by(Job.id.desc())
    ).all()

    limiter = RateLimiter(0.4)
    asked = updated = 0
    for job in candidates:
        if asked >= limit:
            break
        if not job.external_id or not evaluate_prefilter(job, prefs)[0]:
            continue
        asked += 1
        slug = job.source.partition(":")[2]
        url = f"https://api.smartrecruiters.com/v1/companies/{quote(slug, safe='')}/postings/{quote(job.external_id, safe='')}"
        limiter.wait()
        try:
            response = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=15.0)
            response.raise_for_status()
            sections = response.json()["jobAd"]["sections"].values()
            text = "\n\n".join(clean_html(str(part.get("text") or "")) for part in sections).strip()
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as exc:
            logger.warning("No se ha podido leer una oferta de SmartRecruiters: %s", sanitize_error_message(str(exc)))
            continue
        if text:
            job.description = text
            updated += 1
    db.commit()
    return updated
