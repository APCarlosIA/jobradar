"""Fuente abierta: RemoteOK API JSON."""

from __future__ import annotations

import httpx

from jobradar.sources.base import JobSource, RawJob, USER_AGENT, clean_html, parse_datetime


class RemoteOKSource(JobSource):
    """Obtiene ofertas remotas de AI/Tech desde https://remoteok.com/api."""

    name = "remoteok"
    API_URL = "https://remoteok.com/api"

    def fetch(self) -> list[RawJob]:
        resp = httpx.get(self.API_URL, headers={"User-Agent": USER_AGENT}, timeout=15.0)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list):
            return []

        jobs: list[RawJob] = []
        for item in data:
            if len(jobs) >= 80:
                break
            if not isinstance(item, dict) or "position" not in item:
                continue
            title = str(item.get("position") or "").strip()
            company = str(item.get("company") or "").strip()
            if not title or not company:
                continue
            jobs.append(
                RawJob(
                    source=self.name,
                    external_id=str(item.get("id") or ""),
                    title=title,
                    company=company,
                    location=str(item.get("location") or "Remote"),
                    remote_type="remote",
                    url=item.get("url") or item.get("apply_url"),
                    description=clean_html(str(item.get("description") or "")),
                    salary_min=item.get("salary_min") or None,
                    salary_max=item.get("salary_max") or None,
                    salary_currency="USD",
                    posted_at=parse_datetime(item.get("date") or item.get("epoch")),
                )
            )
        return jobs[:80]
