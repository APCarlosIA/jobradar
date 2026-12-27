"""Fuente abierta: JSearch vía RapidAPI (Google for Jobs: Indeed, LinkedIn, Glassdoor...)."""

from __future__ import annotations

import httpx

from jobradar.config import get_settings
from jobradar.profile.preferences import TechnologiesConfig, load_preferences, search_terms
from jobradar.sources.base import (
    JobSource,
    RateLimiter,
    RawJob,
    USER_AGENT,
    clean_html,
    infer_remote_type,
    parse_datetime,
)


class JSearchSource(JobSource):
    """Consulta JSearch (RapidAPI) si `RAPIDAPI_KEY` está configurada en `.env`."""

    name = "jsearch"
    API_URL = "https://jsearch.p.rapidapi.com/search-v2"
    API_HOST = "jsearch.p.rapidapi.com"

    def __init__(self) -> None:
        self.last_errors: list[str] = []
        self._limiter = RateLimiter(0.5)

    def fetch(self) -> list[RawJob]:
        settings = get_settings()
        api_key = settings.rapidapi_key.strip()
        if not api_key:
            return []

        headers = {
            "User-Agent": USER_AGENT,
            "X-RapidAPI-Key": api_key,
            "X-RapidAPI-Host": self.API_HOST,
        }

        seen: set[str] = set()
        jobs: list[RawJob] = []
        self.last_errors = []
        last_exc: Exception | None = None

        prefs = load_preferences()
        # Solo puestos: en un OR, una tecnología suelta llenaría la página de ofertas ajenas
        roles = " OR ".join(search_terms(prefs.model_copy(update={"technologies": TechnologiesConfig()})))
        places = ["Spain", *prefs.locations.allowed_cities[:2]] if roles else []
        for place in places:
            params: dict[str, str | int] = {
                "query": f"{roles} {place}", "country": "es", "date_posted": "month", "num_pages": 1,
            }
            self._limiter.wait()
            try:
                resp = httpx.get(self.API_URL, params=params, headers=headers, timeout=20.0)
                resp.raise_for_status()
                payload = resp.json()
            except (httpx.HTTPError, ValueError) as exc:  # ValueError: respondió 200 sin JSON
                # Una consulta fallida no descarta los resultados de las demás
                last_exc = exc
                self.last_errors.append(f"jsearch:{str(params.get('query'))[:40]} ({type(exc).__name__})")
                continue
            raw_data = payload.get("data") if isinstance(payload, dict) else []
            if isinstance(raw_data, dict):
                items = raw_data.get("jobs", [])
            elif isinstance(raw_data, list):
                items = raw_data
            else:
                items = []

            for item in items:
                ext_id = str(item.get("job_id") or "").strip()
                if ext_id and ext_id in seen:
                    continue
                if ext_id:
                    seen.add(ext_id)

                title = str(item.get("job_title") or "").strip()
                company = str(item.get("employer_name") or "").strip()
                if not title or not company:
                    continue

                loc = str(item.get("job_location") or "").strip()
                if not loc:
                    loc_parts = [
                        str(item.get("job_city") or "").strip(),
                        str(item.get("job_state") or "").strip(),
                        str(item.get("job_country") or "").strip(),
                    ]
                    loc = ", ".join(p for p in loc_parts if p) or "Spain"

                desc = clean_html(str(item.get("job_description") or ""))
                is_remote = bool(item.get("job_is_remote"))
                remote_type = "remote" if is_remote else infer_remote_type(f"{title} {loc}", desc)
                currency = str(item.get("job_salary_currency") or "EUR").strip() or "EUR"

                jobs.append(
                    RawJob(
                        source=self.name,
                        external_id=ext_id or None,
                        title=title,
                        company=company,
                        location=loc,
                        remote_type=remote_type,
                        url=item.get("job_apply_link") or item.get("job_google_link"),
                        description=desc,
                        salary_min=item.get("job_min_salary"),
                        salary_max=item.get("job_max_salary"),
                        salary_currency=currency,
                        posted_at=parse_datetime(
                            item.get("job_posted_at_datetime_utc") or item.get("job_posted_at_timestamp")
                        ),
                    )
                )

        if not jobs and last_exc is not None:
            raise last_exc
        return jobs
