"""Fuente abierta: Adzuna España API REST."""

from __future__ import annotations

import httpx

from jobradar.config import get_settings
from jobradar.profile.preferences import load_preferences
from jobradar.sources.base import (
    JobSource,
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

    def fetch(self) -> list[RawJob]:
        settings = get_settings()
        if not settings.adzuna_app_id or not settings.adzuna_app_key:
            return []

        prefs = load_preferences()
        params: dict[str, str | int] = {
            "app_id": settings.adzuna_app_id,
            "app_key": settings.adzuna_app_key,
            "results_per_page": 40,
            "what_or": "llm agents copilot n8n \"ai engineer\" \"power platform\" \"azure ai\"",  # `what` es AND: la cadena con OR daba 0
            "content-type": "application/json",
        }
        if prefs.max_age_days and prefs.max_age_days > 0:
            params["max_days_old"] = prefs.max_age_days
        resp = httpx.get(self.BASE_URL, params=params, headers={"User-Agent": USER_AGENT}, timeout=15.0)
        resp.raise_for_status()
        payload = resp.json()
        results = payload.get("results", []) if isinstance(payload, dict) else []

        jobs: list[RawJob] = []
        for item in results:
            title = str(item.get("title") or "").strip()
            company = str((item.get("company") or {}).get("display_name") or "").strip()
            location = str((item.get("location") or {}).get("display_name") or "España")
            if not title or not company:
                continue
            desc = clean_html(str(item.get("description") or ""))
            jobs.append(
                RawJob(
                    source=self.name,
                    external_id=str(item.get("id") or ""),
                    title=title,
                    company=company,
                    location=location,
                    remote_type=infer_remote_type(f"{title} {location}", desc),
                    url=item.get("redirect_url"),
                    description=desc,
                    salary_min=int(item["salary_min"]) if item.get("salary_min") else None,
                    salary_max=int(item["salary_max"]) if item.get("salary_max") else None,
                    salary_currency="EUR",
                    posted_at=parse_datetime(item.get("created")),
                )
            )
        return jobs
