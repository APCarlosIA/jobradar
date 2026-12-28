"""Fuente abierta: We Work Remotely RSS."""

from __future__ import annotations

import feedparser
import httpx

from jobradar.sources.base import JobSource, RawJob, USER_AGENT, clean_html, parse_datetime, sanitize_error_message


class WeWorkRemotelySource(JobSource):
    """Lee los feeds RSS públicos de We Work Remotely: el de programación y el general."""

    name = "weworkremotely"
    RSS_URLS = (
        "https://weworkremotely.com/categories/remote-programming-jobs.rss",
        "https://weworkremotely.com/remote-jobs.rss",
    )

    def __init__(self) -> None:
        self.last_errors: list[str] = []

    def fetch(self) -> list[RawJob]:
        entries: dict[str, dict] = {}
        self.last_errors = []
        last_exc: Exception | None = None
        for url in self.RSS_URLS:
            try:
                resp = httpx.get(url, headers={"User-Agent": USER_AGENT}, timeout=15.0)
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                last_exc = exc
                self.last_errors.append(sanitize_error_message(str(exc)))
                continue
            for entry in feedparser.parse(resp.text).entries[:60]:
                entries.setdefault(str(entry.get("link") or entry.get("id") or ""), entry)
        if not entries and last_exc:
            raise last_exc

        jobs: list[RawJob] = []
        for entry in entries.values():
            raw_title = str(entry.get("title") or "").strip()
            if ":" in raw_title:
                company, title = [part.strip() for part in raw_title.split(":", 1)]
            else:
                company, title = "WeWorkRemotely", raw_title
            if not title:
                continue
            jobs.append(
                RawJob(
                    source=self.name,
                    external_id=str(entry.get("id") or entry.get("link") or ""),
                    title=title,
                    company=company,
                    location=str(entry.get("region") or "Remote"),
                    remote_type="remote",
                    url=entry.get("link"),
                    description=clean_html(str(entry.get("summary") or "")),
                    posted_at=parse_datetime(entry.get("published_parsed") or entry.get("published")),
                )
            )
        return jobs
