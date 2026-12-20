"""Fuente abierta: We Work Remotely RSS."""

from __future__ import annotations

import feedparser
import httpx

from jobradar.sources.base import JobSource, RawJob, USER_AGENT, clean_html, parse_datetime


class WeWorkRemotelySource(JobSource):
    """Lee el feed RSS público de programación en We Work Remotely."""

    name = "weworkremotely"
    RSS_URL = "https://weworkremotely.com/categories/remote-programming-jobs.rss"

    def fetch(self) -> list[RawJob]:
        resp = httpx.get(self.RSS_URL, headers={"User-Agent": USER_AGENT}, timeout=15.0)
        resp.raise_for_status()
        feed = feedparser.parse(resp.text)

        jobs: list[RawJob] = []
        for entry in feed.entries[:60]:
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
