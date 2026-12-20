"""Fuente abierta: Remotive API JSON."""

from __future__ import annotations

import httpx

from jobradar.sources.base import JobSource, RawJob, USER_AGENT, clean_html, parse_datetime


class RemotiveSource(JobSource):
    """Obtiene ofertas remotas de software/AI desde Remotive."""

    name = "remotive"
    API_URL = "https://remotive.com/api/remote-jobs?category=software-dev&limit=80"

    def fetch(self) -> list[RawJob]:
        resp = httpx.get(self.API_URL, headers={"User-Agent": USER_AGENT}, timeout=15.0)
        resp.raise_for_status()
        payload = resp.json()
        items = payload.get("jobs", []) if isinstance(payload, dict) else []

        jobs: list[RawJob] = []
        for item in items:
            title = str(item.get("title") or "").strip()
            company = str(item.get("company_name") or "").strip()
            if not title or not company:
                continue
            jobs.append(
                RawJob(
                    source=self.name,
                    external_id=str(item.get("id") or ""),
                    title=title,
                    company=company,
                    location=str(item.get("candidate_required_location") or "Remote"),
                    remote_type="remote",
                    url=item.get("url"),
                    description=clean_html(str(item.get("description") or "")),
                    posted_at=parse_datetime(item.get("publication_date")),
                )
            )
        return jobs
