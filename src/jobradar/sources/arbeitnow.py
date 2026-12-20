"""Fuente abierta: Arbeitnow API JSON (Europa y remoto, sin API key)."""

from __future__ import annotations

import httpx

from jobradar.sources.base import (
    JobSource,
    RawJob,
    USER_AGENT,
    clean_html,
    infer_remote_type,
    parse_datetime,
)


class ArbeitnowSource(JobSource):
    """Obtiene ofertas de tecnología en Europa/remoto desde Arbeitnow."""

    name = "arbeitnow"
    API_URL = "https://www.arbeitnow.com/api/job-board-api"

    def fetch(self) -> list[RawJob]:
        resp = httpx.get(self.API_URL, headers={"User-Agent": USER_AGENT}, timeout=15.0)
        resp.raise_for_status()
        payload = resp.json()
        items = payload.get("data", []) if isinstance(payload, dict) else []

        jobs: list[RawJob] = []
        for item in items[:80]:
            title = str(item.get("title") or "").strip()
            company = str(item.get("company_name") or "").strip()
            if not title or not company:
                continue
            loc = str(item.get("location") or "Europe")
            desc = clean_html(str(item.get("description") or ""))
            remote_type = "remote" if item.get("remote") else infer_remote_type(f"{title} {loc}", desc)
            jobs.append(
                RawJob(
                    source=self.name,
                    external_id=str(item.get("slug") or ""),
                    title=title,
                    company=company,
                    location=loc,
                    remote_type=remote_type,
                    url=item.get("url"),
                    description=desc,
                    posted_at=parse_datetime(item.get("created_at")),
                )
            )
        return jobs
