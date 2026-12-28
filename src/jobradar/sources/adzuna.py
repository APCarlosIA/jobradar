"""Fuente abierta: Adzuna España API REST."""

from __future__ import annotations

import httpx

from jobradar.config import get_settings
from jobradar.profile.preferences import load_preferences, search_queries
from jobradar.sources.base import (
    JobSource,
    RateLimiter,
    RawJob,
    USER_AGENT,
    clean_html,
    infer_remote_type,
    parse_datetime,
)


class AdzunaSource(JobSource):
    """Consulta la API de Adzuna ES si hay credenciales configuradas en `.env`."""

    name = "adzuna"
    BASE_URL = "https://api.adzuna.com/v1/api/jobs/es/search/1"

    def __init__(self) -> None:
        self._limiter = RateLimiter(0.4)
        self.last_errors: list[str] = []

    def fetch(self) -> list[RawJob]:
        settings = get_settings()
        if not settings.adzuna_app_id or not settings.adzuna_app_key:
            return []

        prefs = load_preferences()
        seen: set[str] = set()
        jobs: list[RawJob] = []
        self.last_errors = []
        last_exc: Exception | None = None

        for term, city in search_queries(prefs, 5):
            params: dict[str, str | int] = {
                "app_id": settings.adzuna_app_id,
                "app_key": settings.adzuna_app_key,
                "results_per_page": 40,
                "what": term,  # exige todas las palabras; `what_or` traería cualquier «engineer»
                "content-type": "application/json",
            }
            if city:
                params["where"] = city
            if prefs.max_age_days and prefs.max_age_days > 0:
                params["max_days_old"] = prefs.max_age_days
            self._limiter.wait()
            try:
                resp = httpx.get(self.BASE_URL, params=params, headers={"User-Agent": USER_AGENT}, timeout=15.0)
                resp.raise_for_status()
                payload = resp.json()
            except (httpx.HTTPError, ValueError) as exc:  # ValueError: respondió 200 sin JSON
                # Una consulta fallida no descarta los resultados de las demás
                last_exc = exc
                self.last_errors.append(f"adzuna:{term} ({type(exc).__name__})")
                continue
            results = payload.get("results", []) if isinstance(payload, dict) else []

            for item in results:
                ext_id = str(item.get("id") or "")
                if ext_id and ext_id in seen:
                    continue
                seen.add(ext_id)
                title = str(item.get("title") or "").strip()
                company = str((item.get("company") or {}).get("display_name") or "").strip()
                location = str((item.get("location") or {}).get("display_name") or "España")
                if not title or not company:
                    continue
                desc = clean_html(str(item.get("description") or ""))
                # Un salario predicho por Adzuna no es el de la oferta: no se guarda
                predicted = str(item.get("salary_is_predicted")) == "1"
                if predicted:
                    item = {**item, "salary_min": None, "salary_max": None}
                jobs.append(
                    RawJob(
                        source=self.name,
                        external_id=ext_id,
                        title=title,
                        company=company,
                        location=location,
                        remote_type=infer_remote_type(f"{title} {location}", desc),
                        url=item.get("redirect_url"),
                        description=desc,
                        salary_min=int(item["salary_min"]) if item.get("salary_min") else None,
                        salary_max=int(item["salary_max"]) if item.get("salary_max") else None,
                        salary_currency="EUR",
                        salary_predicted=predicted,
                        posted_at=parse_datetime(item.get("created")),
                    )
                )

        if not jobs and last_exc is not None:
            raise last_exc
        return jobs
