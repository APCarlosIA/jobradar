"""Fuente abierta: Himalayas API JSON."""

from __future__ import annotations

import httpx

from jobradar.sources.base import JobSource, RawJob, USER_AGENT, clean_html, parse_datetime


class HimalayasSource(JobSource):
    """Obtiene ofertas remotas desde Himalayas."""

    name = "himalayas"
    API_URL = "https://himalayas.app/jobs/api?limit=50"

    def fetch(self) -> list[RawJob]:
        resp = httpx.get(self.API_URL, headers={"User-Agent": USER_AGENT}, timeout=15.0)
        resp.raise_for_status()
        payload = resp.json()
        items = payload.get("jobs", []) if isinstance(payload, dict) else []

        jobs: list[RawJob] = []
        for item in items:
            title = str(item.get("title") or "").strip()
            company = str(item.get("companyName") or "").strip()
            if not title or not company:
                continue
            locs = item.get("locationRestrictions") or []
            location = ", ".join(str(x) for x in locs) if isinstance(locs, list) and locs else "Remote"
            jobs.append(
                RawJob(
                    source=self.name,
                    external_id=str(item.get("guid") or ""),
                    title=title,
                    company=company,
                    location=location,
                    remote_type="remote",
                    url=item.get("applicationLink") or item.get("guid"),
                    description=clean_html(str(item.get("description") or "")),
                    salary_min=item.get("minSalary") or None,
                    salary_max=item.get("maxSalary") or None,
                    salary_currency=str(item.get("currency") or "USD"),
                    posted_at=parse_datetime(item.get("pubDate") or item.get("createdAt") or item.get("publishedAt")),
                )
            )
        return jobs
