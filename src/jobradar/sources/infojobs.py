"""Fuente abierta: InfoJobs España API v9 (HTTP Basic Auth)."""

from __future__ import annotations

import base64

import httpx

from jobradar.config import get_settings
from jobradar.profile.preferences import load_preferences, search_terms
from jobradar.sources.base import (
    JobSource,
    RateLimiter,
    RawJob,
    USER_AGENT,
    clean_html,
    infer_remote_type,
    parse_datetime,
)


def _map_infojobs_teleworking(item: dict, title: str, location: str, desc: str) -> str:
    tw = item.get("teleworking") or {}
    key = str(tw.get("key") or tw.get("value") or "").lower()
    if "solo-teletrabajo" in key or "100%" in key:
        return "remote"
    if "hibrido" in key or "híbrido" in key or "mixto" in key:
        return "hybrid"
    if "presencial" in key:
        return "onsite"
    return infer_remote_type(f"{title} {location}", desc)


class InfoJobsSource(JobSource):
    """Consulta la API pública de InfoJobs si hay credenciales configuradas en `.env`."""

    name = "infojobs"
    API_URL = "https://api.infojobs.net/api/9/offer"

    def __init__(self) -> None:
        self.last_errors: list[str] = []
        self._limiter = RateLimiter(0.4)

    def fetch(self) -> list[RawJob]:
        settings = get_settings()
        client_id = settings.infojobs_client_id.strip()
        client_secret = settings.infojobs_client_secret.strip()
        if not client_id or not client_secret:
            return []

        token = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode("ascii")
        headers = {
            "User-Agent": USER_AGENT,
            "Authorization": f"Basic {token}",
            "Accept": "application/json",
        }

        seen: set[str] = set()
        jobs: list[RawJob] = []
        self.last_errors = []
        last_exc: Exception | None = None

        # Sin provincia: la API exige su propia clave y una ciudad cualquiera no lo es
        for term in search_terms(load_preferences(), 4):
            params: dict[str, str | int] = {"q": term, "maxResults": 30}
            self._limiter.wait()
            try:
                resp = httpx.get(self.API_URL, params=params, headers=headers, timeout=15.0)
                resp.raise_for_status()
                payload = resp.json()
            except (httpx.HTTPError, ValueError) as exc:  # ValueError: respondió 200 sin JSON
                # Una consulta fallida no descarta los resultados de las demás
                last_exc = exc
                self.last_errors.append(f"infojobs:{params.get('q')} ({type(exc).__name__})")
                continue
            offers = payload.get("offers", []) if isinstance(payload, dict) else []

            for item in offers:
                ext_id = str(item.get("id") or "").strip()
                if ext_id and ext_id in seen:
                    continue
                if ext_id:
                    seen.add(ext_id)

                title = str(item.get("title") or "").strip()
                author = item.get("author") or item.get("profile") or {}
                company = str(author.get("name") or "").strip()
                if not title or not company:
                    continue

                city = str(item.get("city") or "").strip()
                province = str((item.get("province") or {}).get("value") or "").strip()
                loc_parts = [p for p in (city, province) if p]
                location = ", ".join(dict.fromkeys(loc_parts)) or "España"
                if "españa" not in location.lower() and "spain" not in location.lower():
                    location = f"{location}, Spain"

                desc_parts = [
                    str(item.get("description") or ""),
                    str(item.get("requirementMin") or ""),
                    str((item.get("category") or {}).get("value") or ""),
                    str((item.get("subcategory") or {}).get("value") or ""),
                ]
                desc = clean_html("\n\n".join(p for p in desc_parts if p.strip()))

                sal_min = (item.get("salaryMin") or {}).get("value")
                sal_max = (item.get("salaryMax") or {}).get("value")

                jobs.append(
                    RawJob(
                        source=self.name,
                        external_id=ext_id or None,
                        title=title,
                        company=company,
                        location=location,
                        remote_type=_map_infojobs_teleworking(item, title, location, desc),
                        url=item.get("link"),
                        description=desc,
                        salary_min=sal_min,
                        salary_max=sal_max,
                        salary_currency="EUR",
                        posted_at=parse_datetime(
                            item.get("published") or item.get("creationDate") or item.get("updateDate")
                        ),
                    )
                )

        if not jobs and last_exc is not None:
            raise last_exc
        return jobs
