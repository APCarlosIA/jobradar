"""Fuente abierta: Jooble API REST (España y remoto)."""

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


class JoobleSource(JobSource):
    """Consulta la API de Jooble si `JOOBLE_API_KEY` está configurada en `.env`."""

    name = "jooble"
    BASE_URL = "https://jooble.org/api"

    def __init__(self) -> None:
        self._limiter = RateLimiter(0.4)
        self.last_errors: list[str] = []

    def fetch(self) -> list[RawJob]:
        settings = get_settings()
        api_key = settings.jooble_api_key.strip()
        if not api_key:
            return []

        url = f"{self.BASE_URL}/{api_key}"
        seen: set[str] = set()
        jobs: list[RawJob] = []
        self.last_errors = []
        last_exc: Exception | None = None

        # La cuota gratuita es pequeña: 5 consultas como máximo
        places = [(term, city or "Spain") for term, city in search_queries(load_preferences(), 4)]
        places += [(places[0][0], "Remote")] if places else []
        for keywords, place in places:
            body: dict[str, str | int] = {"keywords": keywords, "location": place, "ResultOnPage": 30, "page": 1}
            self._limiter.wait()
            try:
                resp = httpx.post(
                    url,
                    json=body,
                    headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
                    timeout=15.0,
                )
                resp.raise_for_status()
                payload = resp.json()
            except (httpx.HTTPError, ValueError) as exc:  # ValueError: respondió 200 sin JSON
                # Una consulta fallida no descarta los resultados de las demás
                last_exc = exc
                self.last_errors.append(f"jooble:{body['keywords']} ({type(exc).__name__})")
                continue
            items = payload.get("jobs", []) if isinstance(payload, dict) else []

            for item in items:
                ext_id = str(item.get("id") or "").strip()
                link = str(item.get("link") or "").strip()
                dedup_token = ext_id or link
                if dedup_token and dedup_token in seen:
                    continue
                if dedup_token:
                    seen.add(dedup_token)

                title = str(item.get("title") or "").strip()
                company = str(item.get("company") or "").strip() or "Desconocida"
                if not title:
                    continue

                location = str(item.get("location") or body.get("location") or "España").strip()
                desc = clean_html(str(item.get("snippet") or item.get("description") or ""))
                jobs.append(
                    RawJob(
                        source=self.name,
                        external_id=ext_id or None,
                        title=title,
                        company=company,
                        location=location,
                        remote_type=infer_remote_type(f"{title} {location}", desc),
                        url=link or None,
                        description=desc,
                        posted_at=parse_datetime(item.get("updated")),
                    )
                )

        if not jobs and last_exc is not None:
            raise last_exc
        return jobs
