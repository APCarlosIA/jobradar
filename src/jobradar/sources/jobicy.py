"""Fuente abierta: Jobicy API v2 JSON (sin clave de API)."""

from __future__ import annotations

import httpx

from jobradar.profile.preferences import load_preferences, search_terms
from jobradar.sources.base import (
    JobSource,
    RateLimiter,
    RawJob,
    USER_AGENT,
    clean_html,
    parse_datetime,
)


class JobicySource(JobSource):
    """Obtiene ofertas tech remotas (Europa, España y por puesto) desde Jobicy."""

    name = "jobicy"
    API_URL = "https://jobicy.com/api/v2/remote-jobs"
    GEO_QUERIES: tuple[dict[str, str | int], ...] = (
        {"count": 50, "geo": "europe"},
        {"count": 50, "geo": "spain"},
    )

    def __init__(self) -> None:
        self.last_errors: list[str] = []
        self._limiter = RateLimiter(0.35)

    def fetch(self) -> list[RawJob]:
        seen_ids: set[str] = set()
        jobs: list[RawJob] = []
        self.last_errors = []
        last_exc: Exception | None = None

        tags = [{"count": 50, "tag": term} for term in search_terms(load_preferences(), 2)]
        for params in (*self.GEO_QUERIES, *tags):
            self._limiter.wait()
            try:
                resp = httpx.get(
                    self.API_URL,
                    params=params,
                    headers={"User-Agent": USER_AGENT},
                    timeout=15.0,
                )
                resp.raise_for_status()
                payload = resp.json()
            except (httpx.HTTPError, ValueError) as exc:  # ValueError: respondió 200 sin JSON
                # Una consulta fallida no descarta los resultados de las demás
                last_exc = exc
                self.last_errors.append(f"jobicy:{params} ({type(exc).__name__})")
                continue
            items = payload.get("jobs", []) if isinstance(payload, dict) else []

            for item in items:
                ext_id = str(item.get("id") or "").strip()
                if ext_id and ext_id in seen_ids:
                    continue
                if ext_id:
                    seen_ids.add(ext_id)

                title = str(item.get("jobTitle") or "").strip()
                company = str(item.get("companyName") or "").strip()
                if not title or not company:
                    continue

                raw_desc = str(item.get("jobDescription") or item.get("jobExcerpt") or "")
                location = str(item.get("jobGeo") or "Remote").strip() or "Remote"
                currency = str(item.get("salaryCurrency") or "EUR").strip() or "EUR"

                jobs.append(
                    RawJob(
                        source=self.name,
                        external_id=ext_id or None,
                        title=title,
                        company=company,
                        location=location,
                        remote_type="remote",
                        url=item.get("url"),
                        description=clean_html(raw_desc),
                        salary_min=item.get("annualSalaryMin"),
                        salary_max=item.get("annualSalaryMax"),
                        salary_currency=currency,
                        posted_at=parse_datetime(item.get("pubDate")),
                    )
                )

        if not jobs and last_exc is not None:
            raise last_exc
        return jobs
