"""Fuente abierta: Working Nomads (API JSON pública de empleo remoto)."""

from __future__ import annotations

import httpx

from jobradar.profile.preferences import load_preferences
from jobradar.scoring.prefilter import matches_target_role
from jobradar.sources.base import JobSource, RawJob, USER_AGENT, clean_html, parse_datetime


class WorkingNomadsSource(JobSource):
    """Consume la API pública JSON de Working Nomads (sin API key)."""

    name = "workingnomads"
    API_URL = "https://www.workingnomads.com/api/exposed_jobs/"
    TECH_CATEGORIES = frozenset({"development", "system administration", "data", "devops", "ai", "engineering"})

    def fetch(self) -> list[RawJob]:
        resp = httpx.get(self.API_URL, headers={"User-Agent": USER_AGENT}, timeout=20.0)
        resp.raise_for_status()
        items = resp.json()
        if not isinstance(items, list):
            return []

        roles = load_preferences().target_roles
        jobs: list[RawJob] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            category = str(item.get("category_name") or "").strip().lower()
            title = str(item.get("title") or "").strip()
            tags = str(item.get("tags") or "").strip()
            if not title:
                continue
            if roles and category and category not in self.TECH_CATEGORIES:
                text_hint = f"{title} {tags}".lower()
                if not any(k in text_hint for k in ("ai", "llm", "python", "ml", "agent", "engineer", "developer")) and not (
                    matches_target_role(title, roles)
                ):
                    continue

            company = str(item.get("company_name") or "Desconocida").strip() or "Desconocida"
            loc = str(item.get("location") or "Remote").strip() or "Remote"
            desc = clean_html(str(item.get("description") or ""))
            url = str(item.get("url") or "").strip() or None

            jobs.append(
                RawJob(
                    source=self.name,
                    external_id=url,
                    title=title,
                    company=company,
                    location=loc,
                    remote_type="remote",
                    url=url,
                    description=desc,
                    posted_at=parse_datetime(item.get("pub_date")),
                )
            )
            if len(jobs) >= 120:
                break

        return jobs
